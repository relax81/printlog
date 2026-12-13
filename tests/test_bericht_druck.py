"""Ein PDF für alles: Bericht auch für Druck/Projekt (mit Kosten, Margen, Zahlungen); Kosten-PDF nur noch Umleitung.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import orders as od  # noqa: E402
from app import pages  # noqa: E402
from app import report as rp  # noqa: E402
from tests.test_auftrag_teilen import _exports, _setup  # noqa: E402


def test_bericht_fuer_projekt_mit_geldabschnitten() -> None:
    store, oid = _setup()
    target, _ = od.bill(store, oid)
    store.add_payment(target, 5.0)
    job = store.get(target)
    d = rp.job_data(store, job, Path(tempfile.mkdtemp()), "http://x/")
    titles = [s["title"] for s in d["sections"]]
    assert titles[:2] == ["Kosten", "Preise"] and "Zahlungen" in titles
    assert len(d["rows"]) == 2 and d["avg"] is False
    assert rp.render(d)[:4] == b"%PDF"
    # ohne Preise: keine Geldabschnitte; ohne Status: keine Zahlungen
    assert rp.job_data(store, job, Path(tempfile.mkdtemp()), "http://x/", prices=False)["sections"] == []
    d2 = rp.job_data(store, job, Path(tempfile.mkdtemp()), "http://x/", status=False)
    assert "Zahlungen" not in [s["title"] for s in d2["sections"]]
    # Auftragsbericht nach der Abrechnung trägt dieselben Abschnitte
    o = od.order(store, oid)
    od_d = rp.order_data(store, o, Path(tempfile.mkdtemp()), "http://x/")
    assert [s["title"] for s in od_d["sections"]] == titles


def test_teilen_menue_bericht_statt_kosten_pdf() -> None:
    store, oid = _setup()
    target, _ = od.bill(store, oid)
    page = pages.page_project(store, store.get(target), None)
    items = _exports(page)
    urls = [i[2] for i in items]
    assert f"export/job/{target}.pdf" in urls and not any("kosten.pdf" in u for u in urls)
    rep = next(i for i in items if i[2] == f"export/job/{target}.pdf")
    assert [v[0] for v in rep[6]] == ["full", "raw", "both", "noprice"]


def test_vor_abrechnung_kosten_und_margen() -> None:
    store, oid = _setup()
    o = od.order(store, oid)
    d = rp.order_data(store, o, Path(tempfile.mkdtemp()), "http://x/")
    assert [s["title"] for s in d["sections"]][:1] == ["Kosten"]
    assert rp.render(d)[:4] == b"%PDF"
