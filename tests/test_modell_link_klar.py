"""Druckseite: der Modell-Link (MakerWorld …) ist als solcher erkennbar, auch als Pille oben."""

import asyncio
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app.db import Store  # noqa: E402
from app.pages import link_chip, link_site  # noqa: E402
from app.web import setup_routes  # noqa: E402


def test_seitenname() -> None:
    assert link_site("https://makerworld.com/de/models/123") == "MakerWorld"
    assert link_site("https://www.printables.com/model/1") == "Printables"
    assert link_site("https://www.example.org/x") == "example.org"
    assert link_site("D:\\ordner") == "" and link_site(None) == ""
    assert link_chip({"project_url": "javascript:alert(1)"}) == ""


def _page(url: str, title: str | None) -> str:
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    now = time.time()
    jid = store.insert(printer="h2s", task_name="Wolf", state="done", status="fertig", start_ts=now - 7200,
                       end_ts=now - 3600, cost_total=1.0, created_at=now, project_url=url, project_title=title)

    async def get() -> str:
        app = web.Application()
        setup_routes(app, store, tmp / "img", None)
        async with TestClient(TestServer(app)) as client:
            r = await client.get(f"/job?id={jid}")
            return await r.text()
    return asyncio.run(get())


def test_druckseite_zeigt_makerworld() -> None:
    html = _page("https://makerworld.com/de/models/42", "Christmas Wolf Decoration")
    assert 'class="bdg mwb" href="https://makerworld.com/de/models/42" target="_blank"' in html
    assert "🌐 MakerWorld" in html
    assert '<h3 style="margin-top:16px">MakerWorld</h3>' in html
    assert '<h3 style="margin-top:16px">Auftrag</h3>' not in html
