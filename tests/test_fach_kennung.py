"""Rolle erkennen: geratene Farben, Auswahlliste, Fach-Kennung (tray_uuid) still mit der Rolle verknüpfen."""
from __future__ import annotations

import json
import re

from app import buy
from app import filametrics as fm
from app import fmbook as fb
from app import trays
from tests.test_abbuchen import NOW, _job, _roll, _rows, _store

UID = "7a86af4359fe4bf7934903ec6c9cd9ef"


def _tag(s, jid: int, idx: int = 0, uid: str = UID, remain: float | None = None) -> None:
    trays._ensure(s)
    s._conn.execute("INSERT INTO tray_tag (job_id, idx, uid, remain) VALUES (?, ?, ?, ?)", (jid, idx, uid, remain))
    s._conn.execute("INSERT OR IGNORE INTO tray_done (job_id) VALUES (?)", (jid,))
    s._conn.commit()


def test_farbe_nur_aus_dem_namen_geraten_schliesst_nicht_aus() -> None:
    # „Dark Green“ ohne Farbwert wird zu einem kräftigen Dunkelgrün geraten; der Drucker meldet Graugrün
    f = {"id": "dg", "material": {"name": "Bambu Lab PLA Matte Dark Green", "color_name": "Dark Green",
                                  "material_type": {"abbreviation": "PLA"}}, "weight": 957}
    r = fm.roll(f)
    assert r and r["cg"] and r["color"] == "#1B5E20"
    r["printer"] = "H2S"
    m = {"name": "Bambu PLA Matte", "type": "PLA", "color": "#68724DFF"}
    s = _store("log", [r])
    assert buy.guess_match("#68724D", r["color"])
    assert [x["id"] for x in buy.loaded_rolls(s, "h2s", m, [r])] == ["dg"]
    # Charcoal wird zu Dunkelgrau geraten, der Drucker meldet Schwarz: passt ebenfalls
    assert buy.guess_match("#000000", "#404040") and not buy.guess_match("#68724D", "#404040")


def test_farbliste_wird_gelesen() -> None:
    f = {"id": "x", "material": {"name": "PLA Matte Foo", "color_name": "Foo", "material_type": {"abbreviation": "PLA"},
                                 "all_color_hexes": ["#68724dff"]}, "weight": 500}
    r = fm.roll(f)
    assert r["color"] == "#68724D" and not r["cg"]


def test_auswahlliste_drucker_oben_und_nichts_abgeschnitten() -> None:
    black = [_roll(f"b{i}", "#000000", printer="", g=1100) for i in range(12)]
    mine = {**_roll("mine", "#000000", g=1000), "name": "Charcoal"}
    s = _store("book", black + [mine])
    _job(s, color="#000000FF")
    fb.process(s)
    row = _rows(s)[0]
    html = fb.ask_form(s, row, "hints")
    assert "<select" in html and "Im Drucker" in html
    opts = re.findall(r'<option value="([^"]+)"', html)
    assert opts[0] == "mine"  # die Rolle im Drucker steht ganz oben, auch wenn sie leichter ist
    assert len(opts) == 13  # nichts mehr bei 8 abgeschnitten
    assert 'name="none"' in html


def test_wahl_aus_der_liste_ueber_sel_und_kennung_gemerkt() -> None:
    s = _store("book", [_roll("a"), _roll("b")])
    jid = _job(s, grams=10)
    _tag(s, jid)
    fb.process(s)  # zwei gleiche Rollen im Drucker, aber die Kennung ist neu: still nehmen, keine Frage
    row = _rows(s)[0]
    assert row["state"] == "pending" and not row["reason"]
    assert trays.link(s, UID) == row["roll_id"]


def test_mehrere_gleiche_naechstes_restgewicht() -> None:
    s = _store("book", [_roll("voll", g=1000), _roll("rest", g=480)])
    jid = _job(s, grams=10)
    _tag(s, jid, remain=470)
    fb.process(s)
    assert _rows(s)[0]["roll_id"] == "rest"


def test_verknuepfte_rolle_gilt_ohne_farbvergleich() -> None:
    s = _store("book", [_roll("a"), _roll("b", color="#0000FF")])
    trays.set_link(s, UID, "b")
    jid = _job(s, grams=10)  # rot gedruckt, die Spule mit dieser Kennung ist aber die „blaue“ Rolle
    _tag(s, jid)
    fb.process(s)
    assert _rows(s)[0]["roll_id"] == "b" and _rows(s)[0]["state"] == "pending"


def test_andere_rolle_schon_verknuepft_wird_gemieden() -> None:
    s = _store("book", [_roll("a", g=500), _roll("b", g=500)])
    trays.set_link(s, "ffff0000ffff0000", "a")
    jid = _job(s, grams=10)
    _tag(s, jid)
    fb.process(s)
    assert _rows(s)[0]["roll_id"] == "b"


def test_nullen_sind_keine_kennung() -> None:
    assert trays.valid_uid("00000000000000000000000000000000") == ""
    assert trays.valid_uid("") == "" and trays.valid_uid(None) == ""
    assert trays.valid_uid(UID) == UID


def test_antwort_verknuepft_fuer_das_naechste_mal() -> None:
    s = _store("book", [_roll("a", color="#0000FF")])  # rot gedruckt, keine rote Rolle: Frage
    jid = _job(s, grams=10)
    _tag(s, jid)
    fb.process(s)
    row = _rows(s)[0]
    assert row["state"] == "ask"
    assert fb.answer(s, row["id"], "a", None)
    assert trays.link(s, UID) == "a"
    j2 = _job(s, grams=5)
    _tag(s, j2)
    fb.process(s)
    assert [r for r in _rows(s) if r["job_id"] == j2][0]["state"] == "pending"


def test_zu_wenig_auf_der_rolle_ueber_die_liste_beendet_die_frage() -> None:
    s = _store("book", [_roll("a", g=102.0)])
    _job(s, grams=324.9)
    fb.process(s)
    row = _rows(s)[0]
    assert "auf 0 setzen" in fb.ask_form(s, row, "hints")
    assert fb.answer(s, row["id"], "a", None)
    assert _rows(s)[0]["grams"] == 102.0 and _rows(s)[0]["state"] == "pending"


def test_kennung_aus_ha_verlauf_lesen() -> None:
    import asyncio

    s = _store("book", [_roll("a")])
    s.set_setting("printers", json.dumps([{"key": "h2s", "name": "Bambu Lab H2S"}]))
    from app import printers as pcfg

    cfg = pcfg.by_key(s).get("h2s") or {}
    cfg_ams = {"key": "h2s", "name": "Bambu Lab H2S", "ams": ["h2s_ams_1"]}
    s.set_setting(pcfg.SETTING, json.dumps([cfg_ams]))
    jid = _job(s, slot="AMS 1 Tray 2")

    class HA:
        connected = True

        async def get_history_attrs(self, ents, a, b):
            return {"sensor.h2s_ams_1_tray_2": [(a, "Bambu PLA Matte", {"tray_uuid": UID, "remaining_weight_g": 470.0})],
                    "sensor.h2s_ams_1_tray_1": [(a, "x", {"tray_uuid": "0" * 32})]}

    assert asyncio.run(trays.tag_jobs(s, HA())) == 1
    assert trays.tag(s, jid, 0) == {"uid": UID, "remain": 470.0} and trays.done(s, jid)


# ---- echte Fälle der letzten Tage als Regression ---------------------------------------------------------------

def _gone_roll(s, rid: str, color: str, printer: str = "h2s", first_seen: float | None = None) -> None:
    """Eine inzwischen in Filametrics gelöschte Rolle, die printlog zum Druckzeitpunkt im Drucker kannte."""
    ts = first_seen or NOW - 10 * 86400
    d = {"type": "PLA", "brand": "BrandA", "name": "Basic", "color_name": "Grey", "color": color, "eur_kg": 18.0,
         "printer": printer, "loc": "", "g": 0, "locs": [[ts, "", printer]]}
    s._conn.execute("INSERT INTO fm_buy (id, data, gone, seen) VALUES (?, ?, 1, ?)", (rid, json.dumps(d), NOW))
    s._conn.commit()


def test_blue_grey_geloeschte_rolle_gewinnt_nie_gegen_die_im_drucker() -> None:
    # Staender_Welle: eine gelöschte graue Rolle stand in der Historie im Drucker, die echte „Blue Grey“ ist erst nach
    # dem Druck mit Lagerort eingetragen worden. Mit Chip: die Blue Grey, nicht „gibt es nicht mehr“.
    blue = {**_roll("bg", "#5B6579", g=463.0), "name": "Basic Blue Grey", "color_name": "Blue Grey"}
    s = _store("book", [blue])
    _gone_roll(s, "old", "#5B6579")
    buy.remember_rolls(s, [{**blue, "loc": "Regal"}], NOW - 86400)  # damals im Regal
    buy.remember_rolls(s, [blue], NOW - 600)  # heute im Drucker
    jid = _job(s, grams=135.2, color="#5B6579FF")
    _tag(s, jid, uid="ea684a94318a464f8777b6ceaee1c56c", remain=776)
    fb.process(s)
    row = _rows(s)[0]
    assert row["roll_id"] == "bg" and row["state"] == "pending"
    assert trays.link(s, "ea684a94318a464f8777b6ceaee1c56c") == "bg"


def test_ohne_chip_nur_geloeschte_in_der_historie_fragt_statt_still_zu_ueberspringen() -> None:
    blue = {**_roll("bg", "#5B6579", g=463.0), "name": "Basic Blue Grey", "color_name": "Blue Grey"}
    s = _store("book", [blue])
    _gone_roll(s, "old", "#5B6579")
    buy.remember_rolls(s, [{**blue, "loc": "Regal"}], NOW - 86400)
    buy.remember_rolls(s, [blue], NOW - 600)
    _job(s, grams=135.2, color="#5B6579FF")
    fb.process(s)
    assert (_rows(s)[0]["state"], _rows(s)[0]["reason"]) == ("ask", "multi")


def test_wirklich_geloeschte_rolle_ohne_ersatz_bleibt_uebersprungen() -> None:
    s = _store("book", [])
    _gone_roll(s, "old", "#FF0000")
    _job(s, grams=10)
    fb.process(s)
    assert (_rows(s)[0]["state"], _rows(s)[0]["reason"]) == ("skip", "gone")


def test_still_uebersprungene_zeile_wird_nachtraeglich_gefunden() -> None:
    blue = {**_roll("bg", "#5B6579", g=463.0), "name": "Basic Blue Grey", "color_name": "Blue Grey"}
    s = _store("book", [blue])
    _gone_roll(s, "old", "#5B6579")
    buy.remember_rolls(s, [{**blue, "loc": "Regal"}], NOW - 86400)
    jid = _job(s, grams=135.2, color="#5B6579FF")
    s._conn.execute("INSERT INTO fm_book (job_id, idx, part, mode, state, reason, grams, created) "
                    "VALUES (?, 0, 0, 'book', 'skip', 'gone', 135.2, ?)", (jid, NOW))  # so blieb er still liegen
    s._conn.commit()
    buy.remember_rolls(s, [blue], NOW - 600)
    _tag(s, jid, uid="ea684a94318a464f8777b6ceaee1c56c")  # Chip nachgetragen
    fb.process(s)
    row = _rows(s)[0]
    assert row["roll_id"] == "bg" and row["state"] == "pending"


def test_dark_green_und_charcoal_ohne_farbwert() -> None:
    # Graugrün und Schwarz im H3C: Rollen ohne Hex in Filametrics, Farbe nur aus dem Namen geraten
    dg = {**_roll("dg", "#1B5E20", g=957.0), "name": "Bambu Lab PLA Matte Dark Green", "color_name": "Dark Green", "cg": True}
    ch = {**_roll("ch", "#404040", g=1000.0), "name": "Bambu Lab PLA Matte Charcoal", "color_name": "Charcoal", "cg": True}
    s = _store("book", [dg, ch])
    _job(s, grams=14.3, color="#68724DFF")
    _job(s, grams=57.1, color="#000000FF")
    fb.process(s)
    rows = {r["grams"]: r for r in _rows(s)}
    assert rows[14.3]["roll_id"] == "dg" and rows[57.1]["roll_id"] == "ch"
    assert all(r["state"] == "pending" for r in rows.values())


def test_marble_ohne_farbwert_ueber_den_namen() -> None:
    marble = {**_roll("mb", "", g=510.0), "name": "PLA Marble", "color_name": "Marble", "color": ""}
    s = _store("book", [marble])
    _job(s, grams=465.5, color="#D9D7D7FF", name="JAYO PLA Marble")
    fb.process(s)
    assert _rows(s)[0]["roll_id"] == "mb"


def test_mehrfarbdruck_zwei_rollen_gleicher_farbe_mit_chip() -> None:
    # zwei gleiche rote Rollen im Drucker; der Chip des Fachs gehört schon zur einen: die andere wird nicht belegt
    s = _store("book", [_roll("a", g=900), _roll("b", g=300)])
    trays.set_link(s, "aaaa0000aaaa0000", "a")
    jid = _job(s, grams=20)
    _tag(s, jid, uid="bbbb1111bbbb1111", remain=290)
    fb.process(s)
    assert _rows(s)[0]["roll_id"] == "b"
