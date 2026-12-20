"""Kundenseite: Kennzahlen, Aufträge, Filament und öfter gedruckte Modelle eines Kunden.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.customer import page_customer, summarize  # noqa: E402
from app.db import Store  # noqa: E402
from app.pages import page_customers  # noqa: E402

MAT = '[{"slot":1,"type":"PLA","name":"PLA Basic","color":"#1E40FF","grams":%s}]'


def _job(store: Store, cid: int | None, name: str, cost: float = 3.0, ago: float = 3600, **extra) -> int:
    now = time.time()
    fields = dict(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - ago,
                  end_ts=now - ago + 1800, cost_total=cost, cost=cost / 4, cost_filament=cost / 2, cost_printer=cost / 4,
                  kwh=0.1, filament_g=10.0, customer_id=cid, quantity=1, created_at=now, materials=MAT % 10)
    fields.update(extra)
    return store.insert(**fields)


def test_kennzahlen_und_seite() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "Siggi", "per Telefon", None, 80)
    a = _job(store, cid, "Clip", ago=5 * 86400)       # 5,40 €, 15 € bezahlt
    store.add_payment(a, 15.0, ts=time.time() - 2 * 86400)
    _job(store, cid, "Clip", ago=3 * 86400)           # 5,40 € offen
    _job(store, cid, "Hut", gift=1)                   # verschenkt
    b = _job(store, cid, "A", 1.0)
    c = _job(store, cid, "B", 2.0)
    pid = store.create_project([b, c], name="Set", quantity=2)
    store.add_handover(pid, 2)
    _job(store, None, "Fremd")

    d = summarize(store, cid)
    tot = d["tot"]
    assert tot["n"] == 4 and tot["billed"] == 3 and tot["gift_n"] == 1
    assert round(tot["revenue"], 2) == round(15 + 5.4 + 5.4, 2)
    assert round(tot["open"], 2) == 10.8 and round(tot["paid"], 2) == 15.0
    assert tot["prints"] == 5 and round(tot["grams"]) == 50
    assert [m["name"] for m in d["models"]] == ["Clip"]
    assert d["pay_days"] is not None and 2 < d["pay_days"] < 3.1
    assert tot["delivered"] == 2 and tot["qty"] == 5  # Geschenk wird auch übergeben

    html = page_customer(store, cid)
    assert html and "Siggi" in html and "Auf einen Blick" in html and "Öfter gedruckt" in html and "bezahlt +9,60" in html
    assert page_customer(store, 9999) is None
    assert f'href="customer?id={cid}"' in page_customers(store, None)


def test_gewinn_pro_druck() -> None:
    """„Letzte Drucke“ zeigt pro Druck den Gewinn, die Selbstkosten und Trinkgeld; Summe passt zur Kennzahl oben."""
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "Siggi", None, None, 80)
    a = _job(store, cid, "Clip", ago=5 * 86400)       # Preis 5,40 €, 15 € bezahlt → 9,60 € Trinkgeld
    store.add_payment(a, 15.0, ts=time.time() - 2 * 86400)
    _job(store, cid, "Hut", gift=1)                   # verschenkt: kein Gewinn
    d = summarize(store, cid)
    by = {o["job"]["task_name"]: o for o in d["orders"]}
    assert round(by["Clip"]["profit"], 2) == 12.0 and round(by["Clip"]["cost"], 2) == 3.0
    assert by["Hut"].get("profit") is None and round(by["Hut"]["cost"], 2) == 3.0
    assert round(sum(o.get("profit") or 0 for o in d["orders"]), 2) == round(d["tot"]["profit"], 2)
    html = page_customer(store, cid)
    assert "Verlauf" in html and "Gewinn 12,00 €" in html and "Kosten 3,00 €" in html
    assert "inkl. 9,60 € Trinkgeld" in html


def test_eigenbedarf() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "MakerWorld", None, None, no_billing=True)
    _job(store, cid, "Upload")
    html = page_customer(store, cid)
    assert "Eigenbedarf" in html and "Umsatz pro Monat" not in html and "<th" not in html


def test_verlauf_drucke_und_zahlungen() -> None:
    """Verlauf: Druck und Zahlung in einer Liste, Zahlung zeigt Druckdatum und Abstand, kein Gewinn an der Zahlung."""
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "Siggi", None, None, 80)
    a = _job(store, cid, "Clip", ago=5 * 86400)          # 5,40 €
    store.add_payment(a, 2.0, ts=time.time() - 3 * 86400)
    _job(store, cid, "Hut", ago=86400)
    html = page_customer(store, cid)
    assert "Teilzahlung" in html and "nach 2 Tagen" in html and "2,00 € bezahlt am" in html
    assert "noch nicht bezahlt" in html and 'data-f="pay"' in html and "<h3>Letzte Drucke" not in html
    # Liste: Hut (neuer) vor der Zahlung vor Clip
    lst = html[html.index('class="tll"'):]
    assert lst.index("Hut") < lst.index("Teilzahlung") < lst.index("Clip")
    # Eigenbedarf: nur Drucke, kein Filter
    own = store.save_customer(None, "MakerWorld", None, None, no_billing=True)
    _job(store, own, "Upload")
    html = page_customer(store, own)
    assert "Upload" in html and 'data-f="pay"' not in html


def test_verschenkt_aufschluesselung() -> None:
    """Kachel „Verschenkt“ öffnet ein Fenster mit Strom, Filament, Drucker, Zubehör, Arbeit; die Summe passt zur Kachel."""
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "Leona", None, None)
    _job(store, cid, "Box", 4.0, gift=1)                                         # 1 Strom, 2 Filament, 1 Drucker
    k = _job(store, cid, "Kamera", 6.0, gift=1)
    store.update(k, cost=1.0, cost_filament=2.0, cost_printer=1.0, cost_extras=2.0, cost_work=1.5)
    a = _job(store, cid, "A", 2.0)
    b = _job(store, cid, "B", 2.0)
    pid = store.create_project([a, b], name="Set")
    store.update(pid, gift=1)
    _job(store, cid, "Bezahlt", 3.0)

    tot = summarize(store, cid)["tot"]
    assert tot["gift_n"] == 3
    assert round(tot["gift_power"], 2) == 1 + 1 + 1 and round(tot["gift_filament"], 2) == 2 + 2 + 2
    assert round(tot["gift_printer"], 2) == 3 and round(tot["gift_extras"], 2) == 2 and tot["gift_work"] == 1.5
    parts = sum(tot["gift_" + k] for k in ("power", "filament", "printer", "extras", "work"))
    assert round(parts, 2) == round(tot["gift"], 2) == 15.5
    assert round(tot["gift_raw"], 2) == 9.0

    html = page_customer(store, cid)
    assert 'id="giftdlg"' in html and "Abschreibung + Wartung" in html and "15,50" in html
    assert f"./?customer={cid}&amp;todo=verschenkt" in html
