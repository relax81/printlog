"""Filametrics (Filament-Datenbank) über die REST-API anbinden – lesend; Abbuchen steht in app/fmbook.py.

* Schlüssel (``ak_…``): Stack-Variable ``FILAMETRICS_API_KEY`` oder Feld unter Einstellungen → Filametrics.
  Das Feld speichert ihn in ``<DATA_DIR>/filametrics.key``, nicht in der Datenbank. So landet er weder im
  Backup-ZIP noch im automatischen Backup.
* Abgleich: Rollen (``GET /api/filaments/``, mit Gewichtsverlauf) als Cache in ``fm_rolls``. Danach fragt
  printlog nur ``GET /api/activity/?since=…`` (ein Abruf) und holt die Rollen erst neu, wenn sich dort etwas
  getan hat. Pro: alle 15 min, Free (200 Abrufe am Tag): stündlich. Einmal am Tag sowieso komplett.
* Ergebnis: Bestand je (Material, Farbe) für Aufträge → 🧵 Filament (``filneed.STOCK_SOURCES``) und der
  Verbrauch der letzten Wochen für die Nachbestell-Warnung.

Doku der API: https://api.myfilametrics.com/docs
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import Store
from .i18n import N_, t, tn
from .ui import e, fmt_num, fmt_ts

log = logging.getLogger("printlog.filametrics")

BASE_URL = os.environ.get("FILAMETRICS_URL", "https://api.myfilametrics.com").rstrip("/")
ENV_KEY = "FILAMETRICS_API_KEY"
KEY_FILE = "filametrics.key"
KEY_RE = re.compile(r"ak_[A-Za-z0-9_\-]{8,200}")
PAGE = 100  # Maximum der API
USE_DAYS = 90  # Verbrauch aus dem Gewichtsverlauf der letzten 90 Tage
INITIAL_S = 2 * 3600  # Wiegen kurz nach dem Anlegen ist Ersterfassung, kein Verbrauch
FULL_EVERY_S = 24 * 3600
POLL_S = {"pro": 15 * 60, "free": 60 * 60}
# Wann printlog nachfragt (Einstellung fm_mode). Filametrics kann printlog nicht von selbst Bescheid geben.
MODES = {
    "events": N_("Bei Bedarf (empfohlen)"),
    "interval": N_("Regelmäßig"),
    "manual": N_("Nur von Hand"),
}
PAGE_FRESH_S = 5 * 60  # Filament-Seite: höchstens alle 5 min nachfragen
AFTER_PRINT_S = 3 * 60  # nach Druckende kurz warten (Filametrics' eigene Drucker-Anbindung bucht ab)

# Einstellungen (Tabelle settings): fm_sync_ts, fm_seen (ISO-Zeit für activity?since), fm_usage (JSON),
# fm_error, fm_lead_days, fm_min_g


# ---- Link zur Rolle in der Filametrics-App ----------------------------------

APP_URL = os.environ.get("FILAMETRICS_APP_URL", "https://app.myfilametrics.com").rstrip("/")
_ID_RE = re.compile(r"[0-9A-Za-z-]{4,64}")


def roll_url(roll_id: Any) -> str:
    """Adresse der Rolle in der Filametrics-App (…/filament/<ID>), leer bei unbrauchbarer ID."""
    rid = str(roll_id or "").strip()
    return f"{APP_URL}/filament/{rid}" if _ID_RE.fullmatch(rid) else ""


def roll_link(roll_id: Any, text: str = "↗") -> str:
    """Kleiner Link „↗“ (neuer Tab) zur Rolle in Filametrics."""
    url = roll_url(roll_id)
    if not url:
        return ""
    return (f' <a class="fmlink" href="{e(url)}" target="_blank" rel="noopener" '
            f'title="{e(t("In Filametrics öffnen"))}">{e(text)}</a>')


# ---- Schlüssel ----------------------------------------------------------------

def key_path(data_dir: Path) -> Path:
    return data_dir / KEY_FILE


def env_key() -> str:
    return os.environ.get(ENV_KEY, "").strip()


def get_key(data_dir: Path | None) -> str:
    """Stack-Variable geht vor, sonst die Datei im Datenordner."""
    if env_key():
        return env_key()
    if data_dir is None:
        return ""
    try:
        return key_path(data_dir).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def set_key(data_dir: Path, key: str | None) -> bool:
    """Speichert (oder löscht mit None/"") den Schlüssel. False = sieht nicht wie ein Filametrics-Schlüssel aus."""
    p = key_path(data_dir)
    key = (key or "").strip()
    if not key:
        p.unlink(missing_ok=True)
        return True
    if not KEY_RE.fullmatch(key):
        return False
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(key, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(p)
    return True


def key_hint(key: str) -> str:
    """„ak_…x7Qe“: genug, um den Schlüssel wiederzuerkennen."""
    return f"ak_…{key[-4:]}" if len(key) > 10 else "ak_…"


# ---- API ----------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, status: int, detail: str, code: str = "") -> None:
        super().__init__(f"{status} {code} {detail}".strip())
        self.status, self.detail, self.code = status, detail, code


class Client:
    """Dünner Client. ``calls`` zählt die Abrufe dieses Laufs (für Tests und Log)."""

    def __init__(self, session: Any, key: str, base: str | None = None) -> None:
        self.session, self.key, self.base = session, key, base or BASE_URL
        self.calls = 0
        self.writes = 0
        self.rate: dict[str, str] = {}
        self.on_page: Any = None  # optional: (Seite, Seiten insgesamt) nach jeder gelesenen Seite
        self.max_pages = 50  # Obergrenze je Liste (ganzer Katalog: 174 Seiten, siehe Swatch-Abgleich)
        self.parallel = 1  # gleichzeitige Abrufe beim Blättern

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, params)

    async def request(self, method: str, path: str, params: dict[str, Any] | None = None,
                      json_body: dict[str, Any] | None = None) -> Any:
        self.calls += 1
        headers = {"Authorization": f"Bearer {self.key}", "Accept": "application/json"}
        if method != "GET":
            self.writes += 1
        async with self.session.request(method, self.base + path, params=params or {}, headers=headers, json=json_body) as r:
            self.rate = {k: v for k, v in r.headers.items() if k.lower().startswith("x-ratelimit") or k.lower() == "retry-after"}
            if r.status >= 400:
                try:
                    body = await r.json(content_type=None)
                except Exception:  # noqa: BLE001
                    body = {}
                detail = body.get("detail") if isinstance(body, dict) else None
                code = body.get("code") if isinstance(body, dict) else None
                raise ApiError(r.status, str(detail or r.reason or ""), str(code or ""))
            return await r.json(content_type=None)

    async def pages(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        d = await self.get(path, {**params, "page": 1, "page_size": PAGE})
        if not isinstance(d, dict):
            return out
        data = d.get("data") or []
        out += [x for x in data if isinstance(x, dict)]
        total = min((d.get("pagination") or {}).get("total_pages") or 1, self.max_pages)
        if self.on_page:
            self.on_page(1, total)
        if not data:
            return out
        todo = list(range(2, total + 1))
        done = 1
        while todo:
            batch, todo = todo[:self.parallel], todo[self.parallel:]
            for res in await asyncio.gather(*(self._page(path, params, p) for p in batch)):
                out += res
                done += 1
                if self.on_page:
                    self.on_page(done, total)
        return out

    async def _page(self, path: str, params: dict[str, Any], page: int) -> list[dict[str, Any]]:
        """Eine Seite; bei Limit (429) kurz warten und wiederholen."""
        for attempt in range(4):
            try:
                d = await self.get(path, {**params, "page": page, "page_size": PAGE})
            except ApiError as ex:
                if ex.status != 429 or attempt == 3:
                    raise
                await asyncio.sleep(min(20.0, float(self.rate.get("retry-after") or self.rate.get("Retry-After") or 3) + attempt))
                continue
            return [x for x in ((d.get("data") if isinstance(d, dict) else None) or []) if isinstance(x, dict)]
        return []


# ---- Rollen in printlog-Form --------------------------------------------------

_RGB_RE = re.compile(r"rgba?\(\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})", re.I)


def _hex(c: Any) -> str:
    """#RRGGBB aus „#rrggbb“, „#rrggbbaa“, „rrggbb“, „#rgb“ oder „rgba(r, g, b, a)“; sonst leer."""
    raw = str(c or "").strip()
    m = _RGB_RE.match(raw)
    if m:
        v = [int(x) for x in m.groups()]
        return "#%02X%02X%02X" % tuple(v) if max(v) <= 255 else ""
    s = raw.lstrip("#").upper()
    if re.fullmatch(r"[0-9A-F]{3}", s):
        s = "".join(ch * 2 for ch in s)
    s = s[:6]
    return f"#{s}" if re.fullmatch(r"[0-9A-F]{6}", s) else ""


# Farbnamen (Englisch und Deutsch, so wie sie in Filament-Datenbanken stehen) → typischer Farbton.
# Reihenfolge zählt: Zusammensetzungen („dark blue“) vor einfachen Wörtern.
_NAME_HEX: list[tuple[str, str]] = [
    (r"dark ?gr[ea]y|dunkel ?gr[aeu]u|charcoal|graphite|anthracite|anthrazit", "#404040"),
    (r"light ?gr[ea]y|hell ?grau|silver|silber|ash", "#BFBFBF"),
    (r"blue[ -]?gr[ea]y|gr[ea]y[ -]?blue|blau[ -]?grau|grau[ -]?blau|slate", "#5B6579"),
    (r"dark ?blue|navy|dunkel ?blau|marine", "#0A2989"),
    (r"dark ?green|dunkel ?gr[uü]n|olive|forest|oliv|tannen", "#1B5E20"),
    (r"dark ?red|dunkel ?rot|burgundy|bordeaux|wine|maroon|weinrot", "#8B1A1A"),
    (r"teal|petrol|peacock", "#0F5F6A"),
    (r"turquoise|t[uü]rkis|cyan|aqua|mint", "#20D0C0"),
    (r"pink|rosa|magenta|rose|fuchsia|flamingo", "#FFB6C1"),
    (r"purple|violet|lila|lavender|lavendel|amethyst|indigo", "#8030C0"),
    (r"beige|cream|creme|ivory|elfenbein|sand|champagne|skin|hautfarbe|nude|khaki", "#E8D8B0"),
    (r"brown|braun|coffee|kaffee|chocolate|schoko|wood|holz|bronze|copper|kupfer|caramel|karamell", "#7A4A21"),
    (r"orange|apricot|aprikose|tangerine|mandarine|coral|korall", "#FF8000"),
    (r"yellow|gelb|gold|lemon|zitrone|amber|bernstein", "#FFE000"),
    (r"blue|blau|sky|azure|cobalt|kobalt", "#2060E0"),
    (r"green|gr[uü]n|lime|limette|jade|emerald|smaragd|neon ?g", "#30C030"),
    (r"red|rot|scarlet|crimson|cherry|kirsch|ruby|rubin|tomate", "#E02020"),
    (r"white|wei(ß|ss)|snow|schnee|bone|knochen", "#FFFFFF"),
    (r"gr[ea]y|grau|stone|stein|cement|beton", "#808080"),
    (r"black|schwarz|onyx|jet|nacht|midnight", "#000000"),
]


def name_hex(*names: Any) -> str:
    """Farbton (#RRGGBB) aus einem Farbnamen wie „Sky Blue“ oder „Dunkelgrün“; leer, wenn keiner erkannt wird."""
    for n in names:
        txt = str(n or "").lower()
        if not txt:
            continue
        for pat, hx in _NAME_HEX:
            if re.search(pat, txt):
                return hx
    return ""


ROLL_FMT = "8"  # erhöhen, wenn sich ändert, wie Rollen aus der API gelesen werden → einmal alles neu holen


def _find_hex(o: Any, depth: int = 0) -> str:
    """Sucht in der Antwort nach einem Hex-Farbwert, egal wie das Feld heißt (primary_color, color_hex, …)."""
    if depth > 4:
        return ""
    if isinstance(o, dict):
        for k, v in o.items():
            if "color" in str(k).lower() or str(k).lower() in ("hex", "rgb"):
                if isinstance(v, str) and _hex(v):
                    return _hex(v)
                if isinstance(v, list):  # z. B. all_color_hexes: die erste Farbe zählt
                    for x in v:
                        if isinstance(x, str) and _hex(x):
                            return _hex(x)
        for k, v in o.items():
            if isinstance(v, dict) and str(k) != "weight_history":
                h = _find_hex(v, depth + 1)
                if h:
                    return h
            elif isinstance(v, list) and str(k) != "weight_history":  # z. B. proposals: Liste von Materialien
                for x in v:
                    h = _find_hex(x, depth + 1) if isinstance(x, dict) else ""
                    if h:
                        return h
    return ""


def multi_hex(*objs: Any) -> str:
    """Erste Farbe eines Mehrfarb-/Verlaufsmaterials (all_color_hexes mit mehr als einer Farbe). Dort ist primary_color oft
    ein Platzhalter (z. B. Schwarz), darum geht diese Farbe vor."""
    for o in objs:
        if not isinstance(o, dict):
            continue
        lst = o.get("all_color_hexes")
        if not isinstance(lst, list) and isinstance(o.get("secondary_colors"), list):  # so liefert es die REST-API
            lst = [o.get("primary_color"), *o["secondary_colors"]]
        if isinstance(lst, list):
            cols = [h for h in (_hex(x) for x in lst) if h]
            if len(cols) > 1:
                return cols[0]
    return ""


def _num(v: Any) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _ts(v: Any) -> float | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


_TYPE_IN_NAME = re.compile(r"(?<![A-Za-z])(PLA|PETG|PET|ABS|ASA|TPU|PA6|PA12|PA|PC|PVA|HIPS|PP)(?![A-Za-z])", re.I)


def mat_type(m: dict[str, Any]) -> str:
    """Kurzname des Materials, wie printlog ihn von den Druckern kennt (PLA, PETG …). Fehlt die Angabe an der Materialart
    (selbst angelegte oder importierte Einträge), wird sie aus dem Materialnamen gelesen („Bambu Lab PLA Matte …“)."""
    mt = m.get("material_type") or {}
    ab = str(mt.get("abbreviation") or "").strip() if isinstance(mt, dict) else ""
    if not ab and isinstance(mt, dict):
        ab = str(mt.get("name") or "").strip()
    if not ab:
        hit = _TYPE_IN_NAME.search(str(m.get("name") or ""))
        ab = hit.group(1) if hit else ""
    return ab.upper()[:20]


def used_g(hist: Any, created: float | None, since: float) -> float:
    """Verbrauch (Gramm) aus dem Gewichtsverlauf: Abnahmen seit ``since``, ohne die Ersterfassung."""
    total = 0.0
    for h in hist if isinstance(hist, list) else []:
        if not isinstance(h, dict):
            continue
        ts = _ts(h.get("created_at"))
        if ts is None or ts < since or (created and ts - created < INITIAL_S):
            continue
        ch = _num(h.get("change"))
        if ch is None:
            b, a = _num(h.get("before_weight")), _num(h.get("after_weight"))
            ch = (a - b) if a is not None and b is not None else None
        if ch is not None and ch < 0:
            total -= ch
    return total


def roll(f: dict[str, Any], now: float | None = None) -> dict[str, Any] | None:
    """Eine Rolle aus der API auf das Nötige reduziert (bleibt als JSON im Cache)."""
    if not f.get("id") or f.get("trash") or f.get("deleted_at"):
        return None
    m = f.get("material") if isinstance(f.get("material"), dict) else {}
    brand = (m.get("brand") or {}).get("name") if isinstance(m.get("brand"), dict) else None
    loc = f.get("location") if isinstance(f.get("location"), dict) else {}
    pr = loc.get("printer") if isinstance(loc.get("printer"), dict) else None
    now = now or time.time()
    col = multi_hex(m, f)
    for c in (m.get("primary_color"), m.get("color_hex"), m.get("hex"), f.get("primary_color"), f.get("color_hex")):
        col = col or _hex(c)
        if col:
            break
    col = col or _find_hex(f)
    guessed = False
    if not col:  # Hex fehlt → aus dem Namen ableiten (Englisch oder Deutsch), nur als Hinweis (cg)
        col = name_hex(m.get("color_name"), f.get("color_name"), f.get("color"), m.get("name"))
        guessed = bool(col)
    w = _num(f.get("weight"))
    start = _num(f.get("starting_weight"))
    return {
        "id": str(f["id"]), "mid": str(m.get("id") or f.get("material_id") or ""), "type": mat_type(m), "brand": str(brand or "").strip(), "name": str(m.get("name") or "").strip(),
        "color_name": str(m.get("color_name") or "").strip(), "color": col, "cg": guessed,
        "g": max(0.0, w) if w is not None else None, "start": start, "cost": _num(f.get("cost")),
        "loc": str(loc.get("name") or "").strip(), "printer": str((pr or {}).get("model") or "").strip() if pr else "",
        "used": used_g(f.get("weight_history"), _ts(f.get("created_at")), now - USE_DAYS * 86400),
        "hist": hist_short(f.get("weight_history")),
    }


HIST_KEEP = 40


def hist_short(hist: Any) -> list[list[float | None]]:
    """Letzte Einträge des Gewichtsverlaufs als [Zeit, Änderung] – für den Vergleich mit der Waage (app/fmbook.py)."""
    out = []
    for h in hist if isinstance(hist, list) else []:
        if not isinstance(h, dict):
            continue
        ts = _ts(h.get("created_at"))
        if ts is None:
            continue
        ch = _num(h.get("change"))
        if ch is None:
            b, a = _num(h.get("before_weight")), _num(h.get("after_weight"))
            ch = (a - b) if a is not None and b is not None else None
        out.append([ts, ch])
    return sorted(out, key=lambda x: x[0])[-HIST_KEEP:]


# ---- Cache --------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS fm_rolls (
    id    TEXT PRIMARY KEY,
    data  TEXT NOT NULL
);
"""


def _ensure(store: Store) -> None:
    store._conn.executescript(SCHEMA)


def rolls(store: Store) -> list[dict[str, Any]]:
    _ensure(store)
    out = []
    for r in store._conn.execute("SELECT data FROM fm_rolls"):
        try:
            out.append(json.loads(r["data"]))
        except ValueError:
            continue
    return out


def save_rolls(store: Store, items: list[dict[str, Any]]) -> None:
    _ensure(store)
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM fm_rolls")
        store._conn.executemany("INSERT INTO fm_rolls (id, data) VALUES (?, ?)",
                                [(x["id"], json.dumps(x, ensure_ascii=False)) for x in items])


def clear(store: Store) -> None:
    _ensure(store)
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM fm_rolls")
    for k in ("fm_sync_ts", "fm_seen", "fm_usage", "fm_error"):
        store.set_setting(k, None)


def usage(store: Store) -> dict[str, Any]:
    try:
        d = json.loads(store.settings().get("fm_usage") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def tier(store: Store) -> str:
    return str(usage(store).get("tier") or "")


# ---- Abgleich -----------------------------------------------------------------

def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


async def full_sync(store: Store, client: Client, now: float | None = None) -> int:
    """Alle Rollen (ohne Papierkorb) samt Gewichtsverlauf holen und den Cache ersetzen. Gibt die Anzahl zurück."""
    now = now or time.time()
    raw = await client.pages("/api/filaments/", {"trash": "false", "return_weight_history": "true"})
    items = [x for x in (roll(f, now) for f in raw) if x]
    save_rolls(store, items)
    try:  # Einkaufspreise merken und junge Drucke damit nachrechnen (app/buy.py)
        from . import buy

        buy.remember_rolls(store, items, now)
        buy.refresh_open(store)
    except Exception:  # noqa: BLE001
        log.exception("Einkaufspreise nicht übernommen")
    store.set_setting("fm_sync_ts", f"{now:.0f}")
    store.set_setting("fm_seen", _iso(now))
    store.set_setting("fm_fmt", ROLL_FMT)
    return len(items)


async def fetch_usage(store: Store, client: Client) -> dict[str, Any]:
    d = await client.get("/api/usage/")
    u = {"tier": d.get("tier"), "writes": bool(d.get("writes")), "day": d.get("day") or {}, "ts": time.time()} if isinstance(d, dict) else {}
    store.set_setting("fm_usage", json.dumps(u))
    return u


async def changed_since(client: Client, since: str) -> bool:
    d = await client.get("/api/activity/", {"since": since, "page_size": 1})
    if not isinstance(d, dict):
        return True
    return bool((d.get("pagination") or {}).get("total_items") or d.get("count") or d.get("data"))


async def sync(store: Store, session: Any, data_dir: Path, force: bool = False, now: float | None = None) -> dict[str, Any]:
    """Ein Abgleich-Schritt. Ohne Schlüssel nichts. Gibt {"ok", "rolls", "calls", "error"} zurück."""
    key = get_key(data_dir)
    if not key:
        return {"ok": False, "error": "nokey", "calls": 0}
    now = now or time.time()
    client = Client(session, key)
    store.set_setting("fm_poll_ts", f"{now:.0f}")
    cfg = store.settings()
    res: dict[str, Any] = {"ok": True, "calls": 0}
    try:
        last = float(cfg.get("fm_sync_ts") or 0)
        full = force or not cfg.get("fm_seen") or now - last > FULL_EVERY_S or cfg.get("fm_fmt") != ROLL_FMT
        if not full:
            seen = str(cfg.get("fm_seen"))
            if await changed_since(client, seen):
                full = True
            else:
                store.set_setting("fm_seen", _iso(now))
        if full:
            res["rolls"] = await full_sync(store, client, now)
            try:  # Material-Tags (Silk, Matte …) für die Rollen-Zuordnung, höchstens einmal am Tag, im Hintergrund
                from . import swatch

                if force or swatch.tags_due(store, now):  # „Jetzt abgleichen“ liest die Tags gleich mit
                    swatch.start_sync(store, session, data_dir)
            except Exception:  # noqa: BLE001
                log.exception("Material-Tags nicht gelesen")
            await fetch_usage(store, client)
        store.set_setting("fm_error", None)
        from . import fmbook  # Verbrauch zurückschreiben (Probelauf oder echt)

        res["book"] = await fmbook.run(store, client)
    except ApiError as exc:
        log.warning("Filametrics: %s", exc)
        res = {"ok": False, "error": exc.code or str(exc.status), "detail": exc.detail}
        store.set_setting("fm_error", json.dumps({"ts": now, "code": exc.code, "status": exc.status, "detail": exc.detail[:200]}))
    except Exception as exc:  # noqa: BLE001 – Netz weg, Zeitüberschreitung …
        log.warning("Filametrics nicht erreichbar: %s", exc)
        res = {"ok": False, "error": "net", "detail": str(exc)[:200]}
        store.set_setting("fm_error", json.dumps({"ts": now, "code": "net", "status": 0, "detail": str(exc)[:200]}))
    res["calls"] = client.calls
    return res


def poll_every(store: Store) -> int:
    return POLL_S.get(tier(store), POLL_S["free"])


def mode(store: Store) -> str:
    m = store.settings().get("fm_mode") or "events"
    return m if m in MODES else "events"


def last_check(store: Store) -> float:
    cfg = store.settings()
    return max(float(cfg.get("fm_poll_ts") or 0), float(cfg.get("fm_sync_ts") or 0))


def due(store: Store, now: float | None = None) -> str | None:
    """Warum jetzt abgeglichen werden soll (für die Hintergrundschleife), sonst None."""
    now = now or time.time()
    m = mode(store)
    if m == "manual":
        return None
    last = last_check(store)
    fmt = store.settings().get("fm_fmt")
    if fmt and fmt != ROLL_FMT:  # nach einem Update, das die Rollen anders liest: gleich neu holen
        return "format"
    if not last or now - float(store.settings().get("fm_sync_ts") or 0) >= FULL_EVERY_S:
        return "daily"
    if m == "interval":
        return "interval" if now - last >= poll_every(store) else None
    # Bei Bedarf: ein Druck hat begonnen (Stand der Rollen im Drucker festhalten, für die spätere Zuordnung) ...
    if store._conn.execute("SELECT 1 FROM jobs WHERE start_ts > ? AND start_ts <= ? LIMIT 1", (last, now)).fetchone():
        return "print"
    # ... oder ist seit der letzten Nachfrage zu Ende gegangen (und ein paar Minuten her)
    r = store._conn.execute("SELECT MAX(end_ts) AS t FROM jobs WHERE end_ts > ? AND end_ts <= ?",
                            (last, now - AFTER_PRINT_S)).fetchone()
    return "print" if r and r["t"] else None


def page_due(store: Store, now: float | None = None) -> bool:
    """Filament-Seite geöffnet: kurz nachfragen, wenn die letzte Nachfrage älter als 5 min ist."""
    now = now or time.time()
    return mode(store) != "manual" and now - last_check(store) >= PAGE_FRESH_S


_running = asyncio.Lock()


async def sync_once(store: Store, session: Any, data_dir: Path, force: bool = False) -> dict[str, Any]:
    """Nie zwei Abgleiche gleichzeitig (Seite + Hintergrund). Ohne eigene Sitzung eine kurze öffnen."""
    async with _running:
        if session is not None:
            return await sync(store, session, data_dir, force=force)
        import aiohttp

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
            return await sync(store, s, data_dir, force=force)


async def loop(store: Store, session: Any, data_dir: Path) -> None:
    """Hintergrund: je nach Modus abgleichen, solange ein Schlüssel da ist. Nach Fehlern länger warten."""
    await asyncio.sleep(20)
    while True:
        wait = 60.0
        try:
            if get_key(data_dir) and due(store):
                res = await sync_once(store, session, data_dir)
                if not res.get("ok") and res.get("error") in ("RATE_LIMITED", "net"):
                    wait = 300.0
        except Exception:  # noqa: BLE001
            log.exception("Filametrics-Abgleich fehlgeschlagen")
        await asyncio.sleep(wait)


# ---- Auswertung für Aufträge → Filament --------------------------------------

def groups(store: Store) -> dict[tuple[str, str], dict[str, Any]]:
    """Bestand gruppiert nach (Materialfamilie, Farbwort) – so grob wie „Ähnliche Töne zusammen“."""
    from .filneed import color_word, family

    from .swatch import tagged

    mtags = tagged(store).get("mtags") or {}  # Tags (Silk, Matte …) der Materialien, für die Suche
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rolls(store):
        g = r.get("g") or 0.0
        k = (family(r.get("type") or ""), color_word(r["color"]) if r.get("color") else "")
        x = out.setdefault(k, {"type": k[0], "word": k[1], "g": 0.0, "n": 0, "used": 0.0, "brands": {}, "colors": {},
                               "names": {}, "in_printer": 0.0, "rolls": [], "items": [], "printers": {}, "q": set()})
        x["used"] += r.get("used") or 0.0
        if g <= 0:
            continue
        x["g"] += g
        x["n"] += 1
        x["q"].update(v for v in (r.get("brand"), r.get("type"), r.get("name"), r.get("color_name"), r.get("loc"), r.get("printer"),
                                  *(mtags.get(str(r.get("mid") or "")) or [])) if v)
        x["rolls"].append(g)
        x["items"].append({"id": r.get("id"), "g": g, "color": r.get("color") or "",
                           "label": " · ".join(v for v in (r.get("brand"), r.get("name") or r.get("color_name"), r.get("loc")) if v)})
        if r.get("brand"):
            x["brands"][r["brand"]] = x["brands"].get(r["brand"], 0.0) + g
        if r.get("color"):
            x["colors"][r["color"]] = x["colors"].get(r["color"], 0.0) + g
        nm = r.get("name") or r.get("color_name")
        if nm:
            x["names"][nm] = x["names"].get(nm, 0.0) + g
        if r.get("printer"):
            x["in_printer"] += g
            pn = r.get("loc") or r["printer"]
            x["printers"][pn] = x["printers"].get(pn, 0.0) + g
    for x in out.values():
        x["color"] = max(x["colors"], key=x["colors"].get) if x["colors"] else ""
        x["per_month"] = x["used"] / USE_DAYS * 30
    return out


def stock_source(store: Store) -> dict[tuple[str, str], float]:
    """Für ``filneed.STOCK_SOURCES``: Gramm je (Material, #RRGGBB) aller vorhandenen Rollen."""
    out: dict[tuple[str, str], float] = {}
    for r in rolls(store):
        g = r.get("g") or 0.0
        if g > 0:
            k = (r.get("type") or "", r.get("color") or "")
            out[k] = out.get(k, 0.0) + g
    return out


USABLE_G = 100  # Rolle mit weniger Rest zählt nicht als eigene Spule für gleichzeitiges Drucken


def usable(g: dict[str, Any]) -> int:
    return sum(1 for x in g.get("rolls") or [] if x >= USABLE_G)


def connected(store: Store) -> bool:
    """Gibt es Rollen im Cache (also mindestens ein erfolgreicher Abgleich)?"""
    return bool(store.settings().get("fm_sync_ts"))


def lead_days(store: Store) -> int:
    v = str(store.settings().get("fm_lead_days") or "")
    return int(v) if v.isdigit() and 1 <= int(v) <= 365 else 21


def min_g(store: Store) -> int:
    v = str(store.settings().get("fm_min_g") or "")
    return int(v) if v.isdigit() and int(v) <= 100000 else 500


# ---- Einstellungen → Filametrics ---------------------------------------------

ERRORS = {
    "401": N_("Schlüssel ungültig, abgelaufen oder widerrufen."),
    "API_INVITE_REQUIRED": N_("Dein Filametrics-Konto ist noch nicht für die API freigeschaltet."),
    "RATE_LIMITED": N_("Abruflimit erreicht. printlog versucht es später von selbst erneut."),
    "API_KEY_FORBIDDEN": N_("Filametrics lässt diesen Abruf mit einem API-Schlüssel nicht zu."),
    "net": N_("Filametrics ist gerade nicht erreichbar."),
    "nokey": N_("Kein Schlüssel eingetragen."),
    "badkey": N_("Das sieht nicht wie ein Filametrics-Schlüssel aus (beginnt mit ak_)."),
}


def error_text(code: str) -> str:
    return t(ERRORS.get(code) or N_("Filametrics meldet einen Fehler ({code})."), code=code)


def last_error(store: Store) -> dict[str, Any] | None:
    try:
        d = json.loads(store.settings().get("fm_error") or "null")
        return d if isinstance(d, dict) else None
    except ValueError:
        return None


def printer_map_rows(store: Store) -> str:
    """Pro printlog-Drucker eine Auswahl: Lagerort aus Filametrics (oder automatisch nach dem Namen)."""
    from . import buy
    from . import printers as pcfg

    locs = buy.known_locations(store)
    cur = buy.location_map(store)
    rows = ""
    for c in pcfg.load(store):
        k = c["key"]
        auto = buy.auto_location(store, k)
        sel = cur.get(k)
        opts = (f'<option value="__auto__"{" selected" if sel is None else ""}>'
                f'{e(t("Automatisch ({loc})", loc=auto) if auto else t("Automatisch (nichts gefunden)"))}</option>')
        for x in locs:
            lbl = x["name"] + (f" ({x['printer']})" if x["printer"] else "")
            opts += f'<option value="{e(x["name"])}"{" selected" if sel == x["name"] else ""}>{e(lbl)}</option>'
        opts += f'<option value="__none__"{" selected" if sel == "" else ""}>{e(t("Keiner (nichts zuordnen)"))}</option>'
        n = 0
        loc = buy.printer_location(store, k)
        if loc:
            n = sum(1 for r in rolls(store) if r.get("loc") == loc and (r.get("g") or 0) > 0)
        info = (e(tn(n, "{n} Rolle eingelegt", "{n} Rollen eingelegt")) if loc else e(t("keine Rollen zugeordnet")))
        rows += (f'<div class="frow"><label class="flbl" for="s_fmmap_{e(k)}">{e(c.get("name") or k)}</label>'
                 f'<span class="fctl"><select id="s_fmmap_{e(k)}" name="fm_map_{e(k)}">{opts}</select>'
                 f' <span class="muted">{info}</span></span></div>')
    return rows or f'<p class="muted" style="margin:0">{e(t("Noch kein Drucker eingerichtet."))}</p>'


def settings_pane(store: Store, data_dir: Path | None, msg: str | None = None, n: str | None = None) -> str:
    from . import fmbook

    key = get_key(data_dir)
    from_env = bool(env_key())
    u = usage(store)
    rs = rolls(store) if connected(store) else []
    banner = ""
    if msg == "ok":
        banner = f'<div class="banner">✓ {e(tn(int(n) if (n or "").isdigit() else 0, "Verbunden: {n} Rolle gelesen.", "Verbunden: {n} Rollen gelesen."))}</div>'
    elif msg == "saved":
        banner = f'<div class="banner">{e(t("Gespeichert."))}</div>'
    elif msg == "removed":
        banner = f'<div class="banner">{e(t("Schlüssel entfernt, Filametrics-Daten aus printlog gelöscht."))}</div>'
    elif msg:
        banner = f'<div class="banner warn">⚠ {e(error_text(msg))}</div>'
    err = last_error(store)
    if not key:
        state = f'<span class="muted">{e(t("Nicht verbunden"))}</span>'
    elif err:
        state = f'⚠ {e(error_text(str(err.get("code") or err.get("status") or "")))} <span class="muted">({e(fmt_ts(err.get("ts")))})</span>'
    elif rs:
        g = sum(r.get("g") or 0 for r in rs if (r.get("g") or 0) > 0)
        state = ("✓ " + e(t("Verbunden")) + (f' · <b>{e(str(u.get("tier") or "").capitalize())}</b>' if u.get("tier") else "")
                 + " · " + e(tn(sum(1 for r in rs if (r.get("g") or 0) > 0), "{n} Rolle", "{n} Rollen"))
                 + " · " + e(fmt_num(g / 1000, 1, "kg"))
                 + f' <span class="muted">· {e(t("abgeglichen {when}", when=fmt_ts(float(store.settings().get("fm_sync_ts") or 0))))}</span>')
    else:
        state = f'<span class="muted">{e(t("Schlüssel gespeichert, noch nicht abgeglichen."))}</span>'
    day = u.get("day") or {}
    calls = ""
    if day.get("limit"):
        calls = (f'<div class="frow"><span class="flbl">{e(t("Abrufe heute"))}</span><span>{e(t("{used} von {limit}", used=fmt_num(day.get("used") or 0, 0), limit=fmt_num(day["limit"], 0)))}'
                 f' <span class="muted">({e(t("Stand {when}", when=fmt_ts(u.get("ts"))))})</span></span>'
                 f'<small class="fhint muted">{e(t("Zählt für dein ganzes Filametrics-Konto, also auch Abrufe anderer Programme mit deinem Schlüssel."))}</small></div>')
    if from_env:
        key_ctl = (f'<input id="s_fmkey" value="{e(key_hint(key))}" disabled>'
                   f'<small class="fhint muted">{e(t("Kommt aus der Stack-Variable FILAMETRICS_API_KEY. Ändern nur dort."))}</small>')
    else:
        ph = t("Gespeichert: {hint}", hint=key_hint(key)) if key else "ak_…"
        del_box = (f'<label class="mwork" style="margin-left:0"><input type="checkbox" name="fm_key_del" value="1"> {e(t("Schlüssel entfernen"))}</label>'
                   if key else "")
        key_ctl = (f'<span class="fctl"><input id="s_fmkey" name="fm_key" type="password" autocomplete="off" spellcheck="false" maxlength="220" '
                   f'placeholder="{e(ph)}" style="flex:1 1 220px;max-width:340px">{del_box}</span>'
                   f'<small class="fhint muted">{e(t("Erstellst du in Filametrics unter Einstellungen → API Keys. printlog speichert ihn in einer eigenen Datei im Datenordner, nicht in der Datenbank, und nimmt ihn nie ins Backup mit."))}</small>')
    mode_opts = "".join(f'<option value="{k}"{" selected" if k == mode(store) else ""}>{e(t(v))}</option>' for k, v in MODES.items())
    checked = last_check(store)
    return f"""<h2 style="margin-top:0">Filametrics</h2>
<p class="muted">{e(t("printlog liest deine Rollen aus der Filament-Datenbank Filametrics: Bestand, Farben, Hersteller und Verbrauch. Daraus zeigt Filament, was da ist und was du nachbestellen solltest. Zurückschreiben (Verbrauch abbuchen) ist eine eigene Einstellung unten."))}</p>
{banner}
<input type="hidden" name="fm_form" value="1">
<div class="fbox">
<div class="frow"><span class="flbl">{e(t("Verbindung"))}</span><span>{state}</span></div>
<div class="frow"><label class="flbl" for="s_fmkey">{e(t("API-Schlüssel"))}</label>{key_ctl}</div>
{calls}
<div class="frow"><label class="flbl" for="s_fmmode">{e(t("Abgleich"))}</label><select id="s_fmmode" name="fm_mode">{mode_opts}</select>
<small class="fhint muted">{e(t("Bei Bedarf: beim Öffnen der Filament-Seite (höchstens alle 5 Minuten), ein paar Minuten nach jedem Druckende und einmal am Tag. Regelmäßig: alle 15 Minuten mit Pro, stündlich mit Free. Nur von Hand: nur über „Jetzt abgleichen“."))}
{e(t("Filametrics kann printlog nicht von selbst Bescheid geben, printlog muss nachfragen. Eine Nachfrage ist ein Abruf: Hat sich etwas geändert, holt printlog die Rollen neu (2–3 Abrufe). Angezeigt wird immer der gespeicherte Stand."))}</small></div>
<div class="frow"><span class="flbl">{e(t("Zuletzt geprüft"))}</span><span class="fctl">{e(fmt_ts(checked) if checked else "–")}
<button type="submit" name="fm_sync" value="1" class="btn sm">↻ {e(t("Jetzt abgleichen"))}</button></span></div>
</div>
<h2>{e(t("Drucker zuordnen"))}</h2>
<p class="muted" style="margin-top:0">{e(t("Welcher Filametrics-Lagerort gehört zu welchem printlog-Drucker? Daraus weiß printlog, welche Rollen beim Druck eingelegt waren (für den Einkaufspreis und das Abbuchen). Die Fächer im AMS spielen keine Rolle, es zählen Drucker, Material und Farbe."))}</p>
<div class="fbox">{printer_map_rows(store)}</div>
<h2>{e(t("Nachbestellen"))}</h2>
<div class="fbox">
<div class="frow"><label class="flbl" for="s_fmlead">{e(t("Vorwarnzeit"))}</label><span class="fctl"><span class="ig"><input class="num" id="s_fmlead" name="fm_lead_days" inputmode="numeric" value="{lead_days(store)}"><i>{e(t("Tage"))}</i></span></span>
<small class="fhint muted">{e(t("Lieferzeit plus Puffer. Reicht eine Farbe nach allen offenen Aufträgen kürzer als diese Zeit (gemessen am Verbrauch der letzten 90 Tage), steht sie bei „Nachbestellen“."))}</small></div>
<div class="frow"><label class="flbl" for="s_fmmin">{e(t("Mindestbestand"))}</label><span class="fctl"><span class="ig"><input class="num" id="s_fmmin" name="fm_min_g" inputmode="numeric" value="{min_g(store)}"><i>g</i></span></span>
<small class="fhint muted">{e(t("Pro Farbe und Material. Bleibt nach den offenen Aufträgen weniger übrig, warnt printlog auch ohne bisherigen Verbrauch."))}</small></div>
</div>
<h2>{e(t("Zurückschreiben"))}</h2>
<div class="fbox">
{fmbook.settings_rows(store, str(u.get("tier") or ""))}
</div>"""


async def save_form(store: Store, data_dir: Path, form: Any, session: Any) -> str:
    """Formular aus Einstellungen → Filametrics. Gibt den Meldungs-Code für die Weiterleitung zurück."""
    msg = ""
    lead = str(form.get("fm_lead_days") or "").strip()
    if lead.isdigit() and 1 <= int(lead) <= 365:
        store.set_setting("fm_lead_days", lead)
    if form.get("fm_mode") in MODES:
        store.set_setting("fm_mode", str(form["fm_mode"]))
    if form.get("fm_write"):
        from . import fmbook

        fmbook.set_mode(store, str(form["fm_write"]))
    from . import buy

    known = {x["name"] for x in buy.known_locations(store)}
    for fk in list(form.keys()):
        if str(fk).startswith("fm_map_"):
            pk, v = str(fk)[7:], str(form.get(fk) or "")
            if v == "__auto__":
                buy.set_location(store, pk, None)
            elif v == "__none__":
                buy.set_location(store, pk, "")
            elif v in known:
                buy.set_location(store, pk, v)
    mg = str(form.get("fm_min_g") or "").strip()
    if mg.isdigit() and int(mg) <= 100000:
        store.set_setting("fm_min_g", mg)
    new = str(form.get("fm_key") or "").strip()
    run = bool(form.get("fm_sync"))
    if form.get("fm_key_del") and not env_key():
        set_key(data_dir, None)
        clear(store)
        return "removed"
    if new and not env_key():
        if not set_key(data_dir, new):
            return "badkey"
        clear(store)  # evtl. anderes Konto: alten Bestand nicht mischen
        run = True
    if run:
        res = await sync_once(store, session, data_dir, force=True)
        msg = f"ok&fmn={res.get('rolls', 0)}" if res.get("ok") else str(res.get("error") or "net")
    return msg
