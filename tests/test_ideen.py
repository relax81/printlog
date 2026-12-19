"""Ideen (Merkliste): anlegen, Tags/Kunden, Kosten Roh → Kosten → Preis, Auftrag daraus, Teilen-Link, Seiten."""
from __future__ import annotations

import tempfile
from pathlib import Path

from app import calc
from app import ideas as idx
from app import orders as od
from app.customer import page_customer
from app.db import Store


def _store() -> Store:
    s = Store(Path(tempfile.mkdtemp()) / "t.db")
    s.set_setting("margin1_name", "Privat")
    s.set_setting("margin1_pct", "30")
    s.set_material_price("PLA", "type", 20.0)
    s.set_material_price("PETG", "type", 25.0)
    return s


def _mw() -> dict:
    return idx.data_from_makerworld(calc.demo_sample("https://makerworld.com/de/models/1"))


def test_tags_und_quelle() -> None:
    assert idx.parse_tags("Geschenk, kinder ,geschenk;#Deko") == ["Geschenk", "kinder", "Deko"]
    assert idx.source_of("https://makerworld.com/de/models/1") == "MakerWorld"
    assert idx.source_of("https://www.printables.com/model/5") == "Printables"
    assert idx.source_of("https://example.org/x") == "example.org"
    assert idx.url_in("Schau mal: https://makerworld.com/de/models/12-drache. Cool") == "https://makerworld.com/de/models/12-drache"


def test_bild_aus_seite() -> None:
    html = '<meta property="og:image" content="https://img.example/a.jpg"><title>X</title>'
    assert idx.og_image(html) == "https://img.example/a.jpg"
    assert idx.og_image('{"coverUrl":"https:\\u002F\\u002Fcdn.example\\u002Fc.png"}') == "https://cdn.example/c.png"


def test_anlegen_kunden_und_kosten() -> None:
    s = _store()
    lena = s.save_customer(None, "Lena", None, None, 10, False)
    eigen = s.save_customer(None, "Eigenbedarf", None, None, None, True)
    i = idx.add(s, "https://makerworld.com/de/models/1", "Glocken", None, _mw(), "Notiz", "Weihnachten, Geschenk", [lena])
    it = idx.get(s, i)
    assert it["source"] == "MakerWorld" and it["tags"] == ["Weihnachten", "Geschenk"] and [c["name"] for c in it["customers"]] == ["Lena"]
    c = idx.costs(s, it)
    assert c["grams"] > 100 and c["minutes"] == 220
    assert 0 < c["raw"] <= c["cost"] and c["price"] >= c["cost"] and "Lena" in c["margin"]  # Kundenmarge geht vor
    idx.set_customers(s, i, [])
    assert "Privat" in idx.costs(s, idx.get(s, i))["margin"]  # ohne Kunde: allgemeine Marge
    idx.set_customers(s, i, [eigen])
    assert idx.costs(s, idx.get(s, i))["price"] is None  # Keine Abrechnung: nur Roh + Kosten
    assert idx.count_open(s) == 1 and idx.for_customer(s, eigen)[0]["id"] == i


def test_von_hand() -> None:
    s = _store()
    i = idx.add(s, "https://www.printables.com/model/5", "Vase", None, idx.manual_data(120, 50))
    c = idx.costs(s, idx.get(s, i))
    assert c["minutes"] == 120 and c["grams"] == 50 and c["raw"] > 0
    assert idx.costs(s, idx.get(s, idx.add(s, None, "Nur Titel"))) is None


def test_auftrag_aus_idee() -> None:
    s = _store()
    lena = s.save_customer(None, "Lena", None, None, 10, False)
    i = idx.add(s, "https://makerworld.com/de/models/1", "Glocken", "idea-x.jpg", _mw(), None, None, [lena])
    oid = idx.to_order(s, i)
    o = od.order(s, oid)
    assert o["customer_id"] == lena and o["title"] == "Glocken" and o["agreed_price"] > 0
    item = o["items"][0]
    assert item["url"] == "https://makerworld.com/de/models/1" and item["thumb"] == "idea-x.jpg" and item["calc"]
    it = idx.get(s, i)
    assert it["state"] == "order" and it["order_id"] == oid and idx.count_open(s) == 0
    j = idx.add(s, "https://example.org/x", "Ohne Werte")  # ohne Kalkulation: Position mit Link
    o2 = od.order(s, idx.to_order(s, j))
    assert o2["customer_id"] is None and o2["items"][0]["url"] == "https://example.org/x"


def test_seiten() -> None:
    s = _store()
    lena = s.save_customer(None, "Lena", None, None, 10, False)
    i = idx.add(s, "https://makerworld.com/de/models/1", "Glocken", None, _mw(), "Für Lena", "Deko", [lena])
    idx.add(s, None, "Kabelhalter", tags="Büro")
    html = idx.page(s)
    assert "Glocken" in html and "Kabelhalter" in html and "Roh" in html and "idlg" in html
    assert "Kabelhalter" not in idx.page(s, tag="Deko")
    assert "Glocken" in idx.page(s, customer_id=lena) and "Kabelhalter" not in idx.page(s, customer_id=lena)
    assert "Preis" not in idx.cost_box(idx.costs(s, idx.get(s, i)), show_price=False)
    assert "igh" in idx.page(s, sort="cust")
    assert "💡" in od.page_orders(s) and 'href="ideas"' in od.page_orders(s)
    assert "Liebäugelt mit" in page_customer(s, lena)
    idx.update(s, i, state="gone")
    assert "Glocken" in idx.page(s, archive=True) and "Glocken" not in idx.page(s)
    idx.delete(s, i)
    assert idx.get(s, i) is None


def test_installierbar_service_worker_und_manifest() -> None:
    import asyncio
    import json as _json
    import tempfile
    from pathlib import Path

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from app.web import setup_routes

    s = _store()
    tmp = Path(tempfile.mkdtemp())

    async def run() -> tuple[int, str, str, dict]:
        app = web.Application()
        (tmp / "img").mkdir(exist_ok=True)
        setup_routes(app, s, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            r = await c.get("/sw.js")
            m = await c.get("/manifest.webmanifest")
            return r.status, r.headers.get("Content-Type", ""), await r.text(), _json.loads(await m.text())

    st, ct, js, man = asyncio.run(run())
    assert st == 200 and "javascript" in ct and "fetch" in js
    assert man["share_target"]["action"] == "/ideas/share" and man["scope"] == "/"
    assert {"192x192", "512x512"} <= {i["sizes"] for i in man["icons"]}


def test_daten_vom_lesezeichen() -> None:
    import json as _json

    design = {"title": "Opossum", "instances": [
        {"id": 1, "isDefault": True, "prediction": 3600, "extention": {"modelInfo": {
            "compatibility": {"devProductName": "P1S"},
            "plates": [{"name": "P1", "prediction": 3600, "filaments": [{"type": "PLA", "usedG": 20, "color": "#ff0000"}]}]}}}]}
    title, data = idx.data_from_page("https://makerworld.com/de/models/9", _json.dumps(design))
    assert title == "Opossum" and data and data["plates"][0]["minutes"] == 60
    assert idx.data_from_page("https://example.com/x", _json.dumps(design)) == (None, None)
    assert idx.data_from_page("https://makerworld.com/de/models/9", "kaputt") == (None, None)
    s = _store()
    i = idx.add(s, "https://makerworld.com/de/models/9", "Opossum")
    assert idx.by_url(s, "https://makerworld.com/de/models/9") == i and idx.by_url(s, "https://x.y/") is None


def test_android_schnittstelle() -> None:
    """Stabile Schnittstelle für die Android-App: Skript holen, Daten schicken, Seite zum Öffnen bekommen."""
    import asyncio
    import json as _json
    import tempfile
    from pathlib import Path

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from app.web import setup_routes

    s = _store()
    tmp = Path(tempfile.mkdtemp())
    design = {"title": "Opossum", "instances": [
        {"id": 1, "isDefault": True, "prediction": 3600, "extention": {"modelInfo": {
            "plates": [{"name": "P1", "prediction": 3600, "filaments": [{"type": "PLA", "usedG": 20}]}]}}}]}

    async def run() -> tuple:
        app = web.Application()
        (tmp / "img").mkdir(exist_ok=True)
        setup_routes(app, s, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            info = await (await c.get("/api/share/v1")).json()
            r = await c.get("/api/share/v1/extract.js")
            js = await r.text()
            p1 = await (await c.post("/api/share/v1", data={"url": "https://makerworld.com/de/models/9", "t": "x",
                                                            "d": _json.dumps(design)})).json()
            p2 = await (await c.post("/api/share/v1", data={"url": "https://makerworld.com/de/models/9", "t": "x"})).json()
            p3 = await (await c.post("/api/share/v1", data={"text": "Nur ein Text"})).json()
            return info, r.headers.get("Content-Type", ""), js, p1, p2, p3

    info, ct, js, p1, p2, p3 = asyncio.run(run())
    assert info["share"] == 1 and "javascript" in ct
    assert js.startswith("(function(force)") and js.endswith(")(false)") and "__NEXT_DATA__" in js
    assert p1["open"] == f"ideas?open={p1['id']}" and p2["id"] == p1["id"]  # gleicher Link → dieselbe Idee
    assert (idx.get(s, p1["id"]) or {}).get("title") == "Opossum"
    assert p3["open"].startswith("ideas?add=")


def test_lesezeichen_nutzt_gleiches_skript() -> None:
    import json as _json

    html = idx.page(_store())
    assert "__BMF__" not in html and _json.dumps(idx._BOOKMARKLET) in html
    assert idx._one_line(idx.EXTRACT_JS) in idx._BOOKMARKLET and idx._one_line(idx.EXTRACT_JS) in idx.extract_script()


def test_bild_als_data_url() -> None:
    """Die App schickt das im Browser geladene Bild mit (imgdata), weil der Bildserver printlog oft sperrt."""
    import asyncio
    import base64
    import io
    import tempfile
    from pathlib import Path

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from PIL import Image

    from app.web import setup_routes

    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(buf, "PNG")
    data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    s = _store()
    tmp = Path(tempfile.mkdtemp())
    assert idx.image_from_data_url("data:text/plain;base64,eA==", tmp, "x") is None
    assert idx.image_from_data_url("data:image/png;base64,kaputt", tmp, "x") is None

    async def run() -> dict:
        app = web.Application()
        (tmp / "img").mkdir(exist_ok=True)
        setup_routes(app, s, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            return await (await c.post("/api/share/v1", data={"url": "https://example.com/m/1", "t": "Teil",
                                                              "img": "https://cdn.invalid/x.png", "imgdata": data_url})).json()

    r = asyncio.run(run())
    img = (idx.get(s, r["id"]) or {}).get("image")
    assert img and (tmp / "img" / img).exists()


def test_lesezeichen_post_mit_bild() -> None:
    import asyncio
    import base64
    import io
    import tempfile
    from pathlib import Path

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from PIL import Image

    from app.web import setup_routes

    buf = io.BytesIO()
    Image.new("P", (20, 20), 3).save(buf, "GIF")
    s = _store()
    tmp = Path(tempfile.mkdtemp())

    async def run() -> tuple[int, str]:
        app = web.Application()
        (tmp / "img").mkdir(exist_ok=True)
        setup_routes(app, s, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            r = await c.post("/ideas/page", allow_redirects=False, data={
                "url": "https://example.com/m/2", "t": "Gif", "imgdata": "data:image/gif;base64," + base64.b64encode(buf.getvalue()).decode()})
            return r.status, r.headers.get("Location", "")

    st, loc = asyncio.run(run())
    iid = int(loc.rsplit("=", 1)[1])
    assert st == 303 and (idx.get(s, iid) or {}).get("image")


def test_veraltete_seitendaten_werden_ignoriert() -> None:
    import json as _json

    design = {"id": 1, "title": "Elefant", "instances": [{"id": 5, "isDefault": True, "prediction": 600,
                                                          "instanceFilaments": [{"type": "PLA", "usedG": 9}]}]}
    assert idx.data_from_page("https://makerworld.com/de/models/2-gta", _json.dumps(design)) == (None, None)
    assert idx.data_from_page("https://makerworld.com/de/models/1-elefant", _json.dumps(design))[0] == "Elefant"


def test_filamente_nach_farbe() -> None:
    d = {"plates": [{"on": True, "fil": [{"type": "PLA", "color": "#000000", "grams": 100}, {"type": "PLA", "color": "#FF00AA", "grams": 10}]},
                    {"on": True, "fil": [{"type": "PLA", "color": "#000000", "grams": 28}]},
                    {"on": False, "fil": [{"type": "PETG", "color": "#FFFFFF", "grams": 99}]}]}
    fl = idx.filaments(d)
    assert [(x["color"], x["grams"]) for x in fl] == [("#000000", 128), ("#FF00AA", 10)]
    html = idx.fil_chips({"fil": fl})
    assert "128 g" in html and "#FF00AA" in html


def test_teilen_diagnose() -> None:
    """/api/share/v1/last zeigt, was beim letzten Teilen ankam (Bildfehler aus dem Browser), ohne Bilddaten."""
    import asyncio
    import tempfile
    from pathlib import Path

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from app.web import setup_routes

    s = _store()
    tmp = Path(tempfile.mkdtemp())

    async def run() -> tuple[dict, dict]:
        app = web.Application()
        (tmp / "img").mkdir(exist_ok=True)
        setup_routes(app, s, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            before = await (await c.get("/api/share/v1/last")).json()
            await c.post("/api/share/v1", data={"url": "https://example.com/m/3", "t": "X", "img": "https://cdn.invalid/a.jpg",
                                                "imgerr": "Failed to fetch", "d": "", "imgdata": ""})
            return before, await (await c.get("/api/share/v1/last")).json()

    before, last = asyncio.run(run())
    assert before == {"none": True}
    assert last["imgerr"] == "Failed to fetch" and last["imgdata_bytes"] == 0 and last["image_saved"] is False
