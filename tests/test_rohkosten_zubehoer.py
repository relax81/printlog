"""Rohkosten mit Zubehör und Stückpreis (Kachel, Listenzelle, Kosten-Popup).

Aufruf: python -m pytest tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.pages import _cost_box, raw_line  # noqa: E402


def _job(**kw: object) -> dict:
    j = {"cost": 0.06, "cost_filament": 0.78, "cost_printer": 0.34, "cost_total": 4.48, "quantity": 10, "kwh": 0.191, "filament_g": 38.9}
    j.update(kw)
    return j


def test_kachel_mit_zubehoer() -> None:
    html = raw_line(_job(cost_extras=3.30))
    assert "0,84" in html and "3,30" in html
    assert "= 4,14 €" in html and "0,41 €/Stk." in html


def test_kachel_ohne_zubehoer_mit_stueckpreis() -> None:
    html = raw_line(_job(cost_total=1.18))
    assert "0,84 €" in html and "0,08 €/Stk." in html and "Zubehör" not in html


def test_kachel_einzelstueck_ohne_stueckpreis() -> None:
    assert "/Stk." not in raw_line(_job(quantity=1, cost_total=1.18))


def test_listenzelle_und_popup() -> None:
    html = _cost_box(_job(cost_extras=3.30))
    assert "roh 0,84 + Zub. 3,30 €" in html
    assert "4,14 €" in html and "0,41 €/Stk. bei 10 Stück" in html
