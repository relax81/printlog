"""Aufträge: Abschnitt „Privat“, Priorität (🔥 Eilig / normal / 💤 Wenn Zeit) und ⏸ Wartet.

Aufruf: python -m pytest tests
"""

import asyncio
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app import printplan as pp  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _setup(store: Store) -> dict[str, int]:
    kunde = store.save_customer(None, "Anna", None, None, None)
    ich = store.save_customer(None, "Ich", None, None, None)
    store._conn.execute("UPDATE customers SET no_billing = 1 WHERE id = ?", (ich,))
    mid = mdl.create_model(store, "Vase")
    ids = {
        "kunde": od.create_order(store, kunde, "Für Anna"),
        "geschenk": od.create_order(store, kunde, "Geschenk für Anna", gift=True),
        "eigen": od.create_order(store, ich, "Werkstatt"),
        "vorrat": od.create_order(store, None, "Vorrat"),
    }
    for oid in ids.values():
        it = od.add_item(store, oid, None, "Teil", 2, est_min=60, per_plate=1)
        assert it
        od.set_planned(store, oid, True)
    ids["mid"] = mid
    return ids


def test_privat_geschenk_folgt_kunde() -> None:
    store = _store()
    ids = _setup(store)
    by = {o["id"]: o for o in od.all_orders(store)}
    assert not by[ids["kunde"]]["private"]
    assert not by[ids["geschenk"]]["private"]  # Geschenk an echten Kunden bleibt bei den Kunden
    assert by[ids["eigen"]]["private"] and by[ids["vorrat"]]["private"]
    html = od.page_orders(store)
    i_priv = html.index('class="oprivh"')
    assert html.index("Für Anna") < i_priv < html.index("Werkstatt")
    assert html.index("Geschenk für Anna") < i_priv


def test_prioritaet_sortiert_board_und_zeitstrahl() -> None:
    store = _store()
    ids = _setup(store)
    a = od.create_order(store, store.save_customer(None, "Bert", None, None, None), "Eilt", None)
    od.add_item(store, a, None, "Teil", 1, est_min=30, per_plate=1)
    od.set_priority(store, a, 1)
    od.set_priority(store, ids["kunde"], -1)
    html = od.page_orders(store)
    assert html.index("Eilt") < html.index("Geschenk für Anna") < html.index("Für Anna<")
    assert "🔥" in html and "💤" in html
    plans = pp._plan_items(store)[0]
    order = list(dict.fromkeys(p["oid"] for p in plans))
    assert order[0] == a and order[-1] == ids["kunde"]
    assert order.index(ids["geschenk"]) < order.index(ids["eigen"])  # ohne Termin: Kunden vor Privatem


def test_pause_mit_und_ohne_datum() -> None:
    store = _store()
    ids = _setup(store)
    oid = ids["kunde"]
    od.set_pause(store, oid, "", None)
    o = od.order(store, oid)
    assert o["paused"] and o["pause_reason"] == "Filament"
    assert "opause" in od.page_orders(store) and "opause" in od.page_order(store, o)
    plans, _m, _j, paused = pp._plan_items(store)
    assert paused == 1 and oid not in {p["oid"] for p in plans}
    now = time.time()
    store.insert(printer="h2s", task_name="alt", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                 cost_total=1.0, cost_work=0.0, filament_g=5.0, quantity=1, created_at=now)
    d = pp.build(store, now - 3600, now + 7 * 86400, now=now)
    assert d["paused"] == 1

    # mit Datum: erst ab diesem Tag eingeplant
    until = date.today() + timedelta(days=3)
    od.set_pause(store, oid, "Filament rot", until.isoformat())
    d = pp.build(store, now - 3600, now + 14 * 86400, now=now)
    bars = [b for r in d["rows"] for b in r["bars"] if b["kind"] == "plan" and b["oid"] == oid]
    start_day = pp._deadline(until.isoformat()) - 86400
    assert bars and all(b["s"] >= start_day for b in bars) and bars[0]["wait"] == "Filament rot"

    # Datum erreicht → Pause vorbei
    assert not od.pause_active({**od.order(store, oid)}, today=until)
    # Druck startet → Pause vorbei
    it = od.order(store, oid)["items"][0]["id"]
    j = store.insert(printer="h2s", task_name="Teil", state="printing", status="läuft", start_ts=time.time() + 1,
                     cost_total=0.0, cost_work=0.0, filament_g=0.0, quantity=1, created_at=time.time())
    od.link(store, j, it)
    assert not od.order(store, oid)["paused"]
    od.resume(store, oid)
    assert od.order(store, oid)["paused_at"] is None


def test_route_flag() -> None:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from app.web import setup_routes

    store = _store()
    ids = _setup(store)
    tmp = Path(tempfile.mkdtemp())

    async def run() -> list[tuple[int, str]]:
        app = web.Application()
        (tmp / "img").mkdir(exist_ok=True)
        setup_routes(app, store, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            out = []
            for data in ({"do": "prio", "prio": "1", "back": "orders"},
                         {"do": "pause", "reason": "PETG", "until": "", "back": f"order?id={ids['kunde']}"},
                         {"do": "resume", "back": "https://evil.example"}):
                r = await c.post(f"/orders/{ids['kunde']}/flag", data=data, allow_redirects=False)
                out.append((r.status, r.headers.get("Location", "")))
            return out

    res = asyncio.run(run())
    assert res[0] == (303, "../../orders")
    assert res[1] == (303, f"../../order?id={ids['kunde']}")
    assert res[2] == (303, "../../orders")
    o = od.order(store, ids["kunde"])
    assert o["priority"] == 1 and not o["paused"]
