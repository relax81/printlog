"""Barcode-Scanner über MQTT: Rolle/Zubehör scannen, dann das Ziel – printlog verschiebt und meldet zurück.

Weg: Handscanner (z. B. NETUM C750) → ESP32 mit scanbridge (https://github.com/slastra/scanbridge) → MQTT-Broker →
printlog. printlog abonniert ``<präfix>/+/scan`` und ``<präfix>/+/health`` und antwortet auf jeden Scan mit einem
*Verdict* auf dem Antwort-Topic des Geräts (sonst ``<präfix>/<id>/verdict``).

Ablauf: erst den **Gegenstand** scannen, innerhalb von 60 s das **Ziel**.

* Filametrics-QR (``…/qrcodes/<uuid>``): über ``GET /api/qr-codes/{uuid}`` aufgelöst. Rolle oder Spule (dann die
  Rolle darauf) = Gegenstand, Lagerort (auch ein Drucker) = Ziel. Verschoben wird mit
  ``PATCH /api/filaments/{id}`` (``location_id``). Filament-Orte stehen nur in Filametrics, nicht in printlog.
* printlog-Codes: ``A-XXXX`` (Zubehör) und ``PL-XXXX`` (Druck) = Gegenstand, ``L-XXXX`` (Lagerort) = Ziel. Auch als
  Adresse ``…/go?q=…`` (so stehen sie auf den Etiketten).

Modus (Einstellung ``sc_mode``): Aus (keine Verbindung), Probelauf (Standard: alles erkennen und protokollieren,
nichts verschieben), Scharf. Jede Buchung merkt den alten Ort und lässt sich im Protokoll rückgängig machen.
Fehler werden nie geraten oder später heimlich nachgebucht: Scan ablehnen, rot melden, Grund ins Protokoll.

Das Verdict ist allgemein: ``result`` (ok | wait | error), ``reason`` (Code wie ``unknown``) und ``dry`` für
eigene Hardware (LED-Streifen, Summer), dazu ``color``/``blink``/``sustain`` für die LED der scanbridge-Firmware.
Das Passwort steht wie der Filametrics-Schlüssel in einer Datei im Datenordner (nie in DB oder Backup), die
Stack-Variable ``SCANNER_MQTT_PASSWORD`` geht vor.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import filametrics as fm
from . import mqtt
from . import storage as lg
from .db import Store, code_label
from .i18n import N_, t
from .ui import e, fmt_ts

log = logging.getLogger("printlog.scanner")

MODES = {"off": N_("Aus"), "dry": N_("Probelauf"), "live": N_("Scharf")}
DEFAULT_MODE = "dry"
ENV_PW = "SCANNER_MQTT_PASSWORD"
FLASHER_URL = "https://relax81.github.io/printlog-scanbridge/"
PW_FILE = "scanner-mqtt.key"
WINDOW_S = 60  # so lange wartet printlog nach dem Gegenstand auf das Ziel
LOG_KEEP = 1000
WEB_DEVICE = "web"  # Testscan von der Protokollseite

FM_QR_RE = re.compile(r"/qrcodes?/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
# Neue Form: Typ und ID stehen direkt in der Adresse (…/qr-codes/by-resource/spools/<uuid>)
FM_RES_RE = re.compile(r"/qr-codes/by-resource/(spools|filaments|locations)/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
TOPIC_RE = re.compile(r"[A-Za-z0-9_\-/]{1,60}")

# Gründe (``reason`` im Verdict und im Protokoll)
REASONS = {
    "moved": N_("Verschoben"),
    "dry": N_("Probelauf: würde verschoben"),
    "same": N_("Liegt schon dort"),
    "wait": N_("Erkannt, wartet auf das Ziel"),
    "unknown": N_("Unbekannter Code"),
    "not_found": N_("Code nicht gefunden"),
    "no_item": N_("Kein Gegenstand: erst Rolle, Spule, Zubehör oder Druck scannen, dann das Ziel"),
    "timeout": N_("Zeit abgelaufen: Gegenstand neu scannen"),
    "fm_target": N_("Filament-Rollen nur an Filametrics-Orte (Lagerort oder Drucker in Filametrics)"),
    "pl_target": N_("Zubehör und Drucke nur an printlog-Lagerorte (L-…)"),
    "empty_spool": N_("Auf dieser Spule ist keine Rolle"),
    "wait_refill": N_("Leere Spule erkannt, wartet auf das Nachfüll-Filament"),
    "loaded": N_("Auf die Spule gelegt"),
    "dry_load": N_("Probelauf: würde auf die Spule gelegt"),
    "spool_full": N_("Auf dieser Spule liegt schon eine Rolle"),
    "printer_full": N_("Drucker voll, kein Slot frei"),
    "fm_nokey": N_("Filametrics ist nicht verbunden"),
    "fm_net": N_("Filametrics nicht erreichbar"),
    "fm_api": N_("Filametrics lehnt ab"),
    "undone": N_("Rückgängig gemacht"),
}

# LED der scanbridge-Firmware (Farbe, Blinken, Haltezeit in ms; 0 = bis zum nächsten Scan).
# ``beep`` (Piezo, falls verbaut) nur bei Fehlern: gute Scans bestätigt der Scanner selbst.
LED = {
    "ok": {"color": "#00c800", "brightness": 40, "blink": 2, "sustain": 3000},
    "wait": {"color": "#8000ff", "brightness": 40, "blink": 1, "sustain": WINDOW_S * 1000},
    "error": {"color": "#ff0000", "brightness": 60, "blink": 3, "sustain": 0, "beep": "error"},
}
# Leere Spule erkannt: eigene Farbe (orange) und ein eigener Ton, damit man es hört
LED_EMPTY = {"color": "#ff8000", "brightness": 40, "blink": 1, "sustain": WINDOW_S * 1000, "beep": "info"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS sc_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL NOT NULL,
    device  TEXT,
    code    TEXT,
    result  TEXT,               -- ok | wait | error
    reason  TEXT,               -- Schlüssel aus REASONS
    mode    TEXT,               -- dry | live
    item    TEXT,               -- JSON {sys, type, id, label}
    target  TEXT,               -- JSON {sys, type, id, label}
    prev    TEXT,               -- JSON {id, label}: Ort vorher (für Rückgängig)
    detail  TEXT,
    undone  REAL
);
CREATE TABLE IF NOT EXISTS sc_qr (
    uuid   TEXT PRIMARY KEY,
    type   TEXT NOT NULL,       -- filaments | spools | locations
    id     TEXT NOT NULL,
    label  TEXT,
    ts     REAL
);
"""

def _ensure(store: Store) -> None:
    if not getattr(store, "_sc_ready", False):
        store._conn.executescript(SCHEMA)
        store._sc_ready = True  # type: ignore[attr-defined]


# ---- Einstellungen -----------------------------------------------------------------

def config(store: Store) -> dict[str, Any]:
    s = store.settings()
    port = str(s.get("sc_port") or "")
    return {
        "mode": s.get("sc_mode") if s.get("sc_mode") in MODES else DEFAULT_MODE,
        "host": (s.get("sc_host") or "").strip(),
        "port": int(port) if port.isdigit() else 1883,
        "user": (s.get("sc_user") or "").strip(),
        "prefix": (s.get("sc_prefix") or "scanbridge").strip().strip("/") or "scanbridge",
        "refill": s.get("sc_refill") != "0",  # leere Spule + Nachfüll-Filament: Standard an
    }


def env_password() -> str:
    return os.environ.get(ENV_PW, "")


def get_password(data_dir: Path | None) -> str:
    if env_password():
        return env_password()
    if data_dir is None:
        return ""
    try:
        return (data_dir / PW_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def set_password(data_dir: Path, pw: str | None) -> None:
    p = data_dir / PW_FILE
    if not pw:
        p.unlink(missing_ok=True)
        return
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(pw, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(p)


def save_form(store: Store, data_dir: Path, form: Any) -> bool:
    """Speichert den Tab Scanner. True = Verbindung betroffen (neu verbinden)."""
    before = (config(store), get_password(data_dir))
    if form.get("sc_mode") in MODES:
        store.set_setting("sc_mode", str(form["sc_mode"]))
    host = str(form.get("sc_host") or "").strip()
    store.set_setting("sc_host", host[:120] if re.fullmatch(r"[A-Za-z0-9.\-:\[\]]*", host) else None)
    port = str(form.get("sc_port") or "").strip()
    store.set_setting("sc_port", port if port.isdigit() and 0 < int(port) < 65536 else None)
    store.set_setting("sc_user", str(form.get("sc_user") or "").strip()[:120] or None)
    if form.get("sc_refill") in ("0", "1"):
        store.set_setting("sc_refill", str(form["sc_refill"]))
    prefix = str(form.get("sc_prefix") or "").strip().strip("/")
    store.set_setting("sc_prefix", prefix if prefix and TOPIC_RE.fullmatch(prefix) and "+" not in prefix else None)
    if not env_password():
        if form.get("sc_pw_del"):
            set_password(data_dir, None)
        elif str(form.get("sc_pw") or ""):
            set_password(data_dir, str(form["sc_pw"])[:200])
    return before != (config(store), get_password(data_dir))


# ---- Codes erkennen -----------------------------------------------------------------

def parse(code: str) -> tuple[str, str] | None:
    """Rohtext → ("fmqr", uuid) | ("fmres", "typ:uuid") | ("A"/"L", Kennung) | ("PL", Text) | None."""
    s = (code or "").strip()
    if not s:
        return None
    m = FM_RES_RE.search(s)
    if m:
        return "fmres", f"{m.group(1)}:{m.group(2).lower()}"
    m = FM_QR_RE.search(s)
    if m:
        return "fmqr", m.group(1).lower()
    if "://" in s or "?" in s:  # printlog-Adresse …/go?q=L-XXXX
        q = parse_qs(urlsplit(s).query).get("q")
        if not q:
            return None
        s = q[0].strip()
    item = lg.parse_item_code(s)
    if item:
        return item
    if s.upper().startswith("PL"):
        return "PL", s
    return None


def _thing(sys: str, kind: str, tid: Any, label: str, **extra: Any) -> dict[str, Any]:
    return {"sys": sys, "type": kind, "id": tid, "label": label, **extra}


def roll_label(r: dict[str, Any]) -> str:
    return " · ".join(str(v) for v in (r.get("brand"), r.get("name") or r.get("color_name")) if v) or t("Rolle")


def _cached_roll(store: Store, rid: str) -> dict[str, Any] | None:
    return next((r for r in fm.rolls(store) if r.get("id") == rid), None)


class ScanError(Exception):
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason, self.detail = reason, detail


def _fm_err(exc: Exception) -> ScanError:
    if isinstance(exc, fm.ApiError):
        if "available slot" in (exc.detail or "").lower():  # Filametrics: „Printer has no available slots for filaments“
            return ScanError("printer_full", exc.detail[:300])
        if exc.status == 404:
            return ScanError("not_found", "Filametrics 404")
        return ScanError("fm_api", f"{exc.status} {exc.code} {exc.detail}".strip()[:300])
    return ScanError("fm_net", str(exc)[:200] or type(exc).__name__)


# ---- Scanner (eine Instanz pro App) -------------------------------------------------

class Scanner:
    def __init__(self, store: Store, data_dir: Path | None, session: Any = None) -> None:
        self.store, self.data_dir, self.session = store, data_dir, session
        self.pending: dict[str, dict[str, Any]] = {}
        self.seen: dict[str, list[int]] = {}
        self.health: dict[str, dict[str, Any]] = {}
        self.state: dict[str, Any] = {"up": False, "error": "", "since": 0.0}
        self.client: mqtt.Client | None = None
        self._changed = asyncio.Event()
        self.settled = asyncio.Event()  # Verbindung steht oder ist gescheitert (nicht mehr „Verbindet …“)
        self._lock = asyncio.Lock()
        self.fm_client: Any = None  # Tests setzen hier einen Ersatz ein
        _ensure(store)

    # -- Filametrics --
    def _fm(self) -> Any:
        if self.fm_client is not None:
            return self.fm_client
        key = fm.get_key(self.data_dir)
        if not key or self.session is None:
            raise ScanError("fm_nokey")
        return fm.Client(self.session, key)

    async def _resolve_qr(self, uuid: str, direct: tuple[str, str] | None = None) -> dict[str, Any]:
        row = None if direct else self.store._conn.execute("SELECT * FROM sc_qr WHERE uuid = ?", (uuid,)).fetchone()
        client = self._fm()
        try:
            if direct:
                kind, did, label = direct[0], direct[1], ""
                if kind == "locations":
                    loc = await client.get(f"/api/locations/{did}")
                    pr = loc.get("printer") if isinstance(loc.get("printer"), dict) else None
                    label = str(loc.get("name") or "") + (f" ({pr.get('model')})" if pr and pr.get("model") else "")
            elif row:
                kind, did, label = row["type"], row["id"], row["label"]
            else:
                q = await client.get(f"/api/qr-codes/{uuid}")
                kind, did, label = str(q.get("data_type") or ""), str(q.get("data_id") or ""), ""
                if kind == "locations":
                    loc = await client.get(f"/api/locations/{did}")
                    pr = loc.get("printer") if isinstance(loc.get("printer"), dict) else None
                    label = str(loc.get("name") or "") + (f" ({pr.get('model')})" if pr and pr.get("model") else "")
                if kind in ("filaments", "spools", "locations") and did:
                    with self.store._lock, self.store._conn:
                        self.store._conn.execute("INSERT OR REPLACE INTO sc_qr (uuid, type, id, label, ts) VALUES (?, ?, ?, ?, ?)",
                                                 (uuid, kind, did, label, time.time()))
            if kind == "locations":
                return _thing("fm", "loc", did, label or t("Lagerort"))
            if kind == "spools":
                sp = await client.get(f"/api/spools/{did}")
                f = sp.get("filament") if isinstance(sp.get("filament"), dict) else None
                if not f or not f.get("id"):
                    if not config(self.store)["refill"]:
                        raise ScanError("empty_spool", str(sp.get("name") or ""))
                    return _thing("fm", "spool", did, str(sp.get("name") or "") or t("Leere Spule"))
                did = str(f["id"])
            if kind in ("spools", "filaments"):
                r = _cached_roll(self.store, did)
                return _thing("fm", "roll", did, roll_label(r) if r else t("Rolle"))
        except ScanError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _fm_err(exc) from exc
        raise ScanError("not_found", kind)

    async def resolve(self, code: str) -> dict[str, Any]:
        p = parse(code)
        if not p:
            raise ScanError("unknown")
        kind, val = p
        if kind == "fmqr":
            return await self._resolve_qr(val)
        if kind == "fmres":
            typ, _, rid = val.partition(":")
            return await self._resolve_qr("", (typ, rid))
        if kind == "L":
            loc = lg.by_code(self.store, "locations", val)
            if loc:
                return _thing("pl", "loc", loc["id"], f'{loc["name"]} (L-{val})')
        elif kind == "A":
            acc = lg.by_code(self.store, "accessories", val)
            if acc:
                return _thing("pl", "acc", acc["id"], f'{acc.get("name") or ""} (A-{val})')
        else:
            jid = self.store.find_code(val)
            if jid:
                j = self.store._conn.execute("SELECT task_name, code FROM jobs WHERE id = ?", (jid,)).fetchone()
                return _thing("pl", "job", jid, f'{j["task_name"] or ""} ({code_label(j["code"])})')
        raise ScanError("not_found", code[:60])

    # -- Verschieben --
    async def move(self, item: dict[str, Any], target: dict[str, Any], live: bool) -> tuple[str, dict[str, Any] | None]:
        """Gibt (Grund, alter Ort) zurück; Fehler als ScanError."""
        if item["sys"] == "fm":
            if target["sys"] != "fm":
                raise ScanError("fm_target")
            client = self._fm()
            try:
                f = await client.get(f"/api/filaments/{item['id']}")
            except Exception as exc:  # noqa: BLE001
                raise _fm_err(exc) from exc
            loc = f.get("location") if isinstance(f.get("location"), dict) else {}
            prev = {"id": f.get("location_id") or loc.get("id"), "label": loc.get("name") or ""}
            r = fm.roll(f)
            if r:
                item["label"] = roll_label(r)
            if str(prev["id"] or "") == str(target["id"]):
                return "same", prev
            if live:
                try:
                    await client.request("PATCH", f"/api/filaments/{item['id']}", json_body={"location_id": target["id"]})
                except Exception as exc:  # noqa: BLE001
                    raise _fm_err(exc) from exc
                self._cache_loc(item["id"], target["label"])
            return ("moved" if live else "dry"), prev
        if target["sys"] != "pl":
            raise ScanError("pl_target")
        table = "accessories" if item["type"] == "acc" else "jobs"
        row = self.store._conn.execute(f"SELECT location_id FROM {table} WHERE id = ?", (item["id"],)).fetchone()
        pid = row["location_id"] if row else None
        ploc = lg.location(self.store, pid) if pid else None
        prev = {"id": pid, "label": ploc["name"] if ploc else ""}
        if pid == target["id"]:
            return "same", prev
        if live:
            (lg.assign_accessories if table == "accessories" else lg.assign_jobs)(self.store, [item["id"]], target["id"])
        return ("moved" if live else "dry"), prev

    async def load(self, spool: dict[str, Any], roll: dict[str, Any], live: bool) -> str:
        """Nachfüll-Filament auf eine leere Spule legen (PATCH /api/spools/{id}/swap-filament)."""
        client = self._fm()
        try:
            sp = await client.get(f"/api/spools/{spool['id']}")
            f = sp.get("filament") if isinstance(sp.get("filament"), dict) else None
            if f and f.get("id"):  # nicht überschreiben: nur leere Spulen
                raise ScanError("spool_full", str(sp.get("name") or ""))
            if live:
                await client.request("PATCH", f"/api/spools/{spool['id']}/swap-filament", json_body={"new_filament_id": roll["id"]})
        except ScanError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _fm_err(exc) from exc
        return "loaded" if live else "dry_load"

    def _cache_loc(self, rid: str, label: str) -> None:
        """Gespeicherten Filametrics-Stand gleich mitziehen (Name des neuen Orts), bis zum nächsten Abgleich."""
        rs = fm.rolls(self.store)
        for r in rs:
            if r.get("id") == rid:
                r["loc"] = re.sub(r" \([^)]*\)$", "", label)
                fm.save_rolls(self.store, rs)
                return

    # -- Ein Scan --
    async def handle(self, device: str, code: str, seq: int | None = None, now: float | None = None) -> dict[str, Any]:
        """Verarbeitet einen Scan und gibt das Verdict zurück (ohne LED-Felder: siehe :func:`verdict`)."""
        async with self._lock:
            now = now or time.time()
            mode = config(self.store)["mode"]
            if mode == "off" and device != WEB_DEVICE:
                return {"result": "error", "reason": "off"}
            live = mode == "live"
            try:
                thing = await self.resolve(code)
            except ScanError as exc:
                return self._log(device, code, "error", exc.reason, mode, detail=exc.detail, now=now)
            pend = self.pending.get(device)
            if pend and now - pend["ts"] > WINDOW_S:
                pend = None
            ptype = pend["item"]["type"] if pend else ""
            if (thing["type"], ptype) in (("spool", "roll"), ("roll", "spool")):
                # Leere Spule + Nachfüll-Filament (egal in welcher Reihenfolge): Filament auf die Spule legen
                self.pending.pop(device, None)
                roll, spool = (thing, pend["item"]) if thing["type"] == "roll" else (pend["item"], thing)
                try:
                    reason = await self.load(spool, roll, live)
                except ScanError as exc:
                    return self._log(device, code, "error", exc.reason, mode, item=roll, target=spool, detail=exc.detail, now=now)
                return self._log(device, code, "ok", reason, mode, item=roll, target=spool, now=now)
            if thing["type"] == "spool":
                self.pending[device] = {"item": thing, "ts": now}
                return self._log(device, code, "wait", "wait_refill", mode, item=thing, now=now)
            if thing["type"] != "loc":
                self.pending[device] = {"item": thing, "ts": now}
                return self._log(device, code, "wait", "wait", mode, item=thing, now=now)
            pend = self.pending.pop(device, None)
            if pend and pend["item"]["type"] == "spool":
                return self._log(device, code, "error", "empty_spool", mode, item=pend["item"], target=thing, now=now)
            if not pend:
                return self._log(device, code, "error", "no_item", mode, target=thing, now=now)
            if now - pend["ts"] > WINDOW_S:
                return self._log(device, code, "error", "timeout", mode, item=pend["item"], target=thing, now=now)
            try:
                reason, prev = await self.move(pend["item"], thing, live)
            except ScanError as exc:
                return self._log(device, code, "error", exc.reason, mode, item=pend["item"], target=thing,
                                 detail=exc.detail, now=now)
            return self._log(device, code, "ok", reason, mode, item=pend["item"], target=thing, prev=prev, now=now)

    def _log(self, device: str, code: str, result: str, reason: str, mode: str, item: dict | None = None,
             target: dict | None = None, prev: dict | None = None, detail: str = "", now: float | None = None) -> dict[str, Any]:
        mode = "live" if mode == "live" else "dry"
        j = lambda v: json.dumps(v, ensure_ascii=False) if v is not None else None  # noqa: E731
        with self.store._lock, self.store._conn:
            cur = self.store._conn.execute(
                "INSERT INTO sc_log (ts, device, code, result, reason, mode, item, target, prev, detail) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (now or time.time(), device[:60], (code or "")[:300], result, reason, mode, j(item), j(target), j(prev), detail or None))
            lid = cur.lastrowid
            if lid and lid % 50 == 0:
                self.store._conn.execute("DELETE FROM sc_log WHERE id <= ?", (lid - LOG_KEEP,))
        if result == "error":
            log.info("Scan %s abgelehnt: %s %s", code[:60], reason, detail)
        return {"result": result, "reason": reason, "dry": mode != "live", "log": lid}

    # -- Rückgängig --
    async def undo(self, lid: int) -> str:
        """Eine Buchung zurück an den alten Ort. Gibt "" (ok) oder den Grund zurück."""
        r = entry(self.store, lid)
        if not r or r["result"] != "ok" or r["reason"] != "moved" or r["undone"] or r["mode"] != "live":
            return "not_found"
        item, prev = r["item"] or {}, r["prev"] or {}
        if item.get("sys") == "fm":
            try:
                await self._fm().request("PATCH", f"/api/filaments/{item['id']}", json_body={"location_id": prev.get("id")})
            except ScanError as exc:
                return exc.reason
            except Exception as exc:  # noqa: BLE001
                return _fm_err(exc).reason
            self._cache_loc(item["id"], prev.get("label") or "")
        else:
            pid = prev.get("id")
            if pid and not lg.location(self.store, pid):
                pid = None
            (lg.assign_accessories if item.get("type") == "acc" else lg.assign_jobs)(self.store, [item["id"]], pid)
        with self.store._lock, self.store._conn:
            self.store._conn.execute("UPDATE sc_log SET undone = ? WHERE id = ?", (time.time(), lid))
        return ""

    # -- MQTT --
    def reload(self) -> None:
        """Einstellungen geändert: Verbindung neu aufbauen."""
        self.settled.clear()
        self.state = {"up": False, "error": "", "since": 0.0}
        self._changed.set()

    async def wait_settled(self, timeout: float) -> None:
        """Nach dem Speichern kurz warten, damit die Seite gleich „Verbunden“ oder den Fehler zeigen kann."""
        try:
            await asyncio.wait_for(self.settled.wait(), timeout)
        except asyncio.TimeoutError:
            pass

    async def on_message(self, topic: str, payload: bytes, props: dict[int, Any]) -> None:
        cfg = config(self.store)
        parts = topic.split("/")
        if len(parts) < 3 or "/".join(parts[:-2]) != cfg["prefix"]:
            return
        device, kind = parts[-2], parts[-1]
        try:
            data = json.loads(payload or b"{}")
        except ValueError:
            data = {"code": payload.decode("utf-8", "replace")} if kind == "scan" else {}
        if not isinstance(data, dict):
            data = {"code": str(data)} if kind == "scan" else {}
        if kind == "health":
            self.health[device] = {"battery_pct": data.get("battery_pct"), "bridge_mv": data.get("bridge_mv"),
                                   "ts": time.time()}
            return
        if kind != "scan":
            return
        seq = data.get("seq") if isinstance(data.get("seq"), int) else None
        if seq is not None:  # QoS 1 kann doppelt zustellen
            seen = self.seen.setdefault(device, [])
            if seq in seen:
                return
            seen.append(seq)
            del seen[:-50]
        v = await self.handle(device, str(data.get("code") or ""), seq)
        if v.get("reason") == "off":
            return
        reply = props.get(mqtt.RESPONSE_TOPIC) or f"{cfg['prefix']}/{device}/verdict"
        out = {mqtt.CORRELATION: props[mqtt.CORRELATION]} if mqtt.CORRELATION in props else {}
        if self.client:
            await self.client.publish(reply, json.dumps(verdict(v, seq)).encode(), out)

    async def loop(self) -> None:
        """Hintergrund: verbunden bleiben, solange ein Broker eingetragen und der Modus nicht „Aus“ ist."""
        await asyncio.sleep(3)
        wait = 5.0
        while True:
            self._changed.clear()
            cfg = config(self.store)
            if cfg["mode"] == "off" or not cfg["host"]:
                self.state = {"up": False, "error": "", "since": 0.0}
                self.settled.set()
                await self._wait_change(3600)
                continue
            self.client = mqtt.Client(cfg["host"], cfg["port"], f"printlog-{os.getpid()}", cfg["user"],
                                      get_password(self.data_dir))
            topics = [(f"{cfg['prefix']}/+/scan", 1), (f"{cfg['prefix']}/+/health", 0)]

            def up() -> None:
                nonlocal wait
                self.state = {"up": True, "error": "", "since": time.time()}
                self.settled.set()
                wait = 5.0

            run = asyncio.create_task(self.client.run(topics, self.on_message, up))
            change = asyncio.create_task(self._changed.wait())
            done, _ = await asyncio.wait({run, change}, return_when=asyncio.FIRST_COMPLETED)
            if change in done:
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)
                continue
            change.cancel()
            exc = run.exception() if not run.cancelled() else None
            self.state = {"up": False, "error": (exc.code if isinstance(exc, mqtt.MqttError) else "net") if exc else "closed",
                          "since": time.time(), "detail": str(exc or "")[:200]}
            self.settled.set()
            if exc and not isinstance(exc, mqtt.MqttError):
                log.warning("MQTT: %s", exc)
            await self._wait_change(wait)
            wait = min(wait * 2, 120.0)

    async def _wait_change(self, s: float) -> None:
        try:
            await asyncio.wait_for(self._changed.wait(), s)
        except asyncio.TimeoutError:
            pass


def verdict(v: dict[str, Any], seq: int | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"seq": seq} if seq is not None else {}
    out.update({"result": v["result"], "reason": v["reason"], "dry": bool(v.get("dry"))})
    out.update(LED_EMPTY if v["reason"] == "wait_refill" else LED.get(v["result"], LED["error"]))
    return out


# ---- Protokoll ----------------------------------------------------------------------

def _row(r: Any) -> dict[str, Any]:
    d = dict(r)
    for k in ("item", "target", "prev"):
        try:
            d[k] = json.loads(d[k]) if d.get(k) else None
        except ValueError:
            d[k] = None
    return d


def entry(store: Store, lid: int) -> dict[str, Any] | None:
    _ensure(store)
    r = store._conn.execute("SELECT * FROM sc_log WHERE id = ?", (lid,)).fetchone()
    return _row(r) if r else None


def entries(store: Store, limit: int = 200) -> list[dict[str, Any]]:
    _ensure(store)
    return [_row(r) for r in store._conn.execute("SELECT * FROM sc_log ORDER BY id DESC LIMIT ?", (limit,))]


def reason_text(code: str) -> str:
    return t(REASONS[code]) if code in REASONS else code


# ---- Oberfläche ---------------------------------------------------------------------

ERRORS = {
    "net": N_("Broker nicht erreichbar"),
    "login": N_("Benutzername oder Passwort falsch"),
    "not authorized": N_("Keine Berechtigung (Benutzer darf das Topic nicht lesen)"),
    "closed": N_("Verbindung vom Broker getrennt"),
}


def status_html(sc: Scanner | None, store: Store) -> str:
    cfg = config(store)
    if cfg["mode"] == "off":
        return f'<span class="muted">{e(t("Aus"))}</span>'
    if not cfg["host"]:
        return f'<span class="muted">{e(t("Kein Broker eingetragen"))}</span>'
    st = (sc.state if sc else {}) or {}
    if st.get("up"):
        return '<span class="scok">✓ ' + e(t("Verbunden seit {when}", when=fmt_ts(st.get("since")))) + "</span>"
    if st.get("error"):
        code = str(st["error"])
        return (f'<span class="bad" title="{e(st.get("detail") or "")}">⚠ {e(t(ERRORS[code]) if code in ERRORS else code)}</span>'
                f' <span class="muted">({e(fmt_ts(st.get("since")))}, {e(t("versucht es weiter"))})</span>')
    return f'<span class="muted" data-busy="1">⏳ {e(t("Verbindet …"))}</span>'


def status_json(sc: Scanner | None, store: Store) -> dict[str, Any]:
    """Für die Live-Anzeige im Tab Scanner (fragt alle 2 s, solange „Verbindet …“ oder ein Fehler da steht)."""
    html = status_html(sc, store)
    st = (sc.state if sc else {}) or {}
    return {"state": html, "devices": devices_html(sc), "up": bool(st.get("up"))}


STATUS_JS = """<script>(()=>{const s=document.getElementById('scstate'),d=document.getElementById('scdev');if(!s)return;
let n=0;const tick=()=>{if(++n>90)return;fetch('api/scanner/status',{cache:'no-store'}).then(r=>r.json()).then(j=>{
s.innerHTML=j.state;if(d)d.innerHTML=j.devices;setTimeout(tick,j.up?20000:2000)}).catch(()=>setTimeout(tick,5000))};
setTimeout(tick,1500)})()</script>"""


def devices_html(sc: Scanner | None) -> str:
    if not sc or not sc.health:
        return f'<span class="muted">{e(t("Noch keine Meldung von einem Scanner."))}</span>'
    out = []
    for dev, h in sorted(sc.health.items()):
        bat = f'🔋 {h["battery_pct"]} %' if isinstance(h.get("battery_pct"), (int, float)) else "🔋 –"
        bridge = f' · ESP {h["bridge_mv"] / 1000:.2f} V' if isinstance(h.get("bridge_mv"), (int, float)) and h["bridge_mv"] else ""
        out.append(f'<div><b>{e(dev)}</b> {e(bat)}{e(bridge)} <span class="muted">· {e(fmt_ts(h.get("ts")))}</span></div>')
    return "".join(out)


def settings_pane(store: Store, data_dir: Path | None, sc: Scanner | None) -> str:
    cfg = config(store)
    pw = get_password(data_dir)
    mode_opts = "".join(f'<option value="{k}"{" selected" if k == cfg["mode"] else ""}>{e(t(v))}</option>' for k, v in MODES.items())
    if env_password():
        pw_ctl = (f'<input id="s_scpw" value="••••" disabled><small class="fhint muted">'
                  f'{e(t("Kommt aus der Stack-Variable SCANNER_MQTT_PASSWORD. Ändern nur dort."))}</small>')
    else:
        del_box = (f'<label class="mwork" style="margin-left:0"><input type="checkbox" name="sc_pw_del" value="1"> {e(t("Passwort entfernen"))}</label>'
                   if pw else "")
        pw_ctl = (f'<span class="fctl"><input id="s_scpw" name="sc_pw" type="password" autocomplete="new-password" maxlength="200" '
                  f'placeholder="{e(t("Gespeichert") if pw else "")}" style="flex:1 1 200px;max-width:260px">{del_box}</span>'
                  f'<small class="fhint muted">{e(t("Steht in einer eigenen Datei im Datenordner, nicht in der Datenbank und nie im Backup. Die Stack-Variable SCANNER_MQTT_PASSWORD geht vor."))}</small>')
    return f"""<h2 style="margin-top:0">{e(t("Scanner"))}</h2>
<p class="muted">{e(t("Ein Handscanner schickt über einen ESP32 mit scanbridge jeden Scan per MQTT an printlog. Erst den Gegenstand scannen (Filametrics-Rolle oder -Spule, Zubehör A-…, Druck PL-…), dann innerhalb von 60 Sekunden das Ziel (Filametrics-Lagerort oder -Drucker bzw. printlog-Lagerort L-…). Die LED am ESP zeigt grün (erledigt), violett (wartet auf das Ziel) oder rot (abgelehnt)."))}</p>
<input type="hidden" name="sc_form" value="1">
<div class="fbox">
<div class="frow"><span class="flbl">{e(t("Verbindung"))}</span><span id="scstate">{status_html(sc, store)}</span></div>
<div class="frow"><label class="flbl" for="s_scmode">{e(t("Modus"))}</label><select id="s_scmode" name="sc_mode">{mode_opts}</select>
<small class="fhint muted">{e(t("Probelauf: printlog erkennt alles, meldet zurück und schreibt ins Protokoll, verschiebt aber nichts. Scharf: verschiebt wirklich (Filament in Filametrics, Zubehör und Drucke in printlog). Aus: keine Verbindung zum Broker."))}</small></div>
<div class="frow"><label class="flbl" for="s_screfill">{e(t("Leere Spulen auffüllen"))}</label><span class="fctl"><select id="s_screfill" name="sc_refill"><option value="1"{"" if not cfg["refill"] else " selected"}>{e(t("Ein"))}</option><option value="0"{" selected" if not cfg["refill"] else ""}>{e(t("Aus"))}</option></select></span>
<small class="fhint muted">{e(t("Eine leere Spule scannen, dann das Nachfüll-Filament (oder umgekehrt): das Filament wird der Spule zugeordnet. Ein eigener Ton und orange LED zeigen die leere Spule. Aus: eine leere Spule wird wie bisher abgelehnt."))}</small></div>
<div class="frow"><span class="flbl">{e(t("Scanner"))}</span><span id="scdev">{devices_html(sc)}</span></div>
<div class="frow"><span class="flbl">{e(t("Protokoll"))}</span><span class="fctl"><a class="btn sm" href="scanner">{e(t("Protokoll öffnen"))}</a></span></div>
<div class="frow"><span class="flbl">{e(t("ESP-Firmware"))}</span><span class="fctl"><a class="btn sm" href="{FLASHER_URL}" target="_blank" rel="noopener">{e(t("ESP flashen und einrichten"))} ↗</a></span>
<small class="fhint muted">{e(t("Webflasher im Browser (Chrome oder Edge am PC): Firmware aufspielen, danach WLAN, MQTT und Pins des ESP auf seiner eigenen Einrichtungsseite eintragen. Nichts muss kompiliert werden."))}</small></div>
</div>
<h2>MQTT</h2>
<div class="fbox">
<div class="frow"><label class="flbl" for="s_schost">{e(t("Broker"))}</label><input id="s_schost" name="sc_host" value="{e(cfg["host"])}" placeholder="homeassistant.local" maxlength="120" autocomplete="off" spellcheck="false"></div>
<div class="frow"><label class="flbl" for="s_scport">{e(t("Port"))}</label><span class="fctl"><input class="num" id="s_scport" name="sc_port" inputmode="numeric" value="{cfg["port"]}"></span></div>
<div class="frow"><label class="flbl" for="s_scuser">{e(t("Benutzer"))}</label><input id="s_scuser" name="sc_user" value="{e(cfg["user"])}" maxlength="120" autocomplete="off" spellcheck="false"></div>
<div class="frow"><label class="flbl" for="s_scpw">{e(t("Passwort"))}</label>{pw_ctl}</div>
<div class="frow"><label class="flbl" for="s_scprefix">{e(t("Topic-Präfix"))}</label><input id="s_scprefix" name="sc_prefix" value="{e(cfg["prefix"])}" maxlength="60" spellcheck="false">
<small class="fhint muted">{e(t("printlog liest <Präfix>/+/scan und <Präfix>/+/health und antwortet auf <Präfix>/<Gerät>/verdict. Es darf nur ein Programm auf Scans antworten."))}</small></div>
</div>
<style>#scstate .scok{{color:#1a9e55;font-weight:600}}#scstate .bad{{color:#d33;font-weight:600}}</style>{STATUS_JS}"""


LIVE_JS = """<script>(function(){let last=__LAST__,busy=false;const body=document.getElementById('sclogbody');
const tick=()=>{if(document.hidden||busy||!body)return;busy=true;
fetch('api/scanner/log?after='+last,{cache:'no-store'}).then(r=>r.json()).then(j=>{
if(j.html){const em=document.getElementById('scempty');if(em)em.hidden=true;body.insertAdjacentHTML('afterbegin',j.html);const rows=body.children;while(rows.length>200)body.lastElementChild.remove();}
last=j.last;}).catch(()=>{}).finally(()=>{busy=false;});};
setInterval(tick,1500);document.addEventListener('visibilitychange',tick);})();</script>"""

LOG_CSS = """
.sclog{width:100%;border-collapse:collapse}.sclog td,.sclog th{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.sclog .wait td{color:var(--muted)}.sclog .bad{color:#d33}.sclog .undone{opacity:.55}
.sclog small{display:block;color:var(--muted)}
.scpill{display:inline-block;font-size:11px;padding:1px 7px;border-radius:9px;border:1px solid var(--line);margin-left:4px;color:var(--muted)}
.sctest{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:10px 0 18px}.sctest input{flex:1 1 260px;max-width:420px}
@media (max-width:700px){.sclog thead{display:none}.sclog tr{display:block;padding:8px 0;border-bottom:1px solid var(--line)}
 .sclog td{display:block;border:0;padding:2px 0}}
"""


def _where(x: dict | None) -> str:
    if not x:
        return "–"
    sys = "Filametrics" if x.get("sys") == "fm" else "printlog"
    return f'{e(x.get("label") or "–")} <span class="scpill">{sys}</span>'


def _row_html(r: dict[str, Any]) -> str:
    item, target, prev = r.get("item"), r.get("target"), r.get("prev")
    what = _where(item) if item else f'<code>{e((r.get("code") or "")[:80])}</code>'
    move = ""
    if target:
        move = (f'<small>{e(t("von"))} {e((prev or {}).get("label") or "–")}</small>' if prev else "") + f'→ {_where(target)}'
    res = r["result"]
    txt = e(reason_text(r["reason"])) + (f'<small>{e(r["detail"])}</small>' if r.get("detail") else "")
    if res == "error":
        txt = f'<span class="bad">✕ {txt}</span>'
    elif res == "ok":
        txt = f"✓ {txt}"
    if r["mode"] == "dry" and res == "ok":
        txt += f' <span class="scpill">{e(t("Probelauf"))}</span>'
    act = ""
    if r.get("undone"):
        txt += f'<small>↩ {e(t("Rückgängig gemacht"))} {e(fmt_ts(r["undone"]))}</small>'
    elif res == "ok" and r["reason"] == "moved" and r["mode"] == "live":
        act = (f'<form method="post" action="scanner/undo/{r["id"]}" style="margin:0">'
               f'<button class="btn sm" type="submit">↩ {e(t("Rückgängig"))}</button></form>')
    cls = " ".join(c for c in ("wait" if res == "wait" else "", "undone" if r.get("undone") else "") if c)
    return (f'<tr class="{cls}"><td>{e(fmt_ts(r["ts"]))}<small>{e(r.get("device") or "")}</small></td>'
             f'<td>{what}</td><td>{move}</td><td>{txt}</td><td>{act}</td></tr>')


def log_since(store: Store, after: int) -> dict[str, Any]:
    """Cheap live check: one MAX(id) query; rows are rendered only when something is new."""
    _ensure(store)
    last = store._conn.execute("SELECT MAX(id) FROM sc_log").fetchone()[0] or 0
    if last <= after:
        return {"last": last, "html": ""}
    rs = [_row(r) for r in store._conn.execute("SELECT * FROM sc_log WHERE id > ? ORDER BY id DESC LIMIT 200", (after,))]
    return {"last": last, "html": "".join(_row_html(r) for r in rs)}


def log_page(store: Store, sc: Scanner | None, msg: str | None = None) -> str:
    from .ui import layout, page_head

    cfg = config(store)
    rows = ""
    last = 0
    for r in entries(store):
        last = last or r["id"]
        rows += _row_html(r)
    banner = ""
    if msg == "undone":
        banner = f'<div class="banner">↩ {e(t("Rückgängig gemacht"))}</div>'
    elif msg:
        banner = f'<div class="banner warn">⚠ {e(reason_text(msg))}</div>'
    mode = t(MODES[cfg["mode"]])
    head = page_head(t("Scanner-Protokoll"), f'<a class="btn sm" href="settings#scanner">⚙ {e(t("Scanner"))}</a>')
    body = f"""<style>{LOG_CSS}</style>{head}{banner}
<p class="muted">{e(t("Modus: {mode}", mode=mode))} · {status_html(sc, store)}</p>
<form class="sctest" method="post" action="scanner/test"><input name="code" placeholder="{e(t("Code oder Adresse eingeben"))}" autocomplete="off" spellcheck="false">
<button class="btn" type="submit">{e(t("Testscan"))}</button>
<span class="muted">{e(t("Wirkt wie ein Scan (auch das Ziel nach dem Gegenstand), im eingestellten Modus."))}</span></form>
<div class="wrap"><table class="sclog"><thead><tr><th>{e(t("Zeit"))}</th><th>{e(t("Was"))}</th><th>{e(t("Wohin"))}</th><th>{e(t("Ergebnis"))}</th><th></th></tr></thead><tbody id="sclogbody">{rows}</tbody></table></div>
<p class="muted" id="scempty"{' hidden' if rows else ''}>{e(t("Noch keine Scans."))}</p>"""
    return layout(t("Scanner-Protokoll"), "settings", body + LIVE_JS.replace("__LAST__", str(last)))
