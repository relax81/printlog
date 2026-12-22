"""Zubehör: Foto + Notiz in der Liste, Entnehmen per Scan (A-…), Etiketten, Scan eines eingelagerten Drucks.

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

from app import extras as zk  # noqa: E402
from app import storage as lg  # noqa: E402
from app.db import Store  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _run(fn):
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")

    async def go():
        app = web.Application()
        setup_routes(app, store, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            return await fn(store, c)
    return asyncio.run(go())


def test_notiz_foto_knopf_entnehmen_etikett() -> None:
    async def fn(store, c):
        aid = zk.save_accessory(store, None, name="Ring", stock=10, note="25 mm")
        a = zk.accessory(store, aid)
        lst = lg.page_storage(store, None, None)
        assert 'name="acc_note__%d"' % aid in lst and "athumb add" in lst and "Alle Etiketten" in lst
        # Notiz per Listen-Speichern ändern
        form = {f"acc_name__{aid}": "Ring", f"acc_note__{aid}": "30 mm x 2"}
        r = await c.post("/storage", data=form, allow_redirects=False)
        assert r.status == 303 and zk.accessory(store, aid)["note"] == "30 mm x 2"
        # Scan-Link → Entnehmen-Karte
        r = await c.get(f"/go?q=A-{a['code']}&s=1", allow_redirects=False)
        assert r.headers["Location"] == f"item?c={a['code']}&scan=1"
        html = await (await c.get(f"/item?c={a['code']}&scan=1")).text()
        assert "Entnehmen (Stk.)" in html and "30 mm x 2" in html
        r = await c.post("/storage/item", data={"id": str(aid), "take": "3", "scan": "1"}, allow_redirects=False)
        assert r.headers["Location"].endswith("saved=took") and zk.accessory(store, aid)["stock"] == 7
        # Etiketten
        png = await (await c.get(f"/export/item/{a['code']}.png")).read()
        pdf = await (await c.get("/export/zubehoer.pdf")).read()
        assert png[:4] == b"\x89PNG" and pdf[:4] == b"%PDF"
    _run(fn)


def test_scan_eingelagerter_druck_fuehrt_zum_lagerort() -> None:
    async def fn(store, c):
        kiste = lg.location_by_name(store, "Kiste 1")
        now = time.time()
        jid = store.insert(printer="p1s", task_name="Halter", state="done", status="fertig", start_ts=now - 3600,
                           end_ts=now, cost_total=1.0, quantity=3, created_at=now)
        lg.assign_jobs(store, [jid], kiste)
        code = store._conn.execute("SELECT code FROM jobs WHERE id=?", (jid,)).fetchone()[0]
        loc = lg.location(store, kiste)["code"]
        r = await c.get(f"/go?q=PL-{code}&s=1", allow_redirects=False)
        assert r.headers["Location"] == f"loc?c={loc}&scan=1"
        r = await c.get(f"/go?q=PL-{code}", allow_redirects=False)
        assert r.headers["Location"] == f"job?id={jid}"
    _run(fn)
