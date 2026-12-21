"""Gramm pro Filament aus den Spulen-Restmengen, wenn HA nur die Gesamtmenge kennt (H3C, AMS-Kennung 32).

Aufruf: python -m pytest tests
"""

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import printers as pcfg  # noqa: E402
from app import spools  # noqa: E402
from app.costing import compute  # noqa: E402
from app.db import Store  # noqa: E402
from app.recovery import Recovery  # noqa: E402

START = 1_000_000.0
END = START + 12 * 3600
UNIT = "druckerzimmer_h3c_ams3h"
# echter Druck (ChristmasBear): Fach → (Name, Farbe, Rest vorher, Rest nachher)
TRAYS = {
    1: ("Bambu PLA Matte", "#BB3D43FF", 940, 921),
    2: ("Bambu PLA Matte", "#FFFFFFFF", 159, 128),
    3: ("Bambu PLA Basic", "#000000FF", 594, 571),
    5: ("Bambu PLA Matte", "#CBC6B8FF", 851, 671),
    6: ("Generic PETG", "#FFFFFFFF", 362, 330),
}
MAPPING = [{"ams": 32, "tray": 4}, {"ams": 32, "tray": 1}, {"ams": 32, "tray": 0},
           {"ams": 32, "tray": 2}, {"ams": 32, "tray": 5}]


class FakeHA:
    connected = True

    def __init__(self, mapping=MAPPING, trays=TRAYS, weight_attrs=None):
        self.mapping, self.trays, self.weight_attrs = mapping, trays, weight_attrs

    async def get_history_attrs(self, entity_ids, start_ts, end_ts):
        out = {}
        for e in entity_ids:
            if e.endswith("_print_weight"):
                out[e] = [(START - 30, "282.9", self.weight_attrs)] if self.weight_attrs else []
                continue
            if e.endswith("_task_name"):
                out[e] = [(START - 30, "Bear", {"ams_mapping": self.mapping})]
                continue
            n = int(e.rsplit("_", 1)[1])
            if n not in self.trays:
                continue
            name, color, g0, g1 = self.trays[n]
            typ = "PETG" if "PETG" in name else "PLA"
            out[e] = [(START - 600, name, {"remaining_weight_g": g0, "color": color, "type": typ}),
                      (START + 3600, name, {"remaining_weight_g": (g0 + g1) // 2, "color": color, "type": typ}),
                      (END + 120, name, {"remaining_weight_g": g1, "color": color, "type": typ})]
        return out


CFG = {"key": "h3c", "prefix": "druckerzimmer_rainbow", "ams": [UNIT]}


def test_aufteilung_wie_im_slicer() -> None:
    mats = asyncio.run(spools.split(FakeHA(), CFG, START, END, 282.9))
    assert [m["slot"] for m in mats] == ["AMS 1 Tray 5", "AMS 1 Tray 2", "AMS 1 Tray 1", "AMS 1 Tray 3", "AMS 1 Tray 6"]
    grams = [m["grams"] for m in mats]
    assert abs(sum(grams) - 282.9) < 0.05
    # Slicer: 176,5 / 33,2 / 21,2 / 25,9 / 27,6 g – Restmengen springen in 10-g-Schritten, also grob
    for g, real in zip(grams, [176.5, 33.17, 21.16, 25.89, 27.55]):
        assert abs(g - real) < 6
    assert mats[2]["color"] == "#BB3D43FF" and mats[4]["type"] == "PETG" and all(m["est"] for m in mats)


def test_unbekannte_einheit_und_einzelnes_fach() -> None:
    two_units = {**CFG, "ams": ["a", "b"]}
    assert asyncio.run(spools.split(FakeHA(), two_units, START, END, 100)) is None  # Kennung 32 nicht zuzuordnen
    assert asyncio.run(spools.split(FakeHA(mapping=[{"ams": 32, "tray": 0}]), CFG, START, END, 100)) is None


def test_verteilung() -> None:
    assert spools.allocate(100, [30, 10]) == [75.0, 25.0]
    assert spools.allocate(100, [30, None]) == [30.0, 70.0]
    assert spools.allocate(20, [30, None]) == [20.0, 0.0]
    assert spools.allocate(90, [0, 0, 0]) == [30.0, 30.0, 30.0]


def test_nachtraeglich_fuer_alten_druck() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    pcfg.save(store, [CFG])
    store.set_material_price("PLA", "type", 20.0)
    store.set_material_price("PETG", "type", 30.0)
    now = time.time()
    s, e = now - 13 * 3600, now - 3600
    global START, END
    START, END = s, e
    mats = json.dumps([{"slot": "aktiv", "name": "Bambu PLA Matte", "type": "PLA", "color": "#BB3D43FF", "grams": 282.9}])
    jid = store.insert(printer="h3c", task_name="Bear", state="done", status="fertig", start_ts=s, printer_start_ts=s,
                       end_ts=e, weight_g=282.9, materials=mats, created_at=s)
    store.update(jid, **compute(store.get(jid), store))
    rec = Recovery(store, FakeHA(), None, None, None)  # type: ignore[arg-type]
    assert asyncio.run(rec.split_materials()) == 1
    job = store.get(jid)
    new = json.loads(job["materials"])
    assert len(new) == 5 and abs(job["filament_g"] - 282.9) < 0.05
    petg = next(m for m in new if m["type"] == "PETG")["grams"]
    assert abs(job["cost_filament"] - ((282.9 - petg) * 20 + petg * 30) / 1000) < 0.01
    # zweiter Lauf: nichts mehr zu tun
    assert asyncio.run(rec.split_materials()) == 0


def test_knopf_unter_bearbeiten() -> None:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from app.web import setup_routes

    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    pcfg.save(store, [CFG])
    mats = json.dumps([{"slot": "aktiv", "name": "Bambu PLA Matte", "type": "PLA", "color": "#BB3D43FF", "grams": 100,
                        "manual": True}])
    jid = store.insert(printer="h3c", task_name="Bear", state="done", status="fertig", start_ts=START,
                       end_ts=END, weight_g=100, materials=mats, created_at=START)

    async def run(ha):
        app = web.Application()
        setup_routes(app, store, tmp / "img", ha)
        async with TestClient(TestServer(app)) as client:
            page = await (await client.get(f"/job?id={jid}")).text()
            r = await client.post(f"/api/jobs/{jid}/spools", allow_redirects=False)
            after = await (await client.get(f"/job?id={jid}")).text()
            assert r.status == 303, (r.status, await r.text())
            return page, r.headers["Location"], after

    page, loc, after = asyncio.run(run(FakeHA()))
    assert f'formaction="api/jobs/{jid}/spools"' in page and "saved=1" in loc
    assert len(json.loads(store.get(jid)["materials"])) == 5 and "≈ geschätzt" in after
    _, loc, _ = asyncio.run(run(FakeHA(mapping=[])))
    assert "split=0" in loc


def test_echte_gramm_der_integration_gehen_vor() -> None:
    """Integration 3.x meldet die Gramm pro Fach selbst ("AMS 3H Tray 5"), das schlägt die Schätzung aus den Restmengen."""
    ha = FakeHA(weight_attrs={"unit_of_measurement": "g", "AMS 3H Tray 5": 310.87, "AMS 3H Tray 6": 23.5})
    mats = asyncio.run(spools.split(ha, CFG, START, END, 334.37))
    assert [m["slot"] for m in mats] == ["AMS 3H Tray 5", "AMS 3H Tray 6"]
    assert [m["grams"] for m in mats] == [310.87, 23.5]
    assert mats[1]["type"] == "PETG" and mats[1]["name"] == "Generic PETG" and not mats[1].get("est")
    assert spools.unit_base({"ams": ["x_ams_1", "x_ams_2"]}, "2") == "x_ams_2"
    assert spools.unit_base({"ams": [UNIT]}, "3H") == UNIT


def test_geschaetzte_drucke_werden_neu_berechnet() -> None:
    assert spools.needs_split([{"slot": "AMS 1 Tray 5", "est": True}, {"slot": "AMS 1 Tray 6", "est": True}])
    assert not spools.needs_split([{"slot": "AMS 3H Tray 5", "grams": 1}, {"slot": "AMS 3H Tray 6", "grams": 2}])
    assert not spools.needs_split([{"slot": "a", "est": True, "manual": True}, {"slot": "b", "est": True}])
