"""PartsBox-Etiketten: IDs, Größen, Bild, Seite."""
from __future__ import annotations

import io

from PIL import Image

from app import partslabel as pl

PID = "6c0qy8zmaaj8w92zseg5zanng4"


def test_id_und_url() -> None:
    assert pl.clean_id(PID) == PID
    assert pl.clean_id(PID.upper()) == PID
    assert pl.clean_id(f"https://partsbox.com/I{PID}") == PID
    assert pl.clean_id("zu kurz") == "" and pl.clean_id("x" * 40) == ""
    assert pl.url_for(PID) == f"https://partsbox.com/I{PID}"


def test_groessen() -> None:
    for size, px in (("l", (320, 240)), ("s", (240, 160)), ("m", (456, 256))):
        im = Image.open(io.BytesIO(pl.label_png(PID, "MF1/4DCT52R1004F", "1M OHM 1% 100PPM 1/4W", "AXIAL", "Inbox – 27", size, 203)))
        assert im.size == px
    assert pl.clean_size("x") == "l"
    # ohne ID, ohne Text und mit sehr langem Text geht es auch
    pl.label_png("", "", "", "", "", "s")
    pl.label_png(PID, "x" * 300, "y " * 200, "z" * 90, "w" * 90, "l", 203, "d")


def test_seite() -> None:
    html = pl.page({"id": PID, "n": "M3 × 8", "d": "Senkkopf", "s": "s", "c": "3", "em": "d"})
    assert "30 × 20 mm" in html and "40 × 30 mm" in html and "export/partsbox.png" in html
    assert html.count("&amp;dpi=203") >= 1 and "niimbluelib" in html
    assert pl.page({"s": "kaputt", "c": "abc"})


def test_routen() -> None:
    import asyncio
    import tempfile
    from pathlib import Path

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from app.db import Store
    from app.web import setup_routes

    async def run() -> None:
        d = Path(tempfile.mkdtemp())
        store = Store(d / "t.db")
        app = web.Application()
        (d / "images").mkdir(exist_ok=True)
        setup_routes(app, store, d / "images", None)
        async with TestClient(TestServer(app)) as c:
            r = await c.get(f"/partsbox/label?id={PID}&n=Test&s=s", allow_redirects=False)
            assert r.status == 302 and r.headers["Location"] == f"../partsbox-label?id={PID}&n=Test&s=s"
            r = await c.get(f"/partsbox-label?id={PID}&n=Test&s=s")
            assert r.status == 200 and "export/partsbox.png" in await r.text()
            r = await c.get(f"/export/partsbox.png?id={PID}&n=Test&s=s&dpi=203")
            assert r.status == 200 and r.content_type == "image/png"
            assert Image.open(io.BytesIO(await r.read())).size == (240, 160)

    asyncio.run(run())


def test_druckseite() -> None:
    html = pl.print_page({"id": PID, "n": "x", "s": "m", "c": "3"})
    assert "size:57mm 32mm" in html and ".p:last-of-type" in html and html.count('class="p"') == 3 and "window.print" in html
    assert "data-urls" in pl.page({"s": "l"}) and "data-urls" not in pl.page({"s": "m"})


def test_eigene_groesse() -> None:
    assert pl.dims("c", "89", "36") == (89.0, 36.0)
    assert pl.dims("c", "x", "1") == (50.0, 10.0)  # ungültig/zu klein: Standard bzw. Grenzwert
    assert pl.dims("m") == (57.0, 32.0)
    im = Image.open(io.BytesIO(pl.label_png(PID, "BAT54S", "Diode", "SOT23", "box13-12", "c", 203, "n", (89.0, 36.0))))
    assert im.size == (711, 288)
    html = pl.print_page({"id": PID, "s": "c", "w": "54", "h": "25"})
    assert "size:54mm 25mm" in html and "w=54" in html
    assert 'value="54"' in pl.page({"s": "c", "w": "54", "h": "25"})


def test_druckrand() -> None:
    html = pl.print_page({"id": PID, "s": "m", "pm": "3", "px": "-1", "py": "0.5"})
    assert "width:46.31mm" in html and "left:4.34mm" in html  # 3 mm Rand: kleiner (Faktor 26/32), mittig, 1 mm nach links
    assert "nf=1" in html and "pm" not in pl.print_page({"id": PID, "s": "m"}).split("<style>")[0]
    assert pl.adjust({"pm": "99", "px": "x"}) == (8.0, 0.0, 0.0)
    assert 'id="pbm"' in pl.page({"s": "m"}) and 'id="pbprint"' in pl.page({"s": "m"})
