"""Abgerechneter Auftrag: Zahlung und Übergabe direkt auf der Auftragsseite (dieselben Pillen wie in der Druckliste).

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


def test_abgerechneter_auftrag_zeigt_zahlung_und_uebergabe() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "Siggi", None, None, None)
    mid = mdl.create_model(store, "Brickman")
    oid = od.create_order(store, cid, "Set", None, 18.0, None)
    it = od.add_item(store, oid, mid, None, 1)
    now = time.time()
    j = store.insert(printer="h2s", task_name="Brickman", state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                     cost_total=2.0, cost_work=0.0, filament_g=40.0, quantity=1, model_id=mid, model_state="auto", created_at=now)
    od.link(store, j, it)
    target, err = od.bill(store, oid)
    assert err is None and target

    html = od.page_order(store, od.order(store, oid))
    assert "Zahlung und Übergabe trägst du dort ein" not in html
    assert f"api/jobs/{target}/pay" in html and f"api/jobs/{target}/handover" in html  # Menüs der Pillen
    assert "nicht bezahlt" in html and "nicht übergeben" in html
    assert "bindAct(" in html

    # bezahlt + übergeben: Pillen bleiben (zum Zurücksetzen), Auftrag gilt als erledigt
    store.add_payment(target, 18.0)
    store.add_handover(target, 1)
    o = od.order(store, oid)
    assert o["state"] == "archived"
    html = od.page_order(store, o)
    assert "💶 bezahlt" in html and "📦 übergeben" in html and "nicht bezahlt<" not in html
