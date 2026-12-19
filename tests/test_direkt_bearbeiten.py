"""Auftragsseite: Kunde, Titel, Termin, Preis, Geschenk und Notiz direkt ändern; Notiz auf den Karten im Board.

Aufruf: python -m pytest tests
"""

import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _post(store: Store, oid: int, forms: list[dict[str, str]], fetch: bool = False) -> list[int]:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from app.web import setup_routes

    tmp = Path(tempfile.mkdtemp())

    async def run() -> list[int]:
        app = web.Application()
        (tmp / "img").mkdir(exist_ok=True)
        setup_routes(app, store, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            out = []
            for data in forms:
                r = await c.post(f"/orders/{oid}", data={"do": "field", **data}, allow_redirects=False,
                                 headers={"X-Fetch": "1"} if fetch else {})
                out.append(r.status)
            return out

    return asyncio.run(run())


def test_felder_direkt_speichern() -> None:
    store = _store()
    cid = store.save_customer(None, "Siggi", None, None, None)
    oid = od.create_order(store, cid, "Elefant", None, None, None)
    od.add_item(store, oid, None, "Elefant", 2)
    res = _post(store, oid, [{"f": "title", "v": "Weihnachtselefant"}, {"f": "due", "v": "2026-12-20"},
                             {"f": "agreed", "v": "8"}, {"f": "customer", "new_name": "Petra"}])
    assert res == [303] * 4
    o = od.order(store, oid)
    assert o["title"] == "Weihnachtselefant" and o["due"] == "2026-12-20" and o["agreed_price"] == 8.0
    assert o["agreed_qty"] == 2 and o["customer_name"] == "Petra"
    # Notiz per fetch (speichert beim Tippen), Antwort JSON statt Weiterleitung
    assert _post(store, oid, [{"f": "note", "v": "Abholung Samstag"}], fetch=True) == [200]
    assert od.order(store, oid)["note"] == "Abholung Samstag"
    # leerer Titel bleibt beim alten, leerer Preis nimmt den festen Preis weg, Geschenk an/aus
    _post(store, oid, [{"f": "title", "v": ""}, {"f": "agreed", "v": ""}, {"f": "gift", "v": "1"}])
    o = od.order(store, oid)
    assert o["title"] == "Weihnachtselefant" and o["agreed_price"] is None and o["gift"] == 1
    _post(store, oid, [{"f": "gift", "v": "0"}, {"f": "customer", "customer_id": ""}])
    o = od.order(store, oid)
    assert not o["gift"] and o["customer_id"] is None
    assert _post(store, oid, [{"f": "closed", "v": "1"}]) == [400]


def test_seite_und_karte() -> None:
    store = _store()
    cid = store.save_customer(None, "Siggi", None, None, None)
    oid = od.create_order(store, cid, "Elefant", None, None, "Siggi & Petra privat")
    od.add_item(store, oid, None, "Elefant", 1)
    html = od.page_order(store, od.order(store, oid))
    assert 'class="onbox"' in html and "Siggi &amp; Petra privat" in html
    assert 'class="tag kset ocust"' in html and 'class="oduef"' in html and "opeb" in html
    assert 'data-tgl="oedit"' not in html  # alles steht direkt auf der Seite: kein „Alles bearbeiten“ mehr bei offenen Aufträgen
    assert 'class="ogiftf"' in html and 'class="ogch"' in html  # Geschenk-Chip im Kopf
    card = od._card(od.order(store, oid), {})
    assert 'class="onl"' in card and "Siggi &amp; Petra privat" in card


def test_geschenk_chip() -> None:
    store = _store()
    cid = store.save_customer(None, "Leona", None, None, None)
    # Auftrag mit vereinbartem Preis (z. B. aus einer Idee): Geschenk trotzdem im Kopf wählbar, mit Rückfrage
    oid = od.create_order(store, cid, "Wolf", None, 12.0, None)
    od.add_item(store, oid, None, "Wolf", 2)
    html = od.page_order(store, od.order(store, oid))
    assert 'class="ogiftf" data-q=' in html and 'name="v" value="1"' in html
    assert _post(store, oid, [{"f": "gift", "v": "1"}], fetch=True) == [200]
    o = od.order(store, oid)
    assert o["gift"] and o["agreed_price"] is None
    html = od.page_order(store, o)
    assert 'class="ogch on"' in html and 'aria-pressed="true"' in html
    assert _post(store, oid, [{"f": "gift", "v": "0"}], fetch=True) == [200]
    assert not od.order(store, oid)["gift"]
    # Eigenbedarf-Kunde: kein Geschenk-Chip
    own = store.save_customer(None, "Ich", None, None, None)
    store._conn.execute("UPDATE customers SET no_billing = 1 WHERE id = ?", (own,))
    o2 = od.create_order(store, own, "Halter", None, None, None)
    assert 'class="ogiftf' not in od.page_order(store, od.order(store, o2))
    # abgeschlossener Auftrag: kein Chip, aber „Alles bearbeiten“
    od.save_order(store, oid, closed=1)
    o = od.order(store, oid)
    if o["state"] in ("billed", "archived"):
        html = od.page_order(store, o)
        assert 'class="ogiftf' not in html and 'data-tgl="oedit"' in html


def test_geschenk_chip_druckseite() -> None:
    from app import pages
    store = _store()
    cid = store.save_customer(None, "Leona", None, None, None)
    import time
    now = time.time()
    jid = store.insert(printer="h2s", task_name="Schild", state="running", status="läuft", start_ts=now, customer_id=cid,
                       quantity=1, created_at=now)
    j = store.get(jid)
    chip = pages.gift_chip(store, j)
    assert 'class="bdg gchip"' in chip and 'data-gift="1"' in chip
    store.update(jid, gift=1)
    chip = pages.gift_chip(store, store.get(jid))
    assert 'gchip on' in chip and 'data-gift="0"' in chip
    # Druck in einem Auftrag: Geschenk gilt am Auftrag, kein Chip
    store.update(jid, gift=None)
    oid = od.create_order(store, cid, "Schild", None, None, None)
    iid = od.add_item(store, oid, None, "Schild", 1)
    store.update(jid, order_item_id=iid)
    assert od.item_of_job(store, store.get(jid))
    assert pages.gift_chip(store, store.get(jid)) == ""
