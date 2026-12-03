"""Ø Leistung nach Drucker und Material/Druckplatte, Platte und Betttemperatur aus dem Blueprint.

Aufruf: python -m pytest tests
"""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import beds  # noqa: E402
from app.db import Store  # noqa: E402
from app.logic import Processor  # noqa: E402
from app.stats import page_stats, power_data  # noqa: E402

T0 = 1_800_000_000.0


async def _no_image(job_id: int, entity: str) -> None:
    return None


def _store():
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _print(proc, printer, t0, hours, kwh, bed_type=None, bed_temp=None, stop_temp="0", status="finish"):
    start = {"phase": "start", "printer": printer, "energy_kwh": 10.0, "task_name": "X",
             "materials": json.dumps([{"slot": "AMS 1 Tray 1", "type": "PLA", "grams": 20},
                                      {"slot": "AMS 1 Tray 2", "type": "PETG", "grams": 5}])}
    if bed_type is not None:
        start.update(bed_type=bed_type, bed_temp=bed_temp)
    asyncio.run(proc.handle(start, t0))
    asyncio.run(proc.handle({"phase": "stop", "printer": printer, "status": status, "energy_kwh": 10.0 + kwh,
                             "progress": 100, "bed_type": "unknown", "bed_temp": stop_temp}, t0 + hours * 3600))
    asyncio.run(proc.handle({"phase": "final", "printer": printer, "energy_kwh": 10.0 + kwh, "price": 0.3},
                            t0 + hours * 3600 + 60))


def test_platte_wird_gespeichert_und_beim_ende_nicht_ueberschrieben() -> None:
    store = _store()
    proc = Processor(store, _no_image)
    _print(proc, "h2s", T0, 2, 0.3, "textured_plate", "65")
    job = dict(store._conn.execute("SELECT * FROM jobs").fetchone())
    assert job["bed_type"] == "textured_plate"
    assert job["bed_temp"] == 65
    assert beds.fact(job) == "Textured PEI · 65 °C"


def test_ohne_blueprint_update_bleibt_platte_leer() -> None:
    store = _store()
    proc = Processor(store, _no_image)
    _print(proc, "h2s", T0, 2, 0.3)
    job = dict(store._conn.execute("SELECT * FROM jobs").fetchone())
    assert job["bed_type"] is None and job["bed_temp"] is None
    assert beds.fact(job) is None


def test_durchschnitt_nach_material_und_platte() -> None:
    store = _store()
    proc = Processor(store, _no_image)
    _print(proc, "h2s", T0, 2, 0.3, "textured_plate", "55")          # 150 W
    _print(proc, "h2s", T0 + 10 * 3600, 2, 0.2, "cool_plate", "35")  # 100 W
    _print(proc, "h2s", T0 + 20 * 3600, 2, 0.9, "cool_plate", "35", status="failed")  # Fehldruck zählt nicht
    _print(proc, "h2s", T0 + 30 * 3600, 0.1, 0.5)                    # unter 10 min zählt nicht
    mat = {(d["printer"], d["col"]): d for d in power_data(store, "material")}
    assert set(mat) == {("h2s", ""), ("h2s", "PLA")}                 # Hauptmaterial nach Gramm
    assert round(mat[("h2s", "PLA")]["kwh"] / mat[("h2s", "PLA")]["h"] * 1000) == 125
    plate = {(d["printer"], d["col"]): d for d in power_data(store, "plate")}
    assert round(plate[("h2s", "textured_plate")]["kwh"] / plate[("h2s", "textured_plate")]["h"] * 1000) == 150
    assert round(plate[("h2s", "cool_plate")]["kwh"] / plate[("h2s", "cool_plate")]["h"] * 1000) == 100
    html = page_stats(store, "month", "plate")
    assert "Textured PEI" in html and "150 W" in html and "100 W" in html


def test_parse_ignoriert_leere_werte() -> None:
    assert beds.parse({"bed_type": "unavailable", "bed_temp": "0"}) == {}
    assert beds.parse({"bed_type": "eng_plate", "bed_temp": "100.0"}) == {"bed_type": "eng_plate", "bed_temp": 100}
