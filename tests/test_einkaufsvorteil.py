"""Einkaufspreis aus Filametrics-Rollen, Zuordnung zum Drucker, Glocke „Welche Rolle?“, Statistik Einkaufsvorteil."""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from app import buy, costing
from app.db import Store

NOW = time.time()


def _store() -> Store:
    s = Store(Path(tempfile.mkdtemp()) / "t.db")
    s.set_setting("printers", json.dumps([{"key": "h2s", "name": "Bambu Lab H2S"}]))
    s._conn.execute("INSERT INTO material_prices (key, kind, eur_per_kg) VALUES ('PLA', 'type', 25)")
    s._conn.commit()
    return s


def _roll(i: str, cost: float, printer: str = "H2S", color: str = "#FF0000", brand: str = "BrandA", g: float = 800) -> dict:
    return {"id": i, "type": "PLA", "brand": brand, "name": "Basic", "color_name": "Red", "color": color, "g": g, "start": 1000,
            "cost": cost, "printer": printer, "loc": "", "used": 0}


def _job(s: Store, grams: float = 100, color: str = "#FF0000FF") -> dict:
    mats = [{"slot": "1", "name": "PLA Basic", "type": "PLA", "color": color, "grams": grams}]
    s._conn.execute("INSERT INTO jobs (printer, state, start_ts, end_ts, created_at, materials, status) "
                    "VALUES ('h2s', 'done', ?, ?, ?, ?, 'fertig')", (NOW - 7200, NOW - 3600, NOW, json.dumps(mats)))
    s._conn.commit()
    jid = s._conn.execute("SELECT MAX(id) FROM jobs").fetchone()[0]
    s.update(jid, **costing.compute(s.get(jid), s))
    return s.get(jid)


def test_preis_pro_kg_und_ohne_preis() -> None:
    assert buy.eur_per_kg(_roll("a", 18)) == 18.0
    assert buy.eur_per_kg({"cost": None, "start": 1000}) is None
    assert buy.eur_per_kg({"cost": 10, "start": 0}) is None


def test_druckername_darf_abweichen() -> None:
    assert buy.printer_match(["h2s", "Bambu Lab H2S"], ["H2S"])
    assert buy.printer_match(["h2s"], ["", "AMS am Bambulab H2S Kabelbox"])
    assert buy.printer_match(["x1c", "X1 Carbon"], ["X1C"])
    assert not buy.printer_match(["h2s"], ["P1S"])


def test_eindeutige_rolle_im_drucker_gibt_einkauf_und_vorteil() -> None:
    s = _store()
    buy.remember_rolls(s, [_roll("a", 18), _roll("b", 18.1, printer="P1S", color="#0000FF")])
    j = _job(s)
    assert j["cost_buy"] == 1.8 and j["buy_hint"] in (None, "")
    assert j["buy_gain"] == 0.7  # 100 g × (25 − 18) €/kg
    assert json.loads(j["buy_detail"])[0]["brand"] == "BrandA"


def test_ohne_rolle_kein_wert() -> None:
    s = _store()
    buy.remember_rolls(s, [_roll("a", 18, color="#00FF00")])
    j = _job(s)
    assert j["cost_buy"] is None and j["buy_gain"] is None


def test_zwei_preise_fragt_die_glocke_und_merkt_die_antwort() -> None:
    s = _store()
    buy.remember_rolls(s, [_roll("a", 18), _roll("b", 24, brand="BrandB")])
    j = _job(s)
    assert j["buy_hint"] in (None, "") and j["cost_buy"] is None
    assert buy.count(s) == 0 and buy.questions(s, j) and "BrandB" in buy.card(s, j, "hints")  # keine Glocke, Wahl auf der Druckseite
    assert buy.answer(s, j["id"], 0, "b")
    j = s.get(j["id"])
    assert j["cost_buy"] == 2.4 and j["buy_hint"] in (None, "") and buy.count(s) == 0
    j2 = _job(s)  # gleiche Farbe im selben Drucker: Antwort gilt weiter
    assert j2["cost_buy"] == 2.4 and j2["buy_hint"] in (None, "")


def test_keine_davon() -> None:
    s = _store()
    buy.remember_rolls(s, [_roll("a", 18), _roll("b", 24)])
    j = _job(s)
    assert buy.answer(s, j["id"], 0, "none")
    assert s.get(j["id"])["cost_buy"] is None and buy.count(s) == 0


def test_rolle_bleibt_im_verlauf_auch_wenn_sie_verschwindet() -> None:
    s = _store()
    buy.remember_rolls(s, [_roll("a", 18)])
    buy.remember_rolls(s, [])  # Rolle aus Filametrics verschwunden
    assert buy.all_rolls(s)["a"]["gone"] and buy.all_rolls(s)["a"]["eur_kg"] == 18
    assert _job(s)["cost_buy"] is None  # aber nicht mehr als Kandidat für neue Drucke


def test_nachrechnen_nach_abgleich_und_statistik() -> None:
    s = _store()
    j = _job(s)
    assert j["cost_buy"] is None
    buy.remember_rolls(s, [_roll("a", 18)])
    assert buy.refresh_open(s) == 1
    assert s.get(j["id"])["buy_gain"] == 0.7
    html = buy.stats_card(s, NOW - 86400, NOW + 86400)
    assert "BrandA" in html and "0,70" in html.replace(".", ",") or "0.70" in html
    assert buy.stats_card(s, NOW + 86400, NOW + 2 * 86400) == ""


def _leif(s: Store) -> None:
    from app import filametrics as fm

    rolls = [
        {**_roll("bone", 9, printer="H2S", color="#E3E0D3", brand="BambuLab", g=670), "loc": "Bamboss", "name": "PLA Matte Bone White"},
        {**_roll("jw", 10, printer="H2S", color="#FFFFFF", brand="JAYO", g=544), "loc": "Bamboss", "name": "PLA White"},
        {**_roll("jb", 10, printer="H2S", color="#000000", brand="JAYO", g=1100), "loc": "Bamboss", "name": "PLA+ Black"},
        {**_roll("shelf", 9, printer="", color="#E8E0D0", brand="BambuLab"), "loc": "Regal #1", "name": "PLA Basic Beige"},
        {**_roll("h3c", 9, printer="H3C", color="#FFFFFF", brand="BambuLab"), "loc": "H3C", "name": "Matte Ivory White"},
    ]
    fm.save_rolls(s, rolls)
    buy.remember_rolls(s, rolls)


def test_nur_rollen_aus_dem_drucker_nie_regal() -> None:
    s = _store()
    s.set_setting("printers", json.dumps([{"key": "h2s", "name": "H2S Bamboss"}, {"key": "h3c", "name": "H3C"}]))
    _leif(s)
    m = {"type": "PLA", "color": "#E3E0D3FF", "grams": 100}
    c = buy.loaded_rolls(s, "h2s", m, list(buy.all_rolls(s).values()))
    assert [r["id"] for r in c] == ["bone"]  # Regal- und H3C-Rollen kommen nicht vor
    assert buy.auto_location(s, "h2s") == "Bamboss" and buy.auto_location(s, "h3c") == "H3C"
    m2 = {"type": "PLA", "color": "#F5F1E6FF", "grams": 100}  # zwischen Bone White und Weiß → beide im Drucker, nie das Regal
    assert {r["id"] for r in buy.loaded_rolls(s, "h2s", m2, list(buy.all_rolls(s).values()))} == {"bone", "jw"}


def test_zuordnung_per_einstellung_geht_vor_dem_namen() -> None:
    s = _store()
    s.set_setting("printers", json.dumps([{"key": "x", "name": "Werkstatt"}]))
    _leif(s)
    m = {"type": "PLA", "color": "#E3E0D3FF", "grams": 100}
    allr = list(buy.all_rolls(s).values())
    assert buy.loaded_rolls(s, "x", m, allr) == []  # Name passt zu nichts: keine Rolle, kein Raten
    buy.set_location(s, "x", "Bamboss")
    assert [r["id"] for r in buy.loaded_rolls(s, "x", m, allr)] == ["bone"]
    buy.set_location(s, "x", "")
    assert buy.loaded_rolls(s, "x", m, allr) == []
    buy.set_location(s, "x", None)
    assert "x" not in buy.location_map(s)


def test_einstellungen_zeigen_zuordnung() -> None:
    from app import filametrics as fm

    s = _store()
    _leif(s)
    html = fm.printer_map_rows(s)
    assert "Automatisch (Bamboss)" in html and 'name="fm_map_h2s"' in html


def test_suche_nach_text_id_und_qr_adresse() -> None:
    s = _store()
    _leif(s)
    assert [x["id"] for x in buy.search_rolls(s, "bone")] == ["bone"]
    assert [x["id"] for x in buy.search_rolls(s, "regal beige")] == ["shelf"]
    assert buy.search_rolls(s, "x") == []
    uid = "12345678-1234-1234-1234-123456789abc"
    from app import filametrics as fm
    fm.save_rolls(s, fm.rolls(s) + [{**_roll(uid, 20), "loc": "Stange #1", "name": "Silver"}])
    assert [x["id"] for x in buy.search_rolls(s, f"https://app.example/filament/{uid}")] == [uid]


def test_nichts_im_drucker_fragt_nur_neue_drucke_und_andere_rolle_gilt() -> None:
    s = _store()
    s.set_setting("fm_buy_ask_since", f"{NOW - 7200:.0f}")
    buy.remember_rolls(s, [_roll("a", 18, color="#00FF00")])  # keine passende Rolle
    from app import filametrics as fm
    fm.save_rolls(s, [_roll("a", 18, color="#00FF00")])
    j = _job(s)
    assert buy.count(s) == 0 and "Andere Rolle" in buy.card(s, j, "hints")
    assert buy.answer(s, j["id"], 0, "a")  # eine Rolle aus der Datenbank von Hand gewählt
    j = s.get(j["id"])
    assert j["cost_buy"] == 1.8 and buy.count(s) == 0
    old = _job(s)  # Druck von vor dem Start der Funktion: keine Frage
    s._conn.execute("UPDATE jobs SET end_ts = ? WHERE id = ?", (NOW - 9 * 86400, old["id"]))
    s._conn.commit()
    assert not buy.ask_when_missing(s, s.get(old["id"]))


def test_rolle_nachtraeglich_aendern_zeigt_box() -> None:
    s = _store()
    _leif(s)
    j = _job(s, color="#E3E0D3FF")
    assert j["cost_buy"] == 0.9
    html = buy.job_box(s, s.get(j["id"]))
    assert "Andere Rolle" in html and "BambuLab" in html
    assert buy.answer(s, j["id"], 0, "jb")  # schwarze JAYO-Rolle (10 €/kg) statt Bone White
    assert s.get(j["id"])["cost_buy"] == 1.0


def test_farbe_passt_grob_nicht_silber_bei_rosa_nicht_braun_bei_rot() -> None:
    assert buy.color_match("#D9302C", "#B22222")  # zwei Rots
    assert buy.color_match("#3FA34D", "#2E8B57")  # zwei Grüns, Marke egal
    assert not buy.color_match("#F4A6C8", "#A8A9AA")  # Rosa / Silber
    assert not buy.color_match("#F4A6C8", "#E8E4D6")  # Rosa / Elfenbein
    assert not buy.color_match("#C03030", "#6B4F3A")  # Rot / Braun


def test_alte_drucke_fragen_nicht_und_behalten_den_festen_preis() -> None:
    s = _store()
    s.set_setting("fm_buy_ask_since", f"{NOW - 7200:.0f}")
    buy.remember_rolls(s, [_roll("a", 18), _roll("b", 24, brand="BrandB")])
    old = _job(s)
    s._conn.execute("UPDATE jobs SET end_ts = ? WHERE id = ?", (NOW - 9 * 86400, old["id"]))
    s._conn.commit()
    assert buy.count(s) == 0 and not buy.questions(s, s.get(old["id"]))
    assert buy.count(s) == 0
    new = _job(s)
    assert buy.count(s) == 0 and buy.questions(s, new)  # fragt nicht mehr per Glocke


def test_gemerkte_antwort_gilt_auch_fuer_fast_gleichen_farbton() -> None:
    s = _store()
    buy.remember_rolls(s, [_roll("a", 18), _roll("b", 24, brand="BrandB")])
    j = _job(s, color="#FF0000FF")
    assert buy.answer(s, j["id"], 0, "b")
    j2 = _job(s, color="#F80A0AFF")  # AMS meldet den Farbton minimal anders
    assert j2["cost_buy"] == 2.4 and j2["buy_hint"] in (None, "")


def test_keine_davon_merken() -> None:
    s = _store()
    buy.remember_rolls(s, [_roll("a", 18), _roll("b", 24)])
    j = _job(s)
    assert buy.answer(s, j["id"], 0, "none", remember=True)
    j2 = _job(s)  # nächster Druck, gleiche Farbe: keine Frage, fester Preis
    assert j2["cost_buy"] is None and j2["buy_hint"] in (None, "") and buy.count(s) == 0




def test_rolle_ohne_farbwert_ueber_namen_und_marke_egal() -> None:
    s = _store()
    r = {**_roll("m", 20, brand="OtherBrand", color=""), "name": "PLA Marble", "color_name": "Marble"}
    m = {"name": "Bambu PLA Marble", "type": "PLA", "color": "#C8C0B8", "grams": 50}
    assert [x["id"] for x in buy.loaded_rolls(s, "h2s", m, [r])] == ["m"]
    m2 = {**m, "name": "Bambu PLA Basic"}
    assert buy.loaded_rolls(s, "h2s", m2, [r]) == []


def test_weiss_silber_lockere_farbprobe() -> None:
    s = _store()
    r = _roll("w", 20, color="#FFFFFF")
    m = {"name": "Bambu PLA Silk", "type": "PLA", "color": "#C0C0C0", "grams": 20}
    assert [x["id"] for x in buy.loaded_rolls(s, "h2s", m, [r])] == ["w"]
    red = {**m, "color": "#FF0000"}
    assert buy.loaded_rolls(s, "h2s", red, [r]) == []


def test_altgewicht_vom_vordruck_wird_verworfen() -> None:
    from app import stale

    s = _store()
    mats = [{"slot": "1", "name": "PLA Marble", "type": "PLA", "color": "#C8C0B8FF", "grams": 465.5}]
    s._conn.execute("INSERT INTO jobs (printer, state, start_ts, end_ts, created_at, materials, weight_g, status) "
                    "VALUES ('h2s', 'done', ?, ?, ?, ?, 465.5, 'fertig')", (NOW - 3600, NOW - 3300, NOW, json.dumps(mats)))
    s._conn.execute("INSERT INTO jobs (printer, state, start_ts, end_ts, created_at, materials, weight_g, status) "
                    "VALUES ('h2s', 'done', ?, ?, ?, ?, 465.5, 'fertig')", (NOW - 90000, NOW - 40000, NOW, json.dumps(mats)))
    s._conn.commit()
    assert stale.sweep(s) == 1
    short = s._conn.execute("SELECT * FROM jobs ORDER BY id").fetchall()
    assert short[0]["weight_g"] is None and not short[0]["filament_g"]
    assert short[1]["weight_g"] == 465.5  # der echte lange Druck bleibt
    manual = [{**mats[0], "manual": True}]
    assert not stale.implausible({"start_ts": NOW - 600, "end_ts": NOW, "materials": json.dumps(manual)})


def test_rolle_ohne_preis_wird_erkannt_aber_ohne_einkauf() -> None:
    from app import filametrics

    s = _store()
    r = _roll("np", 0, brand="Geeetech")
    r["cost"] = None
    filametrics.save_rolls(s, [r])
    assert "np" in buy.all_rolls(s) and buy.all_rolls(s)["np"]["eur_kg"] is None
    m = {"name": "Bambu PLA Basic", "type": "PLA", "color": "#FF0000", "grams": 10}
    cands, loaded = buy.candidates(s, "h2s", m)
    assert loaded and cands[0]["id"] == "np"
    res = buy.resolve(s, {"printer": "h2s"}, [m])
    assert res[0]["roll"]["id"] == "np"
    out = buy.apply(s, {"printer": "h2s"}, [m], 1.0, {})
    assert out["cost_buy"] is None


def test_lagerort_zum_druckzeitpunkt_und_geloeschte_rolle() -> None:
    from app import filametrics, fmbook

    s = _store()
    t0 = NOW - 7200
    a = _roll("a", 0, color="#042F56")
    a["cost"] = None
    b = _roll("b", 14, color="#042F56")
    buy.remember_rolls(s, [a, b], t0)  # beide im H3C-Drucker
    # a wird gelöscht, b zieht ins Regal
    b2 = {**b, "printer": "", "loc": "Regal"}
    buy.remember_rolls(s, [b2], NOW - 600)
    filametrics.save_rolls(s, [b2])
    known = buy.all_rolls(s)
    assert known["a"]["gone"] and known["a"]["eur_kg"] is None and known["b"]["loc"] == "Regal"
    m = {"name": "Bambu PLA Matte", "type": "PLA", "color": "#042F56", "grams": 100}
    # heute: nichts im Drucker
    assert buy.loaded_rolls(s, "h2s", m, list(known.values())) == []
    # zum Druckzeitpunkt lagen beide darin
    got = buy.loaded_rolls(s, "h2s", m, list(known.values()), NOW - 3600)
    assert {r["id"] for r in got} == {"a", "b"}
    # Abbuchen: zwei Kandidaten → Rückfrage statt alles auf die übrig gebliebene Rolle
    job = {"printer": "h2s", "end_ts": NOW - 3600, "start_ts": NOW - 5000}
    roll, why = fmbook.find_roll(s, job, 0, m, filametrics.rolls(s))
    assert roll is None and why == "multi"
    # nur die gelöschte Rolle lag drin → nur in printlog, kein Abbuchen
    s._conn.execute("UPDATE fm_buy SET data = json_set(data, '$.locs', json('[[1, \"\", \"\"]]')) WHERE id = 'b'")
    s._conn.commit()
    roll, why = fmbook.find_roll(s, job, 0, m, filametrics.rolls(s))
    assert roll is None and why == "gone"


def test_tags_als_hinweis_silk_nur_als_tag() -> None:
    from app import swatch

    s = _store()
    silver = {**_roll("s", 10, color="#C0C0C0"), "name": "PLA Silver", "color_name": "Silver", "mid": "m-silk"}
    matte = {**_roll("w", 10, color="#C8C8C8"), "name": "PLA Matte Grey", "color_name": "Grey", "mid": "m-matte"}
    s.set_setting(swatch.MATTAG_KEY, json.dumps({"m-silk": ["silk"], "m-matte": ["matte"]}))
    m = {"name": "Bambu PLA Silk", "type": "PLA", "color": "#C4C4C4", "grams": 20}
    got = buy.loaded_rolls(s, "h2s", m, [matte, silver])
    assert [r["id"] for r in got][0] == "s"  # Silk passt per Tag besser
    m2 = {**m, "name": "Bambu PLA Matte"}
    assert [r["id"] for r in buy.loaded_rolls(s, "h2s", m2, [matte, silver])][0] == "w"
    assert len(got) == 2  # ein Hinweis, kein Ausschluss
