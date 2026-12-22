"""Kalender → Drucker: Zeitstrahl mit gedruckten, laufenden und geplanten Platten."""
from __future__ import annotations

import tempfile
from datetime import date, datetime
from pathlib import Path

from app import orders as od
from app import plates as pl
from app import printers as pcfg
from app import printplan as pp
from app.db import Store
from app.stats import page_calendar

NOW = datetime(2026, 3, 18, 12, 0).timestamp()
T0 = datetime(2026, 3, 18).timestamp()
T1 = T0 + 86400


def _setup(due: str | None = None) -> tuple[Store, int]:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    pcfg.save(store, [{"key": "h2s", "name": "Big"}, {"key": "p1s", "name": "Small"}])
    oid = od.create_order(store, None, "Deer", due, None, None)
    od.set_planned(store, oid, True)
    it = od.add_item(store, oid, None, "Deer", 1, n_plates=3)
    pl.save_estimates(store, it, [{"plate": 1, "name": "Legs", "est_min": 60, "est_printer": "h2s"},
                                  {"plate": 2, "name": "Neck", "est_min": 30, "est_printer": "p1s"},
                                  {"plate": 3, "name": "Head", "est_min": 120}])
    od.set_item(store, it, by_plate=1)
    return store, it


def _row(d: dict, key: str) -> dict:
    return next(r for r in d["rows"] if r["key"] == key)


def _plans(r: dict) -> list[dict]:
    return sorted((b for b in r["bars"] if b["kind"] == "plan"), key=lambda b: b["s"])


def test_geplant_hinter_laufendem_druck() -> None:
    store, _ = _setup()
    store.insert(printer="h2s", task_name="Vase", state="running", start_ts=NOW - 3600, created_at=NOW)
    d = pp.build(store, T0, T1, NOW, {"h2s": {"end": NOW + 1800, "progress": 66.0}})
    big, small = _row(d, "h2s"), _row(d, "p1s")
    assert big["run"]["e"] == NOW + 1800 and big["run"]["progress"] == 66.0 and big["run"]["src"] == "ha"
    legs = _plans(big)[0]
    assert legs["name"] == "Legs" and legs["s"] == NOW + 1800 + pp.GAP_S  # nach dem laufenden Druck + Plattenwechsel
    neck, head = _plans(small)
    assert neck["s"] == NOW and not neck["auto"]  # Small ist frei: beginnt jetzt, nie in der Vergangenheit
    assert head["name"] == "Head" and head["auto"]  # ohne Drucker: der zuerst freie
    assert small["waiting"] == 2 and d["running"] == 1
    assert "frei · 2 Platten warten" in pp._status(small, NOW)


def test_platte_auf_anderem_drucker_wandert_mit() -> None:
    store, it = _setup()
    j = store.insert(printer="p1s", task_name="Deer_Legs", gcode_plate=1, state="running", start_ts=NOW - 600, created_at=NOW)
    od.link(store, j, it)
    d = pp.build(store, T0, T1, NOW, {})
    assert [b["name"] for b in _plans(_row(d, "h2s"))] == ["Head"]  # Legs läuft jetzt auf Small
    small = _row(d, "p1s")
    assert small["run"]["e"] == NOW + 50 * 60 and small["run"]["src"] == "order"  # Ende aus der Schätzung (60 min)
    assert [b["name"] for b in _plans(small)] == ["Neck"]


def test_zu_spaet_fuer_abholdatum() -> None:
    store, _ = _setup(due="2026-03-18")
    store.insert(printer="h2s", task_name="Long", state="running", start_ts=NOW - 60, created_at=NOW)
    d = pp.build(store, T0, T1, NOW, {"h2s": {"end": NOW + 11.5 * 3600, "progress": None}})
    legs = _plans(_row(d, "h2s"))[0]
    assert legs["late"] and "Zu spät für 18.3." in pp._pop(legs, _row(d, "h2s"), NOW)
    assert not _plans(_row(d, "p1s"))[0]["late"]


def test_auslastung_und_fehldruck() -> None:
    store, _ = _setup()
    store.insert(printer="p1s", task_name="A", state="done", status="fertig", start_ts=T0 + 3600, end_ts=T0 + 4 * 3600, created_at=T0)
    store.insert(printer="p1s", task_name="B", state="done", status="abgebrochen", start_ts=T0 + 5 * 3600,
                 end_ts=T0 + 6 * 3600, created_at=T0)
    d = pp.build(store, T0, T1, NOW, {}, plan=False)
    small = _row(d, "p1s")
    assert [b["kind"] for b in small["bars"]] == ["done", "cancel"]
    assert round(small["pct"]) == round(4 / 12 * 100)  # 4 h von 12 h bis jetzt
    assert small["last_end"] == T0 + 6 * 3600 and small["waiting"] == 2  # geplantes zählt, auch wenn ausgeblendet


def test_live_werte_aus_ha() -> None:
    v = pp.parse_live(None, {"state": "90", "attributes": {"unit_of_measurement": "min"}}, {"state": "40"}, NOW)
    assert v == {"end": NOW + 5400, "progress": 40.0}
    v = pp.parse_live({"state": "2026-03-18T14:00:00+00:00"}, {"state": "1.5", "attributes": {"unit_of_measurement": "h"}}, None, NOW)
    assert v["end"] == datetime.fromisoformat("2026-03-18T14:00:00+00:00").timestamp() and v["progress"] is None
    assert pp.parse_live({"state": "unknown"}, {"state": "unavailable"}, {"state": "x"}, NOW) == {"end": None, "progress": None}


def test_seiten() -> None:
    store, _ = _setup()
    store.insert(printer="h2s", task_name="Vase", state="done", status="fertig", start_ts=NOW - 7200, end_ts=NOW - 3600, created_at=NOW)
    for rng in ("day", "week", "month"):
        h = page_calendar(store, None, "printers", rng, date.today().isoformat())
        assert "tl-head" in h and "Alle Drucker" in h and "Big" in h and "Small" in h
    assert "calendar?view=printers" in page_calendar(store, None)  # Umschalter in der Monatsansicht
    m = pp.month_hours(store, date.today().replace(day=1), NOW)
    assert isinstance(m, dict)


def test_nur_eingeplante_auftraege_im_zeitstrahl() -> None:
    store, _ = _setup()
    other = od.create_order(store, None, "Other", None, None, None)
    od.add_item(store, other, None, "Other", 1, est_min=45, per_plate=1)
    names = [b["name"] for r in pp.build(store, T0, T1, NOW, {})["rows"] for b in r["bars"] if b["kind"] == "plan"]
    assert sorted(names) == ["Head", "Legs", "Neck"]  # „Other“ ist nicht eingeplant
    od.set_planned(store, next(o["id"] for o in od.all_orders(store) if o["title"] == "Deer"), False)
    assert not [b for r in pp.build(store, T0, T1, NOW, {})["rows"] for b in r["bars"] if b["kind"] == "plan"]


def test_statusleiste_laeuft_und_frei() -> None:
    store, _ = _setup()
    store.insert(printer="h2s", task_name="Vase", state="running", start_ts=NOW - 3600, created_at=NOW)
    html = pp.strip(store, {"h2s": {"end": NOW + 1800, "progress": None}}, NOW)
    assert "Big" in html and "fertig ~12:30" in html and "Small" in html and "frei" in html
    assert "1 Auftrag eingeplant" in html and "calendar?view=printers" in html
