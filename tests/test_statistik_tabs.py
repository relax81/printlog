"""Statistikseite in Tabs: Übersicht, Drucker, Fehldrucke, Geld mit gemeinsamem Zeitraum.

Aufruf: python -m pytest tests
"""

import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Store  # noqa: E402
from app.stats import page_stats  # noqa: E402


def _panes(html: str) -> dict[str, str]:
    parts = re.split(r'<section class="tpane(?: on)?" data-pane="(\w+)">', html)
    return {parts[i]: parts[i + 1].split("</section>")[0] for i in range(1, len(parts), 2)}


def test_vier_tabs_mit_inhalt():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    html = page_stats(store, "week")
    assert re.findall(r'data-tab="(\w+)"', html) == ["ov", "pr", "fd", "geld"]
    panes = _panes(html)
    assert list(panes) == ["ov", "pr", "fd", "geld"]
    assert 'class="tpane on" data-pane="ov"' in html  # Übersicht ist offen
    assert "Druckstunden pro Drucker" in panes["ov"] and "Druckstunden pro Tag" in panes["ov"]
    assert 'class="kpis"' in panes["ov"]
    assert "Drucker im Zeitraum" in panes["pr"]
    assert "Fehldrucke" in panes["fd"]
    assert "Einnahmen und Gewinn" in panes["geld"] and ">Kosten</h3>" in panes["geld"]


def test_zeitraum_ueber_den_tabs():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    html = page_stats(store, "day")
    head = html.split('<section class="tpane')[0]
    assert 'class="stper"' in head and 'href="stats?r=12m' in head and 'href="stats?r=30d' in head
    assert 'class="on">30 Tage</a>' in head  # alter Link period=day = letzte 30 Tage
