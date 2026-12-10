"""Druck ohne Plattennummer (z. B. P1S mit reinem .gcode): Platte wird am Namen erkannt, nicht das erste offene Feld."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from app import orders as od
from app import plates as pl
from app.db import Store


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _job(store: Store, name: str, file: str | None, plate: int | None, state: str = "done") -> int:
    now = time.time()
    return store.insert(printer="p1s", task_name=name, gcode_file=file, gcode_plate=plate, state=state, status="x",
                        start_ts=now - 3600, end_ts=now if state == "done" else None, cost_total=2.0, cost_work=0.0,
                        filament_g=130.0, created_at=now)


def _order(store: Store) -> tuple[int, int]:
    oid = od.create_order(store, None, "Deer", None, None, None)
    it = od.add_item(store, oid, None, "Deer", 1, n_plates=4)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Legs", "est_min": 60, "est_cost": 2.0},
                                  {"plate": 2, "name": "Hind legs - extension", "est_min": 30, "est_cost": 1.0},
                                  {"plate": 3, "name": "Rear body", "est_min": 30, "est_cost": 1.0},
                                  {"plate": 4, "name": "Antler tips", "est_min": 30, "est_cost": 1.0}])
    od.set_item(store, it, by_plate=1)
    return oid, it


def test_druck_ohne_plattennummer_zaehlt_seine_platte() -> None:
    store = _store()
    oid, it = _order(store)
    tips = _job(store, "Christmas_deere_P1S_Antler tips", "123-Christmas_deere_P1S_Antler tips.gcode", None)
    assert od.link(store, tips, it)
    cells = od.order(store, oid)["items"][0]["pl"]["grid"]["cells"]
    assert cells[(1, 4)]["state"] == "done" and cells[(1, 2)]["state"] == "open"


def test_legs_vor_hind_legs_und_volle_platte_nicht_woanders() -> None:
    store = _store()
    oid, it = _order(store)
    a = _job(store, "Christmas_deere_P1S_Legs", None, None)
    b = _job(store, "Christmas_deere_P1S_Legs", None, None)
    od.link(store, a, it)
    od.link(store, b, it)
    i = od.order(store, oid)["items"][0]
    cells = i["pl"]["grid"]["cells"]
    assert cells[(1, 1)]["state"] == "done"
    assert all(cells[(1, p)]["state"] == "open" for p in (2, 3, 4))
    assert i["pl"]["grid"]["extra"][1] == 1


def test_ohne_erkennbaren_namen_erstes_offenes_feld() -> None:
    store = _store()
    oid, it = _order(store)
    j = _job(store, "Irgendwas", None, None)
    od.link(store, j, it)
    assert od.order(store, oid)["items"][0]["pl"]["grid"]["cells"][(1, 1)]["state"] == "done"
