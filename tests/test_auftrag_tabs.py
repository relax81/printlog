"""Auftragsseite mit Tabs; Abrechnung (Endpreis, Zahlung, Übergabe) direkt am Auftrag, Rückweg dorthin.

Aufruf: python -m pytest tests
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import orders as od  # noqa: E402
from app import web  # noqa: E402
from tests.test_auftrag_teilen import _setup  # noqa: E402


class _Req:
    def __init__(self, back: str) -> None:
        self.query = {"back": back}


def _pane(page: str, name: str) -> str:
    m = re.search(rf'<section class="pane[^"]*" data-pane="{name}">(.*?)</section>', page, re.S)
    assert m, name
    return m.group(1)


def test_tabs_vor_der_abrechnung() -> None:
    store, oid = _setup()
    page = od.page_order(store, od.order(store, oid))
    assert [b for b in re.findall(r'data-tab="(\w+)"', page)] == ["ov", "ab", "zk", "ph"]
    ab = _pane(page, "ab")
    assert 'id="dep"' in ab or "Anzahlung" in ab  # Anzahlung vor der Abrechnung
    assert "/pay?" not in ab
    assert 'id="od"' in _pane(page, "ov")


def test_abrechnung_am_auftrag_nach_bill() -> None:
    store, oid = _setup()
    target, err = od.bill(store, oid)
    assert err is None
    page = od.page_order(store, od.order(store, oid))
    ab = _pane(page, "ab")
    bid = od.order(store, oid)["billed_job"]
    assert f"api/jobs/{bid}/pay?redirect=1&back=order%3Fid%3D{oid}" in ab
    assert f"api/jobs/{bid}/handover?redirect=1&back=order%3Fid%3D{oid}" in ab
    assert 'href="#ab"' in page  # Hinweis im Abschluss führt zum Tab


def test_back_nur_auftraege() -> None:
    assert web._back(_Req("order?id=7"), 3, "x") == "../../../order?id=7#ab"
    assert web._back(_Req("https://evil.example/"), 3, "x") == "x"
    assert web._back(_Req("order?id=7&a=1"), 2, "y") == "y"
