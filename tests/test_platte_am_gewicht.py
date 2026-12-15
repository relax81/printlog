"""Plattennummer vom Drucker passt nicht zum Auftrag (Bambu Studio sortiert nach Druckerwechsel um): Gewicht entscheidet."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from app import orders as od
from app import parts
from app import plates as pl
from app.db import Store

# Platten wie aus einer Kalkulation (Slicer-Datei): Nummer = Reihenfolge, Gramm geschätzt
PLATES = [(1, "Body", 138.0), (2, "Mechanik", 134.0), (3, "Sieve", 9.0), (4, "Buttons", 26.0),
          (5, "Lens", 22.0), (6, "95mm", 18.0), (7, "Flash", 16.0)]


def _setup() -> tuple[Store, int, int]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_setting("orders_since", str(time.time() - 7200))
    parts.since(store)
    store.set_setting("parts_since", str(time.time() - 7200))
    oid = od.create_order(store, None, "Kamera", None, None, None)
    it = od.add_item(store, oid, None, "Kamera", 1, n_plates=len(PLATES))
    pl.save_estimates(store, it, [{"plate": n, "name": name, "est_min": 60, "est_g": g, "est_cost": 1.0} for n, name, g in PLATES])
    od.set_item(store, it, by_plate=1)
    return store, oid, it


def _job(store: Store, plate: int, grams: float | None, state: str = "running") -> int:
    now = time.time()
    return store.insert(printer="a1m", task_name=f"Kamera_plate_{plate}", gcode_plate=plate, state=state, status="x",
                        start_ts=now - 1800, end_ts=now if state == "done" else None, weight_g=grams,
                        filament_g=grams if state == "done" else None, created_at=now)


def _cells(store: Store, oid: int) -> dict:
    return od.order(store, oid)["items"][0]["pl"]["grid"]["cells"]


def test_laufender_druck_landet_auf_platte_mit_passendem_gewicht() -> None:
    store, oid, it = _setup()
    j = _job(store, 3, 25.2)  # Drucker sagt Platte 3 (Sieve, 9 g), Gewicht passt zu Platte 4 (26 g)
    assert od.link(store, j, it, state="auto")
    hints = parts.pending(store)
    job = store.get(j)
    assert parts.load(job["parts"]) == [4] and job["parts_ask"] == parts.AUTO_WEIGHT
    assert hints and "Platte 4" in hints[0]
    cells = _cells(store, oid)
    assert cells[(1, 4)]["state"] == "running" and cells[(1, 3)]["state"] == "open"
    assert parts.question_count(store) == 0
    html = od.page_order(store, od.order(store, oid))
    assert "▦ Buttons ⚖ ▾" in html and "Laut Drucker Platte 3, am Gewicht erkannt" in html


def test_passendes_gewicht_bleibt_auf_gemeldeter_platte() -> None:
    store, oid, it = _setup()
    j = _job(store, 4, 25.2)
    od.link(store, j, it, state="auto")
    parts.pending(store)
    job = store.get(j)
    assert job["parts"] is None and job["parts_ask"] == 0
    assert _cells(store, oid)[(1, 4)]["state"] == "running"


def test_unklar_fragt_nach() -> None:
    store, oid, it = _setup()
    j = _job(store, 3, 136.0)  # passt zu Platte 1 und 2 gleich gut → nachfragen statt raten
    od.link(store, j, it, state="auto")
    hints = parts.pending(store)
    job = store.get(j)
    assert job["parts"] is None and job["parts_ask"] == 1 and hints
    assert parts.question_count(store) == 1
    card = parts.card(store, parts.questions(store)[0])
    assert "Sieve" in card and "9 g" in card


def test_ohne_gewicht_wartet_bis_druckende() -> None:
    store, oid, it = _setup()
    j = _job(store, 3, None)
    od.link(store, j, it, state="auto")
    parts.pending(store)
    assert store.get(j)["parts_ask"] is None  # noch nicht geprüft
    store.update(j, state="done", end_ts=time.time(), filament_g=25.0)
    parts.pending(store)
    assert parts.load(store.get(j)["parts"]) == [4]


def test_automatik_ordnet_zu_wenn_gemeldete_platte_schon_fertig() -> None:
    store, oid, it = _setup()
    done = _job(store, 3, 9.0, state="done")
    od.link(store, done, it)
    j = _job(store, 3, 25.2)  # Platte 3 schon gedruckt, Gewicht passt zu Platte 4
    assert pl.needs_job(store, od.order(store, oid)["items"][0], store.get(j))


def test_weight_fit_regeln() -> None:
    g = {n: (x, True) for n, _name, x in PLATES}
    assert pl.weight_fit(g, 25.2, 3) == ("move", 4)
    assert pl.weight_fit(g, 10.0, 3) == ("ok", 3)
    assert pl.weight_fit(g, 136.0, 3) == ("ask", None)
    assert pl.weight_fit(g, 60.0, 3) == ("ask", None)
    assert pl.weight_fit(g, None, 3) == ("unknown", None)
    assert pl.weight_fit({1: (30.0, False)}, 40.0, 1) == ("ok", 1)  # frühere Drucke: weiter Bereich
