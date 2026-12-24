"""Altes Gewicht vom Vordruck verwerfen.

Beim Start eines Drucks hält ``print_weight`` in Home Assistant manchmal noch den Wert des Vordrucks, bis der Drucker
das neue Gewicht meldet. Bei sehr kurzen Drucken bleibt der Altwert dann stehen (Beispiel: 460 g in 5 Minuten). Kein
Drucker schafft so viel Durchsatz; solche Gramm werden verworfen, damit Kosten, Verbrauch und das Abbuchen bei
Filametrics nicht verfälscht werden. Von Hand eingetragene Gramm (``manual``) bleiben immer."""
from __future__ import annotations

import json
import logging
from typing import Any

from .costing import compute, parse_materials
from .db import Store
from .i18n import N_

log = logging.getLogger("printlog.stale")

MAX_G_PER_H = 400.0  # mehr schafft kein Drucker (Bambu: etwa 40–80 g/h)
MIN_G = 20.0  # kleine Mengen sind nie auffällig


def implausible(job: dict[str, Any]) -> bool:
    start, end = job.get("start_ts"), job.get("end_ts")
    if not start or not end or end <= start:
        return False
    mats = parse_materials(job.get("materials"))
    if any(m.get("manual") for m in mats):
        return False
    grams = sum(m["grams"] for m in mats) if mats else (job.get("weight_g") or 0)
    return grams > MIN_G and grams / ((end - start) / 3600) > MAX_G_PER_H


def fix_fields(job: dict[str, Any]) -> dict[str, Any]:
    mats = parse_materials(job.get("materials"))
    for m in mats:
        m["grams"] = 0.0
    notes = [n for n in (job.get("note") or "").split("; ") if n]
    note = N_("Gewicht vom Vordruck verworfen (unmöglich viel für die Druckdauer)")
    if note not in notes:
        notes.append(note)
    return {"materials": json.dumps(mats, ensure_ascii=False) if mats else job.get("materials"),
            "weight_g": None, "note": "; ".join(notes)}


def sweep(store: Store) -> int:
    """Schon gespeicherte Drucke mit Altwert korrigieren und neu rechnen."""
    from . import fmbook

    n = 0
    for r in store._conn.execute(
            "SELECT * FROM jobs WHERE kind IS NULL AND state = 'done' AND start_ts IS NOT NULL AND end_ts > start_ts "
            "AND COALESCE(filament_g, weight_g, 0) > ? AND COALESCE(filament_g, weight_g, 0) * 3600.0 / (end_ts - start_ts) > ?",
            (MIN_G, MAX_G_PER_H)).fetchall():
        job = dict(r)
        if not implausible(job):
            continue
        fields = fix_fields(job)
        fields.update(compute({**job, **fields}, store))
        store.update(job["id"], **fields)
        try:
            fmbook.rebuild(store, job["id"])  # Abgebuchtes bleibt stehen, offene Buchungen entfallen
        except Exception:  # noqa: BLE001
            log.exception("Abbuch-Protokoll für Job %s nicht neu aufgebaut", job["id"])
        log.warning("Job %s: Altgewicht verworfen", job["id"])
        n += 1
    return n
