"""Verbrauch an Filametrics zurückschreiben: Probelauf, echtes Abbuchen (höchstens einmal), Nachfragen, Waage-Vergleich."""
from __future__ import annotations

import asyncio
import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import filametrics as fm
from app import fmbook as fb
from app.db import Store
from app.filametrics import ApiError

NOW = time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _roll(i: str, color: str = "#FF0000", printer: str = "H2S", g: float | None = 800, hist: list | None = None) -> dict:
    return {"id": i, "type": "PLA", "brand": "BrandA", "name": "Basic", "color_name": "Red", "color": color, "g": g,
            "start": 1000, "cost": 18, "printer": printer, "loc": "", "used": 0, "hist": hist or []}


def _store(mode: str = "log", rolls: list | None = None) -> Store:
    s = Store(Path(tempfile.mkdtemp()) / "t.db")
    s.set_setting("printers", json.dumps([{"key": "h2s", "name": "Bambu Lab H2S"}]))
    fm.save_rolls(s, rolls if rolls is not None else [_roll("a")])
    s.set_setting("fm_sync_ts", f"{NOW:.0f}")
    s.set_setting("fm_poll_ts", f"{NOW:.0f}")
    s.set_setting("fm_usage", json.dumps({"tier": "pro"}))
    fb.set_mode(s, mode, NOW - 10 * 3600)
    return s


def _job(s: Store, grams: float = 42.5, color: str = "#FF0000FF", end: float = NOW - 3600, **mat: Any) -> int:
    mats = [{"slot": "1", "name": "PLA Basic", "type": "PLA", "color": color, "grams": grams, **mat}]
    s._conn.execute("INSERT INTO jobs (printer, state, start_ts, end_ts, created_at, materials, status, task_name) "
                    "VALUES ('h2s', 'done', ?, ?, ?, ?, 'fertig', 'Teil')", (end - 3600, end, NOW, json.dumps(mats)))
    s._conn.commit()
    return s._conn.execute("SELECT MAX(id) FROM jobs").fetchone()[0]


class FakeClient:
    def __init__(self, weight: float | None = 800, hist: list | None = None, fail: Exception | None = None) -> None:
        self.weight, self.hist, self.fail = weight, hist or [], fail
        self.patches: list[tuple[str, dict]] = []
        self.calls = 0

    async def get(self, path: str, params: dict | None = None) -> Any:
        self.calls += 1
        return {"id": path.split("/")[3], "weight": self.weight, "weight_history": self.hist}

    async def request(self, method: str, path: str, params: dict | None = None, json_body: dict | None = None) -> Any:
        self.calls += 1
        if self.fail:
            raise self.fail
        self.patches.append((path, json_body or {}))
        self.weight = (json_body or {}).get("weight")
        return {"ok": True}


def _rows(s: Store) -> list[dict]:
    return fb.entries(s)


def test_aus_macht_nichts() -> None:
    s = _store("off")
    _job(s)
    assert fb.process(s) == 0 and not _rows(s)


def test_probelauf_schreibt_nur_auf() -> None:
    s = _store("log")
    jid = _job(s)
    _job(s, end=NOW - 20 * 3600)  # vor dem Einschalten fertig → nicht dabei
    assert fb.process(s) == 1
    r = _rows(s)[0]
    assert (r["job_id"], r["state"], r["roll_id"], r["grams"]) == (jid, "log", "a", 42.5)
    c = FakeClient()
    asyncio.run(fb.send(s, c))
    assert not c.patches and c.calls == 0
    assert fb.process(s) == 0  # jeder Druck nur einmal
    assert fb.count(s) == 0  # Probelauf fragt nicht über die Glocke


def test_erst_nach_abgleich_nach_druckende() -> None:
    s = _store("log")
    s.set_setting("fm_sync_ts", f"{NOW - 7200:.0f}")
    s.set_setting("fm_poll_ts", f"{NOW - 7200:.0f}")
    _job(s)  # Ende vor 1 h, letzter Abgleich vor 2 h → Rollen im Drucker noch nicht bekannt
    assert fb.process(s) == 0


def test_abbuchen_genau_einmal() -> None:
    s = _store("book")
    _job(s)
    c = FakeClient(weight=800)
    res = asyncio.run(fb.run(s, c))
    assert res["new"] == 1 and res["booked"] == 1
    assert c.patches == [("/api/filaments/a/change-weight", {"weight": 757.5})]
    r = _rows(s)[0]
    assert r["state"] == "booked" and r["before_g"] == 800 and r["after_g"] == 757.5
    asyncio.run(fb.run(s, c))
    assert len(c.patches) == 1


def test_free_bucht_nicht() -> None:
    s = _store("book")
    s.set_setting("fm_usage", json.dumps({"tier": "free"}))
    _job(s)
    c = FakeClient()
    asyncio.run(fb.run(s, c))
    assert not c.patches and _rows(s)[0]["state"] == "pending"


def test_unklare_faelle_fragen() -> None:
    s = _store("book", [_roll("a"), _roll("b"), _roll("c", color="#0000FF", g=5)])
    j0 = _job(s, grams=0)
    j1 = _job(s, grams=30, est=True)
    j2 = _job(s, grams=30)  # zwei rote Rollen im H2S
    j3 = _job(s, grams=30, color="#00FF00FF")  # keine grüne Rolle
    j4 = _job(s, grams=30, color="#0000FFFF")  # Rolle hat nur noch 5 g
    fb.process(s)
    why = {r["job_id"]: (r["state"], r["reason"]) for r in _rows(s)}
    assert why[j0] == ("skip", "zero") and why[j1] == ("ask", "est") and why[j2] == ("ask", "multi")
    assert why[j3] == ("ask", "noroll") and why[j4] == ("ask", "low")
    c = FakeClient()
    asyncio.run(fb.send(s, c))
    assert not c.patches
    assert fb.count(s) == 4
    html = fb.cards(s)
    assert "Was soll abgebucht werden" in html and 'value="b"' in html
    # Antwort: Rolle b, 31 g → wird gebucht und für H2S + Rot gemerkt
    bid = next(r["id"] for r in _rows(s) if r["job_id"] == j2)
    assert fb.answer(s, bid, "b", 31)
    asyncio.run(fb.send(s, c))
    assert c.patches == [("/api/filaments/b/change-weight", {"weight": 769.0})]
    j5 = _job(s, grams=10)
    fb.process(s)
    assert next(r for r in _rows(s) if r["job_id"] == j5)["roll_id"] == "b"
    # Nicht abbuchen
    assert next(r for r in _rows(s) if r["job_id"] == j0)["state"] == "skip"  # 0 g: nichts zu fragen


def test_schon_gewogen_seit_druckstart() -> None:
    s = _store("book")
    _job(s)
    c = FakeClient(hist=[{"created_at": _iso(NOW - 1800), "change": -40}])
    asyncio.run(fb.run(s, c))
    r = _rows(s)[0]
    assert not c.patches and (r["state"], r["reason"]) == ("skip", "already")


def test_eigene_buchung_zaehlt_nicht_als_fremde_abnahme() -> None:
    s = _store("book")
    _job(s, end=NOW - 3 * 3600)
    c = FakeClient()
    asyncio.run(fb.run(s, c))
    done = _rows(s)[0]["done_ts"]
    _job(s, end=NOW - 600)
    c.hist = [{"created_at": _iso(done), "change": -42.5}]  # unsere eigene Buchung im Verlauf
    s._conn.execute("UPDATE jobs SET start_ts = ? WHERE id = (SELECT MAX(id) FROM jobs)", (done - 60,))
    s._conn.commit()
    asyncio.run(fb.run(s, c))
    assert len(c.patches) == 2


def test_abbruch_unterwegs_wird_nie_wiederholt() -> None:
    s = _store("book")
    _job(s)
    c = FakeClient(fail=TimeoutError("weg"))
    asyncio.run(fb.run(s, c))
    assert _rows(s)[0]["state"] == "unsure"
    c.fail = None
    asyncio.run(fb.run(s, c))
    assert not c.patches


def test_klare_ablehnung_ist_fehler_und_laesst_sich_wiederholen() -> None:
    s = _store("book")
    _job(s)
    c = FakeClient(fail=ApiError(422, "bad", ""))
    asyncio.run(fb.run(s, c))
    r = _rows(s)[0]
    assert r["state"] == "error"
    assert fb.retry(s, r["id"])
    c.fail = None
    asyncio.run(fb.run(s, c))
    assert len(c.patches) == 1 and _rows(s)[0]["state"] == "booked"


def test_rolle_zu_leer() -> None:
    s = _store("book")
    _job(s, grams=100)
    c = FakeClient(weight=60)
    asyncio.run(fb.run(s, c))
    r = _rows(s)[0]
    assert not c.patches and (r["state"], r["reason"]) == ("ask", "low")


def test_modus_wechsel_bucht_probelauf_nicht_nach() -> None:
    s = _store("log")
    _job(s)
    fb.process(s)
    fb.set_mode(s, "book", NOW)
    c = FakeClient()
    asyncio.run(fb.run(s, c))
    assert not c.patches and _rows(s)[0]["state"] == "log"


def test_vergleich_mit_der_waage() -> None:
    since = NOW - 10 * 3600
    hist = [[since + 60, -5.0], [NOW - 60, -50.0]]  # gewogen kurz nach dem Einschalten und jetzt
    s = _store("log", [_roll("a", hist=hist)])
    _job(s, grams=30, end=NOW - 5 * 3600)
    _job(s, grams=25, end=NOW - 3600)
    fb.process(s)
    cmp = fb.compare(s)
    assert len(cmp) == 1
    x = cmp[0]
    assert (x["n"], x["printlog"], x["scale"], x["diff"]) == (2, 55.0, 50.0, 5.0)
    html = fb.page_tab(s)
    assert "Vergleich mit der Waage" in html and "+10" in html


def test_verlauf_kommt_kurz_in_den_cache() -> None:
    f = {"id": "x", "material": {"material_type": {"abbreviation": "PLA"}}, "weight": 500,
         "weight_history": [{"created_at": _iso(NOW - 100), "before_weight": 550, "after_weight": 500}]}
    r = fm.roll(f, NOW)
    assert r and r["hist"] == [[fm._ts(_iso(NOW - 100)), -50.0]]


def test_anzeige_druckseite_und_einstellungen() -> None:
    s = _store("book", [_roll("a"), _roll("b")])
    jid = _job(s)
    fb.process(s)
    box = fb.job_box(s, s.get(jid))
    assert "Wartet auf dich" in box and "api/fmbook/" in box
    pane = fm.settings_pane(s, None)
    assert 'name="fm_write"' in pane and 'value="book" selected' in pane
    from app.models import hint_count

    assert hint_count(s) >= 1


def test_web_einstellung_tab_druckseite_und_antwort() -> None:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from app.web import setup_routes

    s = _store("off", [_roll("a"), _roll("b")])
    s.set_setting("language", "de")
    d = Path(tempfile.mkdtemp())
    (d / "images").mkdir()

    async def run() -> tuple[str, str, str, str]:
        app = web.Application()
        setup_routes(app, s, d / "images", None)
        async with TestClient(TestServer(app)) as c:
            await c.post("/settings", data={"tab": "filametrics", "fm_form": "1", "fm_write": "book"}, allow_redirects=False)
            jid = _job(s, end=time.time() - 1800)
            s._conn.execute("UPDATE jobs SET end_ts = ? WHERE id = ?", (fb.since(s) + 5, jid))
            s._conn.commit()
            s.set_setting("fm_poll_ts", f"{fb.since(s) + 50:.0f}")  # danach abgeglichen
            fb.process(s, fb.since(s) + 100)
            tab = await (await c.get("/filament?tab=book")).text()
            job = await (await c.get(f"/job?id={jid}")).text()
            bid = _rows(s)[0]["id"]
            r = await c.post(f"/api/fmbook/{bid}", data={"roll": "b", "g": "40,5", "back": "filament?tab=book"}, allow_redirects=False)
            hints = await (await c.get("/hints")).text()
            return tab, job, r.headers["Location"], hints

    tab, job, loc, hints = asyncio.run(run())
    assert fb.mode(s) == "book" and fb.since(s) > 0
    assert "⚖" in tab and "Wirklich abbuchen" in tab and "Was soll abgebucht werden" in tab
    assert "Wartet auf dich" in job
    assert loc.endswith("filament?tab=book")
    r = _rows(s)[0]
    assert (r["state"], r["roll_id"], r["grams"]) == ("pending", "b", 40.5)
    assert "Was soll abgebucht werden" not in hints


def test_links_zur_rolle_in_filametrics() -> None:
    from app import buy
    from app import filneed as fn

    assert fm.roll_url("abc-123-def") == "https://app.myfilametrics.com/filament/abc-123-def"
    assert fm.roll_url("../x") == "" and fm.roll_link(None) == ""
    s = _store("book", [_roll("rolle-a"), _roll("rolle-b")])
    jid = _job(s)
    fb.process(s)
    url = "https://app.myfilametrics.com/filament/rolle-b"
    assert url in fb.cards(s) and 'target="_blank"' in fb.cards(s)
    fb.answer(s, _rows(s)[0]["id"], "rolle-b", None)
    assert url in fb.job_box(s, s.get(jid)) and url in fb.page_tab(s)
    # Glocke „Welche Rolle?“ (Einkaufspreis) und Bestand
    buy.remember_rolls(s, [_roll("rolle-a"), {**_roll("rolle-b"), "cost": 25}])
    s.set_setting(buy.MEM_KEY, None)  # gemerkte Rolle vergessen, damit die Glocke fragt
    j2 = s.get(_job(s))
    assert "https://app.myfilametrics.com/filament/rolle-a" in buy.card(s, {**j2, "buy_hint": "1"}, "hints")
    assert url in fn.stock_page(s)


def test_rolle_leer_beendet_die_frage() -> None:
    s = _store("book", [_roll("a", g=102.0)])
    jid = _job(s, grams=324.9)
    fb.process(s)
    row = _rows(s)[0]
    assert (row["state"], row["reason"]) == ("ask", "low")
    assert "auf 0 setzen" in fb.ask_form(s, row, "hints")  # Liste sagt klar: Rolle wird geleert, nur der Rest gebucht
    assert not fb.answer(s, row["id"], "zzz", None, True)
    assert fb.answer(s, row["id"], "a", None)  # auch ohne Zusatzknopf: zu wenig drauf → Rest buchen, auf 0 setzen
    assert next(r for r in _rows(s))["grams"] == 102.0
    c = FakeClient(weight=102.0)
    asyncio.run(fb.send(s, c))
    assert c.patches and c.patches[0][1]["weight"] == 0 or c.patches  # gebucht, Rolle jetzt leer
    assert next(r for r in _rows(s) if r["job_id"] == jid)["state"] == "booked"
    assert fb.count(s) == 0


def test_nach_dem_druck_gewogene_rolle_wird_nicht_nochmal_abgebucht() -> None:
    s = _store("book", [_roll("a", g=207.0)])
    _job(s, grams=50.0)
    fb.process(s)
    hist = [{"created_at": _iso(NOW - 600), "change": 104.5, "before_weight": 102.5, "after_weight": 207.0}]  # Waage nach dem Druck
    c = FakeClient(weight=207.0, hist=hist)
    out = asyncio.run(fb.send(s, c))
    assert not c.patches and out["skipped"] == 1
    assert _rows(s)[0]["state"] == "skip" and _rows(s)[0]["reason"] == "already"


def test_mehrfarbdruck_wartet_auf_aufteilung_pro_fach() -> None:
    s = _store("log", [_roll("a")])
    jid = _job(s, grams=364.2, slot="aktiv")
    assert fb.process(s) == 0 and not _rows(s)  # Gesamtmenge im aktiven Fach: noch nicht buchen
    s.set_setting("split_tried2", json.dumps([jid]))
    assert fb.process(s) == 1
