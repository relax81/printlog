"""Lager als Heimat des Vorrats, Lagerort-Seite mit allem, was dort liegt, Fotos für Zubehör.

Aufruf: python -m pytest tests
"""

import asyncio
import io
import sys
import tempfile
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import FormData, web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402
from PIL import Image  # noqa: E402

from app import archive  # noqa: E402
from app import extras as zk  # noqa: E402
from app import storage as lg  # noqa: E402
from app.db import Store  # noqa: E402
from app.pages import FILTER_KEYS, page_jobs  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _store() -> tuple[Store, Path]:
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    return store, tmp


def _job(store: Store, name: str, qty: int = 1) -> int:
    now = time.time()
    return store.insert(printer="p1s", task_name=name, state="done", status="fertig", start_ts=now - 3600, end_ts=now,
                        cost_total=1.0, quantity=qty, created_at=now)


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 40, 40)).save(buf, "JPEG")
    return buf.getvalue()


async def _client_call(store: Store, tmp: Path, fn):
    app = web.Application()
    setup_routes(app, store, tmp / "img", None)
    async with TestClient(TestServer(app)) as client:
        return await fn(client)


def test_vorrat_wohnt_im_lager() -> None:
    store, tmp = _store()
    cid = store.customer_by_name("Tom")
    teil = _job(store, "Figur", 6)
    assert store.set_split(teil, [{"customer_id": cid, "qty": 2}]) is None
    html = lg.page_storage(store, "drucke", None)
    # Kacheln des Vorrats, „Abgeben …“ mit Daten fürs Fenster, Tab heißt „Drucke & Vorrat“
    assert "Im Vorrat" in html and "Wert (Kosten)" in html and "spgive" in html and "data-give=" in html
    assert "Drucke &amp; Vorrat" in html or "Drucke & Vorrat" in html
    # Druckliste: „Vorrat“ ist nur noch ein Link ins Lager, alte Adresse leitet um
    f = {k: None for k in FILTER_KEYS}
    lst = page_jobs(store, f, True)
    assert 'href="storage?tab=drucke&amp;f=free"' in lst and 'data-view="stock"' not in lst

    async def go(client):
        r = await client.get("/?view=stock", allow_redirects=False)
        return r.status, r.headers.get("Location")
    status, where = asyncio.run(_client_call(store, tmp, go))
    assert status == 303 and where == "storage?tab=drucke&f=free"


def test_lagerort_seite_zeigt_alles() -> None:
    store, tmp = _store()
    kiste = lg.location_by_name(store, "Kiste 3")
    frei, kunde = _job(store, "Schlüsselanhänger", 10), _job(store, "Halter", 2)
    store.update(kunde, customer_id=store.customer_by_name("Anna"))
    _job(store, "Woanders")
    lg.assign_jobs(store, [frei, kunde], kiste)
    zk.save_accessory(store, None, name="Ring", stock=-3, location_id=kiste)
    loc = lg.location(store, kiste)
    html = lg.page_location(store, loc, None)
    assert "Schlüsselanhänger" in html and "Halter" in html and "Woanders" not in html and "Ring" in html
    assert "verfügbar" in html and "für Kunden" in html and "fehlt für reservierte Stück" in html
    assert "Verschieben" in html and "Lagerort bearbeiten" in html

    # Kurzadresse aus dem Chip (loc?id=…) führt zur festen Adresse
    async def go(client):
        r = await client.get(f"/loc?id={kiste}", allow_redirects=False)
        r2 = await client.get("/loc?id=999", allow_redirects=False)
        return r.headers.get("Location"), r2.headers.get("Location")
    a, b = asyncio.run(_client_call(store, tmp, go))
    assert a == f"loc?c={loc['code']}" and b == "storage?tab=orte"


def test_zubehoer_foto_hochladen_und_entfernen() -> None:
    store, tmp = _store()
    aid = zk.save_accessory(store, None, name="Magnet", icon="🧲", stock=5)
    code = zk.accessory(store, aid)["code"]

    async def up(client, data: bytes, name: str = "m.jpg", ctype: str = "image/jpeg"):
        fd = FormData()
        fd.add_field("id", str(aid))
        fd.add_field("photo", data, filename=name, content_type=ctype)
        r = await client.post("/storage/item/photos", data=fd, allow_redirects=False)
        return r.headers.get("Location")

    where = asyncio.run(_client_call(store, tmp, lambda c: up(c, _jpeg())))
    first = zk.accessory(store, aid)["image"]
    assert where == f"../../item?c={code}&saved=1" and first and (tmp / "img" / first).is_file()
    # Foto erscheint auf der Artikelseite, im Inventar und beim Zuordnen
    assert f"images/{first}" in lg.page_item(store, zk.accessory(store, aid), None)
    assert f"images/{first}" in zk.inventory_rows(store)
    jid = _job(store, "Halter")
    assert f"images/{first}" in zk.picker(store, store.get(jid))

    # Kein Bild → Hinweis, altes Foto bleibt
    where = asyncio.run(_client_call(store, tmp, lambda c: up(c, b"kein bild", "x.txt", "text/plain")))
    assert where.endswith("saved=nophoto") and zk.accessory(store, aid)["image"] == first

    # Ersetzen löscht die alte Datei
    time.sleep(1.1)
    asyncio.run(_client_call(store, tmp, lambda c: up(c, _jpeg())))
    second = zk.accessory(store, aid)["image"]
    assert second != first and not (tmp / "img" / first).exists() and (tmp / "img" / second).is_file()

    # Entfernen
    async def rm(client):
        fd = FormData()
        fd.add_field("id", str(aid))
        fd.add_field("remove", "1")
        await client.post("/storage/item/photos", data=fd, allow_redirects=False)
    asyncio.run(_client_call(store, tmp, rm))
    assert not zk.accessory(store, aid)["image"] and not (tmp / "img" / second).exists()


def test_zubehoer_loeschen_entfernt_foto_und_backup_kennt_es() -> None:
    store, tmp = _store()
    aid = zk.save_accessory(store, None, name="Kette", stock=5)
    (tmp / "img" / "acc_1_1.jpg").write_bytes(_jpeg())
    zk.save_accessory(store, aid, image="acc_1_1.jpg")
    # Sicherung (ZIP) enthält das Foto; fehlt es im ZIP, meldet die Prüfung es als fehlend
    out = tmp / "b.zip"
    archive.build_zip(store, tmp / "img", out)
    assert "images/acc_1_1.jpg" in zipfile.ZipFile(out).namelist()
    assert archive.unpack(out, tmp / "u1")["missing"] == []
    (tmp / "img" / "acc_1_1.jpg").rename(tmp / "weg.jpg")
    archive.build_zip(store, tmp / "img", out)
    assert archive.unpack(out, tmp / "u2")["missing"] == ["acc_1_1.jpg"]
    (tmp / "weg.jpg").rename(tmp / "img" / "acc_1_1.jpg")

    async def delete(client):
        await client.post("/storage", data={f"acc_name__{aid}": "Kette", f"acc_del__{aid}": "1"}, allow_redirects=False)
    asyncio.run(_client_call(store, tmp, delete))
    assert not zk.accessory(store, aid) and not (tmp / "img" / "acc_1_1.jpg").exists()


def test_zubehoer_offene_drucke_oben_und_montiert_knopf() -> None:
    store, tmp = _store()
    aid = zk.save_accessory(store, None, name="Ring", icon="⭕", stock=10)
    code = zk.accessory(store, aid)["code"]
    jid = _job(store, "Offener Halter", 2)
    zk.add_extra(store, jid, aid, 1, True)
    html = lg.page_item(store, zk.accessory(store, aid), None)
    assert ("warten auf" in html or "wartet auf" in html) and f"api/jobs/{jid}/mounted?back=item?c={code}" in html

    async def go(client):
        r = await client.post(f"/api/jobs/{jid}/mounted?back=item?c={code}", data={"mounted": "2"}, allow_redirects=False)
        return r.headers.get("Location")

    where = asyncio.run(_client_call(store, tmp, go))
    assert where == f"../../../item?c={code}#uses"
    assert zk.reserved(store).get(aid, 0) == 0 and zk.accessory(store, aid)["stock"] == 8
    assert "warten auf" not in lg.page_item(store, zk.accessory(store, aid), None)
