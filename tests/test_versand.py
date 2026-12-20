"""Versand als Paket: mehrere Posten in ein Paket, Sendungsnummer, Zustellstatus, Schnittstelle für die Verfolgung.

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

from app import ship  # noqa: E402
from app.db import Store  # noqa: E402
from app.pages import _ho_menu, customer_badges  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _store():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    kunde = store.save_customer(None, "Kundin", None, None)
    andere = store.save_customer(None, "Andere", None, None)
    now = time.time()
    mk = lambda name, cid, q=1: store.insert(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - 7200,  # noqa: E731
                                             end_ts=now - 3600, cost_total=2.0, customer_id=cid, quantity=q, created_at=now)
    return store, tmp, kunde, mk("Vase", kunde, 2), mk("Halter", kunde), mk("Fremd", andere)


def _job(store, jid):
    return next(j for j in store.list_jobs(limit=100) if j["id"] == jid)


async def _client_run(store, tmp, fn):
    app = web.Application()
    setup_routes(app, store, tmp / "img", None)
    async with TestClient(TestServer(app)) as client:
        return await fn(client)


def test_mehrere_posten_in_ein_paket() -> None:
    store, tmp, kunde, vase, halter, fremd = _store()

    async def run(c):
        r = await c.get(f"/ship?job={vase}")
        html = await r.text()
        assert "Versenden an Kundin" in html and "Halter" in html and "Fremd" not in html
        r = await c.post("/api/shipments", data=[("customer", str(kunde)), ("pick", str(vase)), ("pick", str(halter)), ("pick", str(fremd)),
                                                 ("qty_" + str(vase), "2"), ("carrier", "other"), ("tracking", "JJD000390012345678"),
                                                 ("cost", "4,99"), ("when", ""), ("note", "")], allow_redirects=False)
        assert r.status == 303 and "shipment?id=" in r.headers["Location"]
        return int(r.headers["Location"].split("id=")[1].split("&")[0])

    sid = asyncio.run(_client_run(store, tmp, run))
    s = ship.get(store, sid)
    assert s["tracking"] == "JJD000390012345678" and s["cost"] == 4.99 and s["status"] == "sent"
    its = ship.items(store, sid)
    assert sorted(i["job_id"] for i in its) == sorted([vase, halter])  # fremder Kunde bleibt draußen
    j = _job(store, vase)
    assert j["delivered"] == 2
    label, tone, title, items = _ho_menu(j)
    assert label.startswith("versendet ") and tone == "run" and "JJD000390012345678" in title
    assert any(i[0] == "✓ Zugestellt" for i in items) and any(i[1] == f"shipment?id={sid}" for i in items)
    assert "📮 versendet" in customer_badges(j)
    assert _job(store, fremd)["delivered"] == 0


def test_status_und_schnittstelle() -> None:
    store, tmp, kunde, vase, halter, _ = _store()
    sid = ship.create(store, kunde, "dhl", "00340434161234567890", None, None, None)
    ship.add_items(store, sid, [(halter, 1)])

    async def run(c):
        r = await c.get("/api/shipments?show=offen")
        data = await r.json()
        assert data[0]["tracking"] == "00340434161234567890" and "piececode=00340434161234567890" in data[0]["tracking_url"]
        r = await c.post(f"/api/shipments/{sid}/status", json={"status": "out", "detail": "In Zustellung"})
        assert (await r.json())["shipment"]["status"] == "out"
        r = await c.post(f"/api/shipments/{sid}/status", json={"status": "kaputt"})
        assert r.status == 400
        r = await c.post(f"/api/shipments/{sid}/status", data={"status": "delivered"})
        assert (await r.json())["ok"]
        return (await (await c.get(f"/shipment?id={sid}")).text())

    html = asyncio.run(_client_run(store, tmp, run))
    assert "In Zustellung" in html and "Halter" in html
    s = ship.get(store, sid)
    assert s["status"] == "delivered" and s["delivered_ts"]
    label, tone, _, items = _ho_menu(_job(store, halter))
    assert label.startswith("zugestellt ") and tone == "ok" and not any(i[0] == "✓ Zugestellt" for i in items)


def test_dazulegen_und_aufloesen() -> None:
    store, tmp, kunde, vase, halter, _ = _store()
    sid = ship.create(store, kunde, "hermes", "", None, None, None)
    ship.add_items(store, sid, [(vase, 1)])
    assert _job(store, vase)["delivered"] == 1
    assert [s["id"] for s in ship.open_packages(store, kunde)] == [sid]

    async def run(c):
        r = await c.post("/api/shipments", data=[("customer", str(kunde)), ("into", str(sid)), ("pick", str(halter))], allow_redirects=False)
        assert r.status == 303
        assert len(ship.items(store, sid)) == 2
        hid = ship.items(store, sid)[0]["hid"]
        r = await c.post(f"/api/shipments/item/{hid}/delete", allow_redirects=False)
        assert r.status == 303
        r = await c.post(f"/api/shipments/{sid}/delete", allow_redirects=False)
        assert r.status == 303

    asyncio.run(_client_run(store, tmp, run))
    assert ship.get(store, sid) is None
    assert _job(store, vase)["delivered"] == 0 and _job(store, halter)["delivered"] == 0


def test_versender_erkennen() -> None:
    assert ship.detect_carrier("1Z999AA10123456784") == "ups"
    assert ship.detect_carrier("RR123456789DE") == "post"
    assert ship.detect_carrier("JJD000390012345678") == "dhl"
    assert ship.detect_carrier("12345") is None
    assert ship.tracking_url("other", "123") == ""


def test_leere_pakete_verschwinden() -> None:
    store, tmp, kunde, vase, _, _ = _store()
    sid = ship.create(store, kunde, "dhl", "", None, None, None)
    ship.add_items(store, sid, [(vase, 2)])
    store.clear_handovers(vase)  # „Zurücksetzen (nicht übergeben)“ an der Pille
    store._conn.execute("UPDATE shipments SET created_at = 0")
    assert ship.listing(store) == [] and ship.get(store, sid) is None


def test_adresse_beim_kunden_und_im_paket() -> None:
    store, tmp, kunde, vase, halter, _ = _store()

    async def run(c):
        html = await (await c.get(f"/ship?customer={kunde}")).text()
        assert 'name="address"' in html and "Als Adresse von Kundin speichern" in html
        r = await c.post("/api/shipments", data=[("customer", str(kunde)), ("pick", str(halter)), ("carrier", "dhl"),
                                                 ("address", "Kundin\r\nWeg 1\r\n12345 Ort"), ("remember", "1")], allow_redirects=False)
        sid = int(r.headers["Location"].split("id=")[1].split("&")[0])
        html = await (await c.get(f"/shipment?id={sid}")).text()
        assert "Weg 1" in html
        r = await c.post("/customers", data={"id": str(kunde), "name": "Kundin", "phone": "0151 1", "email": "k@example.org",
                                             "address": "Neu 2"}, allow_redirects=False)
        assert r.status == 303
        return sid

    sid = asyncio.run(_client_run(store, tmp, run))
    assert ship.get(store, sid)["address"] == "Kundin\nWeg 1\n12345 Ort"
    c = store.customer(kunde)
    assert c["address"] == "Neu 2" and c["phone"] == "0151 1" and c["email"] == "k@example.org"


def test_fertiger_auftrag_wird_beim_versenden_abgerechnet() -> None:
    from app import models as mdl
    from app import orders as od
    store, tmp, kunde, vase, _, _ = _store()
    mid = mdl.create_model(store, "Pinguin")
    oid = od.create_order(store, kunde, "Deko", None, 10.0, None)
    it = od.add_item(store, oid, mid, None, 1)
    now = time.time()
    j = store.insert(printer="h2s", task_name="Pinguin", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost_total=1.0, cost_work=0.0, filament_g=10.0, quantity=1, model_id=mid, model_state="auto", created_at=now,
                     customer_id=kunde)
    od.link(store, j, it)
    oid2 = od.create_order(store, kunde, "Noch offen", None, 5.0, None)
    od.add_item(store, oid2, mid, None, 3)

    async def run(c):
        html = await (await c.get(f"/ship?customer={kunde}")).text()
        assert "📋 Deko" in html and "wird beim Versenden abgerechnet" in html and "erst 0 von 3" in html
        r = await c.post("/api/shipments", data=[("customer", str(kunde)), ("pick", str(vase)), ("order", str(oid)), ("order", str(oid2)),
                                                 ("carrier", "dhl")], allow_redirects=False)
        return int(r.headers["Location"].split("id=")[1].split("&")[0])

    sid = asyncio.run(_client_run(store, tmp, run))
    o = od.order(store, oid)
    assert o["billed_job"]
    names = {i["task_name"] for i in ship.items(store, sid)}
    assert "Vase" in names and len(names) == 2
    assert not od.order(store, oid2).get("billed_job")  # nicht fertig gedruckt: bleibt offen
    assert _job(store, o["billed_job"])["delivered"] >= 1


def test_druck_in_unabgerechnetem_auftrag_zeigt_hinweis() -> None:
    from app import models as mdl
    from app import orders as od
    store, tmp, kunde, _, _, _ = _store()
    mid = mdl.create_model(store, "Eule")
    oid = od.create_order(store, kunde, "Deko", None, 10.0, None)
    it = od.add_item(store, oid, mid, None, 2)
    now = time.time()
    j = store.insert(printer="h2s", task_name="Eule", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost_total=1.0, quantity=1, model_id=mid, model_state="auto", created_at=now, customer_id=kunde)
    od.link(store, j, it)
    html = customer_badges(_job(store, j))
    assert "Auftrag offen" in html and "st-warn" in html and f"order?id={oid}" in html and "ship?customer=" in html
    store.update(j, gift=1)
    html = customer_badges(_job(store, j))
    assert "verschenkt" in html and "Auftrag offen" in html
    assert "st-warn" not in html  # Geschenk: nichts zu kassieren, nur dezenter Hinweis


def test_paket_zeigt_druckgewicht() -> None:
    store, tmp, kunde, *_ = _store()
    now = time.time()
    j = store.insert(printer="p1s", task_name="Igel", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost_total=1.0, quantity=4, filament_g=100.0, created_at=now, customer_id=kunde)
    sid = ship.create(store, kunde, "dhl", "", None, None, None)
    ship.add_items(store, sid, [(j, 2)])
    its = ship.items(store, sid)
    assert round(its[0]["grams"]) == 50  # 100 g für 4 Stück, 2 im Paket
    html = ship.page_one(store, sid)
    assert "Druckgewicht" in html and "≈ 50 g" in html


def test_paket_galerie_zeigt_fotos_und_plattenbild() -> None:
    store, tmp, kunde, *_ = _store()
    now = time.time()
    a = store.insert(printer="p1s", task_name="Igel", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost_total=1.0, quantity=1, created_at=now, customer_id=kunde, image="igel.png")
    b = store.insert(printer="p1s", task_name="Fuchs", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost_total=1.0, quantity=1, created_at=now, customer_id=kunde, image="fuchs.png")
    store.add_photo(b, "fuchs-foto1.jpg")
    store.add_photo(b, "fuchs-foto2.jpg")
    sid = ship.create(store, kunde, "dhl", "", None, None, None)
    ship.add_items(store, sid, [(a, 1), (b, 1)])
    tiles = ship.gallery_tiles(store, ship.items(store, sid))
    assert [g["file"] for g in tiles] == ["igel.png", "fuchs-foto1.jpg", "fuchs-foto2.jpg"]
    assert [g["photo"] for g in tiles] == [False, True, True]
    html = ship.page_one(store, sid)
    assert 'class="shgal"' in html and "Galerie" in html and "fuchs-foto2.jpg" in html
