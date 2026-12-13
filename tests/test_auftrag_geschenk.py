"""Neuer Auftrag: Häkchen „Geschenk“ und die neue Seite mit Kacheln.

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
from app.pages import billable  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _job(store: Store, name: str, mid: int, qty: int = 2) -> int:
    now = time.time()
    return store.insert(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - 7200, end_ts=now - 3600,
                        cost_total=2.0, cost_work=0.0, filament_g=40.0, quantity=qty, model_id=mid, model_state="auto", created_at=now)


def test_geschenk_ohne_preis_nie_offen_und_verschenkt_abgerechnet() -> None:
    store = _store()
    cid = store.save_customer(None, "Oma", None, None, None)
    mid = mdl.create_model(store, "Vase")
    oid = od.create_order(store, cid, "Geburtstag", None, 12.0, None, gift=True)
    o = od.order(store, oid)
    assert o["gift"] == 1 and o["agreed_price"] is None  # Preis fällt weg
    assert od.price_of(o)[0] is None
    it = od.add_item(store, oid, mid, None, 2)
    j = _job(store, "Vase", mid)
    od.link(store, j, it)
    assert not od.todo_orders(store)  # zählt nicht als offen
    html = od.page_order(store, od.order(store, oid))
    assert "Geschenk" in html or "Gift" in html
    target, err = od.bill(store, oid)
    assert err is None and target
    job = store.get(target)
    assert job["gift"] == 1 and not job.get("final_price")
    assert not billable(job) or job["gift"]

    # Häkchen wieder weg: normaler Auftrag mit Preis
    oid2 = od.create_order(store, cid, "Normal", None, None, None)
    od.save_order(store, oid2, gift=True, agreed_price=5.0)
    assert od.order(store, oid2)["agreed_price"] is None
    od.save_order(store, oid2, gift=False, agreed_price=5.0)
    o2 = od.order(store, oid2)
    assert not o2["gift"] and o2["agreed_price"] == 5.0


def test_neue_seite_kacheln_sichtbar() -> None:
    store = _store()
    html = od.page_new(store)
    for src in ("slc", "shot", "link", "hand"):
        assert f'data-src="{src}"' in html
    assert 'name="gift"' in html and 'class="kqslot"' in html and "nkeepin" in html
    # Kacheln liegen nicht in einem eingeklappten Bereich
    form = html[html.index("<form method=\"post\" action=\"orders\""):]
    assert form.index("class=\"ndrop\"") < form.index("<details")


def test_extra_platten_im_auftrag() -> None:
    """Kalkulation mit „Wie oft“: Platte öfter als Sätze → zusätzliche offene Drucke, seltener → „nicht nötig“."""
    from app import plates as pl

    store = _store()
    oid = od.create_order(store, None, "Ritter", None, None, None)
    it = od.add_item(store, oid, None, "Ritter", 2, n_plates=3)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Körper", "est_min": 60, "est_cost": 2.0},
                                  {"plate": 2, "name": "Fahne", "est_min": 30, "est_cost": 0.5, "extra": 1},
                                  {"plate": 3, "name": "Sockel", "est_min": 20, "est_cost": 0.4, "extra": -1}])
    i = od.order(store, oid)["items"][0]
    sm = i["pl"]
    assert sm, "Position pro Platte erwartet"
    # 2×Körper + 3×Fahne + 1×Sockel
    assert sm["n_print"] == 6 and sm["n_open"] == 6
    assert abs(sm["rest_min"] - (120 + 90 + 20)) < 1e-9
    assert abs(sm["cost"] - (4.0 + 1.5 + 0.4)) < 1e-9
    assert sm["grid"]["cells"][(2, 3)]["state"] == "skip"
    html = od.page_order(store, od.order(store, oid))
    assert "+1 extra" in html


def _plate_job(store: Store, name: str, qty: int, plate: int, ago: float) -> int:
    now = time.time()
    return store.insert(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - ago, end_ts=now - ago + 600,
                        cost_total=1.0, cost_work=0.0, filament_g=10.0, quantity=qty, gcode_file=f"{name}.gcode.3mf",
                        gcode_plate=plate, created_at=now)


def test_vorrat_anteil_beim_abrechnen() -> None:
    """„davon Vorrat“: 3 Köpfe auf einer Platte, 1 für den Auftrag → beim Abrechnen 2 in den Vorrat, Rest ins Projekt."""
    from app import plates as pl

    store = _store()
    cid = store.save_customer(None, "Verein", None, None, None)
    oid = od.create_order(store, cid, "Figur", None, 20.0, None)
    it = od.add_item(store, oid, None, "Figur", 1, n_plates=2)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Körper", "est_min": 60, "est_cost": 2.0},
                                  {"plate": 2, "name": "Kopf und Hände", "est_min": 30, "est_cost": 1.5, "spp": 3, "stock": 2}])
    i = od.order(store, oid)["items"][0]
    assert i["pl"]["plates"][1]["stock"] == 2 and "Vorrat" in od.page_order(store, od.order(store, oid))
    a = _plate_job(store, "Figur", 2, 1, 7200)
    b = _plate_job(store, "Figur", 9, 2, 3600)  # 3 Köpfe + 6 Hände = 3 Sätze
    for j in (a, b):
        od.link(store, j, it)
    plan, notes = od.stock_plan(store, od.order(store, oid))
    assert [(x["job"]["id"], x["stock_pieces"], x["order_pieces"]) for x in plan] == [(b, 6, 3)] and not notes
    target, err = od.bill(store, oid)
    assert target and err is None
    proj = store.get(target)
    assert proj["kind"] == "project" and proj["final_price"] == 20.0
    hb = store.get(b)
    assert hb["split"] == 1
    assert store.stock(hb)["units"] == 6  # 2 Sätze Kopf und Hände im Vorrat
    shares = store.shares([b])[b]
    assert [(s["share_kind"], s["quantity"], s["project_id"]) for s in shares] == [("project", 3, target)]


def test_aelteren_druck_der_platte_zuordnen() -> None:
    """Druck vor dem Auftrag gedruckt: Suche findet ihn, Platte wird am Namen erkannt, Zuordnen setzt die Platte."""
    from app import plates as pl

    store = _store()
    cid = store.save_customer(None, "Siggi", None, None, None)
    oid = od.create_order(store, cid, "Brickmen", None, None, None)
    it = od.add_item(store, oid, None, "Brickmen Set", 1, n_plates=2)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Korpus & Arme", "est_min": 60, "est_cost": 2.0},
                                  {"plate": 2, "name": "Beine", "est_min": 30, "est_cost": 1.0}])
    old = _plate_job(store, "Brick+VFL+Bochum_Beine", 1, 1, 90 * 86400)  # älter als 60 Tage, Plattennummer 1 der eigenen Datei
    o = od.order(store, oid)
    assert old not in [c["id"] for c in od.candidates(store, o)]
    found = od.candidates(store, o, q="Beine")
    assert [c["id"] for c in found] == [old]
    assert od.guess_plate(store, o["items"][0], found[0]) == 2
    assert 'value="%d:2" selected' % it in od.target_select(store, o["items"], found[0])
    assert od.parse_target(f"{it}:2") == (it, 2) and od.parse_target("x") == (None, None)
    assert od.link_to(store, old, it, 2)
    i = od.order(store, oid)["items"][0]
    assert i["pl"]["grid"]["cells"][(1, 2)]["state"] == "done" and i["pl"]["grid"]["cells"][(1, 1)]["state"] == "open"
    assert store.get(old)["customer_id"] == cid
    # Druck-Details: Kasten „Zu Auftrag …“ nur für Drucke ohne Auftrag
    other = _plate_job(store, "Brick+VFL+Bochum_Korpus", 1, 1, 3600)
    assert "Zu Auftrag" in od.job_link_box(store, store.get(other)) and od.job_link_box(store, store.get(old)) == ""


def _set_item(store: Store, name: str, slicer: str | None = "VFL Bochum Brickmen Set.gcode.3mf") -> tuple[int, int, int]:
    from app import plates as pl

    cid = store.save_customer(None, "Siggi", None, None, None)
    oid = od.create_order(store, cid, "Brickmen", None, None, None)
    it = od.add_item(store, oid, None, name, 1, n_plates=2, slicer_file=slicer)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Korpus & Arme", "est_min": 60, "est_cost": 2.0},
                                  {"plate": 2, "name": "Beine", "est_min": 30, "est_cost": 1.0}])
    return cid, oid, it


def test_einzelteil_uebernimmt_nicht_das_modell_der_position() -> None:
    """Beine-Druck mit eigenem Modell der Platte zuordnen: Position bleibt „Brickmen Set“ mit ihren Platten."""
    store = _store()
    _, oid, it = _set_item(store, "VFL Bochum Brickmen Set")
    beine = mdl.create_model(store, "Brick+VFL+Bochum Beine")
    old = _plate_job(store, "Brick+VFL+Bochum_Beine", 1, 1, 3600)
    store.update(old, model_id=beine, model_state="confirmed")
    assert od.link_to(store, old, it, 2)
    i = od.order(store, oid)["items"][0]
    assert i["model_id"] is None and i["label"] == "VFL Bochum Brickmen Set"
    assert [p["name"] for p in i["pl"]["plates"]] == ["Korpus & Arme", "Beine"]
    assert i["pl"]["grid"]["cells"][(1, 2)]["state"] == "done"
    assert store._conn.execute("SELECT COUNT(*) FROM plate_info WHERE model_id = ?", (beine,)).fetchone()[0] == 0
    # Druck aus der eigenen Slicer-Datei: Modell wird wie bisher übernommen
    whole = mdl.create_model(store, "Brickmen Satz")
    j2 = store.insert(printer="h2s", task_name="Korpus", state="done", status="fertig", start_ts=time.time() - 600,
                      end_ts=time.time(), cost_total=1.0, cost_work=0.0, filament_g=10.0, quantity=1,
                      gcode_file="VFL Bochum Brickmen Set.gcode.3mf", gcode_plate=1, created_at=time.time(),
                      model_id=whole, model_state="auto")
    assert od.link_to(store, j2, it, 1)
    assert od.order(store, oid)["items"][0]["model_id"] == whole


def test_reparatur_falsch_uebernommenes_modell() -> None:
    """Schon passiert (vor dem Fix): Position hatte das Beine-Modell samt Platten übernommen → einmalig zurück."""
    from app import plates as pl

    store = _store()
    _, oid, it = _set_item(store, "VFL Bochum Brickmen Set")
    beine = mdl.create_model(store, "Brick+VFL+Bochum Beine")
    old = _plate_job(store, "Brick+VFL+Bochum_Beine", 1, 1, 3600)
    store.update(old, model_id=beine, model_state="confirmed", order_item_id=it)
    with store._conn:
        store._conn.execute("UPDATE order_items SET model_id = ? WHERE id = ?", (beine, it))
    pl.adopt(store, it, beine)
    assert od.order(store, oid)["items"][0]["label"] == "Brick+VFL+Bochum Beine"
    od.repair_adopted(store)
    i = od.order(store, oid)["items"][0]
    assert i["model_id"] is None and i["label"] == "VFL Bochum Brickmen Set"
    assert [p["name"] for p in i["pl"]["plates"]] == ["Korpus & Arme", "Beine"]
    assert store._conn.execute("SELECT COUNT(*) FROM plate_info WHERE model_id = ?", (beine,)).fetchone()[0] == 0
    od.repair_adopted(store)  # nur einmal
    assert store._conn.execute("SELECT COUNT(*) FROM plate_info WHERE item_id = ?", (it,)).fetchone()[0] == 2


def test_passende_drucke_im_plattenmenue() -> None:
    """Plattenmenü zeigt passende Drucke ohne Auftrag; der Beine-Druck steht nur bei der Platte „Beine“."""
    store = _store()
    _, oid, it = _set_item(store, "VFL Bochum Brickmen Set")
    beine = _plate_job(store, "Brick+VFL+Bochum_Beine", 1, 1, 3600)
    o = od.order(store, oid)
    picks = od._plate_picks(store, o, o["items"][0])
    assert [j["id"] for j in picks[2]] == [beine] and picks[1] == []
    html = od.page_order(store, o)
    assert f'name="pick" value="{beine}:2"' in html and f'value="{beine}:1"' not in html


def test_auftrag_ganz_in_den_vorrat() -> None:
    """Auftrag ohne Kunde, alles „davon Vorrat“ (auch bei nur einer Platte): Projekt liegt ganz im Lager, Auftrag im Archiv."""
    from app import plates as pl

    for n_plates in (1, 2):
        store = _store()
        oid = od.create_order(store, None, "Anhänger", None, None, None)
        it = od.add_item(store, oid, None, "Anhänger", 2, n_plates=n_plates)
        pl.save_estimates(store, it, [{"plate": p, "name": f"P{p}", "est_min": 30, "est_cost": 1.0, "stock": 2}
                                      for p in range(1, n_plates + 1)])
        jobs = [_plate_job(store, "Anhänger", 4, p, 7200 - p * 100 - k) for p in range(1, n_plates + 1) for k in (0, 1)]
        for j in jobs:
            od.link(store, j, it)
        target, err = od.bill(store, oid)
        assert target and err is None
        proj = store.get(target)
        assert proj["kind"] == "project" and proj["split"] == 1 and not proj["customer_id"]
        assert sorted(k["id"] for k in store.children([target])[target]) == sorted(jobs)
        assert target in [x["id"] for x in store.stock_items()]
        assert store.stock(proj)["units"] == (8 if n_plates == 1 else 2)  # eine Platte: Stück, sonst Sätze
        o = od.order(store, oid)
        assert o["state"] == "archived"
        assert od.who_label(o) == "📦 Vorrat" and "📦 Vorrat" in od.page_order(store, o)
        if n_plates == 1:
            from app import split as sp
            sp.attach(store, [proj])
            assert sp.unit_word(proj, 8) == "8 Stück"
