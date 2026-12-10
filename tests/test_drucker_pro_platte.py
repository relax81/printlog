"""Auftragsseite: Drucker pro Platte als farbige Pille, Leiste zum Hervorheben bei mehreren Druckern."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from app import orders as od
from app import plates as pl
from app import printers as pcfg
from app.db import Store


def _setup() -> tuple[Store, int, int]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    pcfg.save(store, [{"key": "h2s", "name": "Big"}, {"key": "p1s", "name": "Small"}])
    oid = od.create_order(store, None, "Deer", None, None, None)
    it = od.add_item(store, oid, None, "Deer", 1, n_plates=3)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Legs", "est_min": 60, "est_cost": 2.0, "est_printer": "h2s"},
                                  {"plate": 2, "name": "Neck", "est_min": 30, "est_cost": 1.0, "est_printer": "p1s"},
                                  {"plate": 3, "name": "Head", "est_min": 30, "est_cost": 1.0, "est_printer": "h2s"}])
    od.set_item(store, it, by_plate=1)
    return store, oid, it


def _html(store: Store, oid: int) -> str:
    o = od.order(store, oid)
    return od._plate_box(store, o, o["items"][0], f"order?id={oid}")


def test_pille_und_leiste() -> None:
    store, oid, _ = _setup()
    h = _html(store, oid)
    assert h.count('class="ppr"') == 3 and 'data-pr="h2s"' in h and 'data-pr="p1s"' in h
    assert 'class="pfil"' in h and 'data-pf="h2s"' in h and 'data-pf="p1s"' in h
    assert "var(--s1)" in h and "var(--s2)" in h  # feste Farben wie in der Statistik


def test_tatsaechlicher_drucker_geht_vor() -> None:
    store, oid, it = _setup()
    now = time.time()
    j = store.insert(printer="p1s", task_name="Deer_Legs", gcode_file=None, gcode_plate=1, state="running", status="x",
                     start_ts=now - 60, end_ts=None, cost_total=1.0, cost_work=0.0, filament_g=10.0, created_at=now)
    od.link(store, j, it)
    h = _html(store, oid)
    legs = h.split("<b>Legs</b>")[1].split("</span>")[0]
    assert "Small" in legs and "geplant: Big" in legs


def test_ein_drucker_ohne_leiste() -> None:
    store, oid, it = _setup()
    pl.save_estimates(store, it, [{"plate": 1, "name": "Legs", "est_min": 60, "est_printer": "h2s"},
                                  {"plate": 2, "name": "Neck", "est_min": 30, "est_printer": "h2s"}])
    assert 'class="pfil"' not in _html(store, oid)
