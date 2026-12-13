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


def test_kosten_und_drucke_wie_im_projekt() -> None:
    """Ein Druck, der nur im abgerechneten Projekt steckt, und eigenes Projekt-Zubehör zählen am Auftrag mit."""
    import time

    store, oid = _setup()
    target, _ = od.bill(store, oid)
    extra = store.insert(printer="h2s", task_name="Kabelclip", state="done", status="fertig", start_ts=time.time() - 600,
                         end_ts=time.time() - 60, cost_total=0.5, filament_g=5.0, quantity=1, created_at=time.time())
    store.update(extra, project_id=target)
    store.update(target, cost_extras=1.0)
    store.refresh_project(target)
    o = od.order(store, oid)
    od.attach_billed(store, o)
    assert [j["id"] for j in o["extra_jobs"]] == [extra]
    a = od.actual_costs(o)
    assert round(a["base"], 4) == round(store.get(target)["cost_total"], 4)  # 2 + 2 + 0,5 + 1 Zubehör
    page = od.page_order(store, od.order(store, oid))
    assert "Kabelclip" in page and "keiner Position zugeordnet" in page
    assert 'class="tl"' in page  # Zeitleiste
    assert "5,50 €" in page  # Kosten bisher = Projekt
