"""Diskret-Modus (Auge): Kostenkacheln der Druckliste ganz weg statt verwischt, Zustand übersteht Neuladen (Cookie).

Aufruf: python -m pytest tests
"""

import asyncio
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app.db import Store  # noqa: E402
from app.ui import CSS  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _store():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    now = time.time()
    store.insert(printer="h2s", task_name="Vase", state="done", status="fertig", start_ts=now - 3600,
                 end_ts=now, weight_g=50, filament_g=50, created_at=now)
    return store, tmp


async def _get(store, tmp, cookies):
    app = web.Application()
    setup_routes(app, store, tmp / "img", SimpleNamespace(connected=False))
    async with TestClient(TestServer(app), cookies=cookies) as client:
        return await (await client.get("/")).text()


def test_kacheln_ausblendbar() -> None:
    store, tmp = _store()
    html = asyncio.run(_get(store, tmp, {}))
    assert '<div class="kpis jk hidepriv">' in html
    assert '<span class="calc hidepriv">' in html  # Zeile Kosten pro Drucker
    assert ".priv .hidepriv{display:none!important}" in CSS
    assert 'class="priv"' not in html


def test_auge_bleibt_nach_neuladen() -> None:
    store, tmp = _store()
    html = asyncio.run(_get(store, tmp, {"pl_priv": "1"}))
    assert 'class="priv"' in html
    store.set_setting("show_raw", "0")
    html = asyncio.run(_get(store, tmp, {"pl_priv": "1"}))
    assert 'class="noraw priv"' in html
    html = asyncio.run(_get(store, tmp, {"pl_priv": "0"}))
    assert 'class="noraw"' in html
