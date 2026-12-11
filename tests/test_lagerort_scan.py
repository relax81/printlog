"""QR-Code am Lagerort: Entnahme-Modus, Abgeben/Ausbuchen, Abholung, Rückgängig, Etiketten.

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

from app import bulkpay as bp  # noqa: E402
from app import extras as zk  # noqa: E402
from app import scan as sc  # noqa: E402
from app import storage as lg  # noqa: E402
from app.db import Store  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _store() -> tuple[Store, Path]:
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    return store, tmp


def _job(store: Store, name: str, qty: int = 1, cost: float = 1.0) -> int:
    now = time.time()
    return store.insert(printer="p1s", task_name=name, state="done", status="fertig", start_ts=now - 3600, end_ts=now,
                        cost_total=cost, quantity=qty, created_at=now)


async def _client_call(store: Store, tmp: Path, fn):
    app = web.Application()
    setup_routes(app, store, tmp / "img", None)
    async with TestClient(TestServer(app)) as client:
        return await fn(client)


def _open(store: Store, cid: int) -> dict[int, int]:
    return {j["id"]: max(0, bp._cents(bp.amount_due(j)) - bp._cents(j.get("paid"))) for j in bp.open_items(store, cid)}


def _setup() -> tuple[Store, Path, int, int, int, int]:
    store, tmp = _store()
    kiste = lg.location_by_name(store, "Kiste 1")
    frei = _job(store, "Anhänger", 10, cost=5.0)
    lg.assign_jobs(store, [frei], kiste)
    ring = zk.save_accessory(store, None, name="Ring", stock=20, location_id=kiste)
    cid = store.customer_by_name("Anna")
    return store, tmp, kiste, frei, ring, cid


def test_entnahme_seite_zeigt_vorrat_zubehoer_und_kunden() -> None:
    store, tmp, kiste, frei, ring, cid = _setup()
    halter = _job(store, "Halter", 2)
    store.update(halter, customer_id=cid)
    lg.assign_jobs(store, [halter], kiste)
    html = sc.scan_page(store, lg.location(store, kiste))
    assert "Was nimmst du raus?" in html and "Liegt für Kunden bereit" in html and "Abholung" in html
    assert "Anhänger" in html and "10 Stück" in html and "Ring" in html and "scconf" in html
    # QR → go?q=L-…&s=1 öffnet den Entnahme-Modus
    code = lg.location(store, kiste)["code"]

    async def go(client):
        r = await client.get(f"/go?q=L-{code}&s=1", allow_redirects=False)
        r2 = await client.get(f"/go?q=L-{code}", allow_redirects=False)
        r3 = await client.get(f"/loc?c={code}&scan=1")
        return r.headers.get("Location"), r2.headers.get("Location"), r3.status
    a, b, st = asyncio.run(_client_call(store, tmp, go))
    assert a == f"loc?c={code}&scan=1" and b == f"loc?c={code}" and st == 200
    # normale Seite hat „Entnehmen“ und das Etikett
    page = lg.page_location(store, lg.location(store, kiste), None)
    assert "scan=1" in page and f"export/loc/{code}.png" in page


def test_bezahlt_abgeben_und_rueckgaengig() -> None:
    store, tmp, kiste, frei, ring, cid = _setup()
    r = sc.take(store, kiste, {"customer_id": cid, "how": "paid", "handed": True, "amount": "",
                               "items": [{"id": frei, "qty": 3, "price": "6"}], "acc": [{"id": ring, "qty": 3}]})
    assert r["ok"], r
    sid = r["undo"]["shares"][0]
    share = store.get(sid)
    assert share["customer_id"] == cid and share["quantity"] == 3 and share["final_price"] == 6
    assert _open(store, cid).get(sid, 0) == 0  # genau bezahlt
    assert sum(p["amount"] for p in store.payments(sid)) == 6
    assert store.handovers(sid) and zk.accessory(store, ring)["stock"] == 17
    assert store.stock(store.get(frei))["units"] == 7
    # Rückgängig: alles wie vorher
    sc.undo_all(store, r["undo"])
    assert store.get(sid) is None and zk.accessory(store, ring)["stock"] == 20
    assert store.stock(store.get(frei))["units"] == 10


def test_mehr_bezahlt_ist_trinkgeld_offen_und_geschenk() -> None:
    store, tmp, kiste, frei, ring, cid = _setup()
    r = sc.take(store, kiste, {"customer_id": cid, "how": "paid", "amount": "10", "items": [{"id": frei, "qty": 2, "price": "8"}]})
    sid = r["undo"]["shares"][0]
    assert sum(p["amount"] for p in store.payments(sid)) == 10  # Überzahlung = Trinkgeld auf dem Posten
    r = sc.take(store, kiste, {"customer_id": cid, "how": "open", "items": [{"id": frei, "qty": 1, "price": "4"}]})
    assert _open(store, cid)[r["undo"]["shares"][0]] == 400
    r = sc.take(store, kiste, {"new_name": "Oma", "how": "gift", "handed": True, "items": [{"id": frei, "qty": 1, "price": "4"}]})
    gift = store.get(r["undo"]["shares"][0])
    assert gift["gift"] and gift["final_price"] is None and store.customer(gift["customer_id"])["name"] == "Oma"
    # ohne Kunde: nur ausbuchen
    r = sc.take(store, kiste, {"items": [{"id": frei, "qty": 1}]})
    out = store.get(r["undo"]["shares"][0])
    assert r["ok"] and out["share_kind"] == "out" and not out["customer_id"]
    # zu viel → Fehler, nichts gebucht
    before = store.stock(store.get(frei))["units"]
    r = sc.take(store, kiste, {"customer_id": cid, "items": [{"id": frei, "qty": 99}]})
    assert not r["ok"] and store.stock(store.get(frei))["units"] == before
    # nur Zubehör
    r = sc.take(store, kiste, {"acc": [{"id": ring, "qty": 2}]})
    assert r["ok"] and zk.accessory(store, ring)["stock"] == 18


def test_abholung_uebergeben_und_bezahlen() -> None:
    store, tmp, kiste, frei, ring, cid = _setup()
    halter = _job(store, "Halter", 2)
    store.update(halter, customer_id=cid, final_price=8.5)
    lg.assign_jobs(store, [halter], kiste)
    g = sc.pickup_groups(store, kiste)
    assert len(g) == 1 and g[0]["cid"] == cid and g[0]["items"][0]["qty"] == 2 and g[0]["open"] == 850
    r = sc.pickup(store, kiste, {"customer_id": cid, "how": "paid", "amount": "", "items": [{"id": halter, "qty": 2}]})
    assert r["ok"], r
    assert sum(h["qty"] for h in store.handovers(halter)) == 2
    assert sum(p["amount"] for p in store.payments(halter)) == 8.5
    assert not sc.pickup_groups(store, kiste)
    sc.undo_all(store, r["undo"])
    assert not store.handovers(halter) and not store.payments(halter)
    # Geschenk nachträglich
    r = sc.pickup(store, kiste, {"customer_id": cid, "how": "gift", "items": [{"id": halter, "qty": 1}]})
    assert r["ok"] and store.get(halter)["gift"]
    sc.undo_all(store, r["undo"])
    assert not store.get(halter)["gift"]


def test_api_und_etiketten() -> None:
    store, tmp, kiste, frei, ring, cid = _setup()
    store.set_setting("qr_base", "http://printlog.example/")
    code = lg.location(store, kiste)["code"]

    async def go(client):
        r = await client.post(f"/api/locations/{kiste}/take", json={"customer_id": cid, "how": "open", "items": [{"id": frei, "qty": 1}]})
        d = await r.json()
        u = await client.post("/api/locations/undo", json=d["undo"])
        png = await client.get(f"/export/loc/{code}.png")
        small = await client.get(f"/export/loc/{code}.png?size=s")
        pdf = await client.get("/export/lagerorte.pdf")
        return d, u.status, png.status, (await png.read())[:4], small.status, (await pdf.read())[:4]
    d, us, ps, pb, ss, pdf = asyncio.run(_client_call(store, tmp, go))
    assert d["ok"] and us == 200 and ps == 200 and pb == b"\x89PNG" and ss == 200 and pdf == b"%PDF"
    assert store.stock(store.get(frei))["units"] == 10
    assert sc.scan_link("http://printlog.example/", code) == f"http://printlog.example/go?q=L-{code}&s=1"
