"""Filament → Einkauf: vormerken, Empfehlung, nach Hersteller sortiert, bestellt, angekommen?"""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from app import filametrics as fm
from app import filneed as fn
from app import shoplist as sl
from app.db import Store

NOW = time.time()


def _store() -> Store:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    fm.save_rolls(store, [
        {"id": "a", "type": "PLA", "color": "#2060E0", "g": 300.0, "used": 900.0, "brand": "B1", "cost": 20.0, "start": 1000.0},
        {"id": "b", "type": "PLA", "color": "#111111", "g": 3000.0, "used": 0.0, "brand": "B2"},
    ])
    store.set_setting("fm_sync_ts", f"{NOW:.0f}")
    return store


def test_empfehlung_vormerken_und_nach_hersteller_sortiert() -> None:
    store = _store()
    sug = sl.suggestions(store)
    assert [w["word"] for w in sug] == ["Blau"] and sug[0]["buy_rolls"] >= 1
    assert sl.add_suggestion(store, "PLA|Blau")
    assert not sl.suggestions(store) and sl.open_count(store) == 1  # steht schon auf der Liste
    sl.add(store, "PETG", "Rot", "Zeta", 2)
    sl.add(store, "PLA", "Weiß", "Alpha", 1)
    sl.add(store, "PLA", "Schwarz", "", 1)
    order = [b for b, _ in sl._by_brand(sl.load(store))]
    assert order == ["Alpha", "B1", "Zeta", ""]  # ohne Hersteller zuletzt
    sl.add(store, "PETG", "Rot", "Zeta", 1)  # gleicher Eintrag → Rollen zählen zusammen
    assert next(x for x in sl.load(store) if x["type"] == "PETG")["qty"] == 3
    txt = sl._text(sl.load(store))
    assert "Zeta:" in txt and "3× PETG" in txt
    html = sl.page(store)
    assert "Einkaufsliste" in html and "Zeta" in html and "≈" in html  # Preis aus Rolle a (20 €/kg)


def test_bestellt_angekommen_und_entfernen() -> None:
    store = _store()
    it = sl.add(store, "PLA", "Blau", "B1", 2)
    sl.update(store, it["id"], "inc")
    assert sl.load(store)[0]["qty"] == 3
    sl.update(store, it["id"], "order")
    assert sl.open_count(store) == 0 and "angekommen?" not in sl.page(store)
    fm.save_rolls(store, [{"id": "a", "type": "PLA", "color": "#2060E0", "g": 1300.0, "used": 0.0, "brand": "B1"}])
    assert "angekommen?" in sl.page(store)
    sl.update(store, it["id"], "del")
    assert sl.load(store) == []


def test_nachbestell_karte_hat_vormerken_knopf() -> None:
    store = _store()
    w = fn.reorder(store, fn.estimate(store, 7))[0]
    assert 'action="filament/shop"' in fn.warn_card(w, 7, listed=set())
    assert "Auf der Einkaufsliste" in fn.warn_card(w, 7, listed={"PLA|Blau"})
