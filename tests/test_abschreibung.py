"""Statistik: Treppe „Wo das Geld bleibt“, Eigenbedarf, „Drucker abbezahlt“ und „nach Ziel nur Wartung“.

Aufruf: python -m pytest tests
"""

import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import moneyflow  # noqa: E402
from app.costing import compute, printer_cost  # noqa: E402
from app.db import Store  # noqa: E402
from app.deprec import printer_status  # noqa: E402
from app.stats import page_stats  # noqa: E402

NOW = time.time()


def _store() -> Store:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_printer_rate("p1", purchase_eur=100, life_hours=10, maint_per_1000h=1000)  # 10 €/h + 1 €/h Wartung
    return store


def _job(store: Store, start: float, hours: float, **kw) -> int:
    jid = store.insert(printer="p1", printer_name="P1", task_name="x", state="done", status="fertig",
                       start_ts=start, end_ts=start + hours * 3600, created_at=start, **kw)
    store.update(jid, **compute(store.get(jid), store))
    return jid


def test_druckerkosten_nach_ziel():
    rate = {"purchase_eur": 100, "life_hours": 10, "maint_per_1000h": 1000}
    assert printer_cost(rate, 2) == 22  # 2 h × (10 + 1)
    assert printer_cost(rate, 2, hours_before=9) == 10 + 2  # nur 1 h Abschreibung bis zum Ziel
    assert printer_cost(rate, 2, hours_before=12) == 2  # Ziel erreicht: nur Wartung


def test_nur_wartung_gilt_ab_einschalten():
    store = _store()
    old = _job(store, NOW - 30 * 86400, 12)  # 12 h, Ziel (10 h) schon überschritten
    store.set_setting("deprec_stop", f"{NOW - 86400:.0f}")
    store.update(old, **compute(store.get(old), store))
    assert store.get(old)["cost_printer"] == 132  # vor dem Einschalten: Kosten bleiben
    new = _job(store, NOW - 3600 * 5, 2)
    assert store.get(new)["cost_printer"] == 2  # danach: nur Wartung
    store.set_setting("deprec_stop", None)
    store.update(new, **compute(store.get(new), store))
    assert store.get(new)["cost_printer"] == 22  # Standard aus: volle Kosten


def test_abschreibung_laeuft_ueber_100():
    store = _store()
    _job(store, NOW - 20 * 86400, 4)
    store.set_printer_track("p1", hours_before=8, paid_before=30)
    st = printer_status(store, "p1", store.printer_rates()["p1"], {"p1": 5.0})
    assert round(st["hours"]) == 12 and round(st["pct"]) == 120
    assert st["reached_ts"] is not None and not st["before_reached"]
    assert st["paid"] == 35 and round(st["paid_pct"]) == 35


def test_gruppen_und_treppe():
    store = _store()
    me = store.save_customer(None, "Ich", None, None, None, True)
    kunde = store.save_customer(None, "Kunde", None, None, 50, False)
    _job(store, NOW - 3 * 86400, 1, customer_id=me)
    _job(store, NOW - 2 * 86400, 1, customer_id=kunde)
    _job(store, NOW - 1 * 86400, 1)
    fl = moneyflow.flow(store, NOW - 30 * 86400, NOW + 60)
    g = fl["groups"]
    assert g["eigen"]["n"] == 1 and g["kunden"]["n"] == 1 and g["none"]["n"] == 1
    assert round(g["eigen"]["dep"], 2) == 10 and round(g["eigen"]["maint"], 2) == 1
    assert fl["billed"]["n"] == 1
    html = page_stats(store, "month")
    assert "Wo das Geld bleibt" in html and "Wofür gedruckt" in html and "Kunden-Rangliste" in html
    assert "Drucker abbezahlt" in html and "Gewinn pro Druckstunde" in html
    ov = html.split('data-pane="ov"')[1].split("</section>")[0]
    assert re.search(r"Eigenbedarf</span><b>0,00 €</b>", ov)  # ohne Filament/Strom: nichts echt ausgegeben
    assert "11,00 € Drucker, schon bezahlt" in ov


def test_einstellungen_stunden_laut_drucker():
    from app.web import _save_track

    store = _store()
    _job(store, NOW - 86400, 3)
    store.set_printer_rate("p1", purchase_eur=100, life_hours=10, maint_per_1000h=1000)
    _save_track(store, {"ptotal__p1": "50", "ptotal_shown__p1": "", "paid_before__p1": "12", "deprec_form": "1"})
    r = store.printer_rates()["p1"]
    assert r["hours_before"] == 47 and r["paid_before"] == 12 and r["abs_hide"] == 1  # Häkchen fehlte → aus
    _save_track(store, {"ptotal__p1": "50", "ptotal_shown__p1": "50", "abs_show__p1": "1", "deprec_stop": "1"})
    r = store.printer_rates()["p1"]
    assert r["hours_before"] == 47 and r["abs_hide"] is None  # unverändert bleibt der gespeicherte Startwert
    assert store.settings().get("deprec_stop")


def _three(store: Store) -> None:
    """Wie bei Leif: H2S halb bezahlt, P1S und A1 mini von Kunden vorher (fast) voll bezahlt."""
    store.set_printer_rate("h2s", purchase_eur=1149, life_hours=8000)
    store.set_printer_rate("p1s", purchase_eur=499, life_hours=5000)
    store.set_printer_rate("a1m", purchase_eur=199, life_hours=5000)
    store.set_printer_track("h2s", hours_before=1794, paid_before=377)
    store.set_printer_track("p1s", hours_before=3086, paid_before=499)
    store.set_printer_track("a1m", hours_before=1087, paid_before=209)  # 10 € über dem Kaufpreis


def _names(store: Store) -> None:
    for k in ("h2s", "p1s", "a1m"):
        store.insert(printer=k, printer_name=k.upper(), task_name="x", state="done", status="fertig",
                     start_ts=NOW - 86400, end_ts=NOW - 86400 + 60, created_at=NOW - 86400)


def test_von_kunden_voll_bezahlt_gilt_als_abbezahlt():
    from app.deprec import statuses
    from app.stats_flow import printers_card

    store = _store()
    _three(store)
    _names(store)
    store.set_setting("deprec_share", "off")
    sts = statuses(store)
    assert sts["p1s"]["paid_off"] and sts["p1s"]["pct"] < 100
    card = printers_card(store)
    p1 = card.split("P1S")[1].split('class="p"')[0]
    assert "✓ Von Kunden bezahlt" in p1 and "Bei jetzigem Tempo" not in p1 and "etwa" not in p1


def test_ueberschuss_geht_an_die_anderen():
    from app.deprec import share_surplus, statuses
    from app.stats_flow import printers_card

    store = _store()
    _three(store)
    _names(store)
    sts = statuses(store)  # Standard: gleichmäßig
    assert round(sts["a1m"]["paid_out"], 2) == 10 and round(sts["a1m"]["paid"], 2) == 209
    assert round(sts["h2s"]["paid"], 2) == 387  # einziger offener Drucker bekommt alles
    card = printers_card(store)
    assert "von abbezahlten Druckern" in card and "in die Abzahlung der anderen Drucker" in card

    def st(key, buy, own):
        return {"key": key, "name": key, "buy": buy, "paid_own": own, "paid_in": 0.0, "paid_out": 0.0, "paid_from": []}

    # gleichmäßig: wer voll ist, gibt den Rest weiter
    a, b, c = st("a", 100, 160), st("b", 100, 90), st("c", 100, 0)
    share_surplus([a, b, c], "equal")
    assert round(b["paid"], 2) == 100 and round(c["paid"], 2) == 50 and round(a["paid_out"], 2) == 60
    # nach Restbetrag: alle gleich weit
    a, b, c = st("a", 100, 130), st("b", 100, 70), st("c", 200, 140)
    share_surplus([a, b, c], "rest")
    assert round(b["paid_pct"]) == round(c["paid_pct"]) == 80
    # mehr Überschuss als Bedarf: alle voll, Rest bleibt beim Spender
    a, b = st("a", 100, 500), st("b", 100, 50)
    share_surplus([a, b], "equal")
    assert round(b["paid"], 2) == 100 and round(a["paid_out"], 2) == 50


def test_einstellung_verteilen_speichern():
    from app.web import _save_track

    store = _store()
    _save_track(store, {"deprec_form": "1", "abs_show__p1": "1", "deprec_share": "rest"})
    assert store.settings().get("deprec_share") == "rest"
