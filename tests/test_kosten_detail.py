"""Auftragsseite: aufklappbarer Kasten „Kosten im Detail“ (Strom, Filament, Drucker, Zubehör, Arbeit, Rohkosten, Gewinn).

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402


def _order(store: Store, qty: int = 2) -> tuple[int, int]:
    cid = store.save_customer(None, "Siggi", None, None, None)
    mid = mdl.create_model(store, "Brickman")
    oid = od.create_order(store, cid, "Set", None, 20.0, None)
    return oid, od.add_item(store, oid, mid, None, qty)


def _job(store: Store, it: int, **kw: float) -> int:
    now = time.time()
    f = dict(printer="h2s", task_name="Brickman", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
             cost=0.5, cost_filament=2.0, cost_printer=1.0, cost_extras=1.5, cost_total=5.0, cost_work=3.0, kwh=1.2,
             filament_g=80.0, quantity=1, created_at=now)
    f.update(kw)
    j = store.insert(**f)
    od.link(store, j, it)
    return j


def test_kosten_nach_art_und_gewinn() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    oid, it = _order(store)
    _job(store, it)
    _job(store, it)
    a = od.actual_costs(od.order(store, oid))
    assert round(a["power"], 2) == 1.0 and round(a["filament"], 2) == 4.0 and round(a["printer"], 2) == 2.0
    assert round(a["extras"], 2) == 3.0 and round(a["work"], 2) == 6.0 and round(a["total"], 2) == 16.0
    assert round(a["raw"], 2) == 5.0
    html = od.page_order(store, od.order(store, oid))
    assert 'class="ocd calc"' in html and "Kosten im Detail" in html
    assert "Zubehör" in html and "Arbeit" in html and "= Roh mit Zubehör" in html
    assert "8,00 €" in html  # Rohkosten 5 + Zubehör 3
    assert "4,00 €/Stk." in html  # pro Stück bei 2 Stück
    assert "Gewinn 4,00 €" in html  # 20 vereinbart − 16 Selbstkosten, alles gedruckt


def test_fehldruck_und_noch_nichts_gedruckt() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    oid, it = _order(store, 1)
    assert "Kosten im Detail" not in od.page_order(store, od.order(store, oid))  # weder Drucke noch Schätzung
    _job(store, it, status="abgebrochen")
    html = od.page_order(store, od.order(store, oid))
    assert "davon 1 Fehldruck" in html
