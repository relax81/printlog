"""Glocke: Nachdruck erkennen (mit Frage, ob der Fehldruck berechnet wird) und „Fehldruck: Ursache fehlt“.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import defhints as dh  # noqa: E402
from app import models as mdl  # noqa: E402
from app import projhints as ph  # noqa: E402
from app.db import Store  # noqa: E402

IMG = Path(tempfile.mkdtemp())


def _store(t0):
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_setting("models_ready", "1")
    store.set_setting("defhints_since", f"{t0 - 3600:.0f}")
    store.set_setting("projhints_since", f"{t0 - 3600:.0f}")
    return store


def _job(store, name, ts, status="fertig", **f):
    f.setdefault("weight_g", 20)
    jid = store.insert(printer="a1", task_name=name, state="done", status=status, start_ts=ts, end_ts=ts + 600,
                       created_at=ts, **f)
    mdl.recognize(store, jid, IMG)
    return jid


def test_nachdruck_erkennen_und_berechnen() -> None:
    t0 = time.time() - 2 * 86400
    store = _store(t0)
    anna = store.save_customer(None, "Anna", None, None)
    bert = store.save_customer(None, "Bert", None, None)
    fail = _job(store, "Drache", t0, status="abgebrochen", progress=40, customer_id=anna)
    other_cust = _job(store, "Drache", t0 + 1800, customer_id=bert)  # anderer Kunde: kein Nachdruck
    other = _job(store, "Vase", t0 + 3600, customer_id=anna)  # anderes Modell
    rp = _job(store, "Drache", t0 + 7200)  # ohne Kunde, gleiches Modell
    hints = dh.check_pending(store)
    assert store.get(other_cust)["reprint_hint"] == "" and store.get(other)["reprint_hint"] == ""
    assert store.get(rp)["reprint_hint"] == str(fail)
    assert any("Nachdruck von" in h for h in hints)
    assert dh.count(store) == 2  # Nachdruck-Frage + Ursache fehlt
    html = dh.reprint_card(store, store.get(rp), "hints")
    assert "Ist das der Nachdruck von" in html and "Anna" in html and "Voll berechnen" in html and "gleiches Modell" in html
    assert dh.answer_reprint(store, rp, True, "pct", 30) == fail
    f, r = store.get(fail), store.get(rp)
    assert r["reprint_of"] == fail and r["customer_id"] == anna  # Kunde vom Fehldruck übernommen
    assert f["defect_charge"] == "pct" and f["defect_value"] == 30
    assert dh.count(store) == 1
    dh.check_pending(store)
    assert dh.reprint_jobs(store) == []  # beantwortet bleibt beantwortet


def test_kein_nachdruck_und_ohne_abrechnung() -> None:
    t0 = time.time() - 2 * 86400
    store = _store(t0)
    fail = _job(store, "Schale", t0, status="abgebrochen")
    rp = _job(store, "Schale", t0 + 3600)
    dh.check_pending(store)
    html = dh.reprint_card(store, store.get(rp), "hints")
    assert "Ja, ist der Nachdruck" in html and "Voll berechnen" not in html  # ohne Kunde keine Frage nach dem Preis
    dh.answer_reprint(store, rp, False)
    assert not store.get(rp)["reprint_of"] and dh.reprint_jobs(store) == []
    # zu spät: außerhalb des Zeitfensters
    late = _job(store, "Schale", t0 + (dh.WINDOW_DAYS + 1) * 86400)
    dh.check_pending(store)
    assert store.get(late)["reprint_hint"] == ""
    assert store.get(fail)["reprint_hint"] is None  # Fehldrucke selbst werden nicht als Nachdruck geprüft


def test_nachdruck_vor_zum_projekt() -> None:
    t0 = time.time() - 2 * 86400
    store = _store(t0)
    ok = _job(store, "Figur hat", t0 - 600)
    fail = _job(store, "Figur hat", t0, status="abgebrochen")
    pid = store.create_project([ok, fail], name="Figur")
    rp = _job(store, "Figur hat", t0 + 3600)
    dh.check_pending(store)
    ph.check_pending(store)
    assert store.get(rp)["proj_hint"] == str(pid)
    assert ph.count(store) == 0 and len(dh.reprint_jobs(store)) == 1  # erst die Nachdruck-Frage
    dh.answer_reprint(store, rp, True, "none")
    assert store.get(rp)["project_id"] == pid  # Ja legt ihn ins Projekt des Fehldrucks
    assert ph.count(store) == 0


def test_ursache_fehlt() -> None:
    t0 = time.time() - 2 * 86400
    store = _store(t0)
    old = _job(store, "Alt", t0 - 10 * 86400, status="abgebrochen")
    a = _job(store, "Becher", t0, status="abgebrochen", progress=12)
    b = _job(store, "Teller", t0 + 60, status="abgebrochen")
    c = _job(store, "Löffel", t0 + 120, status="abgebrochen")
    d = _job(store, "Gabel", t0 + 180, status="abgebrochen")
    hints = dh.check_pending(store)
    assert sum("Ursache fehlt" in h for h in hints) == 4
    assert not any("Ursache fehlt" in h for h in dh.check_pending(store))  # nur einmal melden
    assert {j["id"] for j in dh.cause_jobs(store)} == {a, b, c, d} and dh.older_without_cause(store) == 1
    assert mdl.hint_count(store) >= 4
    page = mdl.page_hints(store)
    assert "Was war die Ursache?" in page and "Filament gebrochen" in page and "älterer Fehldruck" in page
    assert dh.answer_cause(store, a, "adhesion") == ""
    assert store.get(a)["defect"] == "adhesion"
    assert dh.answer_cause(store, b, "other") == "note"  # Sonstiges → Notiz
    dh.answer_cause(store, c, "ok")
    assert not store.get(c)["is_scrap"]
    dh.answer_cause(store, d, "no")
    assert dh.cause_jobs(store) == [] and store.get(old)["defect"] is None
