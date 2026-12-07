"""Statistik-Zeitraum: Schnellwahl, eigener Zeitraum, Blättern, Säulen pro Tag/Woche/Monat, Vorjahr.

Aufruf: python -m pytest tests
"""

import re
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.logic import compute  # noqa: E402
from app.db import Store  # noqa: E402
from app.statrange import preset_range, resolve  # noqa: E402
from app.stats import page_stats, range_buckets  # noqa: E402

TODAY = date(2026, 3, 18)


def _job(store: Store, day: date, hours: float = 2) -> int:
    start = datetime(day.year, day.month, day.day, 10).timestamp()
    jid = store.insert(printer="p1", printer_name="P1", task_name="x", state="done", status="fertig",
                       start_ts=start, end_ts=start + hours * 3600, created_at=start)
    store.update(jid, **compute(store.get(jid), store))
    return jid


def _kpi(html: str, label: str) -> str:
    return re.search(rf'<span class="muted">{label}</span><b>([^<]*)</b>', html).group(1)


def test_schnellwahl():
    assert preset_range("m", TODAY) == (date(2026, 3, 1), date(2026, 3, 31))
    assert preset_range("lm", TODAY) == (date(2026, 2, 1), date(2026, 2, 28))
    assert preset_range("y", TODAY) == (date(2026, 1, 1), date(2026, 12, 31))
    assert preset_range("12m", TODAY) == (date(2025, 4, 1), date(2026, 3, 31))
    assert preset_range("30d", TODAY) == (date(2026, 2, 17), TODAY)
    assert preset_range("all", TODAY, date(2024, 5, 2)) == (date(2024, 5, 2), TODAY)
    assert preset_range("lm", date(2026, 1, 10)) == (date(2025, 12, 1), date(2025, 12, 31))


def test_standard_und_alte_links():
    rg = resolve({}, TODAY)
    assert (rg.preset, rg.gran) == ("12m", "month")
    assert resolve({"period": "day"}, TODAY).preset == "30d"
    rg = resolve({"period": "week"}, TODAY)
    assert rg.gran == "week" and rg.start == date(2025, 12, 29) and rg.end == date(2026, 3, 22)


def test_eigener_zeitraum_und_saeulen():
    rg = resolve({"from": "2026-03-10", "to": "2026-02-01"}, TODAY)  # vertauscht → wird sortiert
    assert (rg.start, rg.end, rg.preset, rg.gran) == (date(2026, 2, 1), date(2026, 3, 10), "", "day")
    assert resolve({"from": "2025-01-01", "to": "2025-04-30"}, TODAY).gran == "week"
    assert resolve({"from": "2024-01-01", "to": "2025-12-31"}, TODAY).gran == "month"
    # Tag über ein ganzes Jahr wären zu viele Säulen → automatisch
    assert resolve({"r": "y", "period": "day"}, TODAY).gran == "month"
    rg = resolve({"r": "m", "period": "week"}, TODAY)
    assert rg.gran == "week" and "period=week" in rg.query()
    assert resolve({"from": "kaputt"}, TODAY).preset == "12m"


def test_blaettern():
    rg = resolve({"r": "m"}, TODAY)
    assert rg.shifted(-1) == (date(2026, 2, 1), date(2026, 2, 28))
    rg = resolve({"r": "12m"}, TODAY)
    assert rg.shifted(-1) == (date(2024, 4, 1), date(2025, 3, 31))
    rg = resolve({"from": "2026-03-01", "to": "2026-03-10"}, TODAY)
    assert rg.shifted(1) == (date(2026, 3, 11), date(2026, 3, 20))
    assert rg.label() == "01.03.2026 – 10.03.2026"
    assert resolve({"r": "y"}, TODAY).label() == "2026"
    assert resolve({"r": "lm"}, TODAY).label() == "Februar 2026"


def test_wochen_ueber_jahreswechsel():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    _job(store, date(2025, 12, 30))
    _job(store, date(2026, 1, 2))  # gleiche Woche (Montag 29.12.)
    keys, _l, since, until = range_buckets("week", date(2025, 12, 20), date(2026, 1, 10))
    rows = store.buckets("week", since.timestamp(), until.timestamp())
    assert "2025-12-29" in keys
    assert [(r["bucket"], r["n"]) for r in rows] == [("2025-12-29", 2)]


def test_seite_zeitraum_und_vorjahr():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    today = date.today()
    _job(store, today, 3)
    _job(store, today, 1)
    try:
        last = today.replace(year=today.year - 1)
    except ValueError:
        last = today.replace(year=today.year - 1, day=28)
    _job(store, last, 2)
    html = page_stats(store, query={"r": "30d"})
    assert _kpi(html, "Drucke") == "2" and 'class="vj"' not in html
    html = page_stats(store, query={"r": "30d", "vj": "1"})
    assert "Vorjahr 1" in html and "▲ 100 %" in html
    assert 'class="rgvj on" href="stats?r=30d"' in html
    # eigener Zeitraum nur letztes Jahr
    html = page_stats(store, query={"from": last.isoformat(), "to": last.isoformat()})
    assert _kpi(html, "Drucke") == "1"
    head = html.split('<section class="tpane')[0]
    assert '<form class="rgform" method="get" action="stats">' in head  # offen, weil eigener Zeitraum
    assert 'class="rgcust on"' in head
    # Alles: ab dem ersten Druck
    html = page_stats(store, query={"r": "all"})
    assert _kpi(html, "Drucke") == "3"
