"""Kleinigkeiten aus der Workflow-Analyse: Handy-Menü, Einstellungen, Inventar nur lesen, Offen-Zahlen, „Alles bezahlt“.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import extras as zk  # noqa: E402
from app.db import Store  # noqa: E402
from app.pages import FILTER_KEYS, _open_sub, page_job, page_jobs, page_settings  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _f(**kw: str) -> dict:
    f = {k: None for k in FILTER_KEYS}
    f.update(kw)
    return f


def test_handy_menue_mehr() -> None:
    html = page_jobs(_store(), _f(), True)
    assert '<details class="more">' in html
    # Lager bleibt am Handy sichtbar, Modelle liegen hinter „Mehr“; Kalender ist eine Ansicht, Einstellungen ein Zahnrad
    assert '<a href="storage" class="">' in html and '<a href="filament" class="xm">' in html and 'href="models"' not in html
    assert '<a href="calendar" class=' not in html and 'href="calendar" title="Kalender"' in html
    assert 'class="bell gear" href="settings"' in html
    s = page_settings(_store(), None)
    assert 'class="bell gear on cur" href="settings"' in s and '<details class="more">' in s


def test_einstellungen_reiter() -> None:
    s = page_settings(_store(), None)
    assert 'data-pane="kosten"' not in s and 'data-tab="kosten"' not in s
    drucker = s.split('data-pane="drucker"')[1].split('</section>')[0]
    assert "Anschaffung" in drucker and "Home Assistant" in drucker
    auto = s.split('data-pane="auto"')[1].split('</section>')[0]
    assert 'name="order_auto"' in auto and 'name="hint_notify"' in auto
    ansicht = s.split('data-pane="ansicht"')[1].split('</section>')[0]
    assert 'name="order_auto"' not in ansicht


def test_inventar_speichert_sofort_und_fehlmenge() -> None:
    store = _store()
    zk.save_accessory(store, None, name="Kette", stock=-6, pack_qty=50, pack_price=5.0, unit_price=0.1)
    rows = zk.inventory_rows(store)
    # kein Bearbeiten-Modus mehr: Felder speichern sofort, neue Zeile mit eigenem „Anlegen“
    assert 'class="stack acc"' in rows and "accedit" not in rows and "accnew" in rows
    assert "fehlen 6 Stk." in rows


def test_offen_unterzeile() -> None:
    assert _open_sub(0, 0) == "alles bezahlt"
    assert _open_sub(5, 5) == "5 Posten offen"
    assert _open_sub(47, 44) == "47 Posten offen · 44 mit Geld"


def test_alles_bezahlt_auf_druckseite() -> None:
    store = _store()
    cid = store.customer_by_name("Kunde A")
    now = time.time()
    jid = store.insert(printer="p1s", task_name="Teil", state="done", status="fertig", start_ts=now - 3600, end_ts=now,
                       cost_total=1.0, quantity=1, created_at=now, customer_id=cid, final_price=4.0)
    html = page_job(store, store.get(jid), None)
    assert 'name="rest" value="1"' in html and "Alles bezahlt (4,00 €)" in html
    store.add_payment(jid, 4.0, now, None)
    # nur der Seiteninhalt: die Versionszeile unten kann den Titel des letzten PRs enthalten
    assert "Alles bezahlt (" not in page_job(store, store.get(jid), None).split("<footer")[0]
