"""Teilen am Auftrag: Bon und Etikett nach der Abrechnung, Bericht immer; Rückweg Projekt → Auftrag.

Aufruf: python -m pytest tests
"""

import html as _html
import json
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app import pages  # noqa: E402
from app.db import Store  # noqa: E402


def _exports(page: str) -> list[list]:
    m = re.search(r'id="share"[^>]*data-exports="([^"]*)"', page)
    assert m, "kein Teilen-Knopf"
    return json.loads(_html.unescape(m.group(1)))


def _setup():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    cid = store.save_customer(None, "Siggi", None, None, None)
    mid = mdl.create_model(store, "Brickman")
    oid = od.create_order(store, cid, "Set für Siggi", None, 18.0, None)
    it = od.add_item(store, oid, mid, None, 2)
    now = time.time()
    ids = []
    for k in range(2):
        j = store.insert(printer="h2s", task_name=f"Brickman {k}", state="done", status="fertig", start_ts=now - 7200 + k,
                         end_ts=now - 3600, cost_total=2.0, cost_work=0.0, filament_g=40.0, quantity=1, model_id=mid,
                         model_state="auto", created_at=now)
        od.link(store, j, it)
        ids.append(j)
    return store, oid


def test_vor_der_abrechnung_nur_bericht() -> None:
    store, oid = _setup()
    page = od.page_order(store, od.order(store, oid))
    items = _exports(page)
    assert len(items) == 1 and items[0][2] == f"export/order/{oid}.pdf"  # ein Eintrag „Bericht“ …
    assert [v[0] for v in items[0][6]] == ["full", "raw", "both", "noprice"]  # … mit vier Varianten als Pillen
    assert 'data-nostatus="1"' in page  # ohne Bon kein Häkchen „Bezahlt/Übergeben mit drauf“
    assert "SHARE_JS" not in page and "navigator.share" in page
    # Nochmal drucken und Löschen liegen hinter „⋯“
    assert 'class="orep omore"' in page and 'data-tgl="oagain"' in page and 'name="do" value="delete"' in page


def test_nach_der_abrechnung_bon_etikett_bericht() -> None:
    store, oid = _setup()
    target, err = od.bill(store, oid)
    assert err is None and target
    page = od.page_order(store, od.order(store, oid))
    items = _exports(page)
    urls = [x[2] for x in items]
    assert f"export/{target}/bon-kunde.png" in urls and f"export/{target}/bon-intern.png" in urls
    assert f"export/{target}/etikett.png" in urls
    assert f"export/{target}/kosten.pdf" not in urls  # dafür gibt es den Bericht
    rep = items[-1]
    assert rep[2] == f"export/order/{oid}.pdf" and len(items) == 4
    # „ohne Preise“ darf im Diskret-Modus bleiben, die Varianten mit Preisen nicht
    flags = {v[2]: v[4] for v in rep[6]}
    assert flags[f"export/order/{oid}.pdf?prices=0"] == 0 and flags[f"export/order/{oid}.pdf?costs=raw"] == 1 and rep[5] == 0
    assert 'data-nostatus' not in page
    code = store.get(target)["code"]
    assert all(code in v[3] and v[3].endswith(".pdf") for v in rep[6])  # Dateiname mit PL-Nummer

    # Rückweg: das Projekt zeigt seinen Auftrag
    proj = pages.page_project(store, store.get(target), None)
    assert f'href="order?id={oid}"' in proj and "Set für Siggi" in proj


def test_share_js_haengt_parameter_an_vorhandene_abfrage() -> None:
    assert "u.includes('?')?'&':'?'" in pages.SHARE_JS
    assert "pl_share_var" in pages.SHARE_JS and ".vp.on" in pages.SHARE_CSS
