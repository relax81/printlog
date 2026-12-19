"""Auftragsseite: Platte öfter drucken als Sätze (Ersatzteile zum Beipacken) per ＋/− an der Platte."""
from __future__ import annotations

import tempfile
from pathlib import Path

from app import orders as od
from app import plates as pl
from app.db import Store


def _setup() -> tuple[Store, int, int]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    oid = od.create_order(store, None, "Latte", None, None, None)
    it = od.add_item(store, oid, None, "Latte", 1, n_plates=2)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Body", "est_min": 60, "est_cost": 2.0},
                                  {"plate": 2, "name": "Sieve", "est_min": 30, "est_cost": 0.5}])
    od.set_item(store, it, by_plate=1)
    return store, oid, it


def _item(store: Store, oid: int) -> dict:
    return od.order(store, oid)["items"][0]


def test_extra_hoch_und_runter() -> None:
    store, oid, _ = _setup()
    h = od._plate_box(store, od.order(store, oid), _item(store, oid), f"order?id={oid}")
    assert 'name="xtra" value="p2+"' in h and 'value="p2-"' not in h
    assert pl.set_extra(store, _item(store, oid), 2, 1) == 1
    assert pl.set_extra(store, _item(store, oid), 2, 1) == 2
    it = _item(store, oid)
    sieve = next(p for p in pl.plates_of(store, it) if p["plate"] == 2)
    assert sieve["extra"] == 2 and sieve["name"] == "Sieve" and sieve["est"] is not None
    sm = pl.summary(store, it)
    assert sm["n_print"] == 4 and sm["n_open"] == 4
    h = od._plate_box(store, od.order(store, oid), it, f"order?id={oid}")
    assert 'value="p2-"' in h and "+2 extra" in h
    assert pl.set_extra(store, it, 2, -1) == 1
    assert pl.set_extra(store, it, 2, -1) == 0
    assert pl.set_extra(store, it, 2, -1) == 0  # ein Satz: nicht weniger als einmal


def test_extra_bei_modell_nur_fuer_diese_position() -> None:
    from app import models as mdl
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    mid = mdl.create_model(store, "Latte")
    oid = od.create_order(store, None, "A", None, None, None)
    a = od.add_item(store, oid, mid, None, 1, n_plates=2)
    oid2 = od.create_order(store, None, "B", None, None, None)
    b = od.add_item(store, oid2, mid, None, 1, n_plates=2)
    pl.set_extra(store, _item(store, oid), 2, 1)
    assert next(p for p in pl.plates_of(store, _item(store, oid)) if p["plate"] == 2)["extra"] == 1
    assert all(p["extra"] == 0 for p in pl.plates_of(store, _item(store, oid2)))
    assert a != b


def test_extra_spalte_zeigt_offen() -> None:
    store, oid, _ = _setup()
    h = od._plate_box(store, od.order(store, oid), _item(store, oid), f"order?id={oid}")
    assert "<th class=\"c\">Extra</th>" not in h
    pl.set_extra(store, _item(store, oid), 2, 1)
    h = od._plate_box(store, od.order(store, oid), _item(store, oid), f"order?id={oid}")
    assert '<th class="c">Extra</th>' in h and "○ 1 von 1 offen" in h
    assert h.count("<td class=\"c\"></td>") == 1  # Platte 1 ohne Extra: leere Zelle
