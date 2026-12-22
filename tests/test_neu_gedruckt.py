"""Karte „Neu gedruckt“: Vorschläge (Stückzahl aus Gewicht, Kunde, Arbeit), alles übernehmen, nicht nötig.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from multidict import MultiDict  # noqa: E402

from app import extras  # noqa: E402
from app import fresh  # noqa: E402
from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_setting("models_ready", "1")
    return store


def _job(store: Store, name: str, ago: float, g: float, qty: int | None = None, mid: int | None = None, **f) -> int:
    now = time.time()
    f.setdefault("status", "fertig")
    return store.insert(printer="h2s", task_name=name, state="done", start_ts=now - ago, end_ts=now - ago + 3000,
                        weight_g=g, quantity=qty, model_id=mid, model_state="auto" if mid else None, cost_total=1.0,
                        created_at=now, **f)


def test_nur_neue_drucke() -> None:
    store = _store()
    old = _job(store, "Alt", 5 * 86400, 10)
    assert fresh.count(store) == 0  # erster Aufruf setzt den Startpunkt
    new = _job(store, "Neu", -60, 10)
    assert fresh.count(store) == 1 and [j["id"] for j in fresh.open_jobs(store)] == [new]
    assert not fresh.is_open(store, store.get(old))
    fresh.dismiss(store, new)
    assert fresh.count(store) == 0


def test_stueckzahl_aus_gewicht() -> None:
    store = _store()
    cid = store.save_customer(None, "Lena", None, None, 20)
    mid = mdl.create_model(store, "Haken")
    _job(store, "Haken", 3 * 86400, 48, 6, mid, customer_id=cid)
    same = _job(store, "Haken", 3600, 50, 6, mid, customer_id=cid)
    s = fresh.qty_suggest(store, store.get(same))
    assert s["qty"] == 6 and s["sure"]
    more = _job(store, "Haken", 1800, 184, 6, mid)  # gleiche Platte, viel mehr Objekte
    s = fresh.qty_suggest(store, store.get(more))
    assert s["qty"] == 23 and not s["sure"]
    store.set_setting("fresh_since", f"{time.time() - 86400:.0f}")
    html = fresh.card(store, store.get(more))
    assert 'value="23"' in html and "bitte prüfen" in html and "Zuletzt 6 Stück" in html
    assert 'value="Lena"' in html  # Kunde, für den das Modell meist gedruckt wurde
    assert "Passt, alles übernehmen" in html and "Nicht nötig" in html


def test_alles_uebernehmen() -> None:
    store = _store()
    cid = store.save_customer(None, "Café", None, None, 20)
    mid = mdl.create_model(store, "Untersetzer")
    prev = _job(store, "Untersetzer", 3 * 86400, 40, 4, mid, customer_id=cid, post_min=5)
    extras.add_extra(store, prev, None, 1, True, "Filzgleiter", 0.1)
    oid = od.create_order(store, cid, "Café-Set", None, None, None)
    item = od.add_item(store, oid, mid, None, 20)
    store.set_setting("fresh_since", f"{time.time() - 86400:.0f}")
    j = _job(store, "Untersetzer", 1800, 80, 4, mid)
    html = fresh.card(store, store.get(j))
    assert "Café-Set" in html and 'name="copy_work"' in html
    form = MultiDict(model=str(mid), order_item=str(item), customer="Café", quantity="8", copy_work=str(prev), loc="Kiste 3")
    fresh.apply(store, j, form)
    got = store.get(j)
    assert got["fresh"] == 1 and got["order_item_id"] == item and got["customer_id"] == cid
    assert got["quantity"] == 8 and got["post_min"] == 5 and got["location_name"] == "Kiste 3"
    xs = extras.job_extras(store, j)
    assert xs and xs[0]["name"] == "Filzgleiter"
    assert fresh.count(store) == 0
    assert fresh.section(store)[0] == "" and "Alles erledigt." in mdl.page_hints(store)


def test_abgebrochen_ursache_und_papierkorb() -> None:
    store = _store()
    cid = store.save_customer(None, "Max", None, None, 20)
    store.set_setting("fresh_since", f"{time.time() - 86400:.0f}")
    a = _job(store, "Figur", 1800, 20, 1, None, customer_id=cid, status="abgebrochen")
    html = fresh.card(store, store.get(a))
    assert "Fehldruck" in html and 'name="defect"' in html and "Papierkorb" in html and "berechnen" in html
    assert 'name="quantity"' not in html
    fresh.apply(store, a, MultiDict(customer="Max", defect="adhesion", keep="1", defect_charge="pct", defect_value="30"))
    j = store.get(a)
    assert j["defect"] == "adhesion" and j["defect_charge"] == "pct" and j["defect_value"] == 30 and j["fresh"] == 1
    b = _job(store, "Figur", 900, 5, 1, None, status="abgebrochen")
    fresh.apply(store, b, MultiDict(defect="filament_break", keep="0"))
    assert store.get(b) is None and store.trash_count() == 1


def test_glocke_fragt_nicht_doppelt() -> None:
    from app import defhints
    store = _store()
    store.set_setting("defhints_since", f"{time.time() - 86400:.0f}")
    store.set_setting("fresh_since", f"{time.time() - 86400:.0f}")
    a = _job(store, "Figur", 1800, 20, 1, None, status="abgebrochen")
    assert defhints.cause_jobs(store) == []  # die Karte „Neu gedruckt“ fragt nach der Ursache
    fresh.dismiss(store, a)
    assert [j["id"] for j in defhints.cause_jobs(store)] == [a]  # „Nicht nötig“ → dann die Glocke


def test_arbeit_und_zubehoer_direkt() -> None:
    """Ohne Vorlage vom letzten Mal: Arbeit, Zubehör und einmaliger Posten direkt auf der Karte, „Passt“ übernimmt alles."""
    store = _store()
    ring = extras.save_accessory(store, None, name="Schlüsselring", unit_price=0.2, stock=50)
    store.set_setting("fresh_since", f"{time.time() - 86400:.0f}")
    j = _job(store, "Anhänger", 1800, 30, 3)
    html = mdl.page_hints(store)  # Karte steht auf „Zu erledigen“
    assert "data-ng-work" in html and "data-zk-pick" in html and "data-ng-free" in html
    assert 'id="zkpick"' in html and "Schlüsselring" in html  # Inventar-Dialog auf der Seite
    assert 'name="copy_work"' not in html
    form = MultiDict(quantity="4", work_set="1", prep_min="5", post_min="1,5", acc=f"[[{ring}, 1]]",
                     xname="Geschenkbeutel", xamount="0,50")
    fresh.apply(store, j, form)
    got = store.get(j)
    assert got["prep_min"] == 5 and got["post_min"] == 1.5 and not got["post_once"]
    xs = {x["name"]: x for x in extras.job_extras(store, j)}
    assert xs["Schlüsselring"]["qty"] == 1 and xs["Schlüsselring"]["per_piece"]
    assert xs["Geschenkbeutel"]["unit_price"] == 0.5 and not xs["Geschenkbeutel"]["per_piece"]
    assert abs(got["cost_extras"] - (4 * 0.2 + 0.5)) < 1e-6  # Zubehör pro Stück × neue Stückzahl
    assert extras.reserved(store)[ring] == 4


def test_ohne_arbeit_bleibt_alles_wie_es_ist() -> None:
    """Arbeit-Felder ohne geöffnete Zeile (work_set leer) ändern nichts, Übernehmen vom letzten Mal bleibt."""
    store = _store()
    prev = _job(store, "Haken", 3 * 86400, 10, 1, post_min=4)
    store.set_setting("fresh_since", f"{time.time() - 86400:.0f}")
    j = _job(store, "Haken", 1800, 10, 1)
    fresh.apply(store, j, MultiDict(copy_work=str(prev), work_set="", prep_min="", post_min="", acc=""))
    assert store.get(j)["post_min"] == 4


def test_auftragsdruck_ohne_karte() -> None:
    store = _store()
    fresh.count(store)  # Startpunkt
    plain = _job(store, "Einzeln", -60, 10)
    linked = _job(store, "Im Auftrag", -60, 10, order_item_id=7)
    asked = _job(store, "Auftrag, Modell unklar", -60, 10, order_item_id=7, model_hint=1)
    broken = _job(store, "Auftrag, abgebrochen", -60, 10, order_item_id=7, status="abgebrochen")
    again = _job(store, "Auftrag, Nachdruck?", -60, 10, order_item_id=7, reprint_hint="3")
    ids = {j["id"] for j in fresh.open_jobs(store)}
    assert linked not in ids and {plain, asked, broken, again} <= ids
    assert not fresh.is_open(store, store.get(linked))


def test_einzeldruck_ohne_modellkasten() -> None:
    store = _store()
    fresh.count(store)
    jid = _job(store, "Einzeln", -60, 10)
    html = fresh.card(store, store.get(jid))
    assert "models?q=" not in html and "<small>Modell</small>" not in html
