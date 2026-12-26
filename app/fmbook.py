"""Filamentverbrauch nach Druckende an Filametrics zurückschreiben (Einstellung ``fm_write``).

Modi:

* ``off``  (Standard) nichts.
* ``log``  Probelauf: printlog schreibt nur auf, was es abbuchen würde (Tabelle ``fm_book``). Wiegt Leif eine Rolle
  in Filametrics, vergleicht Filament → ⚖ Abbuchen die Waage mit dem, was printlog seit dem letzten Wiegen notiert hat.
* ``book`` wirklich abbuchen (``PATCH /api/filaments/{id}/change-weight``, braucht Filametrics Pro).

Regeln:

* Nur Drucke, die nach dem Einschalten (``fm_write_since``) zu Ende gegangen sind. Wechsel des Modus setzt den
  Startpunkt neu: was im Probelauf notiert war, wird später nicht nachgebucht.
* Jeder Druck höchstens einmal: eine Zeile je (Druck, Material) mit UNIQUE. Vor dem Abschicken steht sie auf
  ``sending``; bricht die Verbindung mitten im Abbuchen ab, wird sie ``unsure`` und nie von selbst wiederholt.
* Nicht automatisch, sondern nachfragen (``ask``): 0 g, geschätzte Gramm (Mehrfarbdruck ohne Werte pro Fach), Rolle
  unklar (keine oder mehrere passende Rollen im Drucker), Rolle hat laut Filametrics zu wenig oder kein Gewicht.
* Vor dem Abbuchen liest printlog die Rolle frisch. Hat Filametrics seit Druckstart schon eine Abnahme, die nicht von
  printlog kommt (z. B. Waage), bucht printlog nicht noch einmal (``skip``/``already``).

Welche Rolle: wie beim Einkaufspreis (app/buy.py) Rollen im Drucker + Materialfamilie + ähnliche Farbe, aber aus allen
Rollen (auch ohne Preis). Die Antwort „Welche Rolle?“ teilt sich das Gedächtnis mit dem Einkaufspreis.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from . import trays
from .db import Store
from .i18n import N_, t, tn
from .filametrics import roll_link
from .ui import e, fmt_num, fmt_ts

log = logging.getLogger("printlog.fmbook")

MODES = {
    "off": N_("Aus"),
    "log": N_("Nur protokollieren (Probelauf)"),
    "book": N_("Wirklich abbuchen"),
}
OWN_WINDOW_S = 180  # Eintrag im Gewichtsverlauf so nah an einer eigenen Buchung = von printlog
MAX_TRIES = 3
SPLIT_WAIT_S = 2 * 3600  # so lange auf die Aufteilung pro Fach warten, dann wie bisher buchen

REASONS = {
    "zero": N_("0 g gemeldet"),
    "est": N_("Gramm nur geschätzt (Mehrfarbdruck ohne Werte pro Fach)"),
    "noroll": N_("Keine passende Rolle im Drucker gefunden"),
    "multi": N_("Mehrere passende Rollen im Drucker"),
    "low": N_("Rolle hat laut Filametrics weniger übrig"),
    "noweight": N_("Rolle hat in Filametrics kein Gewicht"),
    "already": N_("Rolle wurde seit dem Druck in Filametrics gewogen oder geändert (z. B. gewogen)"),
    "user": N_("Von dir: nicht abbuchen"),
    "gone": N_("Rolle gibt es in Filametrics nicht mehr"),
}

STATES = {
    "log": N_("Probelauf"),
    "ask": N_("Wartet auf dich"),
    "pending": N_("Wird abgebucht"),
    "sending": N_("Wird abgebucht"),
    "booked": N_("Abgebucht"),
    "skip": N_("Nicht abgebucht"),
    "error": N_("Fehler"),
    "unsure": N_("Unklar"),
    "move": N_("Wird umgebucht"),
}

def ensure(store: Store) -> None:
    """Tabelle fm_book kommt aus db.SCHEMA; hier nur für sehr alte Verbindungen nachziehen."""
    if not store._conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fm_book'").fetchone():
        from .db import SCHEMA

        store._conn.executescript(SCHEMA)


# ---- Einstellung --------------------------------------------------------------

def mode(store: Store) -> str:
    m = store.settings().get("fm_write") or "off"
    return m if m in MODES else "off"


def set_mode(store: Store, new: str, now: float | None = None) -> None:
    if new not in MODES or new == mode(store):
        return
    store.set_setting("fm_write", new)
    store.set_setting("fm_write_since", f"{(now or time.time()):.0f}" if new != "off" else None)


def since(store: Store) -> float:
    try:
        return float(store.settings().get("fm_write_since") or 0)
    except ValueError:
        return 0.0


# ---- Rolle finden -------------------------------------------------------------

def _label(r: dict[str, Any]) -> str:
    return " · ".join(x for x in (r.get("brand"), r.get("name") or r.get("color_name"), r.get("loc")) if x)


def _pool(store: Store, printer: str, m: dict[str, Any], rolls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Alle Rollen der Materialfamilie mit passender Farbe (auch nur grob), die jetzt im Drucker liegenden zuerst, dann nach
    Farbnähe, dann nach Gewicht."""
    from . import buy

    fam = buy._family(m.get("type") or "")
    if not fam or not buy._rgb(m.get("color")):
        return []
    ctx: dict[str, Any] = {}

    def dist(r: dict[str, Any]) -> float | None:
        if buy.name_match(m, r):
            return 0.0
        if not buy._rgb(r.get("color")):
            return None
        if r.get("cg"):
            return buy.GUESS_DIST if buy.guess_match(m.get("color"), r.get("color")) else None
        d = buy._dist(m.get("color"), r.get("color"))
        return d if d <= buy.COLOR_DIST else None

    pool = []
    for r in rolls:
        if buy._family(r.get("type") or "") != fam or r.get("gone") or (r.get("g") is not None and r["g"] <= 1):
            continue
        d = dist(r)
        if d is not None:
            pool.append((not buy.in_printer(store, printer, r, ctx), d, -(r.get("g") or 0), r))
    return [x[3] for x in sorted(pool, key=lambda x: x[:3])]


def candidates(store: Store, printer: str, m: dict[str, Any], rolls: list[dict[str, Any]],
               ts: float | None = None) -> tuple[list[dict[str, Any]], bool]:
    """(Rollen, im Drucker?) – zuerst Rollen, die laut Filametrics im Drucker liegen; sonst alle passenden."""
    from . import buy

    loaded = buy.loaded_rolls(store, printer, m, rolls, ts)
    if loaded:
        return loaded, True
    return _pool(store, printer, m, rolls), False


def find_roll(store: Store, job: dict[str, Any], i: int, m: dict[str, Any], rolls: list[dict[str, Any]]
              ) -> tuple[dict[str, Any] | None, str]:
    """(Rolle, Grund) – Grund leer = eindeutig."""
    from . import buy

    by_id = {r["id"]: r for r in rolls}
    pk = buy.picks(job).get(i)
    if pk and pk in by_id:
        return by_id[pk], ""
    if pk:  # in Filametrics gelöscht: nur in printlog verbuchbar
        return None, "gone"
    tr = trays.tag(store, job["id"], i) if job.get("id") else None
    if tr:  # Spule am Chip erkannt und schon mit einer Rolle verknüpft: die gilt, ohne Farbvergleich
        lid = trays.link(store, tr["uid"])
        if lid:
            return (by_id[lid], "") if lid in by_id else (None, "gone")
    # Lagerort zum Druckzeitpunkt, auch inzwischen gelöschte oder umgezogene Rollen (sonst bekäme die übrig gebliebene
    # Rolle den ganzen Verbrauch einer zweiten, leer gewordenen)
    known = buy.all_rolls(store)
    pool = {rid: {**known.get(rid, {}), **r, "gone": False} for rid, r in by_id.items()}
    pool.update({rid: r for rid, r in known.items() if rid not in pool})
    printer = job.get("printer") or ""
    cands, loaded = candidates(store, printer, m, list(pool.values()), buy.job_ts(job))
    if tr:  # Die Spule im Fach ist am Chip bekannt: Rollen, die heute im Drucker liegen, kommen mit in Frage. Der Lagerort
        # in Filametrics wird manchmal erst nach dem Druck eingetragen; der Chip sagt, dass im Fach eine Spule lag.
        have = {c["id"] for c in cands}
        for r in buy.loaded_rolls(store, printer, m, [pool[rid] for rid in by_id], None):
            if r["id"] not in have:
                cands = [*cands, r]
                loaded = True
    if not loaded:
        return None, "noroll"
    live = [c for c in cands if c["id"] in by_id]
    gone = [c for c in cands if c["id"] not in by_id]
    if tr:  # eine gelöschte Rolle, die zu einem anderen Chip gehört, war es nicht
        other = trays.linked_rolls(store, tr["uid"])
        gone = [g for g in gone if g["id"] not in other]
    hit = buy.remembered_roll(buy._mem(store), printer, m, cands)
    if isinstance(hit, dict):
        if hit["id"] in by_id:
            return hit, ""
        if not live:
            return None, "gone"  # gemerkt war eine inzwischen gelöschte Rolle und keine andere liegt im Drucker
    if live:  # eine passende Rolle liegt im Drucker: eine gelöschte gewinnt nie
        if len(live) == 1 and not gone:
            return live[0], ""
        if tr:
            pick = trays.pick_silently(store, tr, live)
            if pick:
                return pick, ""
        return None, "multi"
    if gone and not tr and time.time() - (job.get("end_ts") or 0) < FRESH_S and buy.loaded_rolls(
            store, printer, m, [pool[rid] for rid in by_id], None):
        return None, "multi"  # nur eine gelöschte Rolle in der Historie, aber eine passende liegt jetzt im Drucker: lieber fragen
    if len(gone) == 1:
        return None, "gone"
    return None, "multi" if gone else "noroll"


def plan(store: Store, job: dict[str, Any], rolls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Was printlog für diesen Druck abbuchen würde: je Material {idx, grams, roll, reason}."""
    from .costing import parse_materials

    mats = parse_materials(job.get("materials"))
    factor = 1.0
    if job.get("status") == "abgebrochen" and job.get("progress") is not None:
        factor = max(0.0, min(1.0, job["progress"] / 100.0))
    if not mats:
        return [{"idx": 0, "part": 0, "grams": 0.0, "roll": None, "reason": "zero"}]
    out = []
    from . import buy

    sp_all = buy.splits(job)
    by_id = {r["id"]: r for r in rolls}
    for i, m in enumerate(mats):
        g = round((m.get("grams") or 0) * factor, 1)
        sp = sp_all.get(i)
        if sp and g > 0:  # ein Material aus mehreren Rollen (AMS-Backup): je Rolle eine Buchung
            tot = sum(x["g"] for x in sp) or 1.0
            for k, x in enumerate(sp):
                roll = by_id.get(x["roll"])
                gp = round(g * x["g"] / tot, 1)
                why = ("est" if m.get("est") and not m.get("manual") else
                       "gone" if roll is None else "noweight" if roll.get("g") is None else "low" if roll["g"] < gp else "")
                out.append({"idx": i, "part": k, "grams": gp, "roll": roll, "reason": why, "mat": m})
            continue
        roll, why = find_roll(store, job, i, m, rolls)
        if g <= 0:
            why = "zero"
        elif (m.get("est") and not m.get("manual")) or (len(mats) == 1 and m.get("slot") == "aktiv" and not m.get("manual")):
            # Gramm nur geschätzt, oder nur das aktive Fach mit der Gesamtmenge (Mehrfarbdruck ohne Aufteilung pro Fach):
            # nie automatisch buchen, sonst bekäme eine Rolle das ganze Gewicht
            why = "est"
        elif roll and roll.get("g") is None:
            why = "noweight"
        elif roll and roll["g"] < g:
            why = "low"
        out.append({"idx": i, "part": 0, "grams": g, "roll": roll, "reason": why, "mat": m})
    return out


# ---- Protokoll anlegen --------------------------------------------------------

def _due_jobs(store: Store, now: float) -> list[dict[str, Any]]:
    from . import filametrics as fm

    from . import spools
    from .costing import parse_materials

    start = since(store)
    checked = fm.last_check(store)  # Rollen müssen nach dem Druckende abgeglichen sein (wer liegt im Drucker)
    try:
        tried = set(json.loads(store.settings().get("split_tried2") or "[]"))
    except ValueError:
        tried = set()
    out = []
    for r in store._conn.execute(
            "SELECT * FROM jobs WHERE kind IS NULL AND state = 'done' AND end_ts IS NOT NULL AND end_ts >= ? AND end_ts <= ? "
            "AND end_ts <= ? AND id NOT IN (SELECT job_id FROM fm_book) ORDER BY end_ts", (start, checked, now)):
        job = dict(r)
        # Hatte HA nur die Gesamtmenge (Mehrfarbdruck), schätzt printlog die Gramm pro Fach erst nach der Wartezeit der
        # Spulen-Restmengen (app/spools.py). Vorher nichts buchen, sonst bekäme eine Rolle das ganze Gewicht.
        if (job["id"] not in tried and now - job["end_ts"] < SPLIT_WAIT_S
                and spools.needs_split(parse_materials(job.get("materials")))):
            continue
        if now - job["end_ts"] < trays.WAIT_S and trays.relevant(job) and not trays.done(store, job["id"]):
            continue  # erst die Kennung der Spulen aus Home Assistant lesen lassen
        out.append(job)
    return out


def _refresh_stale(store: Store) -> None:
    """Noch nicht abgebuchte Protokollzeilen, deren Gramm nicht mehr zu den Materialien des Drucks passen (neu berechnet
    oder von Hand geändert), neu aufbauen."""
    from . import buy
    from .costing import parse_materials

    start = since(store) or 0
    stale: list[int] = []
    for jid, in store._conn.execute("SELECT DISTINCT b.job_id FROM fm_book b JOIN jobs j ON j.id = b.job_id "
                                    "WHERE j.end_ts >= ? AND b.state IN ('ask', 'pending', 'log') AND b.job_id NOT IN "
                                    "(SELECT job_id FROM fm_book WHERE state IN ('booked', 'sending', 'unsure', 'move'))",
                                    (start,)).fetchall():
        job = store.get(jid)
        if not job:
            continue
        mats = parse_materials(job.get("materials"))
        f = buy.job_factor(job)
        want = {i: round((m.get("grams") or 0) * f, 1) for i, m in enumerate(mats)}
        have: dict[int, float] = {}
        for r in store._conn.execute("SELECT idx, grams FROM fm_book WHERE job_id = ?", (jid,)):
            have[r["idx"]] = have.get(r["idx"], 0.0) + (r["grams"] or 0.0)
        if set(want) != set(have) and not (not mats and have) or any(abs(have.get(i, 0) - g) > 0.6 for i, g in want.items()):
            stale.append(jid)
    for jid in stale:
        buy.materials_changed(store, jid)


def _learn(store: Store, job: dict[str, Any], plans: list[dict[str, Any]]) -> None:
    """Gefundene Rolle still mit der Spulen-Kennung des Fachs verknüpfen (nur wenn dort noch nichts verknüpft ist)."""
    for p in plans:
        r = p.get("roll")
        if r and not p.get("part") and p["reason"] in ("", "low", "noweight", "est"):
            t = trays.tag(store, job["id"], p["idx"])
            if t and not trays.link(store, t["uid"]):
                trays.set_link(store, t["uid"], r["id"])


def process(store: Store, now: float | None = None) -> int:
    """Neue Drucke ins Protokoll aufnehmen. Gibt die Zahl neuer Zeilen zurück. Ruft keine API auf."""
    from . import filametrics as fm

    ensure(store)
    m = mode(store)
    if m == "off" or not since(store):
        return 0
    now = now or time.time()
    _refresh_stale(store)
    with store._lock, store._conn:  # 0 g gibt es nichts abzubuchen: keine Frage
        store._conn.execute("UPDATE fm_book SET state = 'skip' WHERE state = 'ask' AND reason = 'zero'")
    rolls = fm.rolls(store)
    n = 0
    try:
        revive(store)
    except Exception:  # noqa: BLE001
        log.exception("Übersprungene Zeilen nicht neu bewertet")
    for job in _due_jobs(store, now):
        plans = plan(store, job, rolls)
        _learn(store, job, plans)
        for p in plans:
            r = p["roll"]
            state = ("skip" if p["reason"] in ("gone", "zero") else "ask") if p["reason"] else ("log" if m == "log" else "pending")
            with store._lock, store._conn:
                cur = store._conn.execute(
                    "INSERT OR IGNORE INTO fm_book (job_id, idx, part, mode, state, reason, roll_id, roll, grams, created) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (job["id"], p["idx"], p.get("part", 0), m, state, p["reason"] or None, r["id"] if r else None,
                     json.dumps({"label": _label(r), "color": r.get("color") or "", "type": r.get("type") or ""}, ensure_ascii=False) if r else None,
                     p["grams"], now))
                n += cur.rowcount
    return n


def revive(store: Store) -> int:
    """Zeilen, die still als „Rolle gibt es nicht mehr“ übersprungen wurden, noch einmal bewerten: neue Erkenntnisse (Chip
    des Fachs, Lagerort in Filametrics, Regeln) können die richtige Rolle jetzt finden. Echt gelöschte Rollen bleiben
    übersprungen."""
    from . import filametrics as fm

    ensure(store)
    n = 0
    rolls = fm.rolls(store)
    ids = {r["id"] for r in rolls}
    rows = [dict(r) for r in store._conn.execute(
        "SELECT b.* FROM fm_book b JOIN jobs j ON j.id = b.job_id WHERE b.state = 'skip' AND b.reason = 'gone' AND j.end_ts >= ? "
        "AND b.job_id NOT IN (SELECT job_id FROM fm_book WHERE state IN ('booked', 'sending', 'unsure', 'move'))", (since(store),))]
    by_job: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        by_job.setdefault(r["job_id"], []).append(r)
    for jid, rs in by_job.items():
        job = store.get(jid)
        if not job:
            continue
        plans = plan(store, job, rolls)
        _learn(store, job, plans)
        for p in plans:
            row = next((r for r in rs if r["idx"] == p["idx"] and r["part"] == p.get("part", 0)), None)
            r = p["roll"]
            if not row or not r or r["id"] not in ids or p["reason"] not in ("", "low", "noweight", "est"):
                continue
            state = "ask" if p["reason"] else ("log" if row["mode"] == "log" else "pending")
            with store._lock, store._conn:
                store._conn.execute("UPDATE fm_book SET state = ?, reason = ?, roll_id = ?, roll = ?, grams = ?, tries = 0, error = NULL "
                                    "WHERE id = ?", (state, p["reason"] or None, r["id"],
                                                     json.dumps({"label": _label(r), "color": r.get("color") or "", "type": r.get("type") or ""},
                                                                ensure_ascii=False), p["grams"], row["id"]))
            n += 1
    return n


def reconsider(store: Store, job_id: int) -> None:
    """Nach „Welche Rolle?“ beim Einkaufspreis: offene Fragen dieses Drucks neu bewerten."""
    from . import filametrics as fm

    ensure(store)
    job = store.get(job_id)
    if not job:
        return
    rows = {(r["idx"], r["part"]): dict(r) for r in store._conn.execute(
        "SELECT * FROM fm_book WHERE job_id = ? AND state = 'ask' AND reason IN ('noroll', 'multi')", (job_id,))}
    if not rows:
        return
    for p in plan(store, job, fm.rolls(store)):
        row = rows.get((p["idx"], p.get("part", 0)))
        if not row or p["reason"] in ("noroll", "multi") or not p["roll"]:
            continue
        r = p["roll"]
        state = ("skip" if p["reason"] in ("gone", "zero") else "ask") if p["reason"] else ("log" if row["mode"] == "log" else "pending")
        with store._lock, store._conn:
            store._conn.execute("UPDATE fm_book SET state = ?, reason = ?, roll_id = ?, roll = ? WHERE id = ?",
                                (state, p["reason"] or None, r["id"],
                                 json.dumps({"label": _label(r), "color": r.get("color") or "", "type": r.get("type") or ""}, ensure_ascii=False),
                                 row["id"]))


def entries(store: Store, job_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    ensure(store)
    sql = ("SELECT b.*, j.task_name, j.printer, j.start_ts, j.end_ts FROM fm_book b LEFT JOIN jobs j ON j.id = b.job_id "
           + ("WHERE b.job_id = ? " if job_id is not None else "") + "ORDER BY COALESCE(j.end_ts, b.created) DESC, b.idx, b.part LIMIT ?")
    args: tuple[Any, ...] = (job_id, limit) if job_id is not None else (limit,)
    out = []
    for r in store._conn.execute(sql, args):
        d = dict(r)
        try:
            d["rollinfo"] = json.loads(d.get("roll") or "null") or {}
        except ValueError:
            d["rollinfo"] = {}
        out.append(d)
    return out


def get(store: Store, book_id: int) -> dict[str, Any] | None:
    ensure(store)
    r = store._conn.execute("SELECT * FROM fm_book WHERE id = ?", (book_id,)).fetchone()
    return dict(r) if r else None


# ---- Fragen beantworten -------------------------------------------------------

def answer(store: Store, book_id: int, roll_id: str, grams: float | None, empty: bool = False) -> bool:
    """Frage beantworten: Rolle (oder ``none`` = nicht abbuchen) und Gramm. Merkt sich die Rolle für Drucker + Farbe."""
    from . import buy
    from . import filametrics as fm
    from .costing import parse_materials

    row = get(store, book_id)
    if not row or row["state"] not in ("ask", "error", "pending", "log"):
        return False
    if roll_id == "none":
        with store._lock, store._conn:
            store._conn.execute("UPDATE fm_book SET state = 'skip', reason = 'user' WHERE id = ?", (book_id,))
        return True
    roll = next((r for r in fm.rolls(store) if r["id"] == roll_id), None)
    if not roll:
        return False
    g = grams if grams is not None and grams > 0 else row["grams"]
    if not empty and roll.get("g") is not None and 0 < roll["g"] < (g or 0):
        empty = True  # zu wenig drauf: nur den Rest buchen und auf 0 setzen (sonst käme dieselbe Frage zurück)
    if empty:  # „Rolle ist leer“: nur das buchen, was Filametrics noch auf der Rolle hat
        if roll.get("g") is None or roll["g"] <= 0:
            return False
        g = min(g, roll["g"])
    if not g or g <= 0:
        return False
    state = "log" if row["mode"] == "log" else "pending"
    with store._lock, store._conn:
        store._conn.execute(
            "UPDATE fm_book SET state = ?, reason = NULL, roll_id = ?, roll = ?, grams = ?, tries = 0, error = NULL WHERE id = ?",
            (state, roll["id"], json.dumps({"label": _label(roll), "color": roll.get("color") or "", "type": roll.get("type") or ""},
                                           ensure_ascii=False), round(g, 1), book_id))
    job = store.get(row["job_id"]) or {}
    mats = parse_materials(job.get("materials"))
    if 0 <= row["idx"] < len(mats):
        mem = buy._mem(store)
        mem[buy.mem_key(job.get("printer") or "", mats[row["idx"]])] = roll["id"]
        store.set_setting(buy.MEM_KEY, json.dumps(mem))
    trays.learn(store, row["job_id"], row["idx"], roll["id"])  # dieselbe Spule im Fach: nie wieder fragen
    buy.set_pick(store, row["job_id"], row["idx"], roll["id"])  # derselbe Druck, dieselbe Rolle auch beim Einkaufspreis
    with store._lock, store._conn:  # war das Material aufgeteilt, ist es jetzt eine Rolle: andere Teile entfallen
        store._conn.execute("DELETE FROM fm_book WHERE job_id = ? AND idx = ? AND id <> ? AND state IN ('ask', 'log', 'pending', 'error')",
                            (row["job_id"], row["idx"], book_id))
    return True


def change(store: Store, job_id: int, idx: int, roll_id: str) -> bool:
    """Rolle eines Materials nachträglich ändern (Druckseite). Noch nicht abgebucht: neue Rolle eintragen. Schon
    abgebucht: Umbuchen vormerken (Gramm zurück auf die alte, runter von der neuen Rolle, beim nächsten Abgleich)."""
    ensure(store)
    rows = [dict(r) for r in store._conn.execute("SELECT * FROM fm_book WHERE job_id = ? AND idx = ? ORDER BY part", (job_id, idx))]
    if not rows:
        return False
    if len(rows) > 1 or rows[0].get("part"):  # war aus mehreren Rollen, jetzt eine: Buchungen neu anlegen
        return _redo(store, job_id, idx)
    row = rows[0]
    if row["state"] in ("ask", "error", "pending", "log"):
        return answer(store, row["id"], roll_id, None)
    if row["state"] == "booked" and row["mode"] == "book" and row["roll_id"] != roll_id:
        from . import filametrics as fm

        if not any(r["id"] == roll_id for r in fm.rolls(store)):
            return False
        with store._lock, store._conn:
            store._conn.execute("UPDATE fm_book SET state = 'move', move_to = ?, tries = 0, error = NULL WHERE id = ?", (roll_id, row["id"]))
        trays.learn(store, job_id, idx, roll_id)
        return True
    return False


def _redo(store: Store, job_id: int, idx: int) -> bool:
    """Noch nicht abgebuchte Zeilen dieses Materials löschen und nach dem aktuellen Stand (eine Rolle oder Aufteilung)
    neu anlegen. Ist schon etwas abgebucht, bleibt alles, wie es ist (dann Rollen einzeln umbuchen)."""
    from . import filametrics as fm

    ensure(store)
    rows = [dict(r) for r in store._conn.execute("SELECT * FROM fm_book WHERE job_id = ? AND idx = ?", (job_id, idx))]
    if not rows or any(r["state"] in ("booked", "sending", "unsure", "move") for r in rows):
        return False
    job = store.get(job_id)
    if not job:
        return False
    mode_ = rows[0]["mode"]
    now = time.time()
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM fm_book WHERE job_id = ? AND idx = ?", (job_id, idx))
        for p in plan(store, job, fm.rolls(store)):
            if p["idx"] != idx:
                continue
            r = p["roll"]
            state = ("skip" if p["reason"] in ("gone", "zero") else "ask") if p["reason"] else ("log" if mode_ == "log" else "pending")
            store._conn.execute(
                "INSERT OR IGNORE INTO fm_book (job_id, idx, part, mode, state, reason, roll_id, roll, grams, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, idx, p.get("part", 0), mode_, state, p["reason"] or None, r["id"] if r else None,
                 json.dumps({"label": _label(r), "color": r.get("color") or "", "type": r.get("type") or ""}, ensure_ascii=False) if r else None,
                 p["grams"], now))
    return True


def rebuild(store: Store, job_id: int) -> bool:
    """Materialien des Drucks haben sich geändert (z. B. echte Gramm statt Schätzung): Protokoll neu aufbauen.
    Ist schon etwas abgebucht oder unterwegs, bleibt alles, wie es ist."""
    from . import filametrics as fm

    ensure(store)
    rows = [dict(r) for r in store._conn.execute("SELECT * FROM fm_book WHERE job_id = ?", (job_id,))]
    if not rows or any(r["state"] in ("booked", "sending", "unsure", "move") for r in rows):
        return False
    job = store.get(job_id)
    if not job:
        return False
    mode_ = rows[0]["mode"]
    now = time.time()
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM fm_book WHERE job_id = ?", (job_id,))
        for p in plan(store, job, fm.rolls(store)):
            r = p["roll"]
            state = ("skip" if p["reason"] in ("gone", "zero") else "ask") if p["reason"] else ("log" if mode_ == "log" else "pending")
            store._conn.execute(
                "INSERT OR IGNORE INTO fm_book (job_id, idx, part, mode, state, reason, roll_id, roll, grams, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, p["idx"], p.get("part", 0), mode_, state, p["reason"] or None, r["id"] if r else None,
                 json.dumps({"label": _label(r), "color": r.get("color") or "", "type": r.get("type") or ""}, ensure_ascii=False) if r else None,
                 p["grams"], now))
    return True


def change_split(store: Store, job_id: int, idx: int) -> bool:
    """Nach einer bestätigten Aufteilung: Buchungen dieses Materials je Rolle neu anlegen (nur, was noch nicht abgebucht ist)."""
    return _redo(store, job_id, idx)


def retry(store: Store, book_id: int) -> bool:
    """Fehler erneut versuchen. ``unsure`` nur, wenn Leif in Filametrics nachgesehen hat (Knopf mit Rückfrage)."""
    row = get(store, book_id)
    if not row or row["state"] not in ("error", "unsure") or row["mode"] != "book":
        return False
    with store._lock, store._conn:
        store._conn.execute("UPDATE fm_book SET state = 'pending', tries = 0, error = NULL WHERE id = ?", (book_id,))
    return True


def open_asks(store: Store) -> list[dict[str, Any]]:
    """Fragen für die Glocke: nur beim echten Abbuchen."""
    ensure(store)
    return [e_ for e_ in entries(store) if e_["state"] == "ask" and e_["mode"] == "book"]


def count(store: Store) -> int:
    if mode(store) != "book":
        return 0
    return len(open_asks(store))


# ---- Abbuchen (API) -----------------------------------------------------------

def _own_times(store: Store, roll_id: str) -> list[float]:
    return [r[0] for r in store._conn.execute(
        "SELECT done_ts FROM fm_book WHERE roll_id = ? AND state = 'booked' AND done_ts IS NOT NULL", (roll_id,))]


def external_drops(hist: Any, after: float, own: list[float]) -> float:
    """Abnahmen (g) im Gewichtsverlauf seit ``after``, die nicht von printlog-Buchungen stammen."""
    from .filametrics import _num, _ts

    total = 0.0
    for h in hist if isinstance(hist, list) else []:
        if not isinstance(h, dict):
            continue
        ts = _ts(h.get("created_at"))
        if ts is None or ts < after or any(abs(ts - o) <= OWN_WINDOW_S for o in own):
            continue
        ch = _num(h.get("change"))
        if ch is None:
            b, a = _num(h.get("before_weight")), _num(h.get("after_weight"))
            ch = (a - b) if a is not None and b is not None else None
        if ch is not None and ch < 0:
            total -= ch
    return total


def weighed_after(hist: Any, after: float, own: list[float]) -> bool:
    """Wurde die Rolle seit ``after`` (Druckende) gewogen oder von Hand geändert (auch nach oben)? Dann zeigt ihr
    Gewicht schon den Verbrauch dieses Drucks, und eine Buchung würde ihn doppelt abziehen."""
    from .filametrics import _ts

    for h in hist if isinstance(hist, list) else []:
        if not isinstance(h, dict):
            continue
        ts = _ts(h.get("created_at"))
        if ts is None or ts < after or any(abs(ts - o) <= OWN_WINDOW_S for o in own):
            continue
        return True
    return False


def change_body(new_weight: float) -> dict[str, Any]:
    """Body für ``PATCH /api/filaments/{id}/change-weight`` (Schema FilamentWeightChange: neues Nettogewicht;
    Filametrics trägt die Änderung selbst in den Gewichtsverlauf ein)."""
    return {"weight": round(new_weight, 1)}


async def send(store: Store, client: Any, now: float | None = None) -> dict[str, int]:
    """Offene Buchungen abschicken. Höchstens einmal je Zeile: erst ``sending`` speichern, dann abschicken."""
    from .filametrics import ApiError, _num

    ensure(store)
    out = {"booked": 0, "skipped": 0, "errors": 0}
    if mode(store) != "book":
        return out
    rows = [dict(r) for r in store._conn.execute(
        "SELECT b.*, j.start_ts, j.end_ts FROM fm_book b JOIN jobs j ON j.id = b.job_id WHERE b.state = 'pending' AND b.mode = 'book' "
        "AND b.tries < ? ORDER BY b.created, b.id", (MAX_TRIES,))]
    out["moved"] = await _moves(store, client, now, out)
    for row in rows:
        bid, rid = row["id"], row["roll_id"]

        def upd(**f: Any) -> None:
            with store._lock, store._conn:
                store._conn.execute(f"UPDATE fm_book SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), bid))

        if not rid:
            upd(state="ask", reason="noroll")
            continue
        try:
            f = await client.get(f"/api/filaments/{rid}")
        except ApiError as exc:
            if exc.status == 404:
                upd(state="ask", reason="gone")
            else:
                upd(state="error" if exc.status != 429 else "pending", tries=row["tries"] + 1, error=f"{exc.status} {exc.code}".strip())
                out["errors"] += 1
            continue
        except Exception as exc:  # noqa: BLE001 – nur gelesen, nichts gebucht
            upd(tries=row["tries"] + 1, error=str(exc)[:200])
            out["errors"] += 1
            continue
        w = _num((f or {}).get("weight")) if isinstance(f, dict) else None
        drop = external_drops((f or {}).get("weight_history"), float(row["start_ts"] or row["created"]), _own_times(store, rid))
        if drop > 0:
            upd(state="skip", reason="already", error=f"{drop:.1f}")
            out["skipped"] += 1
            continue
        if weighed_after((f or {}).get("weight_history"), float(row["end_ts"] or row["start_ts"] or row["created"]),
                         _own_times(store, rid)):
            upd(state="skip", reason="already", error=None)
            out["skipped"] += 1
            continue
        if w is None:
            upd(state="ask", reason="noweight")
            continue
        if w < row["grams"]:
            upd(state="ask", reason="low", before_g=w)
            continue
        new_w = w - row["grams"]
        upd(state="sending", before_g=w, tries=row["tries"] + 1)
        try:
            await client.request("PATCH", f"/api/filaments/{rid}/change-weight", json_body=change_body(new_w))
        except ApiError as exc:  # klare Ablehnung: nichts gebucht
            upd(state="error", error=f"{exc.status} {exc.code} {exc.detail}".strip()[:200])
            out["errors"] += 1
            if exc.code == "UPGRADE_REQUIRED":
                break
            continue
        except Exception as exc:  # noqa: BLE001 – Antwort fehlt: vielleicht gebucht, nie von selbst wiederholen
            upd(state="unsure", error=str(exc)[:200])
            out["errors"] += 1
            continue
        upd(state="booked", after_g=round(new_w, 1), done_ts=now or time.time(), error=None)
        out["booked"] += 1
    return out


async def _moves(store: Store, client: Any, now: float | None, out: dict[str, int]) -> int:
    """Schon abgebuchte Gramm auf eine andere Rolle umbuchen: alte Rolle +g, neue Rolle −g (je ein Abruf lesen, ein
    Abruf schreiben). Gelingt nur das erste Schreiben, steht die Zeile auf ``unsure`` und wird nie von selbst wiederholt."""
    from .filametrics import ApiError, _num
    from . import filametrics as fm

    n = 0
    for row in [dict(r) for r in store._conn.execute("SELECT * FROM fm_book WHERE state = 'move' AND mode = 'book' AND tries < ?", (MAX_TRIES,))]:
        bid, old, new, g = row["id"], row["roll_id"], row["move_to"], row["grams"] or 0

        def upd(**f: Any) -> None:
            with store._lock, store._conn:
                store._conn.execute(f"UPDATE fm_book SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), bid))

        if not old or not new or g <= 0:
            upd(state="booked", move_to=None)
            continue
        try:
            fo, fn = await client.get(f"/api/filaments/{old}"), await client.get(f"/api/filaments/{new}")
        except ApiError as exc:
            upd(tries=row["tries"] + 1, error=f"{exc.status} {exc.code}".strip())
            out["errors"] += 1
            continue
        except Exception as exc:  # noqa: BLE001 – nur gelesen
            upd(tries=row["tries"] + 1, error=str(exc)[:200])
            out["errors"] += 1
            continue
        wo, wn = _num((fo or {}).get("weight")), _num((fn or {}).get("weight"))
        if wo is None or wn is None or wn < g:
            upd(state="booked", move_to=None, error=t("Umbuchen nicht möglich: neue Rolle hat zu wenig oder kein Gewicht."))
            continue
        upd(state="sending", tries=row["tries"] + 1)
        try:
            await client.request("PATCH", f"/api/filaments/{old}/change-weight", json_body=change_body(wo + g))
        except ApiError as exc:  # klare Ablehnung: nichts geändert
            upd(state="booked", move_to=None, error=f"{exc.status} {exc.code} {exc.detail}".strip()[:200])
            out["errors"] += 1
            continue
        except Exception as exc:  # noqa: BLE001
            upd(state="unsure", error=str(exc)[:200])
            out["errors"] += 1
            continue
        try:
            await client.request("PATCH", f"/api/filaments/{new}/change-weight", json_body=change_body(wn - g))
        except Exception as exc:  # noqa: BLE001 – alte Rolle ist schon korrigiert: Leif schaut nach
            upd(state="unsure", error=(t("Alte Rolle zurückgebucht, neue nicht: ") + str(exc))[:200])
            out["errors"] += 1
            continue
        info = next((r for r in fm.rolls(store) if r["id"] == new), None)
        upd(state="booked", roll_id=new, move_to=None, before_g=wn, after_g=round(wn - g, 1), done_ts=now or time.time(), error=None,
            roll=json.dumps({"label": _label(info), "color": info.get("color") or "", "type": info.get("type") or ""}, ensure_ascii=False) if info else None)
        n += 1
    return n


async def run(store: Store, client: Any) -> dict[str, int]:
    """Nach jedem Abgleich: neue Drucke aufnehmen und (im Modus „abbuchen“) abschicken."""
    try:
        n = process(store)
    except Exception:  # noqa: BLE001
        log.exception("Abbuch-Protokoll nicht angelegt")
        return {"new": 0}
    res: dict[str, int] = {"new": n}
    try:  # Rollenbestand frisch: offene Fragen „keine passende Rolle“ noch einmal prüfen (Rolle inzwischen zugeordnet?)
        for r in store._conn.execute("SELECT DISTINCT job_id FROM fm_book WHERE state = 'ask' AND reason IN ('noroll', 'multi')").fetchall():
            reconsider(store, r["job_id"])
    except Exception:  # noqa: BLE001
        log.exception("Offene Fragen nicht neu bewertet")
    from .filametrics import tier

    if mode(store) == "book" and tier(store) != "free":
        res.update(await send(store, client))
    return res


# ---- Vergleich mit der Waage --------------------------------------------------

def compare(store: Store) -> list[dict[str, Any]]:
    """Je Wiegen in Filametrics: was printlog seit dem Wiegen davor für diese Rolle notiert hat und was die Waage sagt.
    Zählt nur, wenn auch das Wiegen davor schon im Protokoll-Zeitraum lag (sonst fehlen Drucke)."""
    from . import filametrics as fm

    ensure(store)
    start = since(store)
    rows = [dict(r) for r in store._conn.execute(
        "SELECT b.roll_id, b.grams, b.state, b.done_ts, b.roll, j.end_ts FROM fm_book b JOIN jobs j ON j.id = b.job_id "
        "WHERE b.roll_id IS NOT NULL AND b.state IN ('log', 'booked', 'pending', 'sending')")]
    by_roll: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_roll.setdefault(r["roll_id"], []).append(r)
    cache = {r["id"]: r for r in fm.rolls(store)}
    out = []
    for rid, items in by_roll.items():
        roll = cache.get(rid)
        if not roll:
            continue
        own = [x["done_ts"] for x in items if x["state"] == "booked" and x["done_ts"]]
        weighs = sorted((h for h in roll.get("hist") or [] if not any(abs(h[0] - o) <= OWN_WINDOW_S for o in own)),
                        key=lambda h: h[0])
        prev = None
        for h in weighs:
            ts, ch = h[0], h[1]
            if prev is not None and prev >= start and ch is not None and ch < 0:
                pl = [x for x in items if x["end_ts"] and prev < x["end_ts"] <= ts]
                if pl:
                    g = sum(x["grams"] for x in pl)
                    out.append({"roll_id": rid, "label": _label(roll), "color": roll.get("color") or "", "from": prev, "to": ts,
                                "n": len(pl), "printlog": g, "scale": -ch, "diff": g - (-ch)})
            prev = ts
    return sorted(out, key=lambda x: -x["to"])


# ---- Anzeige ------------------------------------------------------------------

CSS = """
.fbk{width:100%;border-collapse:collapse;font-size:14px}.fbk th,.fbk td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.fbk td.n,.fbk th.n{text-align:right;white-space:nowrap}.fbk small{color:var(--muted)}
.fbsw{display:inline-block;width:12px;height:12px;border-radius:50%;border:1px solid var(--line);vertical-align:-1px;margin-right:6px}
.fbst{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12px;font-weight:600;white-space:nowrap;border:1px solid var(--line)}
.fbst.booked{background:color-mix(in srgb,#2e9d57 16%,var(--card));border-color:#2e9d57}
.fbst.ask,.fbst.unsure{background:color-mix(in srgb,#d08a00 16%,var(--card));border-color:#d08a00}
.fbst.error{background:color-mix(in srgb,#c0392b 14%,var(--card));border-color:#c0392b}
.fbmode{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center;margin:4px 0 14px}
.fmlink{text-decoration:none;font-weight:600;margin-left:2px}.fbopt{display:inline-flex;align-items:center;gap:2px}
.fbq form{display:inline}.fbq .ig{display:inline-flex}.fbjl{margin:8px 0 0;font-size:14px}
@media (max-width:700px){.fbk thead{display:none}.fbk tr{display:block;border-bottom:1px solid var(--line);padding:6px 0}
.fbk td{display:inline-block;border:0;padding:2px 6px}}
"""


def _sw(col: Any) -> str:
    from .buy import _rgb

    c = "#" + str(col or "").lstrip("#")[:6] if _rgb(col) else "transparent"
    return f'<i class="fbsw" style="background:{e(c)}"></i>'


def state_pill(row: dict[str, Any]) -> str:
    st = row["state"]
    label = t(STATES.get(st, st))
    if st == "booked":
        label = t("Abgebucht {when}", when=fmt_ts(row.get("done_ts")))
    elif st == "ask" and row.get("mode") == "log":
        label = t("Würde nachfragen")
    return f'<span class="fbst {e(st)}">{e(label)}</span>'


def reason_text(row: dict[str, Any]) -> str:
    r = row.get("reason") or ""
    if not r:
        return ""
    txt = t(REASONS.get(r, r))
    if r == "already" and row.get("error"):
        txt += " · " + t("{g} seit Druckstart", g=fmt_num(float(row["error"]), 1, "g"))
    if r == "low" and row.get("before_g") is not None:
        txt += " · " + t("noch {g}", g=fmt_num(row["before_g"], 0, "g"))
    return txt


FRESH_S = 3 * 86400  # so lange gilt ein Druck als frisch genug, um bei Unklarheit nachzufragen statt still zu überspringen
ASK_MORE = 25  # so viele weitere passende Rollen höchstens in der Liste (der Rest über die Suche)


def ask_options(store: Store, job: dict[str, Any], m: dict[str, Any], row: dict[str, Any]
                ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(Rollen, die beim Druck im Drucker lagen, weitere passende Rollen) für die Auswahlliste einer Frage."""
    from . import buy
    from . import filametrics as fm

    cache = fm.rolls(store)
    if not m:
        return [], []
    known = buy.all_rolls(store)
    pool = [{**known.get(r["id"], {}), **r, "gone": False} for r in cache]  # Lagerort-Verlauf aus dem Gedächtnis dazu
    printer = job.get("printer") or ""
    inp: list[dict[str, Any]] = []
    # laut Filametrics im Drucker: zum Druckzeitpunkt (Verlauf) und heute; im Zweifel ist beides richtig
    for ts in (buy.job_ts(job), None):
        for r in buy.loaded_rolls(store, printer, m, pool, ts):
            if r.get("id") not in {x["id"] for x in inp} and not r.get("gone"):
                inp.append(r)
    if row.get("roll_id") and not any(c["id"] == row["roll_id"] for c in inp):
        cur = next((r for r in cache if r["id"] == row["roll_id"]), None)
        if cur:
            inp.insert(0, cur)
    have = {x["id"] for x in inp}
    rest = [r for r in _pool(store, printer, m, pool) if r["id"] not in have]
    return inp, rest[:ASK_MORE]


def _opt(r: dict[str, Any], grams: float) -> str:
    g = r.get("g")
    txt = _label(r) + " · " + (fmt_num(g, 0, "g") if g is not None else "?")
    if g is not None and grams and g < grams:  # nicht genug drauf: wird auf 0 gesetzt, nur der Rest wird gebucht
        txt += " · " + t("Rolle ist leer: nur {g} buchen, auf 0 setzen", g=fmt_num(g, 0, "g"))
    from . import filametrics as fm

    return f'<option value="{e(r["id"])}" data-u="{e(fm.roll_url(r["id"]) or "")}">{e(txt)}</option>'


FB_JS = ("document.addEventListener('change',function(ev){var s=ev.target;if(!s.matches||!s.matches('select.fbsel'))return;"
         "var o=s.options[s.selectedIndex],a=s.parentNode.querySelector('a.fmlink');if(a){a.href=o.dataset.u||'#';a.hidden=!o.dataset.u}});")


def ask_form(store: Store, row: dict[str, Any], back: str) -> str:
    """Rolle wählen + Gramm, oder „Nicht abbuchen“. Auswahlliste: oben die Rollen, die beim Druck im Drucker lagen,
    darunter weitere passende; alles andere über „Andere Rolle…“ (Suche)."""
    from .costing import parse_materials
    from . import buy

    job = store.get(row["job_id"]) or {}
    mats = parse_materials(job.get("materials"))
    m = mats[row["idx"]] if 0 <= row["idx"] < len(mats) else {}
    inp, rest = ask_options(store, job, m, row)
    act = f"api/fmbook/{row['id']}"
    g = f'{row["grams"]:g}' if row.get("grams") else ""
    grams = float(row.get("grams") or 0)
    sel = ""
    first = (inp or rest or [None])[0]
    if inp or rest:
        sel = '<select name="sel" class="fbsel" style="max-width:100%">'
        if inp:
            sel += f'<optgroup label="{e(t("Im Drucker"))}">' + "".join(_opt(r, grams) for r in inp) + "</optgroup>"
        if rest:
            sel += f'<optgroup label="{e(t("Weitere passende Rollen"))}">' + "".join(_opt(r, grams) for r in rest) + "</optgroup>"
        sel += "</select>"
        link = roll_link(first["id"], t("In Filametrics öffnen") + " ↗") if first else ""
        sel = (f'<span class="fbpick">{sel}{link}</span> <button class="btn sm pri">{e(t("Abbuchen"))}</button>')
    else:
        sel = f'<span class="muted">{e(t("Keine passende Rolle in Filametrics."))}</span>'
    return (f'<form method="post" action="{act}" class="fbq"><input type="hidden" name="back" value="{e(back)}">'
            f'<div class="frow" style="margin:6px 0"><span class="ig"><input class="num" name="g" inputmode="decimal" value="{e(g)}" style="width:80px"><i>g</i></span></div>'
            f'<div class="mhopts">{sel}<button class="btn sm" name="none" value="1">{e(t("Nicht abbuchen"))}</button></div>'
            f'{buy.picker_html()}<script>{FB_JS}</script></form>')


def card(store: Store, row: dict[str, Any], back: str) -> str:
    """Glocke: „Filametrics: Was abbuchen?“."""
    m_name = ""
    from .costing import parse_materials

    job = store.get(row["job_id"]) or {}
    mats = parse_materials(job.get("materials"))
    if 0 <= row["idx"] < len(mats):
        mm = mats[row["idx"]]
        m_name = f'{_sw(mm.get("color"))}<b>{e(mm.get("name") or mm.get("type") or "?")}</b> '
    return (f'<div class="mhint ord" id="fb{row["id"]}"><div class="mhq"><div class="mhh"><b>⚖ {e(t("Filametrics: Was soll abgebucht werden?"))}</b></div>'
            f'<p class="muted" style="margin:4px 0 6px"><a href="job?id={row["job_id"]}">{e(job.get("task_name") or "–")}</a> · {m_name}'
            f'{e(reason_text(row))}</p>{ask_form(store, row, back)}</div></div>')


def cards(store: Store, back: str = "hints") -> str:
    if mode(store) != "book":
        return ""
    return "".join(card(store, r, back) for r in open_asks(store))


def job_box(store: Store, job: dict[str, Any]) -> str:
    """Druckseite → Material: was printlog an Filametrics gemeldet hat (oder im Probelauf melden würde)."""
    rows = entries(store, job["id"])
    if not rows:
        return ""
    lines = ""
    for r in rows:
        ri = r["rollinfo"]
        roll = f'{_sw(ri.get("color"))}{e(ri.get("label") or "")}{roll_link(r.get("roll_id"))}' if ri else f'<span class="muted">{e(t("Rolle offen"))}</span>'
        extra = ""
        if r["state"] == "ask" and r["mode"] == "book":
            extra = ask_form(store, r, f"job?id={job['id']}")
        why = reason_text(r)
        lines += (f'<div class="fbjl">⚖ <b>{e(fmt_num(r["grams"], 1, "g"))}</b> · {roll} {state_pill(r)}'
                  + (f' <small class="muted">{e(why)}</small>' if why else "") + f'{extra}</div>')
    return f'<style>{CSS}</style><div class="fbjob">{lines}</div>'


def page_tab(store: Store) -> str:
    """Inhalt von Filament → ⚖ Abbuchen: Modus, offene Fragen, Vergleich mit der Waage, Protokoll."""
    m = mode(store)
    rows = entries(store)
    cmp_rows = compare(store)
    intro = {
        "off": t("Abbuchen ist aus. Unter Einstellungen → Filametrics einschalten, am besten erst als Probelauf."),
        "log": t("Probelauf: printlog bucht nichts ab, sondern schreibt nach jedem Druck auf, was es abbuchen würde. Wiege Rollen wie gewohnt in Filametrics – hier siehst du dann, wie genau printlog war."),
        "book": t("printlog bucht nach jedem Druck den Verbrauch in Filametrics ab, jeden Druck höchstens einmal. Unklare Fälle fragt die Glocke."),
    }[m]
    since_ts = since(store)
    head = (f'<div class="fbmode"><span>⚖ <b>{e(t(MODES[m]))}</b>'
            + (f' <span class="muted">· {e(t("seit {when}", when=fmt_ts(since_ts)))}</span>' if since_ts and m != "off" else "")
            + f'</span><a href="settings#filametrics" class="muted">{e(t("Einstellungen"))}</a></div><p class="muted">{e(intro)}</p>')
    asks = cards(store, "filament?tab=book")
    cmp_html = ""
    if cmp_rows:
        tot_p = sum(x["printlog"] for x in cmp_rows)
        tot_s = sum(x["scale"] for x in cmp_rows)
        pct = (tot_p - tot_s) / tot_s * 100 if tot_s else 0
        trs = "".join(
            f'<tr><td>{_sw(x["color"])}{e(x["label"])}{roll_link(x["roll_id"])}<br><small>{e(fmt_ts(x["from"]))} – {e(fmt_ts(x["to"]))}</small></td>'
            f'<td class="n">{x["n"]}</td><td class="n">{e(fmt_num(x["printlog"], 1, "g"))}</td><td class="n">{e(fmt_num(x["scale"], 1, "g"))}</td>'
            f'<td class="n"><b>{e(("+" if x["diff"] > 0 else "") + fmt_num(x["diff"], 1, "g"))}</b>'
            + (f'<br><small>{e(("+" if x["diff"] > 0 else "") + fmt_num(x["diff"] / x["scale"] * 100, 0, "%"))}</small>' if x["scale"] else "")
            + '</td></tr>' for x in cmp_rows)
        cmp_html = (f'<h2>{e(t("Vergleich mit der Waage"))}</h2><div class="card"><p style="margin:0 0 8px">'
                    f'{e(t("Insgesamt printlog {p}, Waage {s}", p=fmt_num(tot_p, 0, "g"), s=fmt_num(tot_s, 0, "g")))} · '
                    f'<b>{e(("+" if pct > 0 else "") + fmt_num(pct, 1, "%"))}</b></p>'
                    f'<table class="fbk"><thead><tr><th>{e(t("Rolle · zwischen zwei Wiegungen"))}</th><th class="n">{e(t("Drucke"))}</th>'
                    f'<th class="n">printlog</th><th class="n">{e(t("Waage"))}</th><th class="n">{e(t("Abweichung"))}</th></tr></thead><tbody>{trs}</tbody></table>'
                    f'<p class="muted" style="font-size:13px;margin:8px 0 0">{e(t("Zählt, sobald eine Rolle zweimal gewogen wurde, seit das Protokoll läuft. Plus = printlog hat mehr gezählt, als die Waage zeigt."))}</p></div>')
    elif m == "log":
        cmp_html = (f'<h2>{e(t("Vergleich mit der Waage"))}</h2><p class="muted">'
                    f'{e(t("Noch kein Vergleich. Wiege eine benutzte Rolle einmal jetzt und nach ein paar Drucken noch einmal in Filametrics – dann steht hier, wie nah printlog an der Waage liegt."))}</p>')
    trs = ""
    for r in rows:
        ri = r["rollinfo"]
        why = reason_text(r)
        trs += (f'<tr><td><a href="job?id={r["job_id"]}">{e(r.get("task_name") or "–")}</a><br><small>{e(fmt_ts(r.get("end_ts")))}</small></td>'
                f'<td>{_sw(ri.get("color")) + e(ri.get("label") or "") + roll_link(r.get("roll_id")) if ri else "<small>" + e(t("Rolle offen")) + "</small>"}</td>'
                f'<td class="n">{e(fmt_num(r["grams"], 1, "g"))}</td>'
                f'<td>{state_pill(r)}' + (f'<br><small>{e(why)}</small>' if why else "")
                + (f'<br><small>{e(r["error"])}</small>' if r["state"] in ("error", "unsure") and r.get("error") else "")
                + _retry_btn(r) + '</td></tr>')
    log_html = (f'<h2>{e(t("Protokoll"))}</h2><table class="fbk"><thead><tr><th>{e(t("Druck"))}</th><th>{e(t("Rolle"))}</th>'
                f'<th class="n">{e(t("Menge"))}</th><th>{e(t("Stand"))}</th></tr></thead><tbody>{trs}</tbody></table>') if rows else (
        f'<p class="muted">{e(t("Noch keine Einträge. Der erste kommt nach dem nächsten Druckende und Abgleich."))}</p>' if m != "off" else "")
    return f'<style>{CSS}</style>{head}<div class="mhl">{asks}</div>{cmp_html}{log_html}'


def _retry_btn(r: dict[str, Any]) -> str:
    if r["mode"] != "book" or r["state"] not in ("error", "unsure"):
        return ""
    conf = (f' onclick="return confirm({e(json.dumps(t("Erst in Filametrics nachsehen, ob schon abgebucht wurde. Trotzdem noch einmal abbuchen?")))})"'
            if r["state"] == "unsure" else "")
    return (f'<form method="post" action="api/fmbook/{r["id"]}/retry" style="margin-top:4px"><input type="hidden" name="back" value="filament?tab=book">'
            f'<button class="btn sm"{conf}>↻ {e(t("Nochmal"))}</button> </form>'
            f'<form method="post" action="api/fmbook/{r["id"]}" style="margin-top:4px"><input type="hidden" name="back" value="filament?tab=book">'
            f'<button class="btn sm" name="roll" value="none">{e(t("Nicht abbuchen"))}</button></form>')


def settings_rows(store: Store, tier_name: str) -> str:
    """Abschnitt „Zurückschreiben“ in Einstellungen → Filametrics."""
    m = mode(store)
    opts = "".join(f'<option value="{k}"{" selected" if k == m else ""}>{e(t(v))}</option>' for k, v in MODES.items())
    note = t("Probelauf zuerst: printlog notiert nur, was es abbuchen würde, und vergleicht das mit deinen Wiegungen. "
             "Wirklich abbuchen erst, wenn das passt. Jeder Druck wird höchstens einmal gebucht; bei 0 g, geschätzten Gramm "
             "oder unklarer Rolle fragt die Glocke. Gilt nur für Drucke, die nach dem Umschalten fertig werden.")
    if tier_name == "free":
        note = t("Wirklich abbuchen braucht Filametrics Pro. Der Probelauf geht auch mit Free.") + " " + note
    n = sum(1 for _ in entries(store, limit=1))
    link = f' <a href="filament?tab=book">{e(t("Protokoll ansehen"))} →</a>' if n or m != "off" else ""
    return (f'<div class="frow"><label class="flbl" for="s_fmwrite">{e(t("Verbrauch abbuchen"))}</label>'
            f'<span class="fctl"><select id="s_fmwrite" name="fm_write">{opts}</select>{link}</span>'
            f'<small class="fhint muted">{e(note)}</small></div>')
