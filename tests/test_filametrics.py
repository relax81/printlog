"""Filametrics: Rollen lesen (API), Cache, sparsamer Abgleich, Bestand + Nachbestellen in Aufträge → 🧵 Filament."""
from __future__ import annotations

import asyncio
import json
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer

from app import archive
from app import filametrics as fm
from app import filneed as fn
from app.db import Store

KEY = "ak_test1234567890abcd"
NOW = time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _fil(i: int, mt: str, col: str, g: float, hist: list[dict[str, Any]] | None = None, **kw: Any) -> dict[str, Any]:
    return {"id": f"f{i}", "trash": False, "deleted_at": None, "created_at": _iso(NOW - 200 * 86400), "weight": g,
            "starting_weight": 1000, "cost": 18.9,
            "material": {"name": f"{mt} test", "color_name": "x", "primary_color": col + "ff",
                         "brand": {"name": "BrandA"}, "material_type": {"name": "Polylactic Acid", "abbreviation": mt}},
            "location": {"name": "Shelf", "printer": None}, "weight_history": hist or [], **kw}


class FakeApi:
    """Spielt die Filametrics-API: zählt Abrufe, prüft den Schlüssel."""

    def __init__(self, filaments: list[dict[str, Any]], changes: int = 0, status: int = 200) -> None:
        self.filaments, self.changes, self.status = filaments, changes, status
        self.hits: list[str] = []

    def app(self) -> web.Application:
        async def handle(request: web.Request) -> web.Response:
            self.hits.append(request.path)
            if request.headers.get("Authorization") != f"Bearer {KEY}" or self.status == 401:
                return web.json_response({"detail": "Invalid API key"}, status=401)
            if self.status == 403:
                return web.json_response({"detail": "invite", "code": "API_INVITE_REQUIRED"}, status=403)
            if request.path == "/api/filaments/":
                assert request.query.get("return_weight_history") == "true"
                p, ps = int(request.query["page"]), int(request.query["page_size"])
                data = self.filaments[(p - 1) * ps:p * ps]
                return web.json_response({"count": len(data), "data": data,
                                          "pagination": {"page": p, "page_size": ps, "total_items": len(self.filaments),
                                                         "total_pages": max(1, -(-len(self.filaments) // ps))}})
            if request.path == "/api/activity/":
                return web.json_response({"count": min(1, self.changes), "data": [{}] * min(1, self.changes),
                                          "pagination": {"total_items": self.changes}})
            if request.path == "/api/usage/":
                return web.json_response({"tier": "pro", "writes": True, "minute": {}, "day": {"limit": 10000, "used": 7}})
            return web.json_response({"detail": "nope"}, status=404)

        a = web.Application()
        a.router.add_get("/{tail:.*}", handle)
        return a


def _store() -> tuple[Store, Path]:
    d = Path(tempfile.mkdtemp())
    return Store(d / "t.db"), d


async def _with_api(api: FakeApi, fn_: Any) -> Any:
    async with TestServer(api.app()) as srv:
        old = fm.BASE_URL
        fm.BASE_URL = str(srv.make_url("")).rstrip("/")
        try:
            async with ClientSession() as session:
                return await fn_(session)
        finally:
            fm.BASE_URL = old


def test_rolle_umrechnen_und_verbrauch_ohne_ersterfassung() -> None:
    created = NOW - 100 * 86400
    hist = [{"created_at": _iso(created + 600), "change": -300},  # Ersterfassung: volle Spule → Restgewicht
            {"created_at": _iso(NOW - 120 * 86400), "change": -50},  # zu alt
            {"created_at": _iso(NOW - 10 * 86400), "change": -120},
            {"created_at": _iso(NOW - 5 * 86400), "before_weight": 500, "after_weight": 420},
            {"created_at": _iso(NOW - 4 * 86400), "change": 200}]  # Nachfüllen zählt nicht
    r = fm.roll(_fil(1, "PLA+", "#FFFFFF", 420, hist, created_at=_iso(created)), NOW)
    assert r["type"] == "PLA+" and r["color"] == "#FFFFFF" and r["brand"] == "BrandA" and r["g"] == 420
    assert r["used"] == 200
    assert fm.roll({**_fil(2, "PLA", "#000000", 1), "trash": True}) is None


def test_schluessel_als_datei_nicht_in_db_und_nicht_im_backup() -> None:
    store, d = _store()
    assert not fm.set_key(d, "kein-schluessel")
    assert fm.set_key(d, KEY) and fm.get_key(d) == KEY
    assert fm.key_hint(KEY) == "ak_…abcd"
    assert KEY not in json.dumps(store.settings())
    img = d / "images"
    img.mkdir()
    z = d / "b.zip"
    archive.build_zip(store, img, z)
    with zipfile.ZipFile(z) as zz:
        assert all(KEY.encode() not in zz.read(n) for n in zz.namelist())
    fm.set_key(d, None)
    assert fm.get_key(d) == ""


def test_abgleich_spart_abrufe() -> None:
    store, d = _store()
    fm.set_key(d, KEY)
    api = FakeApi([_fil(i, "PLA", "#FFFFFF", 500) for i in range(130)])

    async def run(session: ClientSession) -> list[dict[str, Any]]:
        out = [await fm.sync(store, session, d, now=NOW)]  # erstes Mal komplett: 2 Seiten + usage
        out.append(await fm.sync(store, session, d, now=NOW + 900))  # nichts geändert: nur activity
        api.changes = 3
        out.append(await fm.sync(store, session, d, now=NOW + 1800))  # geändert: activity + 2 Seiten + usage
        return out

    a, b, c = asyncio.run(_with_api(api, run))
    assert a["ok"] and a["rolls"] == 130 and a["calls"] == 3
    assert b["ok"] and b["calls"] == 1 and "rolls" not in b
    assert c["calls"] == 4
    assert len(fm.rolls(store)) == 130 and fm.tier(store) == "pro" and fm.usage(store)["day"]["used"] == 7


def test_fehler_werden_gemerkt_und_bestand_bleibt() -> None:
    store, d = _store()
    fm.set_key(d, KEY)
    api = FakeApi([_fil(1, "PLA", "#FFFFFF", 800)])
    asyncio.run(_with_api(api, lambda s: fm.sync(store, s, d, now=NOW)))
    api.status = 403
    res = asyncio.run(_with_api(api, lambda s: fm.sync(store, s, d, force=True, now=NOW + 60)))
    assert not res["ok"] and res["error"] == "API_INVITE_REQUIRED"
    assert fm.last_error(store)["code"] == "API_INVITE_REQUIRED"
    assert len(fm.rolls(store)) == 1  # alter Stand bleibt sichtbar
    assert "freigeschaltet" in fm.settings_pane(store, d)
    assert fm.sync.__name__ and asyncio.run(fm.sync(store, None, Path(tempfile.mkdtemp())))["error"] == "nokey"


def _order_store() -> tuple[Store, Path]:
    from tests.test_filamentbedarf import _setup

    store, _ = _setup()
    return store, Path(tempfile.mkdtemp())


def test_bestand_und_nachbestellen_auf_der_filamentseite() -> None:
    store, d = _order_store()  # Bedarf: PLA Weiß 80 g, PLA Schwarz 5 g, PETG Rot 100 g
    assert fn.reorder(store, fn.estimate(store, 7, now=NOW)) == []  # ohne Filametrics nichts
    fm.save_rolls(store, [
        {"id": "a", "type": "PLA+", "color": "#F5F5F5", "g": 60.0, "used": 0.0, "brand": "B1"},  # Weiß knapp
        {"id": "b", "type": "PLA", "color": "#111111", "g": 900.0, "used": 5400.0, "brand": "B2"},  # Schwarz: 60 g/Tag
        {"id": "c", "type": "PETG", "color": "#D8322B", "g": 3000.0, "used": 300.0, "brand": "B3"},  # Rot reicht
        {"id": "d", "type": "PLA", "color": "#2F9E6B", "g": 5000.0, "used": 0.0},  # Ladenhüter: nie Warnung
    ])
    store.set_setting("fm_sync_ts", f"{NOW:.0f}")
    r = fn.estimate(store, 7, now=NOW)
    assert next(x for x in r["rows"] if x["color"] == "#FFFFFF")["stock"] == 60.0  # PLA+ zählt zu PLA, Weiß ≈ Weiß
    w = {x["word"]: x for x in fn.reorder(store, r)}
    assert w["Weiß"]["state"] == "missing"
    assert w["Schwarz"]["state"] == "reorder" and 14 < w["Schwarz"]["reach"] < 15.5  # 895 g ÷ 60 g/Tag < 21 Tage Vorwarnzeit
    assert "Rot" not in w and "Grün" not in w
    html = fn.page(store)
    assert "nachbestellen" in html and "filament?tab=shop" in html and 'class="fnrc"' not in html  # Karten nur noch im Tab Einkauf
    from app import shoplist as sl

    assert "fnrc" in sl.page(store) and "Wofür?" in sl.page(store)


def test_einstellungen_speichern_und_abgleichen() -> None:
    from app.web import setup_routes

    store, d = _store()
    store.set_setting("language", "de")
    api = FakeApi([_fil(1, "PLA", "#FFFFFF", 750)])

    async def run(_session: ClientSession) -> tuple[str, str, str, str]:
        app = web.Application()
        (d / "images").mkdir(exist_ok=True)
        setup_routes(app, store, d / "images", None)
        async with TestClient(TestServer(app)) as c:
            r1 = await c.post("/settings", data={"tab": "filametrics", "fm_form": "1", "fm_key": "quatsch"}, allow_redirects=False)
            r2 = await c.post("/settings", data={"tab": "filametrics", "fm_form": "1", "fm_key": KEY, "fm_lead_days": "30",
                                                 "fm_min_g": "250"}, allow_redirects=False)
            page = await (await c.get("/settings")).text()
            r3 = await c.post("/settings", data={"tab": "filametrics", "fm_form": "1", "fm_key_del": "1"}, allow_redirects=False)
            return r1.headers["Location"], r2.headers["Location"], page, r3.headers["Location"]

    l1, l2, page, l3 = asyncio.run(_with_api(api, run))
    assert "fm=badkey" in l1 and l1.endswith("#filametrics")
    assert "fm=ok&fmn=1" in l2
    assert fm.lead_days(store) == 30 and fm.min_g(store) == 250
    assert "Verbunden" in page and "ak_…abcd" in page and KEY not in page
    assert "fm=removed" in l3 and not fm.get_key(d) and fm.rolls(store) == [] and not fm.connected(store)


def test_abgleich_nach_bedarf_statt_fest_alle_15_minuten() -> None:
    store, d = _store()
    assert fm.mode(store) == "events" and fm.due(store, NOW) == "daily"  # noch nie abgeglichen
    store.set_setting("fm_sync_ts", f"{NOW:.0f}")
    store.set_setting("fm_poll_ts", f"{NOW:.0f}")
    store.set_setting("fm_usage", json.dumps({"tier": "pro"}))
    assert fm.due(store, NOW + 3 * 3600) is None  # nichts passiert: keine Nachfrage
    store._conn.execute("INSERT INTO jobs (printer, state, start_ts, end_ts, created_at) VALUES ('h2s', 'done', ?, ?, ?)",
                        (NOW + 600, NOW + 3600, NOW))
    store._conn.commit()
    assert fm.due(store, NOW + 650) == "print"  # Druckstart: Stand der Rollen festhalten
    store.set_setting("fm_poll_ts", f"{NOW + 650:.0f}")
    assert fm.due(store, NOW + 3600 + 60) is None  # Druck gerade zu Ende: kurz warten
    assert fm.due(store, NOW + 3600 + 240) == "print"
    store.set_setting("fm_poll_ts", f"{NOW + 3600 + 240:.0f}")
    assert fm.due(store, NOW + 2 * 3600) is None  # schon nachgefragt
    assert fm.due(store, NOW + 25 * 3600) == "daily"
    assert fm.page_due(store, NOW + 3600 + 300) is False and fm.page_due(store, NOW + 3600 + 600) is True
    store.set_setting("fm_mode", "interval")
    assert fm.due(store, NOW + 3600 + 240 + 901) == "interval"
    store.set_setting("fm_mode", "manual")
    assert fm.due(store, NOW + 30 * 3600) is None and not fm.page_due(store, NOW + 30 * 3600)


def test_filamentseite_fragt_beim_oeffnen_und_hat_knopf() -> None:
    from app.web import setup_routes

    store, d = _store()
    fm.set_key(d, KEY)
    api = FakeApi([_fil(1, "PLA", "#FFFFFF", 750)])

    async def run(_session: ClientSession) -> tuple[str, str, int]:
        app = web.Application()
        (d / "images").mkdir(exist_ok=True)
        setup_routes(app, store, d / "images", None)
        async with TestClient(TestServer(app)) as c:
            html = await (await c.get("/filament")).text()  # Seite sofort, Nachfrage danach per Skript
            assert not api.hits
            chk = await (await c.post("/filametrics/check")).json()
            html2 = await (await c.get("/filament")).text()  # gleich danach: nicht nochmal fragen
            n = len(api.hits)
            r = await c.post("/filametrics/sync", data={"back": "filament?d=7"}, allow_redirects=False)
            assert chk["ok"] and chk["changed"]
            assert "data-check" not in html2 and "fnlive ok" in html2
            return html, r.headers["Location"], len(api.hits) - n

    html, loc, extra = asyncio.run(_with_api(api, run))
    assert "data-check" in html and "filametrics/check" in html and "filametrics/sync" in html
    assert fm.connected(store)
    assert loc == "../filament?d=7&fm=ok" and extra == 2  # Knopf: Rollen + Abrufzähler


def test_bestand_tab_rollen_gleichzeitig_und_warnung_am_auftrag() -> None:
    from app import orders as od

    store, d = _order_store()  # Legs (Big) und Neck (Small) drucken Weiß gleichzeitig → 2 Rollen nötig
    assert fn.order_warning(store, 1) == ""  # ohne Filametrics kein Hinweis
    fm.save_rolls(store, [
        {"id": "a", "type": "PLA", "color": "#FFFFFF", "g": 900.0, "used": 300.0, "brand": "B1", "loc": "Big", "printer": "H2S"},
        {"id": "b", "type": "PLA", "color": "#FFFFFF", "g": 40.0, "used": 0.0, "brand": "B1"},  # Rest zählt nicht als Rolle
        {"id": "c", "type": "PLA", "color": "#000000", "g": 2.0, "used": 0.0, "brand": "B2"},
        {"id": "d", "type": "PETG", "color": "#D8322B", "g": 5000.0, "used": 0.0},
    ])
    store.set_setting("fm_sync_ts", f"{NOW:.0f}")
    w = {x["word"]: x for x in fn.reorder(store, fn.estimate(store, 7))}
    assert w["Weiß"]["state"] == "rolls" and w["Weiß"]["parallel"] == 2 and w["Weiß"]["rolls_ok"] == 1
    oid = od.all_orders(store)[0]["id"]
    html = fn.order_warning(store, oid)
    assert "Filament knapp" in html and "Schwarz" in html and "passende Rollen da: 1" in html
    page = fn.stock_page(store)
    assert "auf Lager" in page and "PETG" in page and "Big" in page and 'tab=stock" class="on"' in page
    assert "in 90 Tagen nicht benutzt" in page


def test_farbe_ohne_hex_aus_namen_deutsch_und_englisch() -> None:
    assert fm.name_hex("Sky Blue") == "#2060E0" and fm.name_hex("Dunkelgrün") == "#1B5E20"
    assert fm.name_hex("Dark Blue") == "#0A2989" and fm.name_hex("Schwarz") == "#000000"
    assert fm.name_hex("Rainbow") == "" and fm.name_hex(None, "Silk Burgundy") == "#8B1A1A"
    f = {"id": "z", "weight": 500, "material": {"name": "PLA Matte Ice Blue", "color_name": "", "material_type": {"abbreviation": "PLA"}}}
    assert fm.roll(f, NOW)["color"] == "#2060E0"  # kein Hex in der Antwort
    g = {"id": "y", "weight": 500, "material": {"color_name": "x", "material_type": {"abbreviation": "PLA"}, "extra": {"color_hex": "#52e23cff"}}}
    assert fm.roll(g, NOW)["color"] == "#52E23C"  # Hex unter anderem Feldnamen


def test_nachbestellen_zeigt_herkunft_des_bedarfs() -> None:
    store, d = _order_store()
    fm.save_rolls(store, [{"id": "c", "type": "PLA", "color": "#000000", "g": 2.0, "used": 0.0, "brand": "B2"}])
    store.set_setting("fm_sync_ts", f"{NOW:.0f}")
    w = fn.reorder(store, fn.estimate(store, 7))
    assert w and all(x["src"] and x["ideas"] >= 0 for x in w)
    from app import shoplist as sl

    page = sl.page(store)
    assert 'class="fnwhy"' in page and "Wofür?" in page and "order?id=" in page


def test_nachbestellen_zurueckstellen_kommt_bei_auftrag_oder_weiterer_abnahme_zurueck() -> None:
    store, d = _store()
    w = {"type": "PLA", "word": "Blau", "state": "reorder", "planned": 0.0, "stock": 400.0}
    key = "PLA|Blau"
    fn.set_hold(store, key, "later", 400, 0, 0, now=NOW)
    h = fn.holds(store)[key]
    assert fn.held(h, w, NOW)  # nichts hat sich geändert → bleibt still
    assert not fn.held(h, {**w, "stock": 380.0}, NOW)  # weiter gesunken → zurück
    assert not fn.held(h, {**w, "planned": 50.0}, NOW)  # fester Auftrag braucht mehr → zurück
    assert not fn.held(h, {**w, "state": "short"}, NOW) and not fn.held(h, {**w, "state": "missing"}, NOW)
    fn.set_hold(store, key, "later", 400, 0, 30, now=NOW)
    assert fn.held(fn.holds(store)[key], w, NOW + 29 * 86400) and not fn.held(fn.holds(store)[key], w, NOW + 31 * 86400)
    fn.set_hold(store, key, "demand", 400, 0, 0, now=NOW)
    assert fn.held(fn.holds(store)[key], {**w, "stock": 10.0}, NOW)  # „nur bei Bedarf“ ignoriert Verbrauch
    assert not fn.held(fn.holds(store)[key], {**w, "state": "short"}, NOW)  # Aufträge warnen trotzdem
    fn.set_hold(store, key, "clear")
    assert key not in fn.holds(store)


def test_hold_panel_und_karte_zeigt_knoepfe() -> None:
    store, d = _store()
    fm.save_rolls(store, [{"id": "a", "type": "PLA", "color": "#2060E0", "g": 300.0, "used": 900.0, "brand": "B"}])
    store.set_setting("fm_sync_ts", f"{NOW:.0f}")
    w = [x for x in fn.reorder(store, fn.estimate(store, 7)) if x["word"] == "Blau"]
    assert w and w[0]["state"] == "reorder" and 'action="filament/hold"' in fn.warn_card(w[0], 7)
    assert "Nur bei Bedarf nachbestellen" in fn.hold_panel(store, "filament?tab=stock")
    fn.set_hold(store, "PLA|Blau", "demand")
    assert not [x for x in fn.reorder(store, fn.estimate(store, 7)) if x["word"] == "Blau"]
    assert "Zurücknehmen" in fn.hold_panel(store, "filament?tab=stock")


def test_multicolor_uses_first_gradient_color_not_placeholder() -> None:
    f = _fil(1, "PLA", "000000", 310)
    f["material"]["all_color_hexes"] = ["#e8b0cdff", "#a6c5bfff", "#bf9c87ff"]
    assert fm.roll(f)["color"] == "#E8B0CD"


def test_blue_grey_name_is_not_guessed_as_blue() -> None:
    assert fm.name_hex("Blue Grey") == "#5B6579"
    assert fm.name_hex("Sky Blue") == "#2060E0"


def test_multicolor_secondary_colors_from_rest_api() -> None:
    f = _fil(1, "PLA", "000000", 310)
    f["material"]["primary_color"] = None
    f["material"]["secondary_colors"] = ["#a6c5bf", "#bf9c87"]
    assert fm.roll(f)["color"] == "#A6C5BF"


def test_hex_formats() -> None:
    assert fm._hex("rgba(184, 241, 237, 1)") == "#B8F1ED"
    assert fm._hex("#b8f1edff") == "#B8F1ED"
    assert fm._hex("#fa0") == "#FFAA00"
    assert fm._hex("Ocean Blue") == ""
