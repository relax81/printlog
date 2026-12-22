"""Rohkosten (nur Filament + Strom) klein unter den Kosten, per Einstellung abschaltbar.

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
from app.pages import raw_cost  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _store():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    now = time.time()
    jid = store.insert(printer="h2s", task_name="Vase", state="done", status="fertig", start_ts=now - 3600,
                       end_ts=now, weight_g=50, filament_g=50, created_at=now)
    store.update(jid, cost=0.25, cost_filament=1.00, cost_printer=0.75, cost_total=2.00)
    return store, tmp, jid


async def _run(store, tmp, steps):
    app = web.Application()
    setup_routes(app, store, tmp / "img", SimpleNamespace(connected=False))
    out = []
    async with TestClient(TestServer(app)) as client:
        for method, path, data in steps:
            r = await (client.post(path, data=data, allow_redirects=False) if method == "POST" else client.get(path))
            out.append(await r.text())
    return out


def test_rohkosten_wert() -> None:
    assert raw_cost({"cost": 0.25, "cost_filament": 1.0, "cost_printer": 0.75, "cost_total": 2.0}) == 1.25
    assert raw_cost({"cost": None, "cost_filament": None}) == 0


def test_anzeige_und_abschalten() -> None:
    store, tmp, jid = _store()
    liste, detail, stats = asyncio.run(_run(store, tmp, [("GET", "/", None), ("GET", f"/job?id={jid}", None),
                                                          ("GET", "/stats", None)]))
    for html in (liste, detail, stats):
        assert 'class="noraw"' not in html
    assert "roh 1,25 €" in liste and "Rohkosten 1,25 €" in liste
    assert "Rohkosten 1,25 €" in detail and "Rohkosten 1,25 €" in stats

    # Ansicht speichern ohne Häkchen: aus, die Zeilen werden per Klasse „noraw“ ausgeblendet
    _, liste, settings = asyncio.run(_run(store, tmp, [("POST", "/settings", {"detail_tab": "ov", "show_tips": "1"}), ("GET", "/", None),
                                                       ("GET", "/settings", None)]))
    assert store.settings().get("show_raw") == "0"
    assert 'class="noraw"' in liste
    assert 'name="show_raw" value="1">' in settings

    # wieder an
    asyncio.run(_run(store, tmp, [("POST", "/settings", {"detail_tab": "ov", "show_raw": "1"})]))
    assert store.settings().get("show_raw") is None


def test_erklaerungen_abschalten() -> None:
    """Einstellung „ⓘ-Erklärungen anzeigen“: aus → Klasse „notips“ blendet alle ⓘ aus."""
    store, tmp, _ = _store()
    page, = asyncio.run(_run(store, tmp, [("GET", "/", None)]))
    assert "class=\"notips\"" not in page
    _, page, settings = asyncio.run(_run(store, tmp, [("POST", "/settings", {"detail_tab": "ov", "show_raw": "1"}), ("GET", "/", None),
                                                      ("GET", "/settings", None)]))
    assert store.settings().get("show_tips") == "0"
    assert 'class="notips"' in page
    assert 'name="show_tips" value="1">' in settings
    asyncio.run(_run(store, tmp, [("POST", "/settings", {"detail_tab": "ov", "show_raw": "1", "show_tips": "1"})]))
    assert store.settings().get("show_tips") is None
