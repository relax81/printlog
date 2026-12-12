"""Auftragsseite: Eigenbedarf ohne Preis/Gewinn, Preis aus echten Kosten sobald alles gedruckt.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import orders as od  # noqa: E402
from app import plates as pl  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _order(store: Store, cid: int | None) -> tuple[int, int]:
    """Auftrag mit einer Platte, Slicer-Schätzung 2 €, echter Druck kostet 3 €."""
    oid = od.create_order(store, cid, "Hirsch", None, None, None)
    it = od.add_item(store, oid, None, "Hirsch", 1, n_plates=1)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Körper", "est_min": 60, "est_cost": 2.0}])
    now = time.time()
    j = store.insert(printer="h2s", task_name="Hirsch", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost_total=3.0, cost=0.5, cost_filament=1.5, cost_printer=1.0, cost_work=0.0, filament_g=40.0,
                     quantity=1, created_at=now)
    od.link_to(store, j, it, 1)
    return oid, j


def test_preis_aus_echten_kosten_wenn_alles_gedruckt() -> None:
    store = _store()
    cid = store.save_customer(None, "Kunde", None, None, 50.0)
    oid, _ = _order(store, cid)
    o = od.order(store, oid)
    est = od.estimate(o)
    assert est["actual"] and abs(est["price"] - 4.5) < 1e-6  # 3 € echte Kosten + 50 %
    assert od.price_label(o, est) == "echte Kosten + Kundenmarge"


def test_eigenbedarf_ohne_preis_und_gewinn_mit_rohkosten() -> None:
    store = _store()
    cid = store.save_customer(None, "Ich", None, None, None)
    store._conn.execute("UPDATE customers SET no_billing = 1 WHERE id = ?", (cid,))
    store._conn.commit()
    oid, _ = _order(store, cid)
    o = od.order(store, oid)
    assert od.price_of(o)[0] is None
    html = od.page_order(store, o)
    assert "Gewinn -" not in html and "Gewinn " + chr(8722) not in html and "Preis und Gewinn" not in html and "Rohkosten" in html and "Eigenbedarf" in html
    assert "2,00 €" in html  # Rohkosten = Filament 1,50 + Strom 0,50


def test_kunde_ohne_marge_zeigt_rohkosten_klein() -> None:
    store = _store()
    cid = store.save_customer(None, "Freund", None, None, None)
    oid, _ = _order(store, cid)
    html = od.page_order(store, od.order(store, oid))
    assert "echte Kosten, ohne Marge" in html and "Rohkosten 2,00 €, ohne Drucker" in html
    assert "mit Kundenmarge" not in html
