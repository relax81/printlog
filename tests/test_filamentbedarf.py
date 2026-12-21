"""Aufträge → 🧵 Filament: geschätzter Filamentbedarf aus offenen Aufträgen und Ideen."""
from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path

from app import filneed as fn
from app import ideas as _ideas
from app import orders as od
from app import plates as pl
from app import printers as pcfg
from app.db import Store

NOW = datetime(2026, 3, 18, 12, 0).timestamp()
CALC = {"plates": [{"name": "Legs", "minutes": 60, "fil": [{"type": "PLA", "color": "#FFFFFF", "grams": 50}]},
                   {"name": "Neck", "minutes": 60, "fil": [{"type": "PLA", "color": "#ffffff", "grams": 30},
                                                           {"type": "PLA", "color": "#000000", "grams": 5}]},
                   {"name": "Head", "minutes": 600, "fil": [{"type": "PETG", "color": "#D8322B", "grams": 100}]}]}


def _setup(printers: tuple[str, str] = ("h2s", "p1s")) -> tuple[Store, int]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    pcfg.save(store, [{"key": "h2s", "name": "Big"}, {"key": "p1s", "name": "Small"}])
    oid = od.create_order(store, None, "Deer", None, None, None)
    it = od.add_item(store, oid, None, "Deer", 1, n_plates=3)
    store._conn.execute("UPDATE order_items SET calc = ? WHERE id = ?", (json.dumps(CALC), it))
    store._conn.commit()
    pl.save_estimates(store, it, [{"plate": 1, "name": "Legs", "est_min": 60, "est_printer": printers[0]},
                                  {"plate": 2, "name": "Neck", "est_min": 60, "est_printer": printers[1]},
                                  {"plate": 3, "name": "Head", "est_min": 600, "est_printer": "h2s"}])
    od.set_item(store, it, by_plate=1)
    return store, it


def _row(r: dict, typ: str, col: str) -> dict:
    return next(x for x in r["rows"] if x["type"] == typ and x["color"] == col)


def test_bedarf_pro_farbe_und_spulen_bei_gleichzeitigem_druck() -> None:
    store, _ = _setup()
    r = fn.estimate(store, 7, True, True, NOW)
    white = _row(r, "PLA", "#FFFFFF")  # Farben gleich geschrieben zusammengefasst
    assert white["soon"] == 80 and white["later"] == 0
    assert white["parallel"] == 2 and white["spools"] == 2  # Legs (Big) und Neck (Small) laufen gleichzeitig
    assert _row(r, "PLA", "#000000")["spools"] == 1
    assert r["sum"]["soon"] == 185
    assert fn.estimate(store, 7, False, True, NOW)["rows"][0]["spools"] == 1  # abgeschaltet: nur je angefangenes kg


def test_gleicher_drucker_eine_spule() -> None:
    store, _ = _setup(("h2s", "h2s"))
    assert _row(fn.estimate(store, 7, True, True, NOW), "PLA", "#FFFFFF")["spools"] == 1  # nacheinander auf einem Drucker


def test_zeitraum_trennt_naechste_tage_und_danach() -> None:
    store, _ = _setup(("h2s", "h2s"))
    # Big: Legs 12:00–13:00, Neck ab 13:10, Head ab 14:20 → im 3-Tage-Fenster alles, in einem sehr kurzen nicht
    r = fn.estimate(store, 3, True, True, NOW)
    assert _row(r, "PETG", "#D8322B")["soon"] == 100
    store._conn.execute("UPDATE plate_info SET est_min = 6000 WHERE name = 'Legs'")  # Legs blockiert Big > 3 Tage
    store._conn.commit()
    r = fn.estimate(store, 3, True, True, NOW)
    assert _row(r, "PETG", "#D8322B")["later"] == 100 and _row(r, "PETG", "#D8322B")["soon"] == 0


def test_wunschfarbe_geht_vor_und_ideen_extra() -> None:
    store, it = _setup()
    store._conn.execute("INSERT INTO plate_colors (item_id, plate, colors) VALUES (?, 3, ?)", (it, json.dumps(["#00FF00"])))
    store._conn.commit()
    _ideas.add(store, "https://makerworld.com/x/1", "Stern",
               data={"plates": [{"name": "", "minutes": 30, "fil": [{"type": "PLA", "color": "#000000", "grams": 20}]}]})
    r = fn.estimate(store, 7, True, True, NOW)
    assert _row(r, "PETG", "#00FF00")["soon"] == 100
    black = _row(r, "PLA", "#000000")
    assert black["soon"] == 5 and black["ideas"] == 20
    assert not any(x["ideas"] for x in fn.estimate(store, 7, True, False, NOW)["rows"])


def test_seite_und_umschalter() -> None:
    store, _ = _setup()
    html = fn.page(store)
    assert 'href="filament?tab=need" class="on"' in html and "Spulen" in html and "Filametrics" in html
    assert 'href="filament"' not in _ideas.seg(store, "orders")  # eigener Menüpunkt statt Umschalter bei Aufträgen
    assert '<a href="filament"' in html  # Menü oben


def test_bestand_spalte_erst_mit_quelle() -> None:
    store, _ = _setup()
    assert fn.estimate(store, 7)["stock"] is False
    fn.STOCK_SOURCES.append(lambda s: {("PLA", "#FFFFFF"): 750.0, ("PLA+", "#F4F4F2"): 250.0})
    try:
        r = fn.estimate(store, 7, now=NOW)
        assert r["stock"] and _row(r, "PLA", "#FFFFFF")["stock"] == 1000.0  # gleiche Familie + Farbwort zählt mit
        assert _row(r, "PLA", "#000000")["stock"] == 0.0
        assert "Bestand" in fn.page(store)
    finally:
        fn.STOCK_SOURCES.pop()


def test_aehnliche_toene_zusammen() -> None:
    store, _ = _setup()
    _ideas.add(store, "https://makerworld.com/x/2", "Schneemann",
               data={"plates": [{"name": "", "minutes": 30, "fil": [{"type": "PLA", "color": "#F4EEE6", "grams": 40}]}]})
    r = fn.estimate(store, 7, True, True, NOW)
    white = [x for x in r["rows"] if x["type"] == "PLA" and fn.color_word(x["color"]) == "Weiß"]
    assert len(white) == 1 and white[0]["soon"] == 80 and white[0]["ideas"] == 40
    assert [c for c, _g in white[0]["shades"]] == ["#FFFFFF", "#F4EEE6"]
    assert "2 Töne" in fn.page(store)
    sep = fn.estimate(store, 7, True, True, NOW, similar=False)
    assert sum(1 for x in sep["rows"] if fn.color_word(x["color"]) == "Weiß") == 2
