"""Druckliste: Projekte nach ihrem neuesten Druck einsortieren, Reihenfolge wählbar (Neueste/Älteste/Kosten/Name).

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Store  # noqa: E402
from app.pages import FILTER_KEYS, group_projects, page_jobs, results  # noqa: E402

DAY = 86400


def _job(store: Store, name: str, ago: float, cost: float = 2.0, **extra) -> int:
    now = time.time()
    fields = dict(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - ago,
                  end_ts=now - ago + 1800, cost_total=cost, cost=cost / 4, cost_filament=cost / 2, cost_printer=cost / 4,
                  kwh=0.1, filament_g=10.0, quantity=1, created_at=now)
    fields.update(extra)
    return store.insert(**fields)


def _names(store: Store, sort: str | None = None, **q) -> list[str]:
    tops, _, _ = group_projects(store, store.list_jobs(sort=sort, **q), sort)
    return [j["task_name"] for j in tops]


def _f(**kw) -> dict:
    f = {k: None for k in FILTER_KEYS}
    f.update(kw)
    return f


def _setup() -> tuple[Store, int]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    alt = _job(store, "Alt", 8 * DAY, 9.0)
    _job(store, "Mitte", 3 * DAY, 1.0)
    # Neuester Druck muss heute liegen, auch kurz nach Mitternacht (sonst wäre „vor 2 h“ gestern)
    since_midnight = time.time() - datetime.combine(date.today(), datetime.min.time()).timestamp()
    neu = _job(store, "Neu im Projekt", min(2 * 3600, max(1.0, since_midnight / 2)), 4.0)
    pid = store.create_project([alt, neu], name="Projekt", quantity=1)
    _job(store, "Gestern", DAY, 2.0)
    return store, pid


def test_projekt_steht_beim_neuesten_druck() -> None:
    store, pid = _setup()
    p = store.get(pid)
    # Start des Projekts bleibt der früheste Druck (Anzeige), einsortiert wird nach dem neuesten
    assert p["start_ts"] < time.time() - 7 * DAY
    assert _names(store) == ["Projekt", "Gestern", "Mitte"]
    assert _names(store, "old") == ["Projekt", "Mitte", "Gestern"]


def test_aus_vorrat_ins_projekt_schiebt_es_nicht_nach_unten() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    vorrat = _job(store, "Hände", 8 * DAY, quantity=5)
    _job(store, "Zwischendurch", 3 * DAY)
    a = _job(store, "Trikot", 2 * 3600)
    pid = store.create_project([a], name="Verein", quantity=1)
    assert store.set_split(vorrat, [{"qty": 2, "project_id": pid}]) is None
    assert store.get(pid)["start_ts"] < time.time() - 7 * DAY  # alter Druck zählt für den Start mit
    assert _names(store)[0] == "Verein"


def test_sortierungen() -> None:
    store, _ = _setup()
    assert _names(store, "cost") == ["Projekt", "Gestern", "Mitte"]  # 13 € · 2 € · 1 €
    assert _names(store, "name") == ["Gestern", "Mitte", "Projekt"]
    assert _names(store, "quatsch") == _names(store)


def test_projekt_ueber_filter_gefunden() -> None:
    store, _ = _setup()
    # Suche trifft nur den neuen Druck im Projekt: Projekt kommt dazu und trägt die Zeit seines neuesten Drucks
    tops, _, via = group_projects(store, store.list_jobs(q="neu"), None)
    assert [j["task_name"] for j in tops] == ["Projekt"] and via
    assert tops[0]["last_ts"] > time.time() - DAY


def test_nach_tagen_und_auswahl() -> None:
    store, _ = _setup()
    html = results(store, _f(group="day"))
    # Projekt erscheint unter „Heute“ (Tag des neuesten Drucks), nicht beim alten Druck
    assert html.index("Heute") < html.index('data-name="Projekt"') < html.index("Gestern")
    assert 'class="sortsel"' in html and "Neueste zuerst" in html
    # Bei Kosten/Name gibt es keine Tagesgruppen
    assert 'class="jday"' not in results(store, _f(group="day", sort="cost"))
    page = page_jobs(store, _f(sort="name"), True)
    assert 'name="sort" value="name"' in page and "nogroup" in page
    assert '<option value="name" selected>' in page
