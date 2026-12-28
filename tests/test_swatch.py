"""Swatch-Etiketten: Link, Bild 40 × 30 mm, Tab, Export (PNG/PDF/ZIP), Markierung „gedruckt“."""
from __future__ import annotations

import asyncio
import json
import time
import io
import tempfile
import zipfile
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from app import filametrics as fm
from app import swatch as sw
from app.db import Store

MID = "2f5be2be-db11-5c98-82ed-e42a581b28c1"
MID2 = "0a1b2c3d-1111-5222-8333-444455556666"


def _store() -> tuple[Store, Path]:
    d = Path(tempfile.mkdtemp())
    return Store(d / "t.db"), d


def _fill(store: Store) -> None:
    fm.save_rolls(store, [
        {"id": "a", "mid": MID, "type": "PLA", "brand": "Bambu Lab", "name": "PLA Basic", "color_name": "Jade White", "color": "#FFFFFF", "g": 500.0},
        {"id": "b", "mid": MID, "type": "PLA", "brand": "Bambu Lab", "name": "PLA Basic", "color_name": "Jade White", "color": "#FFFFFF", "g": 250.0},
        {"id": "c", "mid": MID2, "type": "PETG", "brand": "JAYO", "name": "PETG", "color_name": "Sehr langer Farbname Dunkelblau Metallic", "color": "#112233", "g": 0.0},
        {"id": "d", "type": "PLA", "brand": "Alt", "g": 10.0},  # alter Cache ohne Material-ID
    ])


def test_link_und_id() -> None:
    assert sw.mat_url(MID.upper()) == f"https://app.myfilametrics.com/materials/{MID}"
    assert sw.mat_url("quatsch") == ""
    assert sw.mid_from_text(f"https://app.myfilametrics.com/materials/{MID}?x=1") == MID
    assert sw.mid_from_text("nix") == ""


def test_materialien_gruppiert() -> None:
    store, _ = _store()
    _fill(store)
    m = {x["mid"]: x for x in sw.materials(store)}
    assert set(m) == {MID, MID2}
    assert m[MID]["g"] == 750.0 and m[MID]["rolls"] == 2 and m[MID2]["rolls"] == 0
    sw.remember(store, {"mid": "9" * 8 + "-1111-5222-8333-444455556666", "brand": "X", "type": "PLA", "name": "n", "color_name": "c", "color": ""})
    assert len(sw.materials(store)) == 3


def test_etikett_40x30_und_qr_lesbar() -> None:
    store, _ = _store()
    _fill(store)
    for m in sw.materials(store):
        im = Image.open(io.BytesIO(sw.label_png(m, "2026-12-24")))
        assert im.size == (472, 354) and round(im.info["dpi"][0]) == 300
    # QR passt in die Höhe und lässt Platz für Text
    assert len(sw._qr.matrix(sw.mat_url(MID), "L")) <= 37


def test_seite_und_export() -> None:
    from app.web import setup_routes

    store, d = _store()
    store.set_setting("language", "de")
    _fill(store)

    async def run() -> tuple[str, str, int, bytes, bytes, bytes, str]:
        app = web.Application()
        (d / "images").mkdir(exist_ok=True)
        setup_routes(app, store, d / "images", None)
        async with TestClient(TestServer(app)) as c:
            page = await (await c.get(f"/filament?tab=labels&u=https://app.myfilametrics.com/materials/{MID}")).text()
            png = await c.get(f"/export/swatch/{MID}.png?date=2026-12-24")
            pdf = await (await c.get(f"/export/swatches.pdf?ids={MID}&ids={MID2}")).read()
            zp = await (await c.get(f"/export/swatches.zip?ids={MID}&ids={MID2}")).read()
            r = await c.post("/filament/labels/done", data={"ids": [MID], "date": "2026-12-24"}, allow_redirects=False)
            page2 = await (await c.get("/filament?tab=labels")).text()
            miss = await c.get("/export/swatch/" + "0" * 8 + "-0000-0000-0000-000000000000.png")
            return page, page2, png.status, await png.read(), pdf, zp, f"{r.status}{miss.status}"

    page, page2, st, png, pdf, zp, codes = asyncio.run(run())
    assert st == 200 and Image.open(io.BytesIO(png)).size == (472, 354)
    assert "swb1" in page and "static/niimbluelib.min.js" in page and "rollCheck" in page
    assert Image.open(io.BytesIO(sw.label_png({"mid": MID, "brand": "B", "type": "PLA", "color_name": "x"}, "2026-12-24", 203))).size == (320, 240)
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") >= 2 and b"113.38" in pdf and len(zipfile.ZipFile(io.BytesIO(zp)).namelist()) == 2
    assert codes == "303404"
    assert "swr hl" in page and MID in page and "Jade White" in page and "kein Bestand" in page
    assert "gedruckt am 24.12.2026" in page2


def test_swatch_tag_lesen_und_filtern() -> None:
    import asyncio as _a

    store, d = _store()
    store.set_setting("language", "de")
    store.set_setting(sw.TAG_KEY, json.dumps({"ts": 0, "full_ts": time.time(), "full_v": sw.FULL_VER}))  # Vollabgleich war gerade erst
    _fill(store)
    d1, d2 = "11111111-1111-5111-8111-111111111111", MID
    api = [{"id": d1, "name": "n", "brand": {"name": "NurTag"}, "material_type": {"abbreviation": "PLA"}, "color_name": "Rot",
            "primary_color": "ff0000ff", "tags": [{"name": "swatch", "display_name": "Swatch"}]},
           {"id": d2, "name": "n", "tags": [{"name": "swatch"}]},
           {"id": MID2, "name": "x", "tags": [{"name": "matte"}]}]

    class FakeClient:
        def __init__(self, *a: object) -> None: ...

        async def pages(self, path: str, params: dict) -> list:
            assert path == "/api/materials/in-use"
            return api

    orig = fm.Client
    fm.Client = FakeClient  # type: ignore[misc]
    try:
        (d / "k").mkdir()
        fm.set_key(d, "ak_test1234567890abcd")
        assert _a.run(sw.sync_tags(store, None, d)) is True
    finally:
        fm.Client = orig  # type: ignore[misc]
    m = {x["mid"]: x for x in sw.materials(store)}
    assert m[d1]["swatch"] and m[d1]["rolls"] == 0 and m[d1]["brand"] == "NurTag"  # Tag, aber kein Bestand: erscheint trotzdem
    assert m[MID]["swatch"] and not m[MID2]["swatch"]
    assert not sw.tags_due(store)
    html = sw.page(store, "http://x/")
    assert 'data-sw="1"' in html and "Swatch da, neues Etikett fehlt" in html and "NurTag" in html


def test_seite_wartet_nicht_auf_filametrics() -> None:
    """Der Tab erscheint sofort; die Swatch-Tags werden im Hintergrund gelesen."""
    import asyncio as _a
    import time as _t

    from app.web import setup_routes

    store, d = _store()
    store.set_setting("language", "de")
    _fill(store)
    store.set_setting(sw.TAG_KEY, json.dumps({"ts": 0, "full_ts": time.time(), "full_v": sw.FULL_VER}))
    (d / "images").mkdir()
    fm.set_key(d, "ak_test1234567890abcd")
    new = "22222222-2222-5222-8222-222222222222"

    class Slow:
        def __init__(self, *a: object) -> None: ...

        async def pages(self, path: str, params: dict) -> list:
            await _a.sleep(1.5)
            return [{"id": new, "name": "n", "tags": [{"name": "Swatch"}]}]

    orig = fm.Client
    fm.Client = Slow  # type: ignore[misc]

    async def run() -> tuple[float, str, str]:
        app = web.Application()
        setup_routes(app, store, d / "images", None)
        async with TestClient(TestServer(app)) as c:
            t0 = _t.time()
            first = await (await c.get("/filament?tab=labels")).text()
            took = _t.time() - t0
            await _a.sleep(2.2)
            return took, first, await (await c.get("/filament?tab=labels")).text()

    try:
        took, first, later = _a.run(run())
    finally:
        fm.Client = orig  # type: ignore[misc]
    assert took < 1.0 and "wird gelesen" in first and new not in first
    assert new in later and "wird gelesen" not in later


def test_tags_schnell_und_vollstaendig() -> None:
    import asyncio as _a

    store, d = _store()
    d1, d2 = "11111111-1111-5111-8111-111111111111", "33333333-3333-5333-8333-333333333333"
    calls: list[str] = []
    tag = [{"name": "Swatch"}]

    class C:
        def __init__(self, *a: object) -> None: ...

        async def pages(self, path: str, params: dict) -> list:
            calls.append(path)
            if path.endswith("in-use"):
                return [{"id": d1, "name": "a", "tags": tag}]
            return [{"id": d1, "name": "a", "tags": tag}, {"id": d2, "name": "b", "tags": tag}, {"id": MID2, "name": "c", "tags": []}]

    orig = fm.Client
    fm.Client = C  # type: ignore[misc]
    try:
        fm.set_key(d, "ak_test1234567890abcd")
        assert _a.run(sw.sync_tags(store, None, d, full=True))
        assert set(sw.tagged(store)["items"]) == {d1, d2} and calls == ["/api/materials/in-use", "/api/materials/"]
        calls.clear()
        tag.clear()  # d1 verliert den Tag; d2 (ohne Bestand) bleibt aus dem letzten Stand erhalten
        assert _a.run(sw.sync_tags(store, None, d))
        assert set(sw.tagged(store)["items"]) == {d2} and calls == ["/api/materials/in-use"]
    finally:
        fm.Client = orig  # type: ignore[misc]
    assert not sw.tags_due(store)
    store.set_setting("fm_sync_ts", str(time.time() + 10))  # Rollen neu abgeglichen, Tags älter als 1 h → fällig
    old = sw.tagged(store)
    store.set_setting(sw.TAG_KEY, json.dumps({"ts": time.time() - 4000, "items": old["items"]}))
    assert sw.tags_due(store)


def test_etikett_texte_zusatz_in_sortenzeile() -> None:
    def p(brand: str, typ: str, name: str, tags: list[str] | None = None, color: str = "") -> tuple[str, str]:
        return sw.label_parts({"brand": brand, "type": typ, "name": name, "color_name": color, "tags": tags or []})

    assert p("Acme Lab", "PLA", "AcmeLab PLA Matte Bone White") == ("PLA Matte", "Bone White")  # Hersteller auch ohne Leerzeichen
    assert p("X", "PLA", "pla silk gold") == ("PLA Silk", "gold")  # ohne Groß-/Kleinschreibung
    assert p("X", "ABS", "ABS GF Blue", ["Matte"]) == ("ABS GF", "Blue")  # Name geht vor den Tags
    assert p("X", "PETG", "PETG Black", ["Contains carbon fiber", "Swatch", "Abrasive"]) == ("PETG CF", "Black")  # sonst aus den Tags
    assert p("X", "PLA", "Silver", ["Imitates metal", "Silk", "Bio-based"]) == ("PLA Silk", "Silver")
    assert p("X", "PLA", "Black PLA Plus") == ("PLA+", "Black") and p("X", "PLA", "PLA + Silk Green") == ("PLA+ Silk", "Green")
    assert p("X", "PLA+", "PLA+ 2.0 Red") == ("PLA+ 2.0", "Red")
    assert p("X", "PLA", "PLA Marble") == ("PLA", "Marble")  # die Farbe wird nie leer
    assert p("X", "PLA", "PLA", color="Red") == ("PLA", "Red")
    assert p("X", "PLA", "Display Black") == ("PLA", "Display Black")  # nur ganze Wörter
    assert p("X", "PLA", "Matt Red") == ("PLA Matte", "Red")  # „Matt“ = „Matte“
    assert p("X", "PLA", "Basic Cobalt Blue ™") == ("PLA", "Cobalt Blue")


def test_opened_roll():
    from app import swatch

    assert swatch.opened({"g": 446, "start": 1000})
    assert not swatch.opened({"g": 995, "start": 1000})
    assert not swatch.opened({"g": 0, "start": 1000})
    assert not swatch.opened({"g": 500, "start": None})


def test_label_offset_and_clean_dx():
    import io

    from PIL import Image

    from app import swatch

    assert swatch.clean_dx("1,5") == 1.5 and swatch.clean_dx("99") == 4.0 and swatch.clean_dx("x") == 0.0
    m = {"mid": "2f5be2be-db11-5c98-82ed-e42a581b28c1", "brand": "Brand", "type": "PLA", "color_name": "Red", "color": ""}
    a = Image.open(io.BytesIO(swatch.label_png(m, "2026-12-28", 203))).convert("L").point(lambda v: 255 - v)
    b = Image.open(io.BytesIO(swatch.label_png(m, "2026-12-28", 203, 2.0))).convert("L").point(lambda v: 255 - v)
    assert a.size == b.size and a.getbbox()[0] < b.getbbox()[0]


def test_list_title_shows_modifier(tmp_path):
    from app import swatch

    m = {"brand": "Brand", "type": "PLA", "name": "PLA Translucent Mellow Yellow", "color_name": "Mellow Yellow"}
    assert " ".join(swatch.label_parts(m)) == "PLA Translucent Mellow Yellow"


def test_shared_search():
    from app import search

    hay = search.haystack("Brand", "PLA-SILK", "PLA Silver", ["Silk", "Imitates metal"])
    for q in ("silk silber", "silver silk", "brand pla"):
        assert all(w in hay for w in q.split()), q
    assert "gruen" in search.haystack("Green") and "tuerkis" in search.haystack("Cyan")


def test_full_scan_due_without_full_ts() -> None:
    store, _d = _store()
    store.set_setting(sw.TAG_KEY, json.dumps({"ts": time.time(), "items": {}, "mtags": {}}))
    assert sw.tags_due(store)  # noch nie alle Materialien durchgesehen (Materialien ohne Rolle fehlen sonst)
    store.set_setting(sw.TAG_KEY, json.dumps({"ts": time.time(), "items": {}, "mtags": {}, "full_ts": time.time()}))
    assert sw.tags_due(store)  # Vollabgleich noch mit alter Version (nur 50 Seiten) → neu
    store.set_setting(sw.TAG_KEY, json.dumps({"ts": time.time(), "items": {}, "mtags": {}, "full_ts": time.time(), "full_v": sw.FULL_VER}))
    assert not sw.tags_due(store)


def test_pages_reads_whole_catalog_in_parallel() -> None:
    import asyncio as _a

    from app import filametrics as fm

    seen: list[int] = []

    class C(fm.Client):
        async def get(self, path: str, params: dict | None = None):  # type: ignore[override]
            p = int((params or {})["page"])
            seen.append(p)
            await _a.sleep(0.01)
            return {"data": [{"id": str(p)}], "pagination": {"total_pages": 120}}

    c = C(None, "k")
    assert len(_a.run(c.pages("/x", {}))) == 50  # Standard: höchstens 50 Seiten
    c = C(None, "k")
    c.max_pages, c.parallel = 400, 6
    got = _a.run(c.pages("/x", {}))
    assert len(got) == 120 and {x["id"] for x in got} == {str(i) for i in range(1, 121)}


def test_label_common_variants() -> None:
    def p(name: str, tags: list[str] | None = None, color: str = "") -> tuple[str, str]:
        return sw.label_parts({"brand": "Brand", "type": "PLA", "name": name, "color_name": color, "tags": tags or []})

    assert p("High Speed Matte PLA White") == ("PLA HS Matte", "White")
    assert p("PLA Gray", ["High speed", "Swatch"]) == ("PLA HS", "Gray")
    assert p("PLA Sparkly Blue", ["Glitter", "Swatch"]) == ("PLA Glitter", "Sparkly Blue")
    assert p("PLA Carbon Fiber Black") == ("PLA CF", "Black")
    assert p("PLA Neon Orange") == ("PLA Neon", "Orange")
    assert p("PLA Rainbow", ["Gradual color change"]) == ("PLA", "Rainbow")  # reine Eigenschaft, nicht aufs Etikett
    assert p("PLA Silver", ["Imitates metal", "Industrially compostable", "Swatch"]) == ("PLA", "Silver")


def test_fast_gradient_stays_together() -> None:
    m = {"brand": "ZIRO 3D", "type": "PLA", "name": "Fast Gradient Matte PLA Morandi", "color_name": "", "tags": ["Matte", "Swatch"]}
    assert sw.label_parts(m) == ("PLA Fast Gradient Matte", "Morandi")


def test_known_swatch_without_stock_is_rechecked() -> None:
    import asyncio as _a

    store, d = _store()
    store.set_setting(sw.TAG_KEY, json.dumps({"ts": 0, "full_ts": time.time(), "full_v": sw.FULL_VER, "mtags": {}, "items": {
        "a1111111-1111-5111-8111-111111111111": {"brand": "A", "type": "PLA", "name": "n", "color_name": "x", "color": "", "tags": ["Swatch"]},
        "b2222222-2222-5222-8222-222222222222": {"brand": "B", "type": "PLA", "name": "n", "color_name": "y", "color": "", "tags": ["Swatch"]},
        "c3333333-3333-5333-8333-333333333333": {"brand": "C", "type": "PLA", "name": "n", "color_name": "z", "color": "", "tags": ["Swatch"]},
        "d4444444-4444-5444-8444-444444444444": {"brand": "D", "type": "PLA", "name": "n", "color_name": "w", "color": "", "tags": ["Swatch"]}}}))
    (d / "k").mkdir(exist_ok=True)
    fm.set_key(d, "ak_test1234567890abcd")

    class C:
        def __init__(self, *a: object) -> None: ...

        async def pages(self, path: str, params: dict) -> list:
            return []

        async def get(self, path: str, params: dict | None = None):
            mid = path.rsplit("/", 1)[1]
            if mid.startswith("a"):
                return {"id": mid, "name": "n", "tags": []}  # Tag entfernt
            if mid.startswith("b"):
                raise fm.ApiError(404, "gone")  # Material gelöscht
            if mid.startswith("c"):
                raise fm.ApiError(500, "boom")  # Fehler → alter Stand bleibt
            return {"id": mid, "name": "n", "tags": [{"name": "swatch"}]}  # weiter Swatch

    orig = fm.Client
    fm.Client = C  # type: ignore[misc]
    try:
        assert _a.run(sw.sync_tags(store, None, d)) is True
    finally:
        fm.Client = orig  # type: ignore[misc]
    assert set(sw.tagged(store)["items"]) == {"c3333333-3333-5333-8333-333333333333", "d4444444-4444-5444-8444-444444444444"}


def test_trashed_swatch_material_is_left_out() -> None:
    import asyncio as _a

    store, d = _store()
    gone, kept, stocked = ("e5555555-5555-5555-8555-555555555555", "f6666666-6666-5666-8666-666666666666",
                           "a7777777-7777-5777-8777-777777777777")
    (d / "k").mkdir(exist_ok=True)
    fm.set_key(d, "ak_test1234567890abcd")
    tag = [{"name": "swatch"}]

    class C:
        def __init__(self, *a: object) -> None: ...

        async def pages(self, path: str, params: dict) -> list:
            if path == "/api/materials/in-use":  # mit Rolle, aber im Papierkorb: bleibt
                return [{"id": stocked, "name": "n", "trash": True, "tags": tag}]
            return [{"id": gone, "name": "n", "trash": True, "tags": tag}, {"id": kept, "name": "n", "deleted_at": None, "tags": tag}]

    orig = fm.Client
    fm.Client = C  # type: ignore[misc]
    try:
        assert _a.run(sw.sync_tags(store, None, d, full=True)) is True
    finally:
        fm.Client = orig  # type: ignore[misc]
    assert set(sw.tagged(store)["items"]) == {kept, stocked}
