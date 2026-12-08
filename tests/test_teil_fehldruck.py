"""Teil-Fehldruck: auf einer Platte ist nur ein Teil misslungen (z. B. Brustschild gut, Fahne entsorgt).

Aufruf: python -m pytest tests
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import defhints as dh  # noqa: E402
from app import orders as od  # noqa: E402
from app import parts  # noqa: E402
from app import partfail as pf  # noqa: E402
from app.db import Store  # noqa: E402
from app.pages import amount_due, page_job  # noqa: E402
from tests.test_teile import HOME, _item, _row, _setup  # noqa: E402
from tests.test_platten import _job  # noqa: E402


def _due_sql(store, jid):
    return store._conn.execute(f"SELECT {Store.DUE_SQL} FROM jobs WHERE id = ?", (jid,)).fetchone()[0]


def _plate_all(store, mid, iid, **extra):
    """Druck mit allen drei Teilen auf einer Platte, im Auftrag."""
    a = _job(store, "Brickman Figur", 1, mid, ago=5000, gcode_file=HOME, cost_total=9.0, **extra)
    od.link(store, a, iid)
    parts.set_job(store, a, [1, 2, 3], model_id=mid)
    return a


def test_teile_misslungen_auftrag_und_preis() -> None:
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    assert _row(store, oid, 1) == ["done", "done", "done"]
    pf.set_failed(store, a, [2])  # Beine misslungen
    j = store.get(a)
    assert j["is_scrap"] == 0 and json.loads(j["fail_parts"]) == [2]
    assert j["fail_src"] == "weight" and abs(j["fail_share"] - 40 / 120) < 0.001  # 30/40/50 g gelernt
    # Auftrag: Beine bleiben offen und sind als misslungen markiert
    assert _row(store, oid, 1) == ["done", "open", "done"]
    cell = _item(store, oid)["pl"]["grid"]["cells"][(1, 2)]
    assert cell["miss"]["id"] == a
    page = od.page_order(store, od.order(store, oid))
    assert "pc open miss" in page and 'class="tfx"' in page
    # Preis: gute Teile normal, misslungene nicht berechnet (Kunde ohne Marge → Preis = Kosten)
    assert abs(amount_due(j) - 6.0) < 0.01 and abs(_due_sql(store, a) - 6.0) < 0.01
    store.update(a, defect_charge="pct", defect_value=50.0)
    j = store.get(a)
    assert abs(amount_due(j) - 7.5) < 0.01 and abs(_due_sql(store, a) - 7.5) < 0.01
    store.update(a, defect_charge="full")
    assert abs(amount_due(store.get(a)) - 9.0) < 0.01
    # Statistik: nur der Anteil zählt als Fehldruck-Kosten
    st = store.defect_stats(0, time.time() + 10)
    assert abs(sum(r["cost"] for r in st["rows"]) - 3.0) < 0.01 and sum(r["n_partial"] for r in st["rows"]) == 1


def test_anteil_von_hand_und_umschalten() -> None:
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    pf.set_failed(store, a, [2])
    pf.set_share(store, a, "count")
    assert store.get(a)["fail_src"] == "count" and abs(store.get(a)["fail_share"] - 1 / 3) < 0.001
    pf.set_share(store, a, "manual", 25)
    assert store.get(a)["fail_src"] == "manual" and store.get(a)["fail_share"] == 0.25
    pf.set_failed(store, a, [2, 3])  # von Hand bleibt von Hand
    assert store.get(a)["fail_share"] == 0.25 and json.loads(store.get(a)["fail_parts"]) == [2, 3]
    pf.set_failed(store, a, [1, 2, 3])  # alle misslungen → ganzer Fehldruck
    j = store.get(a)
    assert j["is_scrap"] == 1 and j["fail_parts"] is None
    assert _row(store, oid, 1) == ["open", "open", "open"]
    pf.set_failed(store, a, [])  # keins misslungen → kein Fehldruck
    assert store.get(a)["is_scrap"] == 0 and store.get(a)["fail_parts"] is None


def test_aufteilen_nimmt_misslungene_teile_mit() -> None:
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    pf.set_failed(store, a, [3])
    n = parts.split(store, mid, 3, "Torso", "Kopf")
    assert json.loads(store.get(a)["fail_parts"]) == [3, n]


def test_seite_und_nur_ein_teil() -> None:
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    store.update(a, scrap=1)
    html = page_job(store, store.get(a), None)
    assert "api/jobs/%d/failparts" % a in html and "Einzelne Teile" in html or "Single parts" in html
    pf.set_failed(store, a, [2])
    html = page_job(store, store.get(a), None)
    assert "Teil-Fehldruck" in html or "Partial failure" in html
    assert 'type="range"' in html
    # nur ein Teil bekannt: Hinweis zum Aufteilen
    b = _job(store, "Brickman Figur", 2, mid, ago=4000, gcode_file=HOME)
    od.link(store, b, iid)
    store.update(b, scrap=1)
    html = page_job(store, store.get(b), None)
    assert 'value="split"' in html


def test_glocke_fragt_nach_dem_fehlenden_teil() -> None:
    store, mid, oid, iid = _setup()
    store.set_setting("defhints_since", f"{time.time() - 86400:.0f}")
    a = _plate_all(store, mid, iid)
    pf.set_failed(store, a, [2])
    other = _job(store, "Brickman Figur", 3, mid, ago=2000, gcode_file=HOME)  # Torso: kein Nachdruck der Beine
    od.link(store, other, iid)
    b = _job(store, "Brickman Figur", 2, mid, ago=1000, gcode_file=HOME)  # Beine
    od.link(store, b, iid)
    dh.check_pending(store)
    assert store.get(other)["reprint_hint"] == "" and store.get(b)["reprint_hint"] == str(a)
    html = dh.reprint_card(store, store.get(b), "hints")
    assert "Beine" in html and "fdpill ok" in html
    assert dh.answer_reprint(store, b, True, "none") == a
    assert store.get(b)["reprint_of"] == a
    assert _row(store, oid, 1) == ["done", "done", "done"]
