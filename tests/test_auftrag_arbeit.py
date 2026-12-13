"""⏱ Arbeit am ganzen Auftrag: zählt in Kosten bisher, Preis und Kosten im Detail; „Zur Abrechnung“ übergibt sie ans Projekt.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402


def _setup(qty: int = 4) -> tuple[Store, int, int]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_setting("work_rate", "30")
    cid = store.save_customer(None, "Siggi", None, None, None)
    mid = mdl.create_model(store, "Brickman")
    oid = od.create_order(store, cid, "Set", None, None, None)
    return store, oid, od.add_item(store, oid, mid, None, qty)


def _job(store: Store, it: int, qty: int = 2) -> int:
    now = time.time()
    j = store.insert(printer="h2s", task_name="Brickman", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost=0.5, cost_filament=2.0, cost_printer=1.0, cost_total=3.5, kwh=1.2, filament_g=80.0,
                     quantity=qty, created_at=now)
    od.link(store, j, it)
    return j


def test_arbeit_pro_stueck_zaehlt_bisher_und_im_preis() -> None:
    store, oid, it = _setup()
    od.set_work(store, oid, prep_min=20, post_min=5)
    o = od.order(store, oid)
    ow = od.own_work(o)
    assert ow["min"] == 40 and ow["min_done"] == 20  # 20 + 5 × 4, bisher nur Vorbereitung
    assert round(ow["cost"], 2) == 20.0
    _job(store, it)  # 2 von 4 gedruckt
    o = od.order(store, oid)
    est = od.estimate(o)
    assert round(est["spent"], 2) == round(3.5 + 15.0, 2)  # (20 + 5 × 2) min × 30 €/h
    assert od.actual_costs(o)["own"] == 15.0
    html = od.page_order(store, o)
    assert 'id="owk"' in html and "Arbeit am Auftrag" in html and "orders/%d/work" % oid in html


def test_einmalig_und_abrechnen_uebergibt_ans_projekt() -> None:
    store, oid, it = _setup(2)
    od.set_work(store, oid, prep_min=10, post_min=30, post_once=True)
    _job(store, it, 1)
    _job(store, it, 1)
    target, err = od.bill(store, oid)
    assert target and not err
    p = store.get(target)
    assert p["prep_min"] == 10 and p["post_min"] == 30 and p["post_once"] == 1
    assert round(p["cost_work"], 2) == 20.0
    o = od.order(store, oid)
    assert o["work_moved"] == 1
    page = od.page_order(store, o)  # Tab „Arbeit & Zubehör“ zeigt jetzt den Kasten des Projekts, Speichern führt zurück
    assert "Arbeit des Auftrags steckt schon darin" in page
    assert f'action="api/jobs/{target}/work?back=order%3Fid%3D{oid}"' in page
    # wieder öffnen und erneut abrechnen: nicht doppelt
    od.reopen(store, oid)
    od.bill(store, oid)
    assert store.get(target)["prep_min"] == 10


def test_nochmal_kopiert_arbeit() -> None:
    store, oid, _ = _setup()
    od.set_work(store, oid, prep_min=15, post_min=2)
    new = od.copy_order(store, oid, None)
    o = od.order(store, new)
    assert o["prep_min"] == 15 and o["post_min"] == 2 and not o.get("work_moved")
