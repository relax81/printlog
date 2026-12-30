"""Platten einer Auftragsposition: ein Satz besteht aus mehreren Druckplatten.

Ein Modell (z. B. ein MakerWorld-Projekt) kann mehrere Platten haben. printlog lernt sie aus der Plattennummer der
Druckdatei (``jobs.gcode_plate``), bei Freitext-Positionen trägst du die Anzahl ein. Eine Position „pro Platte“ zählt
Sätze statt Stück: Die Tabelle Platte × Satz zeigt für jedes Feld *fertig*, *läuft*, *offen*, *aus Vorrat* oder
*nicht nötig*.

- **Auswahlgruppen** (``plate_info.grp``, z. B. „Design“): pro Satz wird nur eine Platte der Gruppe gedruckt,
  standardmäßig die erste; ein Tipp auf eine andere wählt sie für diesen Satz.
- **Aus Vorrat**: Das Feld muss nicht gedruckt werden. Bei „Zur Abrechnung“ bucht printlog die Teile aus dem Vorrat
  (aufgeteilte Drucke desselben Modells und derselben Platte bzw. desselben gemeinsamen Teils) für den Kunden aus.
- **Gemeinsame Teile** (``plate_info.part_model_id``): Eine Platte entspricht einem eigenen Modell (z. B. „Kopf +
  Hände“, das mehrere Figuren nutzen). Ihr Vorrat wird über alle Modelle geteilt, die diese Platte haben.

Abweichungen vom Standard stehen in ``plate_cells`` (pro Position, Satz und Platte).
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from .db import Store
from .defects import fail_parts, partial
from .i18n import N_, t

STATES = ("print", "stock", "skip")
CELL_LABELS = {"done": N_("fertig"), "running": N_("läuft"), "open": N_("offen"), "stock": N_("aus Vorrat"),
               "skip": N_("nicht nötig"), "unpicked": N_("nicht gewählt")}
STATS_N = 6
MAX_PLATES = 30


# ---- Platten eines Modells -------------------------------------------------------------

def _colors(materials: Any) -> list[str]:
    """Farben eines Drucks (#RRGGBB, ohne Doppelte) aus ``jobs.materials``."""
    try:
        mats = json.loads(materials) if isinstance(materials, str) else (materials or [])
    except (ValueError, TypeError):
        return []
    out: list[str] = []
    for m in mats if isinstance(mats, list) else []:
        c = str((m or {}).get("color") or "").strip().lstrip("#").upper()[:6]
        if len(c) == 6 and all(ch in "0123456789ABCDEF" for ch in c) and f"#{c}" not in out:
            out.append(f"#{c}")
    return out


def parse_colors(text: Any) -> list[str]:
    """Eingabe wie „#FFD21F, d7263d“ → [#FFD21F, #D7263D] (höchstens 4)."""
    out: list[str] = []
    for c in re.findall(r"#?([0-9A-Fa-f]{6})\b", str(text or "")):
        c = f"#{c.upper()}"
        if c not in out:
            out.append(c)
    return out[:4]


def _wanted(store: Store, item_id: int | None) -> dict[int, list[str]]:
    if not item_id:
        return {}
    out = {}
    for r in store._conn.execute("SELECT plate, colors FROM plate_colors WHERE item_id = ?", (item_id,)):
        try:
            out[int(r["plate"])] = [c for c in json.loads(r["colors"]) if isinstance(c, str)]
        except (ValueError, TypeError):
            pass
    return out


def known_colors(store: Store, limit: int = 400) -> list[tuple[str, str]]:
    """Farben der letzten Drucke mit Filamentname, für die Auswahl beim Farbfeld: [(#RRGGBB, Name)]."""
    seen: dict[str, str] = {}
    for r in store._conn.execute("SELECT materials FROM jobs WHERE materials IS NOT NULL AND kind IS NULL "
                                 "ORDER BY start_ts DESC LIMIT ?", (limit,)):
        try:
            mats = json.loads(r["materials"])
        except (ValueError, TypeError):
            continue
        for m in mats if isinstance(mats, list) else []:
            c = _colors([m])
            if c and c[0] not in seen:
                seen[c[0]] = " ".join(x for x in (str((m or {}).get("type") or ""), str((m or {}).get("name") or "")) if x).strip()
    return list(seen.items())[:40]


def plate_stats(store: Store, model_id: int, skip_job: int | None = None) -> dict[int, dict[str, Any]]:
    """Je Teil eines Modells aus den letzten guten Drucken: Minuten, Gramm, Stück, Kosten, Farben.

    Zählt Drucke, die nur dieses Teil enthalten. Gibt es keinen, zählen Drucke mit mehreren Teilen anteilig
    (z. B. alles auf einer Platte: Zeit/Gramm/Kosten ÷ Anzahl Teile). ``single`` sagt, welche Quelle es ist.
    """
    from . import parts as _parts

    ctx = _parts.context(store, model_id)
    rows = [dict(r) for r in store._conn.execute(
        f"SELECT id, gcode_plate, gcode_file, parts, quantity, start_ts, end_ts, filament_g, weight_g, cost_total, cost_work, cost, cost_filament, materials "
        f"FROM jobs WHERE model_id = ? AND kind IS NULL AND (gcode_plate IS NOT NULL OR parts IS NOT NULL) AND state = 'done' "
        f"AND NOT {Store.SCRAP_SQL} ORDER BY start_ts DESC", (model_id,))]
    single: dict[int, list[dict[str, Any]]] = {}
    multi: dict[int, list[tuple[dict[str, Any], int]]] = {}
    for r in rows:
        if r["id"] == skip_job:
            continue
        cols, src = _parts.job_cols(r, ctx)
        if src == "new" or not cols:
            continue
        if len(cols) == 1:
            lst = single.setdefault(cols[0], [])
            if len(lst) < STATS_N:
                lst.append(r)
        else:
            for c in cols:
                lst2 = multi.setdefault(c, [])
                if len(lst2) < STATS_N:
                    lst2.append((r, len(cols)))
    out: dict[int, dict[str, Any]] = {}
    for p in set(single) | set(multi):
        rs = [(r, 1) for r in single[p]] if p in single else multi[p]
        mins = [(r["end_ts"] - r["start_ts"]) / 60 / k for r, k in rs if r["start_ts"] and r["end_ts"] and r["end_ts"] > r["start_ts"]]
        grams = [g / k for g, k in (((r["filament_g"] if r["filament_g"] is not None else r["weight_g"]), k) for r, k in rs) if g]
        cost = [r["cost_total"] / k for r, k in rs if r["cost_total"] is not None]
        work = [(r["cost_work"] or 0) / k for r, k in rs if r["cost_total"] is not None]
        raw = [((r["cost"] or 0) + (r["cost_filament"] or 0)) / k for r, k in rs if r["cost_total"] is not None]
        out[p] = {"raw": sum(raw) / len(raw) if raw else None, "min": sum(mins) / len(mins) if mins else None, "g": sum(grams) / len(grams) if grams else None,
                  "pieces": max(1, int(rs[0][0]["quantity"] or 1)), "cost": sum(cost) / len(cost) if cost else None,
                  "work": sum(work) / len(work) if work else 0.0, "colors": _colors(rs[0][0].get("materials")), "n": len(rs),
                  "single": p in single}
    return out


def _info(store: Store, model_id: int | None, item_id: int | None) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    if model_id:
        for r in store._conn.execute("SELECT * FROM plate_info WHERE model_id = ? ORDER BY id", (model_id,)):
            out[int(r["plate"])] = dict(r)
    if item_id:
        for r in store._conn.execute("SELECT * FROM plate_info WHERE item_id = ? ORDER BY id", (item_id,)):
            base = out.get(int(r["plate"]), {})
            out[int(r["plate"])] = {**base, **{k: v for k, v in dict(r).items() if v is not None}}
    return out


def model_plate_numbers(store: Store, model_id: int) -> list[int]:
    """Bekannte Teile eines Modells (Platten der Stammdatei, benannte und zugeordnete Teile), siehe app/parts.py."""
    from . import parts as _parts

    return sorted(_parts.columns(store, model_id))


def plates_of(store: Store, item: dict[str, Any]) -> list[dict[str, Any]]:
    """Platten einer Position: [{plate, name, grp, part_model_id, min, g, pieces, cost, work, colors, n}] nach Nummer."""
    mid, iid = item.get("model_id"), item.get("id")
    stats = plate_stats(store, mid) if mid else {}
    info = _info(store, mid, iid)
    wanted = _wanted(store, iid)
    nums = set(stats) | set(info)
    if mid:
        nums |= set(model_plate_numbers(store, mid))
    if item.get("n_plates"):
        nums |= set(range(1, int(item["n_plates"]) + 1))
    out = []
    part_stats: dict[int, dict[str, Any]] = {}
    for p in sorted(n for n in nums if 0 < n <= 999)[:MAX_PLATES]:
        i, s = info.get(p, {}), stats.get(p, {})
        if not s and i.get("part_model_id"):  # gemeinsames Teil, an diesem Modell noch nie gedruckt: Werte vom Teil
            pid = i["part_model_id"]
            if pid not in part_stats:
                ps = plate_stats(store, pid)
                ps0 = ps[min(ps)] if ps else {}
                n = ps0.get("pieces") or 1  # Werte pro Stück: ein Satz braucht ein Teil
                part_stats[pid] = {**ps0, "pieces": 1, "min": ps0["min"] / n if ps0.get("min") else None,
                                   "g": ps0["g"] / n if ps0.get("g") else None,
                                   "cost": ps0["cost"] / n if ps0.get("cost") is not None else None,
                                   "work": (ps0.get("work") or 0) / n} if ps0 else {}
            s = {**part_stats[pid], "n": 0}
        est = not s.get("n") and (i.get("est_min") is not None or i.get("est_cost") is not None)  # Schätzung aus der Kalkulation
        out.append({"plate": p, "name": i.get("name") or t("Platte {n}", n=p), "named": bool(i.get("name")),
                    "grp": (i.get("grp") or "").strip() or None, "part_model_id": i.get("part_model_id"),
                    "min": s.get("min") or i.get("est_min"), "g": s.get("g") or i.get("est_g"), "pieces": s.get("pieces") or 1,
                    "cost": s.get("cost") if s.get("cost") is not None else (i.get("est_cost") if i.get("est_cost") is not None else item.get("est_cost")),
                    "raw": s.get("raw") if s.get("cost") is not None else None,  # Rohkosten aus früheren Drucken (sonst aus der Kalkulation, siehe orders)
                    "est": est, "est_printer": i.get("est_printer"), "parts": i.get("parts"), "thumb": i.get("thumb"),
                    "work": s.get("work") or 0.0, "colors": s.get("colors") or [], "want": wanted.get(p) or [], "n": s.get("n") or 0,
                    "extra": int(i.get("extra") or 0), "spp": int(i.get("spp") or 1), "stock": int(i.get("stock") or 0)})
    return out


def name_plate(plates: list[dict[str, Any]], job: dict[str, Any]) -> int | None:
    """Platte am Namen erkennen: Plattenname im Druck- oder Dateinamen („…_Antler tips“ → „Antler tips“).

    Meiste Treffer gewinnt, bei Gleichstand der Name, der am vollständigsten vorkommt („Legs“ vor „Hind legs“)."""
    from . import models as mdl

    text = " ".join(mdl.normalize(job.get(k)) for k in ("task_name", "gcode_file") if job.get(k))
    if not text:
        return None
    tokens = set(text.split())
    best, score = None, (0, 0.0)
    for p in plates:
        if not p.get("named"):
            continue
        allw = [w for w in re.split(r"[^\wäöüß]+", mdl.normalize(p["name"])) if w]
        words = [w for w in allw if len(w) >= 3]
        hit = sum(1 for w in words if w in text)
        # kurze Wörter („1“, „2“, „A1“) zählen nur als ganzes Wort und nur, wenn schon ein langes Wort passt:
        # sie trennen „Runde 1 - A1 mini“ von „Runde 2 - A1 mini“
        short = sum(1 for w in allw if len(w) < 3 and w in tokens) if hit else 0
        sc = (hit + short, (hit + short) / len(allw) if allw else 0.0)
        if hit and sc > score:
            best, score = p["plate"], sc
    return best


# ---- Platte am Gewicht prüfen ------------------------------------------------------------
#
# Die Plattennummer vom Drucker stimmt nicht immer mit der Nummer im Auftrag überein: Wechselst du in Bambu Studio den
# Drucker, sortiert es die Platten je nach Plattengröße manchmal um. Passt das Gewicht des Drucks klar nicht zur
# gemeldeten Platte, aber eindeutig zu einer anderen, gilt die andere.

FIT_OK_REL, FIT_OK_ABS = 0.25, 3.0      # so weit darf der Druck von der Schätzung seiner Platte abweichen
FIT_HIT_REL, FIT_HIT_ABS = 0.15, 2.0    # so nah muss er an einer anderen Platte liegen
STATS_LOW, STATS_HIGH = 0.6, 1.6        # Werte aus früheren Drucken schwanken mehr (wie parts.WEIGHT_LOW/HIGH)


def job_grams(job: dict[str, Any]) -> float | None:
    """Gramm eines Drucks: nach dem Ende gemessen, sonst die Angabe des Druckers beim Start."""
    g = job.get("filament_g") if job.get("filament_g") is not None else job.get("weight_g")
    try:
        return float(g) if g else None
    except (TypeError, ValueError):
        return None


def plate_grams(store: Store, item: dict[str, Any], skip_job: int | None = None) -> dict[int, tuple[float, bool]]:
    """Gramm je Platte einer Position: {Platte: (g, aus_Schätzung)}. Schätzung aus der Kalkulation, bei einem Modell
    überschrieben von früheren Einzeldrucken (ohne ``skip_job``)."""
    mid, iid = item.get("model_id"), item.get("id")
    out: dict[int, tuple[float, bool]] = {}
    for p, i in _info(store, mid, iid).items():
        if i.get("est_g"):
            out[p] = (float(i["est_g"]), True)
    if mid:
        for p, s in plate_stats(store, mid, skip_job=skip_job).items():
            if s.get("g") and s.get("single"):
                out[p] = (float(s["g"]), False)
    return out


def weight_fit(grams: dict[int, tuple[float, bool]], g: float | None, cur: int) -> tuple[str, int | None]:
    """Passt das Gewicht zur gemeldeten Platte? → ("ok"|"move"|"ask"|"unknown", Platte).

    "move": klar eine andere Platte (nur eine passt, oder sie passt deutlich besser als die zweitbeste)."""
    ref = grams.get(cur)
    if not g or not ref:
        return "unknown", None
    r, est = ref
    if est:
        if abs(g - r) <= max(FIT_OK_ABS, FIT_OK_REL * r):
            return "ok", cur
    elif STATS_LOW <= g / r <= STATS_HIGH:
        return "ok", cur
    hits = sorted((abs(g - x) / x, p) for p, (x, e) in grams.items()
                  if p != cur and abs(g - x) <= max(FIT_HIT_ABS, (FIT_HIT_REL if e else FIT_OK_REL) * x))
    if hits and (len(hits) == 1 or hits[0][0] < 0.5 * hits[1][0]):
        return "move", hits[0][1]
    return "ask", None


def has_plates(store: Store, model_id: int | None) -> bool:
    return bool(model_id) and len(model_plate_numbers(store, model_id)) >= 2


# ---- Felder: Platte × Satz -------------------------------------------------------------

def cells(store: Store, item: dict[str, Any], plates: list[dict[str, Any]]) -> dict[tuple[int, int], str]:
    """Soll-Zustand je (Satz, Platte): print | stock | skip."""
    first: dict[str, int] = {}
    for p in plates:
        if p["grp"]:
            first.setdefault(p["grp"], p["plate"])
    out: dict[tuple[int, int], str] = {}
    qty = int(item["qty"])
    for s in range(1, qty + 1):
        for p in plates:
            fewer = p.get("extra", 0) < 0 and s > qty + p["extra"]  # aus der Kalkulation: diese Platte seltener
            out[(s, p["plate"])] = "print" if (not p["grp"] or first[p["grp"]] == p["plate"]) and not fewer else "skip"
    for r in store._conn.execute("SELECT set_no, plate, state FROM plate_cells WHERE item_id = ?", (item["id"],)):
        if (r["set_no"], r["plate"]) in out and r["state"] in STATES:
            out[(r["set_no"], r["plate"])] = r["state"]
    return out


def grid(store: Store, item: dict[str, Any], plates: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Fortschritt pro Feld aus den zugeordneten Drucken.

    Jeder Druck enthält ein oder mehrere Teile (app/parts.py). Er hakt der Reihe nach den ersten Satz ab, in dem alle
    seine Teile noch offen sind (sonst jedes Teil einzeln im ersten offenen Satz). Drucke ohne (passende) Teile füllen
    die ersten offenen Felder. Fehldrucke zählen nicht.
    """
    from . import parts as _parts

    plates = plates_of(store, item) if plates is None else plates
    want = cells(store, item, plates)
    nums = [p["plate"] for p in plates]
    ctx = _parts.context(store, item.get("model_id"))
    jobs = [j for j in item.get("jobs") or [] if not j.get("is_scrap")]
    jobs.sort(key=lambda j: (j["state"] != "done", j.get("start_ts") or 0, j.get("id") or 0))
    qty = int(item["qty"])
    g: dict[tuple[int, int], dict[str, Any]] = {}
    for p in nums:
        for s in range(1, qty + 1):
            g[(s, p)] = {"state": "open"} if want[(s, p)] == "print" else {"state": want[(s, p)]}
    extra: dict[int, int] = {p: 0 for p in nums}
    extra_jobs: dict[int, list[dict[str, Any]]] = {p: [] for p in nums}
    loose = []
    misses: list[tuple[int | None, int, dict[str, Any]]] = []
    pending_miss: list[tuple[dict[str, Any], list[int]]] = []  # ganz misslungen (Fehldruck bzw. Teil offen): Feld markieren
    for j in jobs:
        cols = [c for c in _parts.job_cols(j, ctx)[0] if c in nums]
        if partial(j) and j.get("fail_names"):
            bad = set(cols)  # Teile am Druck eingetragen: das Teil im Auftrag ist nicht vollständig, bleibt offen
        else:
            bad = set(fail_parts(j)) & set(cols) if partial(j) else set()
        if bad:  # Teil-Fehldruck: nur die guten Teile haken ab, die misslungenen bleiben offen
            cols = [c for c in cols if c not in bad]
        if not cols:
            if not bad:
                loose.append(j)
            else:
                pending_miss.append((j, sorted(bad)))
            continue
        st = "done" if j["state"] == "done" else "running"
        s = next((s for s in range(1, qty + 1) if all(g[(s, c)]["state"] == "open" for c in cols)), None)
        if s is not None:
            for c in cols:
                g[(s, c)] = {"state": st, "job": j}
            misses += [(s, c, j) for c in bad]
            continue
        misses += [(None, c, j) for c in bad]
        for c in cols:
            s = next((s for s in range(1, qty + 1) if g[(s, c)]["state"] == "open"), None)
            if s is not None:
                g[(s, c)] = {"state": st, "job": j}
            elif st == "done":
                extra[c] += 1
                extra_jobs[c].append(j)
    for j in loose:  # ohne Plattennummer: Platte am Namen erkennen, sonst erstes offenes Feld
        hit = name_plate(plates, j)
        cell = next(((s, hit) for s in range(1, qty + 1) if g[(s, hit)]["state"] == "open"), None) if hit else None
        if hit and not cell:  # diese Platte ist schon voll: zählt als zusätzlicher Druck, nicht als andere Platte
            if j["state"] == "done":
                extra[hit] += 1
                extra_jobs[hit].append(j)
            continue
        cell = cell or next(((s, p) for p in nums for s in range(1, qty + 1) if g[(s, p)]["state"] == "open"), None)
        if not cell:
            break
        g[cell] = {"state": "done" if j["state"] == "done" else "running", "job": j, "loose": True}
    for s, c, j in misses:  # offenes Feld des misslungenen Teils im selben Satz markieren (bis der Nachdruck es füllt)
        if s is not None and g[(s, c)]["state"] == "open" and "miss" not in g[(s, c)]:
            g[(s, c)] = {**g[(s, c)], "miss": j}
    # Fehldrucke (und Drucke, deren Teil nur teilweise gelang): erstes offenes Feld ihrer Teile markieren, solange kein
    # späterer Druck dieses Teil enthält (dann ist er der Nachdruck)
    scraps = [(j, [c for c in _parts.job_cols(j, ctx)[0] if c in nums])
              for j in item.get("jobs") or [] if j.get("is_scrap") and j["state"] == "done"]
    later = [(j.get("start_ts") or 0, set(_parts.job_cols(j, ctx)[0])) for j in jobs]
    for j, cs in sorted(pending_miss + scraps, key=lambda x: x[0].get("start_ts") or 0):
        if not cs or any(ts > (j.get("start_ts") or 0) and cols_ & set(cs) for ts, cols_ in later if ts):
            continue
        s = next((x for x in range(1, qty + 1) if all(g[(x, c)]["state"] == "open" and "miss" not in g[(x, c)] for c in cs)), None)
        if s is not None:
            for c in cs:
                g[(s, c)] = {**g[(s, c)], "miss": j}
    sets_done = sum(1 for s in range(1, qty + 1) if all(g[(s, p)]["state"] in ("done", "stock", "skip") for p in nums))
    open_cells = [(s, p) for (s, p), c in g.items() if c["state"] == "open"]
    running, seen = [], set()
    for c in g.values():
        if c["state"] == "running" and c["job"]["id"] not in seen:
            seen.add(c["job"]["id"])
            running.append(c["job"])
    # zusätzlich gewünschte Drucke einer Platte (Kalkulation „× pro Platte“ über den Sätzen): noch offen
    extra_open = {p["plate"]: max(0, p.get("extra", 0) - extra[p["plate"]]) for p in plates if p.get("extra", 0) > 0}
    return {"cells": g, "want": want, "sets_done": sets_done, "open": open_cells, "extra": extra, "running": running,
            "extra_open": {p: k for p, k in extra_open.items() if k}, "extra_jobs": extra_jobs}


def summary(store: Store, item: dict[str, Any]) -> dict[str, Any] | None:
    """Für Positionen pro Platte: Platten, Felder, Sätze fertig, Restzeit und Preis-Basis. Sonst None."""
    if not item.get("by_plate"):
        return None
    plates = plates_of(store, item)
    if not plates:
        return None
    gr = grid(store, item, plates)
    by_nr = {p["plate"]: p for p in plates}
    rest_min, missing = 0.0, 0
    for _s, p in gr["open"]:
        m = by_nr[p]["min"] or item.get("est_min")
        if m:
            rest_min += m
        else:
            missing += 1
    printed = [c for c in gr["cells"].values() if c["state"] in ("done", "running", "open")]
    cost = work = grams = 0.0
    cost_missing = g_missing = 0
    for (s, p), c in gr["cells"].items():
        if c["state"] in ("done", "running", "open"):
            pl = by_nr[p]
            if pl["g"]:
                grams += pl["g"]
            else:
                g_missing += 1
            if pl["cost"] is not None:
                cost += pl["cost"]
                work += pl["work"]
            else:
                cost_missing += 1
    n_extra = n_extra_done = 0
    for p in plates:
        if p.get("extra", 0) > 0:
            k = gr["extra_open"].get(p["plate"], 0)
            n_extra += p["extra"]
            n_extra_done += p["extra"] - k
            if k:
                if p["min"] or item.get("est_min"):
                    rest_min += k * (p["min"] or item.get("est_min"))
                else:
                    missing += k
                if p["cost"] is not None:
                    cost += k * p["cost"]
                    work += k * p["work"]
            grams += p["extra"] * (p["g"] or 0)
            if p["cost"] is not None:  # schon gedruckte Extras zählen wie gedruckte Felder
                cost += (p["extra"] - k) * p["cost"]
                work += (p["extra"] - k) * p["work"]
    return {"plates": plates, "grid": gr, "sets_done": gr["sets_done"], "n_print": len(printed) + n_extra,
            "n_done": sum(1 for c in printed if c["state"] == "done") + n_extra_done,
            "n_open": len(gr["open"]) + sum(gr["extra_open"].values()), "n_extra": n_extra,
            "n_stock": sum(1 for c in gr["cells"].values() if c["state"] == "stock"),
            "rest_min": rest_min, "missing": missing, "cost": cost, "work": work, "cost_missing": cost_missing,
            "grams": grams if not g_missing else None}


def needs_job(store: Store, item: dict[str, Any], job: dict[str, Any]) -> bool:
    """Braucht die Position noch einen Druck mit diesen Teilen (offenes Feld)? Ohne Teile: irgendein offenes Feld."""
    from . import parts as _parts

    sm = item.get("pl") or summary(store, item)
    if not sm:
        return True
    nums = {p["plate"] for p in sm["plates"]}
    cols, src = _parts.job_cols(job, _parts.context(store, item.get("model_id")))
    cols = [c for c in cols if c in nums]
    if src == "home" and len(cols) == 1:  # Nummer vom Drucker, Gewicht passt aber zu einer anderen Platte
        how, best = weight_fit(plate_grams(store, item, skip_job=job.get("id")), job_grams(job), cols[0])
        if how == "move" and best in nums:
            cols = [best]
    if not cols:
        hit = name_plate(sm["plates"], job)
        cols = [hit] if hit else []
    if not cols:
        return bool(sm["grid"]["open"] or sm["grid"].get("extra_open"))
    return any(p in cols for _s, p in sm["grid"]["open"]) or any(p in cols for p in sm["grid"].get("extra_open") or {})


# ---- Ändern ---------------------------------------------------------------------------

def set_cell(store: Store, item: dict[str, Any], set_no: int, plate: int, state: str | None = None) -> None:
    """Feld setzen (print, stock, skip); ohne state wird weitergeschaltet. In einer Auswahlgruppe wählt „print“ die
    Platte für den Satz (die anderen der Gruppe werden „nicht gewählt“)."""
    plates = plates_of(store, item)
    p = next((x for x in plates if x["plate"] == plate), None)
    if not p or not 1 <= set_no <= int(item["qty"]):
        return
    cur = cells(store, item, plates)[(set_no, plate)]
    if state not in STATES:
        state = {"print": "stock", "stock": "skip", "skip": "print"}[cur]
    rows = [(set_no, plate, state)]
    if p["grp"] and state == "print":
        busy = grid(store, item, plates)["cells"]
        if any(busy[(set_no, o["plate"])]["state"] in ("done", "running") for o in plates
               if o["grp"] == p["grp"] and o["plate"] != plate):
            return  # für diesen Satz ist schon eine andere Platte der Auswahl gedruckt
        rows += [(set_no, o["plate"], "skip") for o in plates if o["grp"] == p["grp"] and o["plate"] != plate]
    with store._lock, store._conn:
        for s, pl, st in rows:
            store._conn.execute("INSERT OR REPLACE INTO plate_cells (item_id, set_no, plate, state) VALUES (?, ?, ?, ?)",
                                (item["id"], s, pl, st))


def save_plates(store: Store, item: dict[str, Any], rows: list[dict[str, Any]], n_plates: int | None = None) -> None:
    """Namen, Auswahlgruppen und gemeinsame Teile speichern. Bei einem Modell gelten sie für alle Aufträge mit
    diesem Modell, bei Freitext nur für die Position."""
    mid = item.get("model_id")
    with store._lock, store._conn:
        if n_plates is not None:
            store._conn.execute("UPDATE order_items SET n_plates = ? WHERE id = ?",
                                (max(1, min(int(n_plates), MAX_PLATES)) if n_plates else None, item["id"]))
        for r in rows:
            p = int(r["plate"])
            if "colors" in r:
                cols = parse_colors(r.get("colors"))
                if cols:
                    store._conn.execute("INSERT OR REPLACE INTO plate_colors (item_id, plate, colors) VALUES (?, ?, ?)",
                                        (item["id"], p, json.dumps(cols)))
                else:
                    store._conn.execute("DELETE FROM plate_colors WHERE item_id = ? AND plate = ?", (item["id"], p))
            name = (r.get("name") or "").strip()[:80] or None
            grp = (r.get("grp") or "").strip()[:40] or None
            part = r.get("part_model_id")
            key, val = ("model_id", mid) if mid else ("item_id", item["id"])
            old = store._conn.execute(f"SELECT id FROM plate_info WHERE {key} = ? AND plate = ?", (val, p)).fetchone()
            if old:
                store._conn.execute("UPDATE plate_info SET name = ?, grp = ?, part_model_id = ? WHERE id = ?", (name, grp, part, old["id"]))
            elif name or grp or part:
                store._conn.execute(f"INSERT INTO plate_info ({key}, plate, name, grp, part_model_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                                    (val, p, name, grp, part, time.time()))


def set_extra(store: Store, item: dict[str, Any], plate: int, delta: int) -> int:
    """Diese Platte öfter drucken als Sätze (z. B. Ersatzteile zum Beipacken). Gilt nur für diese Position.

    Gibt die neue Anzahl Extra-Drucke zurück (nie unter „ein Druck weniger als Sätze“ bzw. über 999)."""
    qty = int(item.get("qty") or 1)
    with store._lock, store._conn:
        row = store._conn.execute("SELECT id, extra FROM plate_info WHERE item_id = ? AND plate = ?", (item["id"], plate)).fetchone()
        cur = int(row["extra"] or 0) if row else 0
        new = max(-(qty - 1) if qty > 1 else 0, min(cur + delta, 999))
        if row:
            store._conn.execute("UPDATE plate_info SET extra = ? WHERE id = ?", (new or None, row["id"]))
        elif new:
            store._conn.execute("INSERT INTO plate_info (item_id, plate, extra, created_at) VALUES (?, ?, ?, ?)",
                                (item["id"], plate, new, time.time()))
    return new


def save_estimates(store: Store, item_id: int, rows: list[dict[str, Any]]) -> None:
    """Platten einer Freitext-Position aus einer Kalkulation: Name, Teile, Zeit, Gramm, Kosten, Drucker, Bild, Farben.

    Ersetzt die bisherigen Platten-Einträge der Position (Nummer = Reihenfolge der mitgerechneten Platten)."""
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM plate_info WHERE item_id = ?", (item_id,))
        store._conn.execute("DELETE FROM plate_colors WHERE item_id = ?", (item_id,))
        for r in rows[:MAX_PLATES]:
            store._conn.execute(
                "INSERT INTO plate_info (item_id, plate, name, est_min, est_g, est_cost, est_printer, parts, thumb, extra, spp, stock, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item_id, int(r["plate"]), (r.get("name") or "").strip()[:80] or None, r.get("est_min"), r.get("est_g"),
                 r.get("est_cost"), r.get("est_printer"), (r.get("parts") or "")[:300] or None, r.get("thumb"), int(r.get("extra") or 0) or None,
                 int(r.get("spp") or 1) if int(r.get("spp") or 1) > 1 else None, int(r.get("stock") or 0) or None, time.time()))
            cols = parse_colors(r.get("colors") or [])
            if cols:
                store._conn.execute("INSERT OR REPLACE INTO plate_colors (item_id, plate, colors) VALUES (?, ?, ?)",
                                    (item_id, int(r["plate"]), json.dumps(cols)))


def clear_estimates(store: Store, item_id: int) -> None:
    """Kalkulation von der Position nehmen: Schätzwerte pro Platte weg, Namen bleiben."""
    with store._lock, store._conn:
        store._conn.execute("UPDATE plate_info SET est_min = NULL, est_g = NULL, est_cost = NULL, est_printer = NULL, "
                            "parts = NULL, thumb = NULL, extra = NULL, spp = NULL, stock = NULL WHERE item_id = ?", (item_id,))


def adopt(store: Store, item_id: int, model_id: int) -> None:
    """Freitext-Position bekommt ein Modell: ihre Platten-Einträge gehen ans Modell, wenn es dort noch keine gibt."""
    with store._lock, store._conn:
        store._conn.execute("UPDATE plate_info SET model_id = ?, item_id = NULL WHERE item_id = ? AND plate NOT IN "
                            "(SELECT plate FROM plate_info WHERE model_id = ?)", (model_id, item_id, model_id))
        store._conn.execute("DELETE FROM plate_info WHERE item_id = ?", (item_id,))


def forget_item(store: Store, item_id: int) -> None:
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM plate_cells WHERE item_id = ?", (item_id,))
        store._conn.execute("DELETE FROM plate_info WHERE item_id = ?", (item_id,))
        store._conn.execute("DELETE FROM plate_colors WHERE item_id = ?", (item_id,))


# ---- Vorrat ---------------------------------------------------------------------------

def _sources(store: Store, model_id: int | None, plate: dict[str, Any]) -> list[tuple[str, Any]]:
    """Woher Teile dieser Platte kommen dürfen: dasselbe Modell mit gleicher Platte, und bei einem gemeinsamen Teil
    dessen Modell sowie alle Platten anderer Modelle, die dasselbe Teil sind."""
    src: list[tuple[str, Any]] = []
    if model_id:
        src.append(("mp", (model_id, plate["plate"])))
    part = plate.get("part_model_id")
    if part:
        src.append(("m", part))
        for r in store._conn.execute("SELECT model_id, plate FROM plate_info WHERE part_model_id = ? AND model_id IS NOT NULL", (part,)):
            if (r["model_id"], r["plate"]) != (model_id, plate["plate"]):
                src.append(("mp", (r["model_id"], r["plate"])))
    return src


def part_colors(store: Store, part_model_id: int | None) -> list[str]:
    """Farben des letzten guten Drucks eines gemeinsamen Teils (für den Farbabgleich im Vorrat)."""
    if not part_model_id:
        return []
    r = store._conn.execute(f"SELECT materials FROM jobs WHERE model_id = ? AND kind IS NULL AND state = 'done' AND NOT {Store.SCRAP_SQL} "
                            "ORDER BY start_ts DESC LIMIT 1", (part_model_id,)).fetchone()
    return _colors(r["materials"]) if r else []


def stock_for(store: Store, model_id: int | None, plate: dict[str, Any], want_colors: list[str] | None = None) -> dict[str, Any]:
    """Vorrat für eine Platte: Stück gesamt, davon in passender Farbe, und die Quellen (aufgeteilte Drucke)."""
    src = _sources(store, model_id, plate)
    if not src:
        return {"pieces": 0, "match": 0, "parents": []}
    conds, args = [], []
    for kind, v in src:
        if kind == "m":
            conds.append("model_id = ?")
            args.append(v)
        else:
            conds.append("(model_id = ? AND gcode_plate = ?)")
            args += [v[0], v[1]]
    rows = [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, {Store.SCRAP_SQL} AS is_scrap FROM jobs WHERE split = 1 AND kind IS NULL AND ({' OR '.join(conds)}) "
        "ORDER BY start_ts", args)]
    want = set(want_colors or plate.get("want") or plate.get("colors") or part_colors(store, plate.get("part_model_id")))
    out, pieces, match = [], 0, 0
    for r in rows:
        units = store.stock(r)["units"]
        if units <= 0:
            continue
        cols = _colors(r.get("materials"))
        same = not want or not cols or set(cols) == want
        pieces += units
        match += units if same else 0
        out.append({"id": r["id"], "units": units, "colors": cols, "same": same, "name": r.get("task_name"), "code": r.get("code")})
    out.sort(key=lambda x: not x["same"])  # passende Farbe zuerst
    return {"pieces": pieces, "match": match, "parents": out}


def book_stock(store: Store, item: dict[str, Any], customer_id: int | None, free: bool) -> list[str]:
    """Bei „Zur Abrechnung“: Felder „aus Vorrat“ ausbuchen (Anteil für den Kunden, bei vereinbartem Preis zu 0 €).
    Gibt Hinweise zurück, wo der Vorrat nicht gereicht hat."""
    sm = summary(store, item)
    if not sm:
        return []
    notes = []
    for p in sm["plates"]:
        n = sum(1 for (s, pl), c in sm["grid"]["cells"].items() if pl == p["plate"] and c["state"] == "stock")
        if not n:
            continue
        need = n * (p["pieces"] or 1)
        st = stock_for(store, item.get("model_id"), p)
        for par in st["parents"]:
            if need <= 0:
                break
            take = min(need, par["units"])
            res = store.give(par["id"], customer_id, int(take), final_price=0.0 if free else None,
                             note=t("Auftrag: {p}", p=p["name"]))
            if isinstance(res, int):
                need -= take
        if need > 0:
            notes.append(t("{p}: {n} Stk. nicht im Vorrat", p=p["name"], n=need))
    return notes


def suggestions(store: Store, item: dict[str, Any], sm: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Platten mit offenen Feldern, die (teilweise) im Vorrat liegen: {plate, name, sets, pieces, match, colors}."""
    sm = summary(store, item) if sm is None else sm
    if not sm:
        return []
    out = []
    for p in sm["plates"]:
        open_sets = [s for (s, pl) in sm["grid"]["open"] if pl == p["plate"]]
        if not open_sets:
            continue
        st = stock_for(store, item.get("model_id"), p)
        reserved = sum(1 for (s, pl), c in sm["grid"]["cells"].items() if pl == p["plate"] and c["state"] == "stock") * (p["pieces"] or 1)
        free_same = st["match"] - reserved
        free_all = st["pieces"] - reserved
        per = p["pieces"] or 1
        k = min(len(open_sets), free_same // per)
        if k <= 0 and free_all // per <= 0:
            continue
        other = sorted({c for par in st["parents"] if not par["same"] for c in par["colors"]})
        same_cols = sorted({c for par in st["parents"] if par["same"] for c in par["colors"]})
        out.append({"plate": p["plate"], "name": p["name"], "sets": sorted(open_sets)[:max(k, 0)], "n_sets": k,
                    "n_open": len(open_sets), "pieces": free_all, "match": free_same, "other_colors": other, "colors": same_cols, "per": per,
                    "shared": bool(p.get("part_model_id"))})
    return out


def use_stock(store: Store, item: dict[str, Any], plate: int, n: int | None = None) -> int:
    """Vorschlag annehmen: bis zu ``n`` offene Felder dieser Platte auf „aus Vorrat“ (ohne n: so viele wie passen)."""
    sm = summary(store, item)
    if not sm:
        return 0
    sug = next((x for x in suggestions(store, item, sm) if x["plate"] == plate), None)
    if not sug:
        return 0
    k = sug["n_sets"] if n is None else max(0, min(n, sug["n_open"], sug["pieces"] // sug["per"]))
    sets = sorted(s for (s, pl) in sm["grid"]["open"] if pl == plate)[:k]
    with store._lock, store._conn:
        for s in sets:
            store._conn.execute("INSERT OR REPLACE INTO plate_cells (item_id, set_no, plate, state) VALUES (?, ?, ?, 'stock')",
                                (item["id"], s, plate))
    return len(sets)
