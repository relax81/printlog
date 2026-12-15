"""„📋 Neuer Auftrag aus diesem Druck“: Auftrag aus laufendem/fertigem Druck, Druck gleich auf der passenden Platte."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from app import fresh
from app import models as mdl
from app import orders as od
from app.db import Store


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _job(store: Store, name: str, plate: int | None = None, mid: int | None = None, state: str = "done", ago: float = 3600,
         **extra) -> int:
    now = time.time()
    f = dict(printer="h2s", task_name=name, state=state, status="fertig" if state == "done" else "läuft", start_ts=now - ago,
             end_ts=now - ago + 3600 if state == "done" else None, cost_total=1.0, cost_work=0.0, filament_g=30.0,
             model_id=mid, model_state="auto" if mid else None, gcode_plate=plate, created_at=now,
             materials='[{"slot":1,"type":"PLA","color":"#FF0000","grams":30}]')
    f.update(extra)
    return store.insert(**f)


def test_laufender_druck_ohne_modell() -> None:
    store = _store()
    cid = store.save_customer(None, "Siggi", None, None, None)
    j = _job(store, "Drache_Kopf", state="running", ago=600, customer_id=cid, quantity=2, gcode_file="Drache.gcode.3mf",
             project_url="https://makerworld.com/de/models/1", project_title="Drache")
    box = od.job_link_box(store, store.get(j))
    assert "orders/from_job" in box and "Zu Auftrag" not in box  # noch keine Aufträge: nur der Knopf
    oid = od.from_job(store, j)
    o = od.order(store, oid)
    assert o["title"] == "Drache" and o["customer_id"] == cid
    i = o["items"][0]
    assert len(o["items"]) == 1 and i["qty"] == 2 and i["url"] == "https://makerworld.com/de/models/1"
    assert i["slicer_file"] == "Drache.gcode.3mf"
    assert store.get(j)["order_item_id"] == i["id"]
    assert od.job_link_box(store, store.get(j)) == "" and od.from_job(store, j) is None  # nur einmal


def test_modell_mit_platten_bekommt_seine_platte() -> None:
    store = _store()
    mid = mdl.create_model(store, "Lochwand-Set")
    for p in (1, 2, 3):
        _job(store, "Lochwand-Set", p, mid, ago=20 * 86400)  # gelernte Platten
    j = _job(store, "Lochwand-Set", 2, mid, state="running", ago=300)
    other = _job(store, "Sonstwas")
    od.from_job(store, other)  # jetzt gibt es einen offenen Auftrag: Knopf steckt im Menü „Zu Auftrag …“
    box = od.job_link_box(store, store.get(j))
    assert "Zu Auftrag" in box and "orders/from_job" in box and "orders/answer" in box
    oid = od.from_job(store, j)
    i = od.order(store, oid)["items"][0]
    assert i["model_id"] == mid and i["qty"] == 1 and i["by_plate"] == 1
    assert store.get(j)["parts"]  # Platte 2 als Teile des Drucks
    cells = i["pl"]["grid"]["cells"]
    assert cells[(1, 2)]["state"] in ("running", "done") and cells[(1, 1)]["state"] == "open"


def test_neu_gedruckt_karte() -> None:
    store = _store()
    store.set_setting("fresh_since", "0")
    j = _job(store, "Vase")
    card = fresh.card(store, store.get(j))
    assert 'name="order_item" value="new"' in card
    fresh.apply(store, j, {"order_item": "new", "customer": "Oma", "quantity": "3"})
    job = store.get(j)
    assert job["order_item_id"]
    o = od.order(store, od.item_of_job(store, job)["order_id"])
    assert o["customer_name"] == "Oma" and o["items"][0]["qty"] == 3


def test_auswahl_offene_zuerst_fertige_eingeklappt() -> None:
    """Zwei Aufträge mit demselben Modell: der offene (Kunde des Drucks) steht oben und ist vorausgewählt,
    der schon fertige liegt eingeklappt unter „Fertige Aufträge“."""
    store = _store()
    siggi = store.save_customer(None, "Siggi", None, None, None)
    leif = store.save_customer(None, "Leif", None, None, None)
    mid = mdl.create_model(store, "Elefant")
    fertig = od.create_order(store, leif, "Elefant")
    fi = od.add_item(store, fertig, mid, "Elefant", 1)
    od.link(store, _job(store, "Elefant", mid=mid, ago=86400), fi)
    offen = od.create_order(store, siggi, "Elefant")
    oi = od.add_item(store, offen, mid, "Elefant", 2)
    andere = od.create_order(store, leif, "Wolf")
    od.add_item(store, andere, None, "Wolf", 1)
    assert od.order(store, fertig)["state"] == "done"
    j = _job(store, "Elefant", mid=mid, state="running", ago=300, customer_id=siggi)
    box = od.job_link_box(store, store.get(j))
    assert f'value="{oi}" checked' in box  # offener Auftrag vorausgewählt
    a, b, c = box.index(f'value="{oi}"'), box.index("Wolf"), box.index(f'value="{fi}"')
    assert a < b < c  # passend zuerst, fertige ganz unten
    assert box.index("jfin") < c  # … und eingeklappt
