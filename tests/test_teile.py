"""Teile statt Plattennummern: andere Aufteilung derselben Figur, Rückfrage, Aufteilen/Zusammenlegen.

Aufruf: python -m pytest tests
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app import parts  # noqa: E402
from app import plates as pl  # noqa: E402
from tests.test_platten import _job, _store  # noqa: E402

HOME = "Figur.gcode.3mf"


def _setup(qty: int = 3):
    store = _store()
    parts.since(store)
    store.set_setting("parts_since", str(time.time() - 40 * 86400))
    cid = store.save_customer(None, "Verein", None, None, 0)
    mid = mdl.create_model(store, "Brickman Figur")
    # gelernt: Platte 1 Arme+Hände (H2S), Platte 2 Beine (P1S), Platte 3 Torso
    for p, pr, g in ((1, "h2s", 30.0), (2, "p1s", 40.0), (3, "h2s", 50.0)):
        _job(store, "Brickman Figur", p, mid, ago=20 * 86400, printer=pr, filament_g=g, gcode_file=HOME)
    pl.save_plates(store, {"id": 0, "model_id": mid}, [{"plate": 1, "name": "Arme+Hände"}, {"plate": 2, "name": "Beine"},
                                                       {"plate": 3, "name": "Torso"}])
    oid = od.create_order(store, cid, "Figuren", None, None, None)
    iid = od.add_item(store, oid, mid, None, qty)
    store.set_setting("orders_since", str(time.time() - 7200))
    store.set_setting("models_ready", "1")
    return store, mid, oid, iid


def _item(store, oid):
    return od.order(store, oid)["items"][0]


def _row(store, oid, s):
    i = _item(store, oid)
    return [i["pl"]["grid"]["cells"][(s, p["plate"])]["state"] for p in i["pl"]["plates"]]


def _sweep(store):
    mdl.recognize_pending(store, Path("/tmp"))
    od.match_pending(store)
    return parts.pending(store)


def test_alles_auf_einer_platte_gleiche_datei() -> None:
    store, mid, oid, iid = _setup()
    a = _job(store, "Brickman Figur", 1, None, qty=None, ago=3000, filament_g=120.0, gcode_file=HOME, cost_total=9.0)
    hints = _sweep(store)
    j = store.get(a)
    assert j["order_item_id"] == iid and j["parts_ask"] == 1 and hints  # Gewicht passt nicht zu „Arme+Hände“
    assert "Arme+Hände" in parts.card(store, parts.questions(store)[0])
    parts.set_job(store, a, [1, 2, 3], remember=True, model_id=mid)  # gleiche Datei: nur dieser Druck
    assert store._conn.execute("SELECT COUNT(*) FROM plate_layout").fetchone()[0] == 0
    assert _row(store, oid, 1) == ["done", "done", "done"] and _item(store, oid)["done"] == 1
    # Durchschnitt von Platte 1 bleibt beim Einzeldruck
    assert pl.plate_stats(store, mid)[1]["g"] == 30.0
    assert parts.question_count(store) == 0


def test_neue_datei_wird_gemerkt_und_auf_zwei_drucker_verteilt() -> None:
    store, mid, oid, iid = _setup()
    # kleiner Drucker: neue Datei, Platte 1 = Arme+Hände, Platte 2 = Beine, Platte 3 = Torso, Platte 4 = Torso-Rest
    small = "Figur klein.gcode.3mf"
    a = _job(store, "Brickman Figur", 2, None, qty=None, ago=3000, gcode_file=small, printer="p1s")
    _sweep(store)
    assert store.get(a)["order_item_id"] == iid and store.get(a)["parts_ask"] == 1
    parts.set_job(store, a, [2], remember=True, model_id=mid)
    b = _job(store, "Brickman Figur", 2, None, qty=None, ago=2000, gcode_file=small, printer="p1s")
    _sweep(store)
    assert store.get(b)["parts_ask"] == 0 and store.get(b)["order_item_id"] == iid  # gemerkt: keine Frage mehr
    assert _row(store, oid, 1) == ["open", "done", "open"] and _row(store, oid, 2) == ["open", "done", "open"]
    # Platte 4 der neuen Datei ist kein eigenes Teil
    _job(store, "Brickman Figur", 4, None, qty=None, ago=1000, gcode_file=small)
    _sweep(store)
    assert [p["plate"] for p in _item(store, oid)["pl"]["plates"]] == [1, 2, 3]
    # Kosten bleiben am Druck mit seinem Drucker
    assert store.get(a)["printer"] == "p1s" and store.get(a)["cost_total"] == 1.0


def test_teil_aufteilen_und_zusammenlegen() -> None:
    store, mid, oid, iid = _setup(qty=2)
    a = _job(store, "Brickman Figur", 1, mid, ago=3000, gcode_file=HOME)
    od.link(store, a, iid)
    assert _row(store, oid, 1) == ["done", "open", "open"]
    pl.set_cell(store, _item(store, oid), 2, 1, "stock")
    n = parts.split(store, mid, 1, "Arme", "Hände")
    assert n == 4
    i = _item(store, oid)
    assert [(p["plate"], p["name"]) for p in i["pl"]["plates"]] == [(1, "Arme"), (2, "Beine"), (3, "Torso"), (4, "Hände")]
    assert _row(store, oid, 1) == ["done", "open", "open", "done"]  # alter Druck enthielt beides
    assert _row(store, oid, 2) == ["stock", "open", "open", "stock"]  # Feldzustand wird mitgenommen
    # neue Aufteilung: Hände einzeln
    h = _job(store, "Brickman Figur", 2, None, qty=None, ago=100, gcode_file="Figur Hände.3mf")
    od.link(store, h, iid)
    parts.set_job(store, h, [4], remember=True, model_id=mid)
    assert parts.job_cols(store.get(h), parts.context(store, mid))[0] == [4]
    # Zusammenlegen: Hände wieder zu Arme
    assert parts.merge(store, mid, 1, 4, "Arme+Hände")
    i = _item(store, oid)
    assert [(p["plate"], p["name"]) for p in i["pl"]["plates"]] == [(1, "Arme+Hände"), (2, "Beine"), (3, "Torso")]
    assert parts.job_cols(store.get(h), parts.context(store, mid))[0] == [1]
    assert parts.job_cols(store.get(a), parts.context(store, mid))[0] == [1]


def test_name_mit_zusatz_fragt_nach() -> None:
    store, mid, oid, iid = _setup()
    a = _job(store, "Brickman Figur all in one", 1, None, qty=None, ago=600, gcode_file="Brickman Figur all in one.3mf")
    _sweep(store)
    j = store.get(a)
    assert j["order_item_id"] is None and j["order_state"] == "ask"  # vorher: endgültig „kein Auftrag“
    od.answer(store, a, iid)
    parts.pending(store)
    assert store.get(a)["parts_ask"] == 1


def test_seiten() -> None:
    store, mid, oid, iid = _setup()
    a = _job(store, "Brickman Figur", 1, None, qty=None, ago=3000, filament_g=120.0, gcode_file=HOME)
    _sweep(store)
    html = mdl.page_hints(store)
    assert "Was ist auf dieser Platte?" in html or "What is on this plate?" in html
    page = od.page_order(store, od.order(store, oid))
    assert 'class="pjm"' in page and "split_part" in page and "merge_part" in page
    parts.set_job(store, a, [1, 2], model_id=mid)
    page = od.page_order(store, od.order(store, oid))
    assert "Arme+Hände, Beine" in page
