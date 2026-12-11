"""Grundcheck Dez. 2026: einheitliche Bedienung (Auswahllisten, Offen-Betrag, Löschen, Namen).

Aufruf: python -m pytest tests
"""

import asyncio
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app import models as mdl  # noqa: E402
from app.db import Store  # noqa: E402
from app.pages import page_job  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _store():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    return store, tmp


def _job(store, cid, name="Vase", **kw):
    now = time.time()
    f = dict(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
             cost_total=2.0, customer_id=cid, quantity=1, created_at=now)
    f.update(kw)
    return store.insert(**f)


async def _post(store, tmp, path, data):
    app = web.Application()
    setup_routes(app, store, tmp / "img", None)
    async with TestClient(TestServer(app)) as client:
        r = await client.post(path, data=data, allow_redirects=False)
        return r.status, (await r.json() if r.content_type == "application/json" else None)


def test_offen_betrag_gleich_in_druckliste_und_kundenliste() -> None:
    store, _ = _store()
    k = store.save_customer(None, "Kundin", None, None)
    a = _job(store, k, final_price=1.93336)
    store.add_payment(a, 1.93)  # Rundungsrest unter einem halben Cent zählt nicht als offen
    _job(store, k, final_price=5.0)
    cust = next(c for c in store.customers() if c["id"] == k)
    assert round(cust["open_amount"], 2) == 5.0
    assert round(store.summary()["total"]["open_amount"], 2) == 5.0


def test_projekt_dialog_nimmt_kundennamen_und_legt_neu_an() -> None:
    store, tmp = _store()
    a, b = _job(store, None, "A"), _job(store, None, "B")
    st, d = asyncio.run(_post(store, tmp, "/api/projects", {"ids": f"{a},{b}", "mode": "new", "name": "Set",
                                                            "customer_name": "Neue Kundin", "quantity": "1"}))
    assert st == 200
    p = store.get(d["id"])
    assert p["customer_id"] and next(c for c in store.customers() if c["id"] == p["customer_id"])["name"] == "Neue Kundin"


def test_anderes_modell_per_name() -> None:
    store, tmp = _store()
    a = _job(store, None, "Vase")
    mdl.create_model(store, "Vase")
    hid = mdl.create_model(store, "Haken")
    st, _ = asyncio.run(_post(store, tmp, f"/api/jobs/{a}/model", {"model_name": "haken", "back": "hints"}))
    assert st == 303
    assert store.get(a)["model_id"] == hid


def test_druckseite_kunde_als_chip_und_loeschen_nur_oben() -> None:
    store, _ = _store()
    k = store.save_customer(None, "Kundin", None, None)
    jid = _job(store, k)
    job = next(j for j in store.list_jobs(limit=10) if j["id"] == jid)
    html = page_job(store, job, None)
    assert 'class="c3 kfield"' in html and 'select name="customer_id"' not in html
    assert html.count(f'action="api/jobs/{jid}/delete"') == 1
    assert "Wieder drucken" not in html and "Als Auftrag wieder drucken" not in html


def test_kundenliste_offen_oeffnet_zahlung_fuer_alle() -> None:
    from app.pages import page_customers
    store, _ = _store()
    k = store.save_customer(None, "Kundin", None, None)
    _job(store, k, final_price=5.0)
    html = page_customers(store, None)
    assert f'data-bulkpay="{k}"' in html and 'id="bpdlg"' in html


def test_auftrag_vier_kacheln_und_anzahlung_eingeklappt() -> None:
    from app import orders as o
    store, _ = _store()
    k = store.save_customer(None, "Kundin", None, None)
    oid = o.create_order(store, k, "Test")
    html = o.page_order(store, o.order(store, oid))
    assert html.count('<div class="okp">') == 1 and "Druckzeit bisher" not in html
    assert '<details class="obox odepd" id="dep">' in html


def test_lager_drucke_zeigen_zahlung_und_uebergabe() -> None:
    from app.storage import create_location, page_storage
    store, _ = _store()
    k = store.save_customer(None, "Kundin", None, None)
    jid = _job(store, k, final_price=5.0)
    lid = create_location(store, "Kiste")
    store.update(jid, location_id=lid)
    html = page_storage(store, "drucke", None)
    assert 'class="lgpills"' in html and "bindAct(" in html


def test_kundenverlauf_offenes_mit_pillen() -> None:
    from app.customer import page_customer
    store, _ = _store()
    k = store.save_customer(None, "Kundin", None, None)
    _job(store, k, final_price=5.0)
    html = page_customer(store, k)
    assert 'class="tlpills"' in html and "bindAct(" in html


def test_lagerort_chip_einheitlich_fuer_zubehoer() -> None:
    from app.storage import _acc_move, loc_cell
    a = {"id": 7, "name": "Magnet", "location_id": 3, "loc_name": "Kiste"}
    for html in (loc_cell(7, a), _acc_move(a)):
        assert 'class="tag lcx"' in html and 'href="loc?id=3"' in html and "▾" in html
    assert "lnone" in loc_cell(7, {"name": "Neu"}) and "lnone" in _acc_move({"id": 8, "name": "x"})


def test_glocke_fragt_nicht_doppelt_solange_neu_gedruckt() -> None:
    from app import orders as o
    store, _ = _store()
    store.set_setting("fresh_since", str(time.time() - 86400))
    jid = _job(store, None, order_state="ask")
    assert o.question_count(store) == 0 and not o.open_questions(store)
    store.update(jid, fresh=1)  # in „Neu gedruckt“ erledigt (z. B. „Später“ → durchgesehen)
    assert o.question_count(store) == 1


def test_druckseite_notiz_in_uebersicht_und_fotos_ohne_tab() -> None:
    store, _ = _store()
    jid = _job(store, None, job_note="Rand nacharbeiten")
    job = next(j for j in store.list_jobs(limit=10) if j["id"] == jid)
    html = page_job(store, job, None)
    assert f'action="api/jobs/{jid}?redirect=ov"' in html and "Notiz ändern" in html
    assert 'data-tab="ph"' not in html and 'id="fotos"' in html
