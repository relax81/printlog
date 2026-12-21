"""Druckliste: Drucke eines offenen Auftrags als eine aufklappbare Auftragszeile.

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


def _job(store: Store, name: str, running: bool = False, ago: float = 3600, cost: float = 2.0) -> int:
    now = time.time()
    return store.insert(printer="h2s", task_name=name, state="running" if running else "done",
                        status="läuft" if running else "fertig", start_ts=now - ago,
                        end_ts=None if running else now - ago + 600, cost_total=None if running else cost,
                        cost_work=0.0, filament_g=40.0, quantity=1, created_at=now)


def _setup():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "Lena", None, None, 50)
    mid = mdl.create_model(store, "Geist")
    oid = od.create_order(store, cid, "Geister-Set", None, None, None)
    it = od.add_item(store, oid, mid, None, 1)
    return store, cid, oid, it


def test_auftragsdrucke_gebuendelt() -> None:
    store, cid, oid, it = _setup()
    a, b = _job(store, "Geist Kopf", running=True, ago=600), _job(store, "Geist Beine", running=True, ago=300)
    done = _job(store, "Geist Körper", ago=7200)
    for j in (a, b, done):
        od.link(store, j, it)
    loose = _job(store, "Handyständer", ago=60)
    html = pages.results(store, {})
    # eine Auftragszeile, darunter die drei Drucke eingeklappt
    assert html.count('class="jr proj ogrp') == 1
    assert f'class="otag" href="order?id={oid}"' in html and "Geister-Set" in html
    assert html.count(f'data-parent="o{oid}"') == 3
    assert "2 laufen" in html and "1 fertig" in html
    # der lose Druck bleibt eine eigene Zeile und steht oben (neuester)
    assert html.index(f'job?id={loose}') < html.index("ogrp")
    # Handy: eine Karte für den Auftrag
    assert html.count('class="mcard proj ogrp"') == 1
    # Preis aus den fertigen Drucken mit Kundenmarge (2 € × 1,5)
    assert "3,00" in html.split('class="jr proj ogrp')[1].split('data-parent')[0]


def test_einzelner_auftragsdruck_mit_schild() -> None:
    store, cid, oid, it = _setup()
    a = _job(store, "Geist Kopf", running=True)
    od.link(store, a, it)
    html = pages.results(store, {})
    assert 'class="jr proj ogrp' not in html
    assert f'class="tag otg2" href="order?id={oid}"' in html and "📋 Geister-Set" in html


def test_abgerechneter_auftrag_nicht_gebuendelt() -> None:
    store, cid, oid, it = _setup()
    js = [_job(store, "Geist Kopf"), _job(store, "Geist Beine")]
    for j in js:
        od.link(store, j, it)
    _, err = od.bill(store, oid)
    assert not err
    html = pages.results(store, {})
    assert 'class="jr proj ogrp' not in html  # jetzt ein Projekt wie bisher
    assert 'class="jr proj' in html
