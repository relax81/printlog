"""Glocke: Teile einer Figur nicht als gleiches Modell vorschlagen, ✕ „eigenes Modell“, Hinweis „Zum Projekt?“.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import projhints as ph  # noqa: E402
from app.db import Store  # noqa: E402

IMG = Path(tempfile.mkdtemp())


def _store():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_setting("models_ready", "1")
    store.set_setting("model_ask", "always")  # Erkennungsfragen wie früher (Standard: nur bei offenem Auftrag)
    return store


def _job(store, name, ts, **f):
    f.setdefault("weight_g", 20)
    return store.insert(printer="a1", task_name=name, state="done", status="fertig", start_ts=ts, end_ts=ts + 600,
                        created_at=ts, **f)


def test_siblings() -> None:
    assert mdl.siblings("club lego brick figur hat", "club lego brick figur korpus ohne schriftzug")
    assert mdl.siblings("lego brick figur fahnenhalter beige", "club 06 lego brick figur hat")
    assert not mdl.siblings("schluesselanhaenger name", "schluesselanhaenger namen")  # Tippfehler
    assert not mdl.siblings("wolfbox", "wolfbox klein")  # nur ein Zusatz: weiter „ähnlich“
    assert not mdl.siblings("phone stand", "phone stand")
    assert not mdl.siblings("card 1", "toy set 1 plate 2")  # nur die „1“ gemeinsam


def test_teile_einer_figur_werden_eigene_modelle() -> None:
    store = _store()
    t0 = time.time() - 5 * 86400
    hat = _job(store, "Club Lego Brick Figur_hat", t0, weight_g=6)
    mdl.recognize(store, hat, IMG)
    body = _job(store, "Club Lego Brick Figur_Korpus ohne Schriftzug", t0 + 3600, weight_g=18)
    assert mdl.recognize(store, body, IMG) is None  # keine Frage „Hut?“
    jh, jb = store.get(hat), store.get(body)
    assert jb["model_state"] == "new" and jb["model_id"] != jh["model_id"] and not jb["model_hint"]
    # „ähnlich“ bleibt bei echten Varianten
    v = _job(store, "Club Lego Brick Figur_hat klein", t0 + 7200, weight_g=5)
    mdl.recognize(store, v, IMG)
    assert store.get(v)["model_state"] == "suggest"


def test_alte_fragen_werden_neu_bewertet() -> None:
    store = _store()
    t0 = time.time() - 5 * 86400
    hat = _job(store, "Figur hat", t0)
    mdl.recognize(store, hat, IMG)
    mid = store.get(hat)["model_id"]
    # Frage aus der alten Regel: Korpus → „Figur hat“?
    body = _job(store, "Figur Korpus", t0 + 60, model_state="suggest", model_hint=1, model_cands=f"[[{mid}, 35, [\"similar\"]]]")
    assert mdl.hint_count(store) == 1
    mdl.recognize_pending(store, IMG)
    jb = store.get(body)
    assert not jb["model_hint"] and jb["model_id"] and jb["model_id"] != mid
    assert mdl.hint_count(store) == 0


def test_x_eigenes_modell_fragt_nie_wieder() -> None:
    store = _store()
    t0 = time.time() - 5 * 86400
    a = _job(store, "Wolfbox", t0)
    mdl.recognize(store, a, IMG)
    b = _job(store, "Wolfbox klein", t0 + 60)
    mdl.recognize(store, b, IMG)
    assert store.get(b)["model_hint"] == 1
    html = mdl.hint_card(store, store.get(b), "hints", None, with_job=True)
    assert "Passt so, eigenes Modell" in html and "Dieser Druck" in html and "Vorschlag: Modell" in html
    assert "<mark>klein</mark>" in html and "Name ähnlich" in html
    mdl.make_new(store, b)
    jb = store.get(b)
    assert not jb["model_hint"] and jb["model_id"] != store.get(a)["model_id"]
    c = _job(store, "Wolfbox klein", t0 + 120)
    mdl.recognize(store, c, IMG)
    assert store.get(c)["model_id"] == jb["model_id"]  # gleicher Name wie das neue Modell, nicht mehr „Wolfbox“


def test_zubehoer_zaehlt_nicht_in_der_glocke() -> None:
    from app import extras

    store = _store()
    extras.save_accessory(store, None, name="Magnet", stock=2, warn_at=5)
    assert extras.low_stock(store)
    assert mdl.hint_count(store) == 0


def _project(store, t0):
    hat = _job(store, "Figur hat", t0)
    body = _job(store, "Figur Korpus", t0 + 3600)
    for j in (hat, body):
        mdl.recognize(store, j, IMG)
    pid = store.create_project([hat, body], name="Brick-Figur")
    return pid, hat, body


def test_zum_projekt_gleiches_modell_und_zusatz() -> None:
    store = _store()
    t0 = time.time() - 2 * 86400
    store.set_setting("projhints_since", f"{t0:.0f}")
    pid, hat, _ = _project(store, t0)
    more = _job(store, "Figur hat", t0 + 86400)  # noch ein Hut
    flag = _job(store, "Figur Fahnenhalter", t0 + 86400)  # anderes Teil derselben Figur
    other = _job(store, "Handyständer", t0 + 86400)
    for j in (more, flag, other):
        mdl.recognize(store, j, IMG)
    hints = ph.check_pending(store)
    assert len(hints) == 2 and ph.count(store) == 2
    assert store.get(more)["proj_hint"] == str(pid) and store.get(flag)["proj_hint"] == str(pid)
    assert store.get(other)["proj_hint"] == ""
    assert ph.match(store, store.get(more))[1] == "model" and ph.match(store, store.get(flag))[1] == "sibling"
    html = ph.card(store, store.get(flag), "hints")
    assert "Brick-Figur" in html and "Gehört nicht dazu" in html and "gleicher Anfang" in html
    n_models = store._conn.execute("SELECT COUNT(*) FROM jobs WHERE model_hint = 1").fetchone()[0]
    assert mdl.hint_count(store) == 2 + n_models
    assert ph.answer(store, more, add=True) == pid
    assert store.get(more)["project_id"] == pid
    ph.answer(store, flag, add=False)
    assert store.get(flag)["proj_hint"] == "" and not store.get(flag)["project_id"]
    assert ph.count(store) == 0
    ph.check_pending(store)
    assert ph.count(store) == 0  # beantwortet bleibt beantwortet


def test_zum_projekt_gelernt_und_zeitfenster() -> None:
    store = _store()
    t0 = time.time() - 30 * 86400
    store.set_setting("projhints_since", f"{t0:.0f}")
    pid, hat, body = _project(store, t0)
    late = _job(store, "Figur hat", t0 + 20 * 86400)  # zu spät für das alte Projekt
    mdl.recognize(store, late, IMG)
    ph.check_pending(store)
    assert store.get(late)["proj_hint"] == ""
    # gelernt: Hut und Korpus lagen schon zusammen; neues Projekt mit einem Korpus, dann ein Hut
    b2 = _job(store, "Figur Korpus", t0 + 25 * 86400)
    mdl.recognize(store, b2, IMG)
    p2 = store.create_project([b2], name="Zweite Figur")
    h2 = _job(store, "Figur hat", t0 + 25 * 86400 + 3600)
    mdl.recognize(store, h2, IMG)
    ph.check_pending(store)
    assert store.get(h2)["proj_hint"] == str(p2)
    assert ph.match(store, store.get(h2))[1] == "learned"


def test_modelle_seite_gehoert_zu() -> None:
    store = _store()
    pid, hat, body = _project(store, time.time() - 86400)
    groups = ph.group_of(store)
    assert groups[store.get(hat)["model_id"]] == (pid, "Brick-Figur")
    html = mdl.page_models(store)
    # Teile stehen gebündelt unter einer Projektkarte statt verstreut mit „gehört zu“
    card = html[html.index(f'id="p{pid}"'):]
    card = card[:card.index('id="mmpop"')]
    assert "Brick-Figur" in card and "2 Teile" in card and "gehört zu" not in html
    for j in (hat, body):
        assert f'id="m{store.get(j)["model_id"]}"' in card
    assert f'<form id="pa{pid}" method="post" action="orders/from_project"' in html and f'form="pa{pid}"' in html
    assert 'class="mproj"' in html  # ohne Suche zugeklappt
    lone = _job(store, "Handyständer", time.time())
    mdl.recognize(store, lone, IMG)
    html = mdl.page_models(store, q="hat")
    assert 'class="mproj open"' in html and "1 passend" in html and f'id="m{store.get(lone)["model_id"]}"' not in html
    html = mdl.page_models(store)
    assert html.index('id="m' + str(store.get(lone)["model_id"]) + '"') < html.index(f'id="p{pid}"')  # neuestes zuerst


def test_neu_gedruckt_auftrag_vorschlag_in_einer_auswahl() -> None:
    """„Zum Projekt?“ steckt jetzt in der Auftragsauswahl der Karte „Neu gedruckt“ (eine Frage statt zwei)."""
    from app import fresh

    store = _store()
    t0 = time.time() - 2 * 86400
    store.set_setting("projhints_since", f"{t0:.0f}")
    pid, _, _ = _project(store, t0)
    more = _job(store, "Figur hat", t0 + 86400)
    mdl.recognize(store, more, IMG)
    ph.check_pending(store)
    html, warn = fresh._order_field(store, store.get(more))
    assert '<option value="proj" selected>' in html and "Brick-Figur" in html and 'name="proj"' not in html and warn
    fresh.apply(store, more, {"order_item": "proj"})
    assert store.get(more)["project_id"] == pid and store.get(more)["proj_hint"] == ""
