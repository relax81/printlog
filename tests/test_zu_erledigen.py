"""„Zu erledigen“: Glocke und „Neu gedruckt“ an einem Ort, Fragen zu neuen Drucken nur in deren Karte.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from multidict import MultiDict  # noqa: E402

from app import defhints as dh  # noqa: E402
from app import fresh  # noqa: E402
from app import models as mdl  # noqa: E402
from app.db import Store  # noqa: E402

IMG = Path(tempfile.mkdtemp())


def _store(t0: float) -> Store:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_setting("models_ready", "1")
    for k in ("defhints_since", "projhints_since", "fresh_since"):
        store.set_setting(k, f"{t0 - 3600:.0f}")
    return store


def _job(store: Store, name: str, ts: float, status: str = "fertig", **f) -> int:
    f.setdefault("weight_g", 20)
    jid = store.insert(printer="a1", task_name=name, state="done", status=status, start_ts=ts, end_ts=ts + 600,
                       created_at=ts, **f)
    mdl.recognize(store, jid, IMG)
    return jid


def test_nachdruck_in_der_karte_nicht_doppelt() -> None:
    t0 = time.time() - 86400
    store = _store(t0)
    anna = store.save_customer(None, "Anna", None, None)
    fail = _job(store, "Drache", t0, status="abgebrochen", progress=40, customer_id=anna)
    store.update(fail, fresh=1)  # Fehldruck schon durchgesehen (Ursache offen) – sonst stünde auch er als Karte da
    rp = _job(store, "Drache", t0 + 7200)
    dh.check_pending(store)
    assert store.get(rp)["reprint_hint"] == str(fail)
    assert fresh.is_open(store, store.get(rp))
    # Nachdruck-Frage steht in der Karte, nicht noch einmal unter „Weitere Fragen“; Glocke zählt den Druck einmal
    html = fresh.card(store, store.get(rp))
    assert 'name="reprint"' in html and "Ist das der Nachdruck von" in html and "voll berechnen" in html
    # Original als Kachel: Link auf den Fehldruck (neuer Tab), Name, Kunde, Abbruch-Stand
    assert f'class="ngo" href="job?id={fail}" target="_blank"' in html
    tile = html.split('class="ngo"', 1)[1].split("</a>", 1)[0]
    assert "Drache" in tile and "Anna" in tile and "40 %" in tile
    assert dh.count(store) == 1  # nur „Ursache fehlt“ des Fehldrucks
    page = mdl.page_hints(store)
    assert "Zu erledigen" in page and page.count(f'id="rp{rp}"') == 0 and 'name="reprint"' in page
    n = mdl.hint_count(store)
    assert n == fresh.count(store) + 1
    m = str(store.get(rp)["model_id"] or "new")  # Modell-Feld schickt die Karte immer mit
    fresh.apply(store, rp, MultiDict(model=m, reprint="pct", reprint_pct="30", quantity="1"))
    f, r = store.get(fail), store.get(rp)
    assert r["reprint_of"] == fail and r["fresh"] == 1 and f["defect_charge"] == "pct" and f["defect_value"] == 30
    assert mdl.hint_count(store) == n - 1


def test_nicht_noetig_fragt_weiter_unten() -> None:
    t0 = time.time() - 86400
    store = _store(t0)
    fail = _job(store, "Drache", t0, status="abgebrochen", progress=40)
    store.update(fail, fresh=1)  # Fehldruck schon durchgesehen (Ursache offen) – sonst stünde auch er als Karte da
    rp = _job(store, "Drache", t0 + 7200)
    dh.check_pending(store)
    fresh.dismiss(store, rp)  # „Nicht nötig“: Karte weg, die offene Frage wandert unter „Weitere Fragen“
    page = mdl.page_hints(store)
    assert f'id="rp{rp}"' in page and "Weitere Fragen" in page
    assert dh.count(store) == 2 and store.get(fail)


def test_kein_nachdruck_und_leiste() -> None:
    t0 = time.time() - 86400
    store = _store(t0)
    fail = _job(store, "Drache", t0, status="abgebrochen", progress=40)
    store.update(fail, fresh=1)
    rp = _job(store, "Drache", t0 + 7200)
    dh.check_pending(store)
    strip = fresh.strip(store)
    assert 'href="hints"' in strip and "zu erledigen" in strip and "1 neuer Druck" in strip and "1 weitere Frage" in strip
    fresh.apply(store, rp, MultiDict(reprint="no", quantity="1"))
    assert not store.get(rp)["reprint_of"] and store.get(rp)["reprint_hint"] == ""
    assert "Alles erledigt." not in mdl.page_hints(store)  # Ursache fehlt bleibt offen
