"""Fach-Kennung (``tray_uuid``) der Bambu-Spulen: der Drucker liest den Chip der Spule im AMS, Home Assistant zeigt die
Nummer am Fach. printlog merkt sich je Druck und Material, welche Spule im Fach lag, und verknüpft die Nummer still mit
der Rolle in Filametrics. Ab dann gilt bei dieser Nummer immer dieselbe Rolle, ohne Farbvergleich und ohne Frage.
Nur Nummern, die wirklich eine Spule benennen: leere Fächer und Spulen ohne Chip melden Nullen und zählen nie."""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from . import printers as pcfg
from . import spools
from .costing import parse_materials
from .db import Store

log = logging.getLogger(__name__)

LOOKBACK_S = 4 * 86400  # so weit zurück werden Drucke noch markiert
WAIT_S = 15 * 60  # so lange wartet das Abbuchen höchstens auf die Fach-Kennung eines Drucks
SCHEMA = """
CREATE TABLE IF NOT EXISTS tray_tag (job_id INTEGER NOT NULL, idx INTEGER NOT NULL, uid TEXT NOT NULL, remain REAL,
                                     PRIMARY KEY (job_id, idx));
CREATE TABLE IF NOT EXISTS tray_done (job_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS tray_link (uid TEXT PRIMARY KEY, roll_id TEXT NOT NULL, ts REAL);
"""


def _ensure(store: Store) -> None:
    store._conn.executescript(SCHEMA)


def valid_uid(u: Any) -> str:
    """Die Kennung, wenn sie eine Spule benennt (nicht leer, nicht nur Nullen), sonst ""."""
    s = str(u or "").strip().lower()
    return s if len(s) >= 8 and s.strip("0") and s not in ("unknown", "unavailable", "none") else ""


def tag(store: Store, job_id: int, idx: int) -> dict[str, Any] | None:
    """{"uid", "remain"} der Spule, die bei diesem Material im Fach lag, sonst None."""
    _ensure(store)
    r = store._conn.execute("SELECT uid, remain FROM tray_tag WHERE job_id = ? AND idx = ?", (job_id, idx)).fetchone()
    return {"uid": r["uid"], "remain": r["remain"]} if r else None


def relevant(job: dict[str, Any]) -> bool:
    """Hat der Druck Material, dessen Fach sich bestimmen lässt (AMS-Fach oder aktives Fach)?"""
    return any(spools.SLOT_RE.match(str(m.get("slot") or "")) or m.get("slot") == "aktiv"
               for m in parse_materials(job.get("materials")))


def done(store: Store, job_id: int) -> bool:
    _ensure(store)
    return bool(store._conn.execute("SELECT 1 FROM tray_done WHERE job_id = ?", (job_id,)).fetchone())


def link(store: Store, uid: str) -> str | None:
    _ensure(store)
    r = store._conn.execute("SELECT roll_id FROM tray_link WHERE uid = ?", (uid,)).fetchone()
    return r["roll_id"] if r else None


def linked_rolls(store: Store, except_uid: str = "") -> set[str]:
    """Rollen, die schon mit einer (anderen) Spulen-Kennung verknüpft sind."""
    _ensure(store)
    return {r["roll_id"] for r in store._conn.execute("SELECT roll_id FROM tray_link WHERE uid <> ?", (except_uid,))}


def set_link(store: Store, uid: str, roll_id: str, now: float | None = None) -> None:
    _ensure(store)
    with store._lock, store._conn:
        store._conn.execute("INSERT INTO tray_link (uid, roll_id, ts) VALUES (?, ?, ?) ON CONFLICT(uid) DO UPDATE SET "
                            "roll_id = excluded.roll_id, ts = excluded.ts", (uid, roll_id, now or time.time()))


def learn(store: Store, job_id: int, idx: int, roll_id: str) -> bool:
    """Nummer des Fachs dieses Materials mit der Rolle verknüpfen (nach einer Antwort oder einer eindeutigen Zuordnung)."""
    t = tag(store, job_id, idx)
    if not t or not roll_id or roll_id == "none":
        return False
    set_link(store, t["uid"], roll_id)
    return True


def pick_silently(store: Store, t: dict[str, Any], cands: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Mehrere gleich gute Rollen: erst die, die noch mit keiner anderen Spule verknüpft sind, dann die mit dem Restgewicht,
    das am besten zur gemeldeten Restmenge der Spule passt (die Reihenfolge der Liste: im Drucker, dann Farbnähe)."""
    if not cands:
        return None
    taken = linked_rolls(store, t["uid"])
    free = [r for r in cands if r["id"] not in taken] or cands
    rem = t.get("remain")
    if rem is None or len(free) == 1:
        return free[0]
    return min(free, key=lambda r: abs((r["g"] if r.get("g") is not None else 1e9) - rem))


def _entities(cfg: dict[str, Any], mats: list[dict[str, Any]], mapping_trays: list[tuple[int, int]]) -> dict[int, str]:
    """Material-Nr. → Sensor des Fachs."""
    out: dict[int, str] = {}
    for i, m in enumerate(mats):
        sm = spools.SLOT_RE.match(str(m.get("slot") or ""))
        if sm:
            base = spools.unit_base(cfg, sm.group(1))
            if base:
                out[i] = f"sensor.{base}_tray_{sm.group(2)}"
        elif len(mats) == 1 and len(mapping_trays) == 1:  # nur das aktive Fach bekannt: das einzige der Fachzuordnung
            ent, _ = spools.tray_entity(cfg, *mapping_trays[0])
            if ent:
                out[i] = ent
    return out


async def tag_jobs(store: Store, ha: Any, now: float | None = None) -> int:
    """Fertige Drucke ohne Markierung: Kennung der Spulen aus dem HA-Verlauf lesen. Gibt die Zahl markierter Drucke zurück."""
    if not ha.connected:
        return 0
    _ensure(store)
    now = now or time.time()
    cfgs = pcfg.by_key(store)
    n = 0
    rows = store._conn.execute(
        "SELECT * FROM jobs WHERE kind IS NULL AND state = 'done' AND end_ts IS NOT NULL AND start_ts IS NOT NULL AND end_ts >= ? "
        "AND end_ts <= ? AND id NOT IN (SELECT job_id FROM tray_done) ORDER BY end_ts", (now - LOOKBACK_S, now - 60)).fetchall()
    for r in rows[:20]:
        job = dict(r)
        cfg = cfgs.get(job.get("printer") or "")
        mats = parse_materials(job.get("materials"))
        found: list[tuple[int, str, float | None]] = []
        try:
            if cfg and mats:
                start = float(job.get("printer_start_ts") or job["start_ts"])
                maps: list[tuple[int, int]] = []
                task = pcfg.sensor(cfg, "task_name")
                if task and len(mats) == 1 and not spools.SLOT_RE.match(str(mats[0].get("slot") or "")):
                    hist = await ha.get_history_attrs([task], start, float(job["end_ts"]) + 60)
                    for _, _, attrs in hist.get(task, []):
                        maps = spools.mapping(attrs) or maps
                    maps = list(dict.fromkeys(maps))
                ents = _entities(cfg, mats, maps)
                if ents:
                    th = await ha.get_history_attrs(sorted(set(ents.values())), start - 600, start + 300)
                    for i, ent in ents.items():
                        info = spools.at(th.get(ent, []), start + 120) or spools.at(th.get(ent, []), start)
                        if not info:
                            continue
                        uid = valid_uid(info[1].get("tray_uuid"))
                        if uid:
                            found.append((i, uid, spools.remaining(info[1])))
        except Exception:  # noqa: BLE001 – später noch einmal
            log.exception("Fach-Kennung für Job %s nicht gelesen", job["id"])
            continue
        with store._lock, store._conn:
            for i, uid, rem in found:
                store._conn.execute("INSERT OR REPLACE INTO tray_tag (job_id, idx, uid, remain) VALUES (?, ?, ?, ?)",
                                    (job["id"], i, uid, rem))
            store._conn.execute("INSERT OR IGNORE INTO tray_done (job_id) VALUES (?)", (job["id"],))
        n += 1 if found else 0
    return n
