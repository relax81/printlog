"""Zahlungshistorie: Sammelbuchungen zusammenfassen, Bon zum Zahlungstag, Quittung.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import bulkpay as bp  # noqa: E402
from app import export, payhist  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> tuple[Store, int, list[int]]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "Kundin", None, None)
    now = time.time()
    ids = [store.insert(printer="h2s", task_name=f"Druck {i}", state="done", status="fertig", start_ts=now - 86400 * (10 - i),
                        end_ts=now, cost_total=1.0, customer_id=cid, quantity=1, created_at=now, final_price=p)
           for i, p in enumerate((5.0, 10.0, 3.0))]
    return store, cid, ids


def test_gruppen() -> None:
    store, cid, ids = _store()
    t0 = time.time() - 5 * 86400
    store.add_payment(ids[0], 2.0, t0, "bar")
    # Sammelbuchung mit Kennung
    r = bp.book(store, cid, ids, 16.0, "oldest", "tip", False, None, "für alles")
    # ältere Sammelbuchung ohne Kennung: gleiche Notiz, fast gleiche Zeit
    store.add_payment(ids[1], 1.0, t0 + 100, "alt")
    store.add_payment(ids[2], 1.0, t0 + 101, "alt")
    groups = payhist.group(store.payment_history(cid))
    assert [len(g["items"]) for g in groups] == [3, 2, 1]
    assert groups[0]["batch"] and groups[0]["total"] == 16.0
    assert sorted(p["id"] for p in groups[0]["items"]) == sorted(r["payments"])
    html = payhist.view(store, {"customer": str(cid)})
    assert "Zahlung für 3 Posten" in html and "export/quittung.png?ids=" in html and "asof=" in html
    from app.customer import page_customer
    page = page_customer(store, cid)
    assert 'class="card tl' in page and "Zahlung für 3 Posten" in page and "export/quittung.png?ids=" in page


def test_bon_zum_zahlungstag_und_quittung() -> None:
    store, cid, ids = _store()
    t0 = time.time() - 5 * 86400
    from datetime import datetime
    d = datetime.fromtimestamp(t0)
    t0 = datetime(d.year, d.month, d.day, 10).timestamp()
    store.add_payment(ids[0], 2.0, t0)
    store.add_payment(ids[0], 3.0, t0 + 86400)
    store.add_handover(ids[0], 1, t0 + 3600)  # später am selben Tag übergeben: zählt zum Stand des Tages
    data = export.collect(store, store.get(ids[0]), Path(tempfile.mkdtemp()), asof=t0)
    assert data["paid"] == 2.0 and data["open"] == 3.0 and len(data["payments"]) == 1
    assert data["delivered"] == 1
    assert export.bon_png(data, "kunde")[:4] == b"\x89PNG"
    full = export.collect(store, store.get(ids[0]), Path(tempfile.mkdtemp()))
    assert full["paid"] == 5.0 and full["open"] == 0
    r = bp.book(store, cid, ids[1:], 13.0, "oldest", "tip", False, None, None)
    png = export.receipt_png(store, store.payment_history(ids=r["payments"]), Path(tempfile.mkdtemp()))
    assert png[:4] == b"\x89PNG"
