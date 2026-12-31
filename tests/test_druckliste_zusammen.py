"""Auftragsseite: Drucke stehen unter ihrer Platte statt in einer zweiten Liste darüber."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from app import orders as od
from app import plates as pl
from app.db import Store


def _setup() -> tuple[Store, int, int]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    oid = od.create_order(store, None, "Deer", None, None, None)
    it = od.add_item(store, oid, None, "Deer", 1, n_plates=2)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Legs", "parts": "Left leg, Right leg", "est_min": 60},
                                  {"plate": 2, "name": "Head", "est_min": 30}])
    od.set_item(store, it, by_plate=1)
    return store, oid, it


def _job(store: Store, name: str, plate: int | None, state: str = "running") -> int:
    now = time.time()
    return store.insert(printer="p1s", task_name=name, gcode_file=None, gcode_plate=plate, state=state, status="x",
                        start_ts=now - 60, end_ts=now if state == "done" else None, cost_total=1.0, cost_work=0.0,
                        filament_g=10.0, created_at=now)


def test_druck_steht_unter_der_platte() -> None:
    store, oid, it = _setup()
    j = _job(store, "UniqueRunJob", 1)
    od.link(store, j, it)
    h = od.page_order(store, od.order(store, oid))
    assert h.count("UniqueRunJob") == 1  # nur einmal, in der Platten-Tabelle
    assert 'class="pjr"' in h or 'class="pjr' in h
    assert h.index("UniqueRunJob") > h.index('class="pm"')


def test_druck_ohne_feld_bleibt_in_der_liste_darueber() -> None:
    store, oid, it = _setup()
    for k in range(3):  # beide Platten voll, der dritte Druck passt nirgends hin
        od.link(store, _job(store, f"Done{k}", 1 + k % 2, "done"), it)
    h = od.page_order(store, od.order(store, oid))
    for k in range(3):
        assert f"Done{k}" in h


def test_teile_beim_zuordnen() -> None:
    store, oid, it = _setup()
    o = od.order(store, oid)
    sel = od.target_select(store, o["items"], {"id": 0, "model_id": None})
    assert "Teile: Left leg, Right leg" in sel
