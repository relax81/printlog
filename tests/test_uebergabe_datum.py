"""Übergabe mit Datum und Uhrzeit: wird gespeichert, angezeigt und lässt sich nachträglich ändern.

Aufruf: python -m pytest tests
"""

import asyncio
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app.db import Store  # noqa: E402
from app.pages import _deal_box, _ho_menu, csv_rows  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _store():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    kunde = store.save_customer(None, "Kundin", None, None)
    now = time.time()
    jid = store.insert(printer="h2s", task_name="Vase", state="done", status="fertig", start_ts=now - 7200,
                       end_ts=now - 3600, cost_total=2.0, customer_id=kunde, quantity=2, created_at=now)
    return store, tmp, jid


async def _post(store, tmp, path, data):
    app = web.Application()
    setup_routes(app, store, tmp / "img", None)
    async with TestClient(TestServer(app)) as client:
        r = await client.post(path, data=data, allow_redirects=False)
        return r.status


def _job(store, jid):
    return next(j for j in store.list_jobs(limit=100) if j["id"] == jid)


def test_schnell_uebergeben_merkt_zeitpunkt() -> None:
    store, tmp, jid = _store()
    before = time.time()
    assert asyncio.run(_post(store, tmp, f"/api/jobs/{jid}/handover", {"qty": "rest"})) == 200
    j = _job(store, jid)
    assert j["delivered"] == 2 and j["handed_ts"] >= before - 1
    label, tone, title, items = _ho_menu(j)
    today = datetime.now()
    assert label == f"übergeben {today.day}.{today.month}." and tone == "ok"
    assert title.startswith("Übergeben am ") and today.strftime("%H:%M") in title[-6:]
    assert any(i[0] == "Datum ändern …" for i in items)


def test_uebergabe_mit_uhrzeit_und_nachtraeglich_aendern() -> None:
    store, tmp, jid = _store()
    asyncio.run(_post(store, tmp, f"/api/jobs/{jid}/handover", {"qty": "1", "date": "2026-11-20T17:45", "note": "Büro"}))
    h = store.handovers(jid)[0]
    assert datetime.fromtimestamp(h["ts"]) == datetime(2026, 11, 20, 17, 45) and h["note"] == "Büro"
    status = asyncio.run(_post(store, tmp, f"/api/handovers/{h['id']}/edit", {"when": "2026-11-21T09:05", "note": ""}))
    assert status == 303
    h = store.handovers(jid)[0]
    assert datetime.fromtimestamp(h["ts"]) == datetime(2026, 11, 21, 9, 5) and h["note"] is None

    j = _job(store, jid)
    label, _, title, _ = _ho_menu(j)
    assert label == "1/2 übergeben" and "zuletzt am 21.11.26 09:05" in title
    html = _deal_box(j, store.handovers(jid), store.payments(jid))
    assert "21.11.26 <small>09:05</small>" in html and f"api/handovers/{h['id']}/edit" in html
    assert 'value="2026-11-21T09:05"' in html

    rows = csv_rows(store, {})
    col = rows[0].index("Übergeben am")
    row = next(r for r in rows[1:] if r[0] == jid)
    assert row[col] == "21.11.26 09:05"


def test_nur_datum_bleibt_wie_bisher() -> None:
    store, tmp, jid = _store()
    asyncio.run(_post(store, tmp, f"/api/jobs/{jid}/handover", {"qty": "rest", "date": "2026-11-20"}))
    assert datetime.fromtimestamp(store.handovers(jid)[0]["ts"]) == datetime(2026, 11, 20, 12, 0)
