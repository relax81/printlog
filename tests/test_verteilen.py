"""✂ Stück eines Drucks verteilen: an andere Aufträge und in den Vorrat (app/alloc.py).

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import alloc  # noqa: E402
from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _job(store: Store, name: str, qty: int, mid: int | None, ago: float = 3600) -> int:
    now = time.time()
    return store.insert(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - ago, end_ts=now - ago + 3600,
                        cost_total=2.0, cost=0.2, cost_filament=1.2, cost_printer=0.6, cost_work=0.0, filament_g=40.0,
                        quantity=qty, model_id=mid, model_state="auto", created_at=now)


def _setup():
    store = _store()
    a_c = store.save_customer(None, "Anna", None, None, 0)
    b_c = store.save_customer(None, "Ben", None, None, 0)
    mid = mdl.create_model(store, "Kopf")
    side = mdl.create_model(store, "Fahne")
    oa = od.create_order(store, a_c, "Set Anna", None, None, None)
    ob = od.create_order(store, b_c, "Set Ben", None, None, None)
    ia = od.add_item(store, oa, mid, None, 1)
    ib = od.add_item(store, ob, mid, None, 1)
    fa = od.add_item(store, oa, side, None, 1)
    fb = od.add_item(store, ob, side, None, 1)
    kopf = _job(store, "Kopf", 2, mid)
    od.link(store, kopf, ia)
    for it in (fa, fb):  # jeder Auftrag hat noch einen eigenen Druck
        j = _job(store, "Fahne", 1, side, ago=1800)
        od.link(store, j, it)
    return store, oa, ob, ia, ib, kopf


def _item(store: Store, oid: int, iid: int) -> dict:
    return next(i for i in od.order(store, oid)["items"] if i["id"] == iid)


def test_ein_druck_zwei_auftraege_offen_und_abgerechnet() -> None:
    store, oa, ob, ia, ib, kopf = _setup()
    assert alloc.set_dist(store, kopf, [{"item_id": ib, "qty": 1}]) is None
    a, b = _item(store, oa, ia), _item(store, ob, ib)
    assert a["done"] == 1 and b["done"] == 1  # jeder Auftrag hat sein Stück
    assert a["jobs"][0]["cost_total"] == 1.0 and b["jobs"][0]["cost_total"] == 1.0
    assert od.order(store, ob)["state"] == "done"
    assert not store.get(kopf).get("split")  # bis zur Abrechnung nur vorgemerkt

    pa, err = od.bill(store, oa)
    assert pa and err is None and store.get(pa)["kind"] == "project"
    assert store.get(kopf)["split"] and store.get(kopf)["project_id"] is None
    shares = store.shares([kopf])[kopf]
    assert [(s["project_id"], s["quantity"]) for s in shares] == [(pa, 1)]
    o = od.order(store, oa)
    od.attach_billed(store, o)
    assert round(od.actual_costs(o)["base"], 2) == 3.0  # Fahne 2 € + halber Kopf 1 €

    pb, err = od.bill(store, ob)
    assert pb and err is None
    shares = {s["project_id"]: s["quantity"] for s in store.shares([kopf])[kopf]}
    assert shares == {pa: 1, pb: 1}
    assert round(store.get(pb)["bill_base"], 2) == 3.0

    # Seite zeigt den Druck in beiden Aufträgen, mit Hinweis auf die Herkunft
    page = od.page_order(store, od.order(store, ob))
    assert "gedruckt für „Set Anna“" in page and 'name="do" value="dist"' in page


def test_vorrat_nach_abrechnung_und_zurueck() -> None:
    store, oa, ob, ia, ib, kopf = _setup()
    pa, _ = od.bill(store, oa)
    assert store.get(kopf)["project_id"] == pa
    before = store.get(pa)["bill_base"]
    assert alloc.set_dist(store, kopf, [{"item_id": None, "qty": 1}]) is None
    assert store.get(kopf)["split"] and round(store.get(pa)["bill_base"], 2) == round(before - 1.0, 2)
    assert store.stock(store.get(kopf))["units"] == 1
    assert "1 Stk. in den Vorrat" in od.page_order(store, od.order(store, oa))
    assert alloc.set_dist(store, kopf, []) is None  # zurück: wieder ganzer Druck im Auftrag
    j = store.get(kopf)
    assert not j.get("split") and j["project_id"] == pa and round(store.get(pa)["bill_base"], 2) == round(before, 2)


def test_formular_von_der_anderen_seite_und_grenzen() -> None:
    store, oa, ob, ia, ib, kopf = _setup()
    # aus Auftrag B: 1 Stk. hier, 1 Stk. bleibt bei A (Heimat)
    assert od.save_dist(store, kopf, ib, {"new_item": str(ib), "new_n": "0", "d_stock": "0", f"d_i{ia}": "1"}) is None
    assert alloc.allocs(store, [kopf])[kopf] == [{"item_id": ib, "qty": 1}]
    assert alloc.set_dist(store, kopf, [{"item_id": ib, "qty": 3}])  # mehr als gedruckt
    assert alloc.drop_item(store, kopf, ib) is None and not alloc.allocs(store, [kopf])
    od.delete_item(store, ib)  # gelöschte Position: Anteil geht zurück
    assert _item(store, oa, ia)["done"] == 2
