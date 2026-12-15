"""Teil-Fehldruck: auf einer Platte ist nur ein Teil misslungen (z. B. Brustschild gut, Fahne entsorgt).

Aufruf: python -m pytest tests
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import defhints as dh  # noqa: E402
from app import orders as od  # noqa: E402
from app import parts  # noqa: E402
from app import partfail as pf  # noqa: E402
from app.db import Store  # noqa: E402
from app.pages import amount_due, page_job  # noqa: E402
from tests.test_teile import HOME, _item, _row, _setup  # noqa: E402
from tests.test_platten import _job  # noqa: E402


def _due_sql(store, jid):
    return store._conn.execute(f"SELECT {Store.DUE_SQL} FROM jobs WHERE id = ?", (jid,)).fetchone()[0]


def _plate_all(store, mid, iid, **extra):
    """Druck mit allen drei Teilen auf einer Platte, im Auftrag."""
    a = _job(store, "Brickman Figur", 1, mid, ago=5000, gcode_file=HOME, cost_total=9.0, **extra)
    od.link(store, a, iid)
    parts.set_job(store, a, [1, 2, 3], model_id=mid)
    return a


def test_teile_misslungen_auftrag_und_preis() -> None:
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    assert _row(store, oid, 1) == ["done", "done", "done"]
    pf.set_failed(store, a, [2])  # Beine misslungen
    j = store.get(a)
    assert j["is_scrap"] == 0 and json.loads(j["fail_parts"]) == [2]
    assert j["fail_src"] == "weight" and abs(j["fail_share"] - 40 / 120) < 0.001  # 30/40/50 g gelernt
    # Auftrag: Beine bleiben offen und sind als misslungen markiert
    assert _row(store, oid, 1) == ["done", "open", "done"]
    cell = _item(store, oid)["pl"]["grid"]["cells"][(1, 2)]
    assert cell["miss"]["id"] == a
    page = od.page_order(store, od.order(store, oid))
    assert "pc open miss" in page and 'class="tfx"' in page
    # Preis: gute Teile normal, misslungene nicht berechnet (Kunde ohne Marge → Preis = Kosten)
    assert abs(amount_due(j) - 6.0) < 0.01 and abs(_due_sql(store, a) - 6.0) < 0.01
    store.update(a, defect_charge="pct", defect_value=50.0)
    j = store.get(a)
    assert abs(amount_due(j) - 7.5) < 0.01 and abs(_due_sql(store, a) - 7.5) < 0.01
    store.update(a, defect_charge="full")
    assert abs(amount_due(store.get(a)) - 9.0) < 0.01
    # Statistik: nur der Anteil zählt als Fehldruck-Kosten
    st = store.defect_stats(0, time.time() + 10)
    assert abs(sum(r["cost"] for r in st["rows"]) - 3.0) < 0.01 and sum(r["n_partial"] for r in st["rows"]) == 1


def test_anteil_von_hand_und_umschalten() -> None:
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    pf.set_failed(store, a, [2])
    pf.set_share(store, a, "count")
    assert store.get(a)["fail_src"] == "count" and abs(store.get(a)["fail_share"] - 1 / 3) < 0.001
    pf.set_share(store, a, "manual", 25)
    assert store.get(a)["fail_src"] == "manual" and store.get(a)["fail_share"] == 0.25
    pf.set_failed(store, a, [2, 3])  # von Hand bleibt von Hand
    assert store.get(a)["fail_share"] == 0.25 and json.loads(store.get(a)["fail_parts"]) == [2, 3]
    pf.set_failed(store, a, [1, 2, 3])  # alle misslungen → ganzer Fehldruck
    j = store.get(a)
    assert j["is_scrap"] == 1 and j["fail_parts"] is None
    assert _row(store, oid, 1) == ["open", "open", "open"]
    pf.set_failed(store, a, [])  # keins misslungen → kein Fehldruck
    assert store.get(a)["is_scrap"] == 0 and store.get(a)["fail_parts"] is None


def test_aufteilen_nimmt_misslungene_teile_mit() -> None:
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    pf.set_failed(store, a, [3])
    n = parts.split(store, mid, 3, "Torso", "Kopf")
    assert json.loads(store.get(a)["fail_parts"]) == [3, n]


def test_seite_und_nur_ein_teil() -> None:
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    store.update(a, scrap=1)
    html = page_job(store, store.get(a), None)
    assert "api/jobs/%d/failparts" % a in html and "Einzelne Teile" in html or "Single parts" in html
    pf.set_failed(store, a, [2])
    html = page_job(store, store.get(a), None)
    assert "Teil-Fehldruck" in html or "Partial failure" in html
    assert 'type="range"' in html
    # nur ein Teil bekannt: Teile direkt eintragen
    b = _job(store, "Brickman Figur", 2, mid, ago=4000, gcode_file=HOME)
    od.link(store, b, iid)
    store.update(b, scrap=1)
    html = page_job(store, store.get(b), None)
    assert 'value="names"' in html


def test_glocke_fragt_nach_dem_fehlenden_teil() -> None:
    store, mid, oid, iid = _setup()
    store.set_setting("defhints_since", f"{time.time() - 86400:.0f}")
    a = _plate_all(store, mid, iid)
    pf.set_failed(store, a, [2])
    other = _job(store, "Brickman Figur", 3, mid, ago=2000, gcode_file=HOME)  # Torso: kein Nachdruck der Beine
    od.link(store, other, iid)
    b = _job(store, "Brickman Figur", 2, mid, ago=1000, gcode_file=HOME)  # Beine
    od.link(store, b, iid)
    dh.check_pending(store)
    assert store.get(other)["reprint_hint"] == "" and store.get(b)["reprint_hint"] == str(a)
    html = dh.reprint_card(store, store.get(b), "hints")
    assert "Beine" in html and "fdpill ok" in html
    assert dh.answer_reprint(store, b, True, "none") == a
    assert store.get(b)["reprint_of"] == a
    assert _row(store, oid, 1) == ["done", "done", "done"]


def test_ohne_auftrag_teile_am_druck_eintragen() -> None:
    store, mid, oid, iid = _setup()
    a = _job(store, "VFL Set_Brustschild & Fahne", 1, None, ago=3000, cost_total=0.64, scrap=1)
    assert pf.info(store, store.get(a)) is None
    assert pf.name_suggestions(store, store.get(a)) == ["Brustschild", "Fahne"]
    html = page_job(store, store.get(a), None)
    assert 'value="names"' in html and 'value="Brustschild"' in html and 'value="Fahne"' in html
    pf.set_names(store, a, ["Brustschild", "Fahne", ""])
    inf = pf.info(store, store.get(a))
    assert [p["name"] for p in inf["parts"]] == ["Brustschild", "Fahne"] and inf["item"] is None
    pf.set_failed(store, a, [2])  # Fahne misslungen
    j = store.get(a)
    assert j["is_scrap"] == 0 and j["fail_src"] == "count" and j["fail_share"] == 0.5
    assert pf.names_of(store, j) == ["Fahne"]
    html = page_job(store, j, None)
    assert "Teile ändern" in html or "Change parts" in html
    st = store.defect_stats(0, time.time() + 10)
    assert abs(sum(r["cost"] for r in st["rows"]) - 0.32) < 0.01
    # andere Teile eintragen: wieder ganze Platte
    pf.set_names(store, a, ["Brustschild", "Fahne", "Sockel"])
    assert store.get(a)["is_scrap"] == 1 and store.get(a)["fail_parts"] is None
    # später einem Auftrag zugeordnet: dort zählen dessen Teile
    pf.set_failed(store, a, [2])
    od.link(store, a, iid)
    j = store.get(a)
    assert j["fail_names"] is None and j["fail_parts"] is None and j["is_scrap"] == 1


def test_slicer_objekte_als_vorschlag() -> None:
    store, mid, oid, iid = _setup()
    o2 = od.create_order(store, None, "Brickmen", None, None, None)
    it = od.add_item(store, o2, None, "Brickmen Set", 1)
    store._conn.execute("UPDATE order_items SET slicer_file = 'Brickmen Set.gcode.3mf' WHERE id = ?", (it,))
    store._conn.execute("INSERT INTO plate_info (item_id, plate, name, parts, created_at) VALUES (?, 2, 'Brustschild & Fahne', "
                        "'Zusammenbau, Flag v12', 0)", (it,))
    a = _job(store, "Brickmen Set_Brustschild", 2, None, ago=3000, gcode_file="Brickmen Set.gcode.3mf", scrap=1)
    assert pf.name_suggestions(store, store.get(a)) == ["Zusammenbau", "Flag v12"]


def test_platte_mit_einem_teil_im_auftrag() -> None:
    """Leifs Fall: Teil „Brustschild & Fahne“ im Auftrag, Brustschild gut, Fahne misslungen."""
    store, mid, oid, iid = _setup(qty=1)
    from app import plates as pl
    pl.save_plates(store, {"id": 0, "model_id": mid}, [{"plate": 1, "name": "Arme+Hände"}, {"plate": 2, "name": "Brustschild & Fahne"},
                                                       {"plate": 3, "name": "Torso"}])
    store.set_setting("defhints_since", f"{time.time() - 86400:.0f}")
    a = _job(store, "Set_Brustschild & Fahne", 2, mid, ago=5000, gcode_file=HOME, scrap=1)
    od.link(store, a, iid)
    # ganzer Fehldruck: Feld bleibt offen, zeigt aber den Fehldruck
    assert _row(store, oid, 1) == ["open", "open", "open"]
    assert _item(store, oid)["pl"]["grid"]["cells"][(1, 2)]["miss"]["id"] == a
    assert "✕ Fehldruck" in od.page_order(store, od.order(store, oid))
    inf = pf.info(store, store.get(a))
    assert pf.name_suggestions(store, store.get(a), inf["parts"][0]) == ["Brustschild", "Fahne"]
    pf.set_names(store, a, ["Brustschild", "Fahne"])
    pf.set_failed(store, a, [2])
    j = store.get(a)
    assert j["is_scrap"] == 0 and pf.names_of(store, j) == ["Fahne"] and j["fail_share"] == 0.5
    # Feld bleibt offen (Fahne fehlt), mit Markierung
    assert _row(store, oid, 1) == ["open", "open", "open"]
    assert _item(store, oid)["pl"]["grid"]["cells"][(1, 2)]["miss"]["id"] == a
    # Fahne einzeln nachgedruckt (anderer Name), derselben Platte im Auftrag zugeordnet → Glocke fragt, Feld fertig
    b = _job(store, "Set_Fahne", 2, None, ago=1000, gcode_file="Fahne.gcode.3mf", model_state="auto")
    od.link(store, b, iid)
    parts.set_job(store, b, [2], model_id=mid)
    dh.check_pending(store)
    assert store.get(b)["reprint_hint"] == str(a)
    assert _row(store, oid, 1) == ["open", "done", "open"]


def test_position_ohne_modell_mit_slicer_platten() -> None:
    """Leifs echter Fall: Freitext-Position aus der Slicer-Datei (kein Modell), Platte 2 „Brustschild & Fahne“."""
    store, mid, oid, iid = _setup(qty=1)
    o2 = od.create_order(store, None, "Brickmen", None, None, None)
    it = od.add_item(store, o2, None, "VFL Set", 1)
    store._conn.execute("UPDATE order_items SET by_plate = 1, n_plates = 2 WHERE id = ?", (it,))
    for p, n in ((1, "Korpus"), (2, "Brustschild & Fahne")):
        store._conn.execute("INSERT INTO plate_info (item_id, plate, name, parts, created_at) VALUES (?, ?, ?, 'a, b', 0)", (it, p, n))
    a = _job(store, "VFL Set_Brustschild & Fahne", 2, None, ago=3000, gcode_file="VFL Set.gcode.3mf", scrap=1)
    od.link(store, a, it)
    html = page_job(store, store.get(a), None)
    assert 'value="Brustschild"' in html and 'value="Fahne"' in html
    pf.set_names(store, a, ["Brustschild", "Fahne"])
    pf.set_failed(store, a, [2])
    assert store.get(a)["is_scrap"] == 0 and pf.names_of(store, store.get(a)) == ["Fahne"]
    i = od.order(store, o2)["items"][0]
    assert i["pl"]["grid"]["cells"][(1, 2)]["state"] == "open" and i["pl"]["grid"]["cells"][(1, 2)]["miss"]["id"] == a
    # Auftrag: im Plattenfeld sieht man pro Teil, was gut ist und was noch offen ist; „noch nie gedruckt“ steht dort nicht
    page = od.page_order(store, od.order(store, o2))
    # erstes Vorkommen ist die Druckzeile unter der Position, die Platte steht in der Tabelle darunter
    row2 = next(x.split("</tr>", 1)[0] for x in page.split("Brustschild &amp; Fahne")[1:] if 'class="pc ' in x.split("</tr>", 1)[0])
    assert "noch nie gedruckt" not in row2
    # gute Teile grün, misslungene rot – je ein eigenes Segment in der Pille
    assert ('pc open miss split' in row2 and '<span class="sg">Brustschild ✓</span>' in row2
            and '<span class="sb">Fahne ✕ offen</span>' in row2)


def test_fehldruck_knopf_oben_statt_bearbeiten() -> None:
    """Fehldruck wird oben auf der Druckseite markiert, nicht mehr im Tab „Bearbeiten“."""
    store, mid, oid, iid = _setup()
    a = _plate_all(store, mid, iid)
    html = page_job(store, store.get(a), None)
    assert 'class="btn sm fdmark"' in html and f'api/jobs/{a}?redirect=fd' in html
    assert 'name="scrap"><' not in html and "<select name=\"scrap\"" not in html
    store.update(a, scrap=1)
    html = page_job(store, store.get(a), None)
    assert 'class="btn sm fdmark"' not in html and 'id="fd"' in html
    pf.set_failed(store, a, [2])  # Teil-Fehldruck: Knopf auch weg
    assert 'class="btn sm fdmark"' not in page_job(store, store.get(a), None)
