"""Kalender → Drucker: Auslastung der Drucker als Zeitstrahl (eine Zeile pro Drucker, gemeinsame Zeitachse).

* Gedruckt: echte Drucke (Start/Ende aus Home Assistant), abgebrochen schraffiert, Fehldruck mit rotem Strich.
* Läuft: Fortschritt im Balken, Ende aus HA (``sensor.<präfix>_end_time`` bzw. ``_remaining_time``), sonst aus
  früheren Drucken desselben Modells bzw. der Schätzung der Auftragsplatte.
* Geplant: offene Platten aus offenen Aufträgen (Dauer aus Slicer-Schätzung/früheren Drucken). Sie werden nicht
  gespeichert, sondern bei jedem Aufruf neu hinter den laufenden Druck gereiht: Drucker der Platte (Kalkulation bzw.
  zuletzt gedruckt), sonst der Drucker, der zuerst frei wird. Nie vor „jetzt“; zu spät für das Abholdatum → rot.
  Reihenfolge: 🔥 Eilig, dann nach Termin, dann ohne Termin (Kunden vor Privatem), 💤 Wenn Zeit zuletzt.
  ⏸️ Wartet: mit Datum erst ab diesem Tag eingeplant, ohne Datum gar nicht (Hinweis unter dem Zeitstrahl).
* Tag (0–24 Uhr), Woche (5 Tage zurück bis morgen), Monat (Stunden pro Tag als Kacheln).
"""

from __future__ import annotations

import calendar as cal
import math
import time
from datetime import date, datetime, timedelta
from typing import Any

from .db import Store
from .i18n import N_, t, tn
from .ui import e, fmt_date, fmt_hours

GAP_S = 10 * 60  # Platte wechseln zwischen zwei geplanten Drucken
MAX_PLAN = 40  # geplante Platten pro Drucker höchstens
STALE_S = 3 * 86400  # „läuft“ ohne Ende seit mehr als drei Tagen: hängengeblieben, nicht mehr zeigen
WD = [N_("Mo"), N_("Di"), N_("Mi"), N_("Do"), N_("Fr"), N_("Sa"), N_("So")]
MONTHS = [N_("Januar"), N_("Februar"), N_("März"), N_("April"), N_("Mai"), N_("Juni"), N_("Juli"), N_("August"),
          N_("September"), N_("Oktober"), N_("November"), N_("Dezember")]


# ---- Live-Werte aus Home Assistant ----------------------------------------------

def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _iso_ts(v: Any) -> float | None:
    if not v or not isinstance(v, str):
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse_live(end_state: dict[str, Any] | None, remain_state: dict[str, Any] | None,
               progress_state: dict[str, Any] | None, now: float) -> dict[str, Any]:
    """Ende und Fortschritt eines laufenden Drucks aus den HA-Zuständen (fehlende Werte → None)."""
    end = _iso_ts((end_state or {}).get("state"))
    if end is None and remain_state:
        v = _num(remain_state.get("state"))
        unit = ((remain_state.get("attributes") or {}).get("unit_of_measurement") or "min").lower()
        if v is not None and v >= 0:
            end = now + v * {"h": 3600, "s": 1, "d": 86400}.get(unit, 60)
    prog = _num((progress_state or {}).get("state"))
    return {"end": end, "progress": prog if prog is not None and 0 <= prog <= 100 else None}


async def live(ha: Any, store: Store) -> dict[str, dict[str, Any]]:
    """Laufende Drucke: Kurzname → {end, progress} aus HA. Leer ohne Verbindung."""
    import asyncio

    from . import printers as pcfg

    if not getattr(ha, "connected", False):
        return {}
    now = time.time()
    out: dict[str, dict[str, Any]] = {}

    async def get(entity: str | None) -> dict[str, Any] | None:
        if not entity:
            return None
        try:
            return await ha.get_state(entity)
        except Exception:  # noqa: BLE001
            return None

    async def one(cfg: dict[str, Any]) -> None:
        if not store.open_job(cfg["key"], "running"):
            return
        end, rem, prog = await asyncio.gather(get(pcfg.sensor(cfg, "end_time")), get(pcfg.sensor(cfg, "remaining_time")),
                                              get(pcfg.sensor(cfg, "print_progress")))
        out[cfg["key"]] = parse_live(end, rem, prog, now)

    try:
        await asyncio.wait_for(asyncio.gather(*(one(c) for c in pcfg.load(store))), 4)
    except asyncio.TimeoutError:
        pass
    return out


# ---- Daten ---------------------------------------------------------------------

def _jobs(store: Store, t0: float, t1: float) -> list[dict[str, Any]]:
    return [dict(r) for r in store._conn.execute(  # noqa: SLF001
        f"SELECT id, printer, task_name, state, status, start_ts, end_ts, model_id, gcode_plate, order_item_id, defect, "
        f"{Store.SCRAP_SQL} AS is_scrap FROM jobs WHERE kind IS NULL AND COALESCE(printer, '') != '' AND start_ts < ? "
        "AND (end_ts > ? OR (end_ts IS NULL AND state != 'done')) ORDER BY start_ts", (t1, t0))]


def _typical_s(store: Store, job: dict[str, Any]) -> float | None:
    """Übliche Dauer dieses Modells (dieselbe Platte, wenn bekannt) aus früheren fertigen Drucken."""
    if not job.get("model_id"):
        return None
    args: list[Any] = [job["model_id"], job["id"]]
    plate = ""
    if job.get("gcode_plate"):
        plate, args = " AND gcode_plate = ?", [*args, job["gcode_plate"]]
    rows = [r[0] for r in store._conn.execute(  # noqa: SLF001
        "SELECT end_ts - start_ts FROM jobs WHERE kind IS NULL AND model_id = ? AND id != ? AND state = 'done' "
        f"AND status = 'fertig' AND end_ts > start_ts{plate} ORDER BY start_ts DESC LIMIT 7", args)]
    return sorted(rows)[len(rows) // 2] if rows else None


def running_end(store: Store, job: dict[str, Any], lv: dict[str, Any] | None, now: float,
                plan_min: dict[int, float] | None = None) -> tuple[float | None, str]:
    """Voraussichtliches Ende eines laufenden Drucks und woher es kommt (ha, model, order, '')."""
    if lv and lv.get("end") and lv["end"] > job["start_ts"]:
        return max(lv["end"], now), "ha"
    typ = _typical_s(store, job)
    src = "model"
    if not typ and plan_min and plan_min.get(job["id"]):
        typ, src = plan_min[job["id"]] * 60, "order"
    if not typ:
        return None, ""
    return max(job["start_ts"] + typ, now), src


def _plan_order(o: dict[str, Any]) -> tuple[Any, ...]:
    from . import orders as od

    return (od.prio_rank(o), o.get("due") is None, o.get("due") or "", bool(o.get("private")))


def _plan_items(store: Store, skipped: list[dict[str, Any]] | None = None,
                with_fil: bool = False, only_planned: bool = False) -> tuple[list[dict[str, Any]], int, dict[int, float], int]:
    """Offene Platten aus offenen Aufträgen in Reihenfolge (siehe oben). Dazu: Anzahl ohne Zeitschätzung und
    geschätzte Minuten der laufenden Auftragsdrucke (Druck-ID → Minuten). Pausierte Aufträge ohne Datum fehlen
    (Anzahl als viertes Ergebnis), mit Datum tragen sie „nb“ = frühester Start.

    ``skipped`` sammelt, was nicht eingeplant wird (ohne Zeitschätzung, ⏸️ ohne Datum); ``with_fil`` hängt an jede
    Platte das geschätzte Filament (``fil``, siehe filneed) – beides für Aufträge → Filament."""
    from . import filneed as _fn
    from . import orders as od

    out: list[dict[str, Any]] = []
    missing = 0
    paused = 0
    job_min: dict[int, float] = {}
    todo_orders = sorted((o for o in od.all_orders(store) if o["state"] in ("open", "running")), key=_plan_order)
    def fil(i: dict[str, Any], plate: dict[str, Any] | None) -> list[dict[str, Any]]:
        return _fn.plate_fil(store, i, plate) if with_fil else []

    for o in todo_orders:
        if only_planned and not o.get("planned"):
            continue
        nb = None
        hold = False
        if o.get("paused"):
            nb = _deadline(o.get("pause_until")) if o.get("pause_until") else None
            if nb is None:
                paused += 1
                if skipped is None:
                    continue
                hold = True
            else:
                nb -= 86400  # ab Beginn dieses Tages
        base = {"oid": o["id"], "order": o.get("title") or t("Auftrag"), "due": o.get("due"), "prio": od.prio_rank(o),
                "nb": nb, "wait": o.get("pause_reason") if nb else None}
        for i in o["items"]:
            pl = i.get("pl")
            if pl:
                by_nr = {p["plate"]: p for p in pl["plates"]}
                cells = pl["grid"]["cells"]
                for (_s, q), c in cells.items():
                    if c["state"] == "running" and c.get("job") and (by_nr[q].get("min") or i.get("est_min")):
                        job_min[c["job"]["id"]] = by_nr[q].get("min") or i.get("est_min")
                todo = sorted(pl["grid"]["open"]) + [(0, p) for p, k in pl["grid"]["extra_open"].items() for _ in range(k)]
                for s, p in todo:
                    pp = by_nr[p]
                    m = pp.get("min") or i.get("est_min")
                    last = sorted((c["job"] for (_s, q), c in cells.items() if q == p and c.get("job")),
                                  key=lambda j: j.get("start_ts") or 0, reverse=True)
                    printer = pp.get("est_printer") or (last[0].get("printer") if last else None)
                    entry = {**base, "name": pp["name"], "item": i["label"], "min": m, "printer": printer,
                             "set": s or None, "fil": fil(i, pp)}
                    if hold or not m:
                        missing += 0 if hold else 1
                        if skipped is not None:
                            skipped.append(entry)
                        continue
                    out.append(entry)
                continue
            s = i.get("stats") or {}
            per = int(s.get("per_plate") or i.get("per_plate") or 1)
            rest = max(i["qty"] - i["done"], 0)
            n = max(0, math.ceil(rest / per) - len(i["running"])) if rest else 0
            m = s.get("min") or i.get("est_min")
            if m:
                job_min.update({j["id"]: m for j in i["running"]})
            if not n:
                continue
            printer = next((j["printer"] for j in i["jobs"] if j.get("printer")), None)
            f1 = fil(i, None)
            ents = [{**base, "name": i["label"] + (f" ({k + 1}/{n})" if n > 1 else ""), "item": i["label"],
                     "min": m, "printer": printer, "set": None, "fil": f1} for k in range(n)]
            if hold or not m:
                missing += 0 if hold else n
                if skipped is not None:
                    skipped += ents
                continue
            out += ents
    return out, missing, job_min, paused


def _deadline(due: Any) -> float | None:
    try:
        d = date.fromisoformat(str(due)[:10])
    except ValueError:
        return None
    return datetime.combine(d + timedelta(days=1), datetime.min.time()).timestamp()


def build(store: Store, t0: float, t1: float, now: float | None = None,
          live_vals: dict[str, dict[str, Any]] | None = None, plan: bool = True, with_fil: bool = False) -> dict[str, Any]:
    """Zeilen pro Drucker mit Balken (done/cancel/defect/run/plan), Auslastung und Hinweisen.

    ``with_fil``: geplante Balken tragen ``fil``, dazu ``unplanned`` = Platten, die nicht eingeplant sind."""
    from .ui import printer_colors, printer_names
    from . import printers as pcfg

    now = now or time.time()
    live_vals = live_vals or {}
    names, colors = printer_names(store), printer_colors(store)
    jobs = _jobs(store, t0 - STALE_S, max(t1, now + 1))
    configured = [c["key"] for c in pcfg.load(store)]
    keys = configured or []
    for j in jobs:
        if j["printer"] not in keys and j["start_ts"] < t1 and (j["end_ts"] or now) > t0:
            keys.append(j["printer"])
    if not keys:
        keys = [k for k in names][:8]
    unplanned: list[dict[str, Any]] = []
    # Zeitstrahl: nur eingeplante Aufträge (📅); die Filament-Planung (with_fil) betrachtet weiter alle offenen
    plans, missing, item_min, n_paused = _plan_items(store, unplanned if with_fil else None, with_fil, not with_fil)

    rows: dict[str, dict[str, Any]] = {k: {"key": k, "name": names.get(k, k), "color": colors.get(k, "var(--s1)"),
                                           "bars": [], "run": None, "last_end": None, "busy": 0.0, "waiting": 0}
                                       for k in keys}
    free: dict[str, float] = {k: now for k in keys}
    for j in jobs:
        r = rows.get(j["printer"])
        if not r:
            continue
        if j["state"] != "done" and not j["end_ts"]:
            if now - j["start_ts"] > STALE_S:
                continue
            end, src = running_end(store, j, live_vals.get(j["printer"]), now, item_min)
            lv = live_vals.get(j["printer"]) or {}
            prog = lv.get("progress")
            if prog is None and end and end > j["start_ts"]:
                prog = min(99.0, max(0.0, (now - j["start_ts"]) / (end - j["start_ts"]) * 100))
            bar = {"kind": "run", "s": j["start_ts"], "e": end or now, "open": end is None, "name": j["task_name"] or "–",
                   "job": j["id"], "progress": prog, "src": src, "oiid": j.get("order_item_id")}
            r["bars"].append(bar)
            r["run"] = bar
            free[j["printer"]] = max(free[j["printer"]], end or now)
            r["busy_iv"] = r.get("busy_iv", []) + [(j["start_ts"], now)]
            continue
        end = j["end_ts"] or j["start_ts"]
        kind = "cancel" if j["status"] == "abgebrochen" else ("defect" if j["is_scrap"] else "done")
        r["bars"].append({"kind": kind, "s": j["start_ts"], "e": end, "name": j["task_name"] or "–", "job": j["id"],
                          "oiid": j.get("order_item_id")})
        r["busy_iv"] = r.get("busy_iv", []) + [(j["start_ts"], min(end, now))]
        if end <= now and (not r["last_end"] or end > r["last_end"]):
            r["last_end"] = end

    # geplante Platten hinter den laufenden Druck reihen
    count = {k: 0 for k in keys}
    for p in [p for p in plans if not p.get("nb")] + [p for p in plans if p.get("nb")]:  # Wartende füllen nicht vor
        if not keys:  # noch kein Drucker bekannt
            unplanned.append(p)
            continue
        k = p["printer"] if p["printer"] in rows else None
        auto = k is None
        if auto:
            k = min(keys, key=lambda x: (free[x], keys.index(x)))
        if count[k] >= MAX_PLAN:
            unplanned.append(p)
            continue
        start = free[k] + (GAP_S if free[k] > now else 0)
        if p.get("nb"):
            start = max(start, p["nb"])
        end = start + p["min"] * 60
        free[k] = end
        count[k] += 1
        dl = _deadline(p["due"]) if p.get("due") else None
        rows[k]["waiting"] += 1
        if plan:
            rows[k]["bars"].append({"kind": "plan", "s": start, "e": end, "name": p["name"], "item": p["item"],
                                    "order": p["order"], "oid": p["oid"], "auto": auto, "due": p.get("due"),
                                    "late": bool(dl and end > dl), "min": p["min"], "prio": p.get("prio", 1),
                                    "wait": p.get("wait"), "nb": p.get("nb"), "fil": p.get("fil") or []})

    # Auslastung im sichtbaren Zeitraum (nur Vergangenheit)
    past_end = min(t1, now)
    span = max(past_end - t0, 1.0)
    events: list[tuple[float, int]] = []
    for r in rows.values():
        busy = 0.0
        for a, b in _merge(r.pop("busy_iv", [])):
            a, b = max(a, t0), min(b, past_end)
            if b > a:
                busy += b - a
                events += [(a, 1), (b, -1)]
        r["busy"] = busy
        r["pct"] = busy / span * 100 if past_end > t0 else None
    steps, n = [], 0
    for ts, d in sorted(events):
        n += d
        steps.append((ts, n))
    total = sum(r["busy"] for r in rows.values())
    return {"rows": list(rows.values()), "t0": t0, "t1": t1, "now": now, "steps": steps, "missing": missing,
            "paused": n_paused, "unplanned": unplanned,
            "pct": total / span / max(len(rows), 1) * 100 if past_end > t0 else None,
            "running": sum(1 for r in rows.values() if r["run"])}


def strip(store: Store, live_vals: dict[str, dict[str, Any]], now: float | None = None) -> str:
    """Schmale Statusleiste für „Drucke“: pro Drucker läuft/frei, plus Zahl der eingeplanten Aufträge. Billig:
    nur offene Drucke + ein Zähler, keine Planung."""
    from . import printers as pcfg
    from .ui import printer_names

    now = now or time.time()
    names = printer_names(store)
    items = ""
    for c in pcfg.load(store):
        k = c["key"]
        j = store.open_job(k, "running")
        if j and now - j["start_ts"] > STALE_S:
            j = None
        if j:
            end, _src = running_end(store, j, live_vals.get(k), now)
            txt = t("fertig ~{t}", t=_when(end, now)) if end else t("läuft")
            cls = "run"
        else:
            txt, cls = t("frei"), "free"
        items += f'<span class="ps-i {cls}"><b>{e(names.get(k, k))}</b> {e(txt)}</span>'
    if not items:
        return ""
    n = store._conn.execute(  # noqa: SLF001
        "SELECT COUNT(*) FROM orders WHERE planned = 1 AND closed IS NULL AND billed_job IS NULL").fetchone()[0]
    more = f'<span class="ps-i">📅 {e(tn(n, "{n} Auftrag eingeplant", "{n} Aufträge eingeplant"))}</span>' if n else ""
    return (f'<a class="pstrip" href="calendar?view=printers" title="{e(t("Drucker-Zeitstrahl öffnen"))}">{items}{more}'
            f'<span class="ps-go">{e(t("Zeitstrahl"))} →</span></a>'
            '<style>.pstrip{display:flex;gap:6px 16px;flex-wrap:wrap;align-items:center;margin:0 0 12px;padding:8px 14px;'
            'background:var(--card);border:1px solid var(--line);border-radius:10px;color:var(--fg);text-decoration:none;font-size:13.5px}'
            '.pstrip:hover{border-color:var(--accent)}.ps-i b{font-weight:600}.ps-i.run{color:var(--run)}.ps-i.free{color:var(--muted)}'
            '.ps-go{margin-left:auto;color:var(--muted)}</style>')


def _merge(iv: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(iv):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def month_hours(store: Store, first: date, now: float | None = None) -> dict[str, list[float]]:
    """Druckstunden pro Drucker und Tag eines Monats (laufende bis jetzt)."""
    now = now or time.time()
    days = cal.monthrange(first.year, first.month)[1]
    t0 = datetime.combine(first, datetime.min.time()).timestamp()
    t1 = datetime.combine(first + timedelta(days=days), datetime.min.time()).timestamp()
    out: dict[str, list[float]] = {}
    for j in _jobs(store, t0, t1):
        end = j["end_ts"] or (now if now - j["start_ts"] < STALE_S else None)
        if not end:
            continue
        end = min(end, now)
        hrs = out.setdefault(j["printer"], [0.0] * days)
        for d in range(days):
            a = t0 + d * 86400  # Sommerzeit: ein Tag ist hier immer 24 h, reicht für die Anzeige
            s, x = max(a, j["start_ts"]), min(a + 86400, end)
            if x > s:
                hrs[d] += (x - s) / 3600
    return out


# ---- Ansicht -------------------------------------------------------------------

def _hm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def _when(ts: float, now: float) -> str:
    d, today = datetime.fromtimestamp(ts).date(), datetime.fromtimestamp(now).date()
    if d == today:
        return _hm(ts)
    if d == today - timedelta(days=1):
        return t("gestern {t}", t=_hm(ts))
    if d == today + timedelta(days=1):
        return t("morgen {t}", t=_hm(ts))
    return fmt_date(ts, "dm_hm")


def _dur(s: float) -> str:
    return fmt_hours(max(s, 0) / 3600)


def _status(r: dict[str, Any], now: float) -> str:
    if r["run"]:
        b = r["run"]
        if b["open"]:
            return f'<small class="run">{e(t("läuft"))}</small>'
        return f'<small class="run">{e(t("läuft · fertig ~{t}", t=_when(b["e"], now)))}</small>'
    if r["waiting"]:
        return f'<small class="wait">{e(tn(r["waiting"], "frei · {n} Platte wartet", "frei · {n} Platten warten"))}</small>'
    if r["last_end"]:
        return f'<small>{e(t("frei seit {t}", t=_when(r["last_end"], now)))}</small>'
    return f'<small>{e(t("frei"))}</small>'


def _pop(b: dict[str, Any], r: dict[str, Any], now: float) -> str:
    """Inhalt des kleinen Fensters beim Klick auf einen Balken."""
    head = f'<b>{e(b["name"])}</b><div class="m">{e(r["name"])}'
    if b["kind"] == "plan":
        head += f' · {e(t("geplant"))}</div>'
        body = (f'<div>{e(t("Auftrag"))}: {e(b["order"])} · {e(b["item"])}</div>'
                f'<div>~{e(_when(b["s"], now))} – ~{e(_when(b["e"], now))} ({e(_dur(b["e"] - b["s"]))})</div>')
        if b.get("prio") == 0:
            body += f'<div class="bad">{e(t("🔥 Eilig"))}</div>'
        elif b.get("prio") == 2:
            body += f'<div class="m">{e(t("💤 Wenn Zeit"))}</div>'
        if b.get("wait"):
            body += f'<div class="wait">⏸️ {e(t("Wartet auf {x}", x=b["wait"]))} · {e(t("ab {d}", d=fmt_date(b["nb"], "dm")))}</div>'
        if b["auto"]:
            body += f'<div class="m">{e(t("Kein Drucker festgelegt: der zuerst freie."))}</div>'
        if b["late"]:
            d = date.fromisoformat(str(b["due"])[:10])
            body += f'<div class="bad">{e(t("Zu spät für {d}", d=fmt_date(datetime.combine(d, datetime.min.time()), "dm")))}</div>'
        return head + body + f'<a href="order?id={b["oid"]}">{e(t("Zum Auftrag"))}</a>'
    if b["kind"] == "run":
        head += "</div>"
        prog = b.get("progress")
        body = (f'<div class="bar"><i style="width:{prog or 0:.0f}%;background:{r["color"]}"></i></div>' if prog is not None else "")
        body += f'<div>{e(t("Gestartet {t}", t=_when(b["s"], now)))} · {e(t("läuft seit {d}", d=_dur(now - b["s"])))}</div>'
        if not b["open"]:
            src = {"ha": t("laut Drucker"), "model": t("aus früheren Drucken"), "order": t("aus der Schätzung")}.get(b["src"], "")
            body += (f'<div><b>{e(t("Fertig ~{t}", t=_when(b["e"], now)))}</b> <span class="m">'
                     f'({e(t("noch {d}", d=_dur(b["e"] - now)))}{", " + e(src) if src else ""})</span></div>')
        nxt = next((x for x in sorted(r["bars"], key=lambda x: x["s"]) if x["kind"] == "plan"), None)
        if nxt:
            body += f'<div class="m">{e(t("Danach geplant: {n}", n=nxt["name"]))}</div>'
        return head + body + f'<a href="job?id={b["job"]}">{e(t("Zum Druck"))}</a>'
    kind = {"cancel": t("abgebrochen"), "defect": t("Fehldruck")}.get(b["kind"])
    head += (f' · <span class="bad">{e(kind)}</span>' if kind else "") + "</div>"
    body = f'<div>{e(_when(b["s"], now))} – {e(_when(b["e"], now))} ({e(_dur(b["e"] - b["s"]))})</div>'
    return head + body + f'<a href="job?id={b["job"]}">{e(t("Zum Druck"))}</a>'


def _track(r: dict[str, Any], t0: float, t1: float, now: float, ticks: int, label_min: float) -> str:
    span = t1 - t0
    x = lambda ts: max(0.0, min(100.0, (ts - t0) / span * 100))  # noqa: E731
    out = ""
    for b in sorted(r["bars"], key=lambda b: (b["kind"] == "plan", b["s"])):
        if b["e"] <= t0 or b["s"] >= t1:
            continue
        left, w = x(b["s"]), max(x(b["e"]) - x(b["s"]), 0.3)
        cls = b["kind"] + (" open" if b.get("open") else "") + (" late" if b.get("late") else "") + (" auto" if b.get("auto") else "")
        if b["kind"] == "run":
            txt = e(b["name"]) + ("" if b["open"] else f'<span class="t"> · ~{e(_hm(b["e"]))}</span>')
            style = f'--pr:{b.get("progress") or 0:.0f}%'
        elif b["kind"] == "plan":
            txt, style = e(b["name"]), ""
        else:
            txt, style = e(b["name"]), ""
        tip = f'{b["name"]} · {_hm(b["s"])}–{_hm(b["e"])}'
        out += (f'<button type="button" class="tl-b {cls}" style="left:{left:.3f}%;width:{w:.3f}%;{style}" title="{e(tip)}" '
                f'data-pop="{e(_pop(b, r, now))}">{txt if w >= label_min else ""}</button>')
    if t0 <= now <= t1:
        out += f'<i class="tl-now" style="left:{x(now):.3f}%"></i>'
    return f'<div class="tl-tr" style="--tw:{100 / ticks:.4f}%">{out}</div>'


def _util(d: dict[str, Any]) -> str:
    t0, t1, n = d["t0"], d["t1"], max(len(d["rows"]), 1)
    end = min(t1, d["now"])
    if end <= t0:
        return '<div class="tl-tr tl-u"></div>'
    span = t1 - t0
    x = lambda ts: max(0.0, min(100.0, (ts - t0) / span * 100))  # noqa: E731
    pts, cur = ["0,16"], 0
    for ts, k in d["steps"]:
        if ts < t0 or ts > end:
            cur = k if ts < t0 else cur
            continue
        y0, y1 = 16 - cur / n * 16, 16 - k / n * 16
        pts += [f"{x(ts):.3f},{y0:.2f}", f"{x(ts):.3f},{y1:.2f}"]
        cur = k
    pts += [f"{x(end):.3f},{16 - cur / n * 16:.2f}", f"{x(end):.3f},16"]
    nowl = f'<i class="tl-now" style="left:{x(d["now"]):.3f}%"></i>' if t0 <= d["now"] <= t1 else ""
    return (f'<div class="tl-tr tl-u"><svg viewBox="0 0 100 16" preserveAspectRatio="none"><polygon points="{" ".join(pts)}"/>'
            f'</svg>{nowl}</div>')


def _pct(v: float | None, sub: str) -> str:
    return f'<div class="tl-pct">{"–" if v is None else f"{v:.0f} %"}<small>{e(sub)}</small></div>'


def view(store: Store, rng: str, day: date | None, live_vals: dict[str, dict[str, Any]] | None = None,
         now: float | None = None, switch: str = "") -> tuple[str, str]:
    """HTML der Drucker-Ansicht (Kopfzeile, Raster, Legende) und Seitenskript."""
    now = now or time.time()
    today = datetime.fromtimestamp(now).date()
    day = day or today
    rng = rng if rng in ("day", "week", "month") else "day"
    seg = "".join(f'<a href="calendar?view=printers&r={k}&d={day.isoformat()}" class="{"on" if k == rng else ""}">{e(t(lbl))}</a>'
                  for k, lbl in (("day", N_("Tag")), ("week", N_("Woche")), ("month", N_("Monat"))))
    if rng == "month":
        first = day.replace(day=1)
        prev, nxt = (first - timedelta(days=1)).replace(day=1), first + timedelta(days=cal.monthrange(first.year, first.month)[1])
        title = f"{t(MONTHS[first.month - 1])} {first.year}"
        body = _month(store, first, now)
    else:
        if rng == "day":
            t0d, n_days, step = day, 1, timedelta(days=1)
            title = f"{t(WD[day.weekday()])}, {fmt_date(datetime.combine(day, datetime.min.time()))}"
        else:
            t0d, n_days, step = day - timedelta(days=5), 7, timedelta(days=7)
            end = t0d + timedelta(days=6)
            title = (f"{fmt_date(datetime.combine(t0d, datetime.min.time()), 'dm')} – "
                     f"{fmt_date(datetime.combine(end, datetime.min.time()))}")
        prev, nxt = day - step, day + step
        t0 = datetime.combine(t0d, datetime.min.time()).timestamp()
        t1 = datetime.combine(t0d + timedelta(days=n_days), datetime.min.time()).timestamp()
        d = build(store, t0, t1, now, live_vals)
        body = _grid(d, rng, t0d, n_days, today)
    head = (f'<div class="tl-head">{switch}<span class="seg">{seg}</span>'
            f'<a href="calendar?view=printers&r={rng}&d={prev.isoformat()}" aria-label="{e(t("zurück"))}">←</a>'
            f'<h2>{e(title)}</h2><a href="calendar?view=printers&r={rng}&d={nxt.isoformat()}" aria-label="{e(t("weiter"))}">→</a>'
            f'<a href="calendar?view=printers&r={rng}" class="muted">{e(t("heute"))}</a><span class="sp"></span>'
            + ("" if rng == "month" else
               f'<label class="tl-tg"><input type="checkbox" id="tlplan" checked> {e(t("Geplantes"))}</label>')
            + "</div>")
    return TL_CSS + head + body, TL_JS


def _grid(d: dict[str, Any], rng: str, t0d: date, n_days: int, today: date) -> str:
    t0, t1, now = d["t0"], d["t1"], d["now"]
    span = t1 - t0
    x = lambda ts: (ts - t0) / span * 100  # noqa: E731
    if rng == "day":
        ticks = [(t0 + h * 3600, f"{h:02d}:00") for h in range(0, 24, 2)]
        near = lambda ts: t0 <= now <= t1 and abs(x(ts) - x(now)) < 8  # noqa: E731  (Platz für „jetzt …“)
        axis = "".join(f'<span class="{"l" if i == 0 else ""}" style="left:{x(ts):.3f}%">{lbl}</span>'
                       for i, (ts, lbl) in enumerate(ticks) if not near(ts))
        n_ticks, label_min = 12, 4.0
    else:
        axis = ""
        for k in range(n_days):
            dd = t0d + timedelta(days=k)
            mid = datetime.combine(dd, datetime.min.time()).timestamp() + 43200
            axis += (f'<a href="calendar?view=printers&r=day&d={dd.isoformat()}" class="{"today" if dd == today else ""}" '
                     f'style="left:{x(mid):.3f}%">{e(t(WD[dd.weekday()]))} {dd.day}.</a>')
        n_ticks, label_min = n_days, 6.0
    nowlab = f'<b class="tl-nowl" style="left:{x(now):.3f}%">{e(t("jetzt {t}", t=_hm(now)))}</b>' if t0 <= now <= t1 else ""
    rows = (f'<div class="tl-row tl-ax"><div></div><div class="tl-axt">{axis}{nowlab}</div><div></div></div>'
            f'<div class="tl-row tl-all"><div class="tl-lab u"><b>{e(t("Alle Drucker"))}</b>'
            f'<small>{e(t("{n} von {m} laufen", n=d["running"], m=len(d["rows"])))}</small></div>{_util(d)}'
            f'{_pct(d["pct"], t("Auslastung"))}</div>')
    for r in d["rows"]:
        rows += (f'<div class="tl-row" style="--c:{r["color"]}"><div class="tl-lab"><b>{e(r["name"])}</b>{_status(r, now)}</div>'
                 f'{_track(r, t0, t1, now, n_ticks, label_min)}{_pct(r["pct"], fmt_hours(r["busy"] / 3600))}</div>')
    note = ""
    if d["missing"]:
        note = (f'<p class="muted tl-note">{e(tn(d["missing"], "{n} offene Platte hat noch keine Zeitschätzung und fehlt hier.", "{n} offene Platten haben noch keine Zeitschätzung und fehlen hier."))}</p>')
    if d.get("paused"):
        note += (f'<p class="tl-note tl-wait">⏸️ {e(tn(d["paused"], "{n} Auftrag wartet ohne Datum und ist nicht eingeplant.", "{n} Aufträge warten ohne Datum und sind nicht eingeplant."))} '
                 f'<a href="orders">{e(t("Zu den Aufträgen"))}</a></p>')
    legend = (f'<div class="tl-leg"><span><i></i>{e(t("gedruckt"))}</span><span><i class="run"></i>{e(t("läuft"))}</span>'
              f'<span class="tlp"><i class="plan"></i>{e(t("geplant"))}</span><span class="tlp"><i class="plan late"></i>{e(t("zu spät"))}</span>'
              f'<span><i class="cancel"></i>{e(t("abgebrochen"))}</span><span><i class="defect"></i>{e(t("Fehldruck"))}</span></div>')
    return f'<div class="tl-scroll"><div class="tl">{rows}</div></div>{legend}{note}'


def _month(store: Store, first: date, now: float) -> str:
    from .ui import printer_colors, printer_names
    from . import printers as pcfg

    days = cal.monthrange(first.year, first.month)[1]
    hours = month_hours(store, first, now)
    names, colors = printer_names(store), printer_colors(store)
    keys = [c["key"] for c in pcfg.load(store)]
    keys += [k for k in hours if k not in keys]
    today = datetime.fromtimestamp(now).date()
    t0 = datetime.combine(first, datetime.min.time()).timestamp()
    past_h = max(0.0, min(now, t0 + days * 86400) - t0) / 3600
    axis = "".join(f'<span class="{"today" if first.replace(day=k) == today else ""}">{k}</span>' for k in range(1, days + 1))
    tot = [0.0] * days
    rows = ""
    for k in keys:
        hrs = hours.get(k, [0.0] * days)
        cells = ""
        for i, h in enumerate(hrs):
            dd = first.replace(day=i + 1)
            tot[i] += h
            fut = dd > today
            v = 0 if fut else (max(min(h / 24, 1), 0.12) if h else 0)
            cls = ("lo " if v < .45 else "") + ("today " if dd == today else "") + ("fut" if fut else "")
            cells += (f'<a class="c {cls}" href="calendar?view=printers&r=day&d={dd.isoformat()}" style="--v:{v * 100:.0f}%" '
                      f'title="{dd.day}.{dd.month}.: {e(fmt_hours(h))}">{round(h) if h >= 1 else ""}</a>')
        s = sum(hrs)
        rows += (f'<div class="tl-row" style="--c:{colors.get(k, "var(--s1)")}"><div class="tl-lab"><b>{e(names.get(k, k))}</b>'
                 f'<small>{e(t("{h} im Monat", h=fmt_hours(s)))}</small></div><div class="tl-tr tl-m">{cells}</div>'
                 f'{_pct(s / past_h * 100 if past_h else None, t("bis heute") if first.month == today.month and first.year == today.year else "")}</div>')
    n = max(len(keys), 1)
    ucells = "".join(
        f'<a class="c" href="calendar?view=printers&r=day&d={first.replace(day=i + 1).isoformat()}" '
        f'style="--c:var(--accent);--v:{(min(h / (24 * n), 1) * 88 + 12) if h else 0:.0f}%" title="{e(fmt_hours(h))}"></a>'
        for i, h in enumerate(tot))
    allp = sum(tot) / (past_h * n) * 100 if past_h else None
    rows = (f'<div class="tl-row tl-ax"><div></div><div class="tl-axt tl-m">{axis}</div><div></div></div>'
            f'<div class="tl-row tl-all"><div class="tl-lab u"><b>{e(t("Alle Drucker"))}</b><small>{e(t("Stunden pro Tag"))}</small></div>'
            f'<div class="tl-tr tl-m tl-mu">{ucells}</div>{_pct(allp, t("Auslastung"))}</div>') + rows
    return (f'<div class="tl-scroll"><div class="tl tl-month" style="--nd:{days}">{rows}</div></div>'
            f'<p class="muted tl-note">{e(t("Je kräftiger das Feld, desto länger lief der Drucker an dem Tag (Zahl = Stunden). Ein Klick öffnet den Tag."))}</p>')


TL_CSS = """<style>
.tl-head{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.tl-head h2{margin:0;font-size:20px}.tl-head .sp{flex:1}
.tl-tg{display:inline-flex;align-items:center;gap:6px;color:var(--muted);cursor:pointer}
.tl-scroll{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:12px}
.tl{padding:8px 14px 14px;min-width:640px}
.tl-row{display:grid;grid-template-columns:150px minmax(0,1fr) 66px;align-items:center;gap:12px;min-height:46px}
.tl-row+.tl-row:not(.tl-all){border-top:1px solid var(--grid)}
.tl-ax{min-height:22px}.tl-all{border-bottom:1px solid var(--line);padding-bottom:4px;min-height:38px}
.tl-lab{display:flex;flex-direction:column;gap:2px;line-height:1.2;min-width:0}
.tl-lab b{display:flex;align-items:center;gap:7px;font-size:15px}
.tl-lab b:before{content:"";flex:none;width:10px;height:10px;border-radius:3px;background:var(--c)}
.tl-lab.u b:before{background:var(--accent)}
.tl-lab small{color:var(--muted);font-size:12.5px;padding-left:17px}
.tl-lab small.run{color:var(--run);font-weight:600}.tl-lab small.wait{color:var(--warn);font-weight:600}
.tl-pct{text-align:right;font-variant-numeric:tabular-nums;font-weight:600;font-size:14px}
.tl-pct small{display:block;color:var(--muted);font-weight:400;font-size:11.5px}
.tl-axt{position:relative;height:20px;font-size:11.5px;color:var(--muted)}
.tl-axt>span,.tl-axt>a{position:absolute;top:2px;transform:translateX(-50%);white-space:nowrap;color:inherit;text-decoration:none}
.tl-axt>span.l{transform:none}.tl-axt>.today{color:var(--fg);font-weight:700}
.tl-nowl{position:absolute;bottom:-4px;transform:translateX(-50%);font-size:11px;color:var(--bad);background:var(--card);padding:0 3px;white-space:nowrap;z-index:2}
.tl-tr{position:relative;height:30px;border-radius:6px;
 background:repeating-linear-gradient(90deg,transparent 0 calc(var(--tw,100%) - 1px),var(--grid) calc(var(--tw,100%) - 1px) var(--tw,100%))}
.tl-b{position:absolute;top:3px;bottom:3px;border-radius:5px;background:var(--c);color:#fff;font:600 12px/24px inherit;border:0;
 white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:0 6px;min-width:3px;text-align:left;cursor:pointer;margin:0}
.tl-b:hover{filter:brightness(1.08);z-index:2}
.tl-b .t{opacity:.85;font-weight:500}
.tl-b.cancel{background:repeating-linear-gradient(135deg,color-mix(in srgb,var(--c) 45%,transparent) 0 4px,transparent 4px 8px);
 color:var(--fg);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--c) 60%,transparent)}
.tl-b.defect{box-shadow:inset 0 -4px 0 var(--bad)}
.tl-b.run{background:linear-gradient(90deg,var(--c) 0 var(--pr),color-mix(in srgb,var(--c) 55%,transparent) var(--pr));outline:2px solid var(--c);outline-offset:1px}
.tl-b.run.open{background:linear-gradient(90deg,var(--c) 70%,color-mix(in srgb,var(--c) 15%,transparent))}
.tl-b.plan{background:color-mix(in srgb,var(--c) 14%,transparent);box-shadow:inset 0 0 0 1.5px var(--c);color:var(--fg);font-weight:500;
 background-image:none;border:1.5px dashed var(--c);line-height:21px}
.tl-b.plan.late{border-color:var(--bad);box-shadow:inset 0 0 0 1px var(--bad)}
.tl.noplan .tl-b.plan,.tl-leg.noplan .tlp{display:none}
.tl-now{position:absolute;top:-5px;bottom:-5px;width:2px;margin-left:-1px;background:var(--bad);z-index:3;pointer-events:none}
.tl-u{height:18px;background:none}.tl-u svg{position:absolute;inset:0;width:100%;height:100%}
.tl-u polygon{fill:var(--accent);opacity:.55}
.tl-leg{display:flex;gap:14px;flex-wrap:wrap;margin-top:10px;color:var(--muted);font-size:12.5px;align-items:center}
.tl-leg span{display:inline-flex;align-items:center;gap:6px}
.tl-leg i{display:inline-block;width:22px;height:11px;border-radius:3px;background:var(--s2);box-sizing:border-box}
.tl-leg i.run{background:linear-gradient(90deg,var(--s2) 0 60%,color-mix(in srgb,var(--s2) 55%,transparent) 60%);outline:1.5px solid var(--s2);outline-offset:1px}
.tl-leg i.plan{background:color-mix(in srgb,var(--s2) 14%,transparent);border:1.5px dashed var(--s2)}
.tl-leg i.plan.late{border-color:var(--bad)}
.tl-leg i.cancel{background:repeating-linear-gradient(135deg,color-mix(in srgb,var(--s2) 45%,transparent) 0 3px,transparent 3px 6px);border:1px solid color-mix(in srgb,var(--s2) 60%,transparent)}
.tl-leg i.defect{box-shadow:inset 0 -3px 0 var(--bad)}
.tl-note{margin:8px 0 0;font-size:13px}.tl-wait,.tl-pop .wait{color:var(--warn);font-weight:600}
.tl-pop{position:absolute;z-index:20;background:var(--card);border:1px solid var(--line);border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.18);
 padding:10px 12px;width:270px;max-width:calc(100vw - 24px);font-size:13.5px;line-height:1.45}
.tl-pop b{font-size:14.5px}.tl-pop .m{color:var(--muted)}.tl-pop .bad{color:var(--bad);font-weight:600}
.tl-pop .bar{height:6px;border-radius:3px;background:var(--grid);margin:6px 0;overflow:hidden}.tl-pop .bar i{display:block;height:100%}
.tl-pop a{display:inline-block;margin-top:6px;font-weight:600}
.tl-m{display:grid;grid-template-columns:repeat(var(--nd,31),minmax(0,1fr));gap:2px;background:none;height:30px}
.tl-axt.tl-m{height:auto}.tl-axt.tl-m>span{position:static;transform:none;text-align:center}
.tl-m .c{border-radius:4px;background:color-mix(in srgb,var(--c) var(--v),var(--grid));font-size:10.5px;color:#fff;font-weight:600;
 display:flex;align-items:center;justify-content:center;text-decoration:none}
.tl-m .c.lo{color:var(--fg)}.tl-m .c.today{outline:2px solid var(--fg);outline-offset:1px}.tl-m .c.fut{opacity:.5}
.tl-mu{height:18px}
@media (max-width:640px){
 .tl{padding:6px 10px 12px}
 .tl-row{grid-template-columns:96px minmax(0,1fr) 44px;gap:8px}
 .tl-row>div:first-child{position:sticky;left:0;z-index:5;background:var(--card);align-self:stretch;justify-content:center;
  margin-left:-10px;padding-left:10px;box-shadow:6px 0 6px -6px rgba(0,0,0,.25)}
 .tl-lab small{padding-left:0}.tl-lab b{font-size:14px}.tl-lab b:before{display:none}
 .tl-lab b{color:var(--c)}.tl-lab.u b{color:var(--fg)}
 .tl-pct small{display:none}
 .tl-head h2{font-size:17px;order:5;width:100%}
}
</style>"""

TL_JS = r"""
(()=>{const tl=document.querySelector('.tl');if(!tl)return;
const cb=document.getElementById('tlplan'),leg=document.querySelector('.tl-leg');
const setPlan=on=>{tl.classList.toggle('noplan',!on);if(leg)leg.classList.toggle('noplan',!on);if(cb)cb.checked=on};
let on=true;try{on=localStorage.getItem('pl_tl_plan')!=='0'}catch(_){}setPlan(on);
if(cb)cb.onchange=()=>{setPlan(cb.checked);try{localStorage.setItem('pl_tl_plan',cb.checked?'1':'0')}catch(_){}};
let pop=null;const close=()=>{if(pop){pop.remove();pop=null}};
document.addEventListener('click',ev=>{const b=ev.target.closest('.tl-b');if(pop&&pop.contains(ev.target)&&!b)return;close();if(!b)return;
 pop=document.createElement('div');pop.className='tl-pop';pop.innerHTML=b.dataset.pop;document.body.appendChild(pop);
 const r=b.getBoundingClientRect(),w=pop.offsetWidth;let x=Math.min(Math.max(8,ev.clientX-w/2),innerWidth-w-8);
 let y=r.bottom+8;if(y+pop.offsetHeight>innerHeight-8)y=Math.max(8,r.top-pop.offsetHeight-8);
 pop.style.left=(x+scrollX)+'px';pop.style.top=(y+scrollY)+'px'});
document.addEventListener('keydown',ev=>{if(ev.key==='Escape')close()});
// Jetzt-Linie ins Bild rücken (Handy: Raster scrollt waagerecht)
const sc=document.querySelector('.tl-scroll'),nl=document.querySelector('.tl-nowl');
if(sc&&nl&&sc.scrollWidth>sc.clientWidth){const r=nl.getBoundingClientRect(),s=sc.getBoundingClientRect();sc.scrollLeft+=r.left-s.left-s.width/3}
// Läuft gerade etwas: jede Minute neu laden, solange die Seite sichtbar ist und kein Fenster offen ist
if(document.querySelector('.tl-now'))setInterval(()=>{if(document.visibilityState==='visible'&&!pop)location.reload()},60000);
})();
"""
