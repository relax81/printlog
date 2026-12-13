"""Laufender Druck im Auftrag: Kosten und Preise als Schätzung aus der Slicer-Datei/Kalkulation der Platte."""

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import calc  # noqa: E402
from app import orders as od  # noqa: E402
from app import pages  # noqa: E402
from app import plates as pl  # noqa: E402
from app import printers as pcfg  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    pcfg.save(store, [{"key": "h2s", "name": "H2S"}, {"key": "a1m", "name": "A1 mini", "fixed_w": 100}])
    store.set_printer_rate("h2s", purchase_eur=1000, life_hours=5000, maint_per_1000h=100)  # 0,30 €/h
    store.set_printer_rate("a1m", purchase_eur=300, life_hours=3000, maint_per_1000h=None)  # 0,10 €/h
    store.set_material_price("PLA", "type", 20.0)
    now = time.time()
    store.insert(printer="h2s", task_name="x", state="done", status="fertig", start_ts=now - 7200, end_ts=now,
                 kwh=0.5, cost=0.15, created_at=now)  # H2S 0,25 kW, Strom 0,30 €/kWh
    return store


CALC = {"plates": [{"name": "Kopf", "minutes": 60, "fil": [{"type": "PLA", "grams": 50}]},
                   {"name": "Beine", "minutes": 120, "fil": [{"type": "PLA", "grams": 100}]}], "printer": "a1m"}


def _order(store: Store) -> tuple[int, int]:
    oid = od.create_order(store, None, "Elefant")
    iid = od.add_item(store, oid, None, "Elefant", 1)
    od.set_item(store, iid, calc=json.dumps(CALC), slicer_file="Elefant.gcode.3mf", n_plates=2)
    pl.save_estimates(store, iid, calc.plate_rows(store, CALC))
    return oid, iid


def _running(store: Store, iid: int | None, plate: int | None = 2) -> dict:
    now = time.time()
    j = store.insert(printer="h2s", task_name="Elefant", state="running", status="läuft", start_ts=now - 300,
                     gcode_file="Elefant.gcode.3mf", gcode_plate=plate, created_at=now)
    if iid:
        od.link(store, j, iid)
    return store.get(j)


def test_schaetzung_mit_echtem_drucker() -> None:
    store = _store()
    _oid, iid = _order(store)
    est = od.running_estimate(store, _running(store, iid))
    assert est and est["src"] == "slicer" and est["plates"] == ["Beine"]
    # Platte 2 auf dem H2S (nicht dem A1 mini der Kalkulation): 2 h × 0,25 kW × 0,30 € + 2 h × 0,30 € + 100 g × 0,02 €
    assert abs(est["energy"] - 0.15) < 1e-6 and abs(est["printer"] - 0.6) < 1e-6 and abs(est["filament"] - 2.0) < 1e-6
    assert abs(est["total"] - 2.75) < 1e-6 and est["grams"] == 100 and est["minutes"] == 120


def test_seite_zeigt_schaetzung() -> None:
    store = _store()
    _oid, iid = _order(store)
    job = _running(store, iid)
    html = pages.page_job(store, job, None)
    assert "≈</i>2,75 €" in html and "Schätzung aus der Slicer-Datei" in html and "kpest" in html
    assert "≈ 100,0 g" in html and "wird nach dem Druck berechnet" not in html


def test_ohne_auftrag_und_fertig_keine_schaetzung() -> None:
    store = _store()
    _oid, iid = _order(store)
    assert od.running_estimate(store, _running(store, None)) is None
    job = _running(store, iid)
    assert od.running_estimate(store, {**job, "state": "done", "cost_total": 3.0}) is None


def test_ohne_platte_mit_freitext_werten() -> None:
    store = _store()
    oid = od.create_order(store, None, "Vase")
    iid = od.add_item(store, oid, None, "Vase", 1, est_min=60, est_g=40)
    est = od.running_estimate(store, _running(store, iid, plate=None))
    assert est and abs(est["filament"] - 0.8) < 1e-6 and est["plates"] == []
