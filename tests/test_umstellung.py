"""Umstellung „Projekte → Aufträge“: Vorschau, Umziehen, Rückgängig; Projektseite leitet um; PL-Nummer am Auftrag.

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

from app import migrate  # noqa: E402
from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402
from app.web import setup_routes  # noqa: E402


def _setup():
    tmp = Path(tempfile.mkdtemp())
    store = Store(tmp / "t.db")
    cid = store.save_customer(None, "Siggi", None, None, None)
    mid = mdl.create_model(store, "Brickman")
    now = time.time()
    ids = []
    for k in range(2):
        ids.append(store.insert(printer="h2s", task_name=f"Brickman {k}", state="done", status="fertig", start_ts=now - 7200 + k,
                                end_ts=now - 3600, cost_total=2.0, filament_g=40.0, quantity=3, model_id=mid,
                                model_state="auto", created_at=now))
    pid = store.create_project(ids, name="Set für Siggi", customer_id=cid)
    store.add_payment(pid, 5.0)
    return store, tmp, pid, ids


async def _get(store, tmp, path):
    app = web.Application()
    (tmp / "img").mkdir(exist_ok=True)
    setup_routes(app, store, tmp / "img", None)
    async with TestClient(TestServer(app)) as client:
        r = await client.get(path, allow_redirects=False)
        return r.status, r.headers.get("Location")


def test_vorschau_umstellen_rueckgaengig() -> None:
    store, tmp, pid, ids = _setup()
    c = migrate.candidates(store)
    assert [x["id"] for x in c] == [pid] and c[0]["customer"] == "Siggi" and c[0]["payments"] == 1 and c[0]["items"] == 1
    assert migrate.apply(store) == 1 and migrate.active(store)
    o = od.all_orders(store)[0]
    assert o["billed_job"] == pid and o["from_project"] == pid and o["state"] in ("billed", "archived")
    assert [(i["label"], i["done"], i["qty"]) for i in o["items"]] == [("Brickman", 6, 6)]
    assert len(store.payments(pid)) == 1 and store.get(ids[0])["customer_id"] == o["customer_id"]
    assert migrate.candidates(store) == []
    od.page_order(store, od.order(store, o["id"]))  # rendert
    # Projektseite leitet zum Auftrag um, ?raw=1 zeigt sie weiter
    st, loc = asyncio.run(_get(store, tmp, f"/job?id={pid}"))
    assert st == 303 and loc == f"order?id={o['id']}"
    assert asyncio.run(_get(store, tmp, f"/job?id={pid}&raw=1"))[0] == 200
    # Rückgängig: Auftrag weg, Drucke wieder ohne Position, Projekt und Zahlung bleiben
    assert migrate.undo(store) == 1 and not migrate.active(store)
    assert od.all_orders(store) == [] and store.get(ids[0])["order_item_id"] is None
    assert store.get(pid) and len(store.payments(pid)) == 1
    assert [x["id"] for x in migrate.candidates(store)] == [pid]


def test_neues_projekt_wird_auftrag_nach_umstellung() -> None:
    store, tmp, pid, ids = _setup()
    migrate.apply(store)
    j = store.insert(printer="h2s", task_name="Haken", state="done", status="fertig", start_ts=time.time(),
                     end_ts=time.time(), cost_total=1.0, quantity=1, created_at=time.time())
    j2 = store.insert(printer="h2s", task_name="Haken", state="done", status="fertig", start_ts=time.time(),
                      end_ts=time.time(), cost_total=1.0, quantity=1, created_at=time.time())
    p2 = store.create_project([j, j2], name="Haken")
    oid = migrate.to_order(store, p2, mark=False)
    assert oid and od.order(store, oid)["billed_job"] == p2 and od.order(store, oid)["from_project"] is None


def test_auftrag_hat_pl_nummer() -> None:
    store, tmp, pid, ids = _setup()
    oid = od.create_order(store, None, "Neu")
    o = od.order(store, oid)
    assert o["code"] and od.code_of(o) == o["code"]
    assert store.find_order_code("pl-" + o["code"].lower()) == oid
    assert asyncio.run(_get(store, tmp, f"/go?q=PL-{o['code']}")) == (303, f"order?id={oid}")
    migrate.apply(store)
    mo = next(x for x in od.all_orders(store) if x.get("from_project"))
    assert od.code_of(mo) == store.get(pid)["code"]  # abgerechnet: Nummer des Projekts (Bons/Etiketten bleiben gültig)


def test_aufgeteiltes_projekt_ohne_kunde_wird_erledigt() -> None:
    """Auftrag aus einem aufgeteilten Projekt (ohne festen Kunden): erledigt, sobald alle Kundenanteile bezahlt und übergeben sind."""
    store, tmp, pid, ids = _setup()
    for pay in store.payments(pid):
        store.delete_payment(pay["id"])
    store.update(pid, quantity=6)
    other = store.save_customer(None, "Andere", None, None, None)
    assert store.set_split(pid, [{"customer_id": other, "qty": 2}]) is None  # Rest liegt im Vorrat
    migrate.apply(store)
    o = next(x for x in od.all_orders(store) if x.get("from_project"))
    assert o["customer_id"] is None and o["state"] == "billed"
    sh = [x for x in store.shares([pid])[pid] if x.get("customer_id") == other][0]
    from app.pages import amount_due
    store.add_payment(sh["id"], amount_due(store.get(sh["id"])) or 0)
    store.add_handover(sh["id"], 2)
    assert od.order(store, o["id"])["state"] == "archived"
