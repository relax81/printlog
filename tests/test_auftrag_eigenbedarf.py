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


def test_fertig_zeigt_schaetzung_vorher_als_vergleich() -> None:
    store = _store()
    cid = store.save_customer(None, "Ich", None, None, None, no_billing=True)
    oid = od.create_order(store, cid, "Hirsch", None, None, None)
    it = od.add_item(store, oid, None, "Hirsch", 1, est_min=60, est_g=30.0, est_cost=2.0)
    now = time.time()
    j = store.insert(printer="h2s", task_name="Hirsch", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost_total=3.0, cost=0.5, cost_filament=1.5, cost_printer=1.0, cost_work=0.0, filament_g=40.0,
                     quantity=1, created_at=now)
    od.link(store, j, it)
    html = od.page_order(store, od.order(store, oid))
    assert "Schätzung vorher" in html and "Geschätzt, ganzer Auftrag" not in html
    assert "echt +1,00 €" in html and "+10 g" in html


def test_platte_zeigt_echte_werte_nach_druck() -> None:
    store = _store()
    oid = od.create_order(store, None, "Hirsch", None, None, None)
    it = od.add_item(store, oid, None, "Hirsch", 1, n_plates=2)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Beine", "est_min": 360, "est_g": 131, "est_cost": 2.4},
                                  {"plate": 2, "name": "Kopf", "est_min": 600, "est_g": 197, "est_cost": 6.39}])
    now = time.time()
    j = store.insert(printer="h2s", task_name="Hirsch_Beine", state="done", status="fertig", start_ts=now - 7 * 3600, end_ts=now,
                     cost_total=3.1, cost=0.6, cost_filament=1.7, cost_work=0.0, filament_g=152.0, quantity=1, created_at=now)
    od.link_to(store, j, it, 1)
    html = od.page_order(store, od.order(store, oid))
    assert 'class="pv real"' in html and "152 g" in html and 'class="pv est"' in html
    assert "Schätzung, noch nie gedruckt" in html  # Kopf: weiter nur Schätzung
    # Umschalter Kosten/Rohkosten: beide Werte stehen da, CSS blendet einen aus
    assert 'class="cvsw"' in html and '<span class="cv t">3,10 €</span>' in html and '<span class="cv r"' in html and ">2,30 €</span>" in html
