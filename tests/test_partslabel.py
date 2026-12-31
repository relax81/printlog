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


def test_qr_etikett() -> None:
    assert pl.dims("q") == (24.0, 24.0) and "r" not in pl.SIZES
    assert pl.clean_kind(None, "q") == "t" and pl.clean_kind(None, "l") == "" and pl.clean_kind("o", "l") == "o" and pl.clean_kind("x", "l") == ""
    assert pl.adjust({"s": "q"})[0] == 0.3 and pl.adjust({"s": "b"})[0] == 0.3 and pl.adjust({"s": "m"})[0] == 2.0
    for kind in ("t", "o"):
        im = Image.open(io.BytesIO(pl.label_png(PID, "M3 x 8", "", "", "", "q", 600, "n", None, True, kind, "M3 × 8")))
        assert im.size == (567, 567)
    pl.label_png("", "x" * 300, "", "", "", "q", 203, "n", None, False, "t", "y" * 300)  # ohne ID, sehr langer Text
    assert pl.module_mm(pl.dims("q"), "o") > pl.module_mm(pl.dims("q"), "t") > 0.3
    html = pl.page({"id": PID, "s": "q", "n": "M3 x 8"})
    assert 'name="k"' in html and "checked" in html and "QR-Modul" in html and "k=t" in html
    assert "dpi=600" in pl.print_page({"id": PID, "s": "q"})
    assert html.index('name="k"') < html.index("</form>")  # die Auswahl gehört ins Formular


def test_bandgroesse_brother():
    assert pl.dims("b") == (18.0, 30.0)
    assert pl.PAGE_MM["b"] == (24.0, 30.0)
    assert pl.clean_kind(None, "b") == "t"


def test_groessenwechsel():
    a = pl.resolve_size({"cs": "q", "s": "l", "k": "t", "pm": "0.3"})
    assert a["s"] == "l" and "k" not in a and "pm" not in a
    a = pl.resolve_size({"cs": "q", "k": "o"})  # „Vorschau aktualisieren“: Größe und Art bleiben
    assert a["s"] == "q" and a["k"] == "o"
    assert pl.resolve_size({"s": "m"})["s"] == "m"  # alte Adressen / Erweiterung
    html = pl.page({"id": "a" * 26, "cs": "q", "s": "b"})
    assert 'name="cs" value="b"' in html and 'type="hidden" name="s"' not in html
