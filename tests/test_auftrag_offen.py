"""Aufträge in „Offen“: eine Zeile pro laufendem Auftrag, Anzahlung, Projekt aus einem Auftrag.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app import pages  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _job(store: Store, name: str, qty: int = 4, mid: int | None = None, ago: float = 3600) -> int:
    now = time.time()
    return store.insert(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - ago,
                        end_ts=now - ago + 3600, cost_total=2.0, cost_work=0.0, filament_g=40.0, quantity=qty,
                        model_id=mid, model_state="auto" if mid else None, created_at=now)


def _setup():
    store = _store()
    cid = store.save_customer(None, "Lena", None, None, 50)
    mid = mdl.create_model(store, "Lochwand-Haken")
    oid = od.create_order(store, cid, "Lochwand-Set", None, None, None)
    it = od.add_item(store, oid, mid, None, 6)
    od.add_item(store, oid, None, "Schild", 2)
    return store, cid, mid, oid, it


def test_auftragsdrucke_nicht_einzeln_offen() -> None:
    store, cid, mid, oid, it = _setup()
    a, b = _job(store, "Lochwand-Haken", 3, mid), _job(store, "Lochwand-Haken", 3, mid)
    for j in (a, b):
        od.link(store, j, it)
    loose = _job(store, "Handyständer", 1)
    store.assign_customer([loose], cid)
    ja = store.get(a)
    assert ja["in_order"] == oid and not pages.billable(ja)
    assert pages.billable(store.get(loose))
    # nur der lose Druck ist offen, die Auftragsdrucke nicht
    ids = {j["id"] for j in store.list_jobs(pending="1")}
    assert loose in ids and a not in ids and b not in ids
    c = next(c for c in store.customers() if c["id"] == cid)
    assert c["open_n"] == 1
    html = pages._todo_view(store, {})
    assert "Lochwand-Set" in html and "6 von 8 Stück gedruckt" in html and "in laufenden Aufträgen" in html
    assert html.count('class="or') == 2  # eine Auftragszeile + der lose Druck
    # Druckseite verweist auf den Auftrag
    assert "Lochwand-Set" in od.order_note(store, ja) and f"order?id={oid}" in od.order_note(store, ja)


def test_anzahlung_wird_beim_abrechnen_gebucht() -> None:
    store, cid, mid, oid, it = _setup()
    jobs = [_job(store, "Lochwand-Haken", 3, mid) for _ in range(2)]
    for j in jobs:
        od.link(store, j, it)
    od.add_deposit(store, oid, 10.0, note="bar")
    assert [d["amount"] for d in od.deposits(store, oid)] == [10.0]
    o = od.order(store, oid)
    assert "Anzahlung" in od.deposit_box(store, o, f"orders/{oid}") and "10,00 € angezahlt" in od.todo_row(store, {**o, "deposits": od.deposits(store, oid)})
    od.save_order(store, oid, agreed_price=25.0)
    target, err = od.bill(store, oid)
    assert not err
    p = store.get(target)
    assert p["kind"] == "project" and p["paid"] == 10.0 and p["final_price"] == 25.0
    assert p["quantity"] == 8  # Summe der Positionen (6 + 2), nicht 1
    assert od.deposits(store, oid) == []
    # jetzt läuft alles über das Projekt: offen mit 15 €
    assert pages.billable(p) and abs(pages.amount_due(p) - p["paid"] - 15.0) < 0.01
    assert not store.get(jobs[0])["in_order"]
    # Karte zeigt den echten Preis, Projektseite den Auftrag
    assert "25,00" in od._card(od.order(store, oid), {})
    assert f"order?id={oid}" in od.job_chip(store, p)


def test_projekt_bilden_vor_abrechnung_gehoert_zum_auftrag() -> None:
    store, cid, mid, oid, it = _setup()
    jobs = [_job(store, "Lochwand-Haken", 3, mid) for _ in range(2)]
    for j in jobs:
        od.link(store, j, it)
    pid = store.create_project(jobs, name="Set", customer_id=cid)
    p = store.get(pid)
    assert p["in_order"] == oid and not pages.billable(p)
    assert pid not in {j["id"] for j in store.list_jobs(pending="1")}
    assert f"order?id={oid}" in od.job_chip(store, p)
    target, _ = od.bill(store, oid)
    assert target == pid and pages.billable(store.get(pid))
