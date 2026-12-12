"""Modelle ausblenden (bleiben in der Erkennung) und Auftrag „↻ Nochmal“ (Kopie mit allen Positionen).

Aufruf: python -m pytest tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from tests.test_platten import _job, _store  # noqa: E402


def test_ausblenden_und_wieder_auftauchen() -> None:
    store = _store()
    store.set_setting("models_ready", "1")
    keep = mdl.create_model(store, "Fahne")
    once = mdl.create_model(store, "Einmal Test")
    _job(store, "Fahne", None, keep)
    _job(store, "Einmal Test", None, once)
    mdl.save_model(store, once, hidden=1)
    html = mdl.page_models(store)
    assert "Fahne" in html and 'id="m%d"' % once not in html
    assert "🙈 Ausgeblendet" in html  # Filter erscheint erst, wenn es Ausgeblendete gibt
    assert 'id="m%d"' % once in mdl.page_models(store, flt="hidden")
    assert 'id="m%d"' % once in mdl.page_models(store, q="einmal")  # Suche findet auch Ausgeblendete
    assert "Einmal Test" not in od._modellist(store)
    # Drucke bleiben, Erkennung kennt das Modell weiter; ein neuer Druck blendet es wieder ein
    j = _job(store, "Einmal Test", None, None)
    mdl.recognize(store, j, Path("/nonexistent"))
    assert store.get(j)["model_id"] == once
    assert not mdl.model(store, once).get("hidden")


def test_modell_ohne_drucke_nicht_in_liste() -> None:
    store = _store()
    mid = mdl.create_model(store, "Cube")
    j = _job(store, "Cube", None, mid)
    assert 'id="m%d"' % mid in mdl.page_models(store)
    store.trash_job(j)
    assert 'id="m%d"' % mid not in mdl.page_models(store)
    assert mdl.model(store, mid)  # bleibt gespeichert, falls der Druck aus dem Papierkorb zurückkommt
    mdl.save_model(store, mid, fav=1)
    assert 'id="m%d"' % mid in mdl.page_models(store)


def test_auftrag_nochmal() -> None:
    store = _store()
    siggi = store.save_customer(None, "Siggi", None, None, 0)
    olli = store.save_customer(None, "Olli", None, None, 0)
    mid = mdl.create_model(store, "Brustschild")
    oid = od.create_order(store, siggi, "Bochum Set", "2026-12-01", 25.0, "rot-blau")
    a = od.add_item(store, oid, mid, None, 3)
    b = od.add_item(store, oid, None, "Fahne", 2, url="https://makerworld.com/de/models/1", n_plates=2, by_plate=1, est_min=90)
    store._conn.execute("INSERT INTO plate_info (item_id, plate, name, created_at) VALUES (?, 1, 'Stange', 0), (?, 2, 'Tuch', 0)", (b, b))
    store._conn.execute("INSERT INTO plate_colors (item_id, plate, colors) VALUES (?, 2, '[\"#0000ff\"]')", (b,))
    store._conn.execute("INSERT INTO plate_cells (item_id, set_no, plate, state) VALUES (?, 1, 1, 'skip'), (?, 2, 1, 'stock')", (b, b))
    store._conn.commit()
    j = _job(store, "Brustschild", None, mid, customer_id=siggi)
    od.link(store, j, a)

    new = od.copy_order(store, oid, olli, "Nachbestellung")
    o = od.order(store, new)
    assert o["customer_id"] == olli and o["title"] == "Nachbestellung" and o["note"] == "rot-blau"
    assert o.get("due") is None and o.get("agreed_price") is None
    assert [(i["model_id"], i["label"], i["qty"]) for i in o["items"]] == [(mid, "Brustschild", 3), (None, "Fahne", 2)]
    nb = o["items"][1]
    assert nb["url"] == "https://makerworld.com/de/models/1" and nb["n_plates"] == 2 and nb["by_plate"] == 1 and nb["est_min"] == 90
    assert [r["name"] for r in store._conn.execute("SELECT name FROM plate_info WHERE item_id = ? ORDER BY plate", (nb["id"],))] == ["Stange", "Tuch"]
    assert store._conn.execute("SELECT colors FROM plate_colors WHERE item_id = ?", (nb["id"],)).fetchone()[0] == '["#0000ff"]'
    assert [tuple(r) for r in store._conn.execute("SELECT set_no, plate, state FROM plate_cells WHERE item_id = ?", (nb["id"],))] == [(1, 1, "skip")]
    assert all(i["done"] == 0 for i in o["items"]) and o["state"] == "open"  # Drucke fangen neu an
    assert od.order(store, oid)["items"][0]["done"] == 1  # alter Auftrag unverändert
    assert od.copy_order(store, 9999, None) is None
    html = od.page_order(store, od.order(store, oid), again=True)
    assert 'id="oagain"' in html and 'value="again"' in html


def test_archiv_zeigt_projektlinks() -> None:
    store = _store()
    siggi = store.save_customer(None, "Siggi", None, None, 0)
    mid = mdl.create_model(store, "Brustschild")
    one = od.create_order(store, siggi, "Ein Link", None, None, None)
    od.add_item(store, one, None, "Fahne", 1, url="https://www.makerworld.com/de/models/1")
    multi = od.create_order(store, siggi, "Mehrere", None, None, None)
    a = od.add_item(store, multi, mid, None, 1)  # kein eigener Link: Projektlink des Drucks zählt
    od.add_item(store, multi, None, "Tuch", 1, url="https://www.printables.com/model/2")
    od.add_item(store, multi, None, "Doppelt", 1, url="https://www.printables.com/model/2")
    j = _job(store, "Brustschild", None, mid, customer_id=siggi)
    od.link(store, j, a)
    store.update(j, project_url="https://makerworld.com/de/models/3")
    none = od.create_order(store, siggi, "Ohne", None, None, None)
    od.add_item(store, none, None, "Nix", 1, url="javascript:alert(1)")
    store._conn.execute("UPDATE orders SET closed = 1")
    store._conn.commit()
    html = od.page_orders(store, archive=True)
    assert '>🔗 makerworld.com</a>' in html  # ein Link: Domain ohne www
    assert 'href="https://makerworld.com/de/models/3"' in html and '>🔗 Brustschild</a>' in html  # mehrere: Positionsname
    assert html.count('href="https://www.printables.com/model/2"') == 1  # gleicher Link nur einmal
    assert "javascript:" not in html


def test_archiv_fotos_und_kacheln() -> None:
    store = _store()
    mid = mdl.create_model(store, "Hirsch")
    oid = od.create_order(store, None, "Deko", None, None, None)
    a = od.add_item(store, oid, mid, None, 1)
    j = _job(store, "Hirsch", None, mid)
    od.link(store, j, a)
    store.add_photo(j, "foto-hirsch.jpg")
    store._conn.execute("UPDATE orders SET closed = 1")
    store._conn.commit()
    html = od.page_orders(store, archive=True)
    assert '<img src="images/foto-hirsch.jpg"' in html and "📷 1" in html  # eigenes Foto zuerst, mit Anzahl
    assert 'data-v="grid"' in html and "localStorage" in html  # Umschalter Liste/Kacheln, Auswahl gemerkt
