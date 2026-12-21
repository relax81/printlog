"""Sammlung: Ideen bleiben nach „→ Auftrag“, gedruckte Karten zeigen echte Zahlen, „📚 Aufnehmen“ aus Archiv/Auftrag.

Aufruf: python -m pytest tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import collection as coll  # noqa: E402
from app import ideas as idx  # noqa: E402
from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402
from tests.test_platten import _job, _store  # noqa: E402


def test_idee_bleibt_und_wird_gedruckt() -> None:
    s = _store()
    T = '<b class="t">Gelenkdrache'
    lena = s.save_customer(None, "Lena", None, None, 10, False)
    i = idx.add(s, None, "Gelenkdrache", tags="Deko", customers=[lena])
    assert "💡" in idx.page(s) and T in idx.page(s, status="idea")
    oid = idx.to_order(s, i)
    html = idx.page(s)
    assert T in html and "🖨" in html  # verschwindet nicht mehr, steht „im Auftrag“
    assert T in idx.page(s, status="order") and T not in idx.page(s, status="idea")
    assert T not in idx.page(s, archive=True)
    # Druck mit Modell → Position bekommt das Modell → Karte zeigt echte Zahlen
    mid = mdl.create_model(s, "Gelenkdrache")
    item = od.order(s, oid)["items"][0]
    with s._lock, s._conn:
        s._conn.execute("UPDATE order_items SET model_id = ? WHERE id = ?", (mid, item["id"]))
    _job(s, "Gelenkdrache", None, mid, cost=0.2, cost_filament=0.5)
    _job(s, "Gelenkdrache", None, mid, ago=7200, cost=0.2, cost_filament=0.5)
    assert coll.idea_models(s) == {i: mid}
    r = coll.real(s, mid)
    assert r["n"] == 2 and round(r["raw"], 2) == 0.7 and r["cost"] == 1.0 and round(r["min"]) == 60
    html = idx.page(s, status="done")
    assert T in html and "2× gedruckt" in html and "echt" in html and f'data-model="{mid}"' in html
    # das Modell steht nicht noch einmal als eigene Karte da, auch wenn es aufgenommen ist
    coll.set_collected(s, [mid])
    assert idx.page(s).count("<b class=\"t\">Gelenkdrache") == 1
    assert coll.count(s) == 1


def test_favoriten_und_aufgenommene_modelle() -> None:
    s = _store()
    a = mdl.create_model(s, "Kabelhalter")
    b = mdl.create_model(s, "Testwürfel")
    _job(s, "Kabelhalter", None, a, qty=4)
    _job(s, "Testwürfel", None, b)
    def cards(html: str) -> list[int]:
        return [m for m in (a, b) if f'data-href="model?id={m}"' in html]

    assert cards(idx.page(s)) == []  # Einzeldrucke landen nicht automatisch in der Sammlung
    mdl.save_model(s, a, fav=1)  # ★ gehört immer dazu
    html = idx.page(s)
    assert cards(html) == [a] and "★ Kabelhalter" in html and "4 Stk./Platte" in html
    assert cards(idx.page(s, status="fav")) == [a] and cards(idx.page(s, status="done")) == [a]
    mdl.save_model(s, a, collected=None)
    assert cards(idx.page(s)) == []
    assert "📚" in mdl_page(s, b) and "In Sammlung" in mdl_page(s, b)


def mdl_page(s: Store, mid: int) -> str:
    from app.modelpage import page_model

    return page_model(s, mid, Path("/nonexistent")) or ""


def test_migration_favoriten_in_sammlung() -> None:
    import tempfile

    p = Path(tempfile.mkdtemp()) / "t.db"
    s = Store(p)
    m = mdl.create_model(s, "Alt")
    with s._lock, s._conn:
        s._conn.execute("UPDATE models SET fav = 1 WHERE id = ?", (m,))
    s._conn.execute("ALTER TABLE models DROP COLUMN collected")
    s._conn.commit()
    s2 = Store(p)
    assert mdl.model(s2, m)["collected"] == 1


def test_aufnehmen_aus_archiv_und_auftrag() -> None:
    s = _store()
    tom = s.save_customer(None, "Tom", None, None, 0)
    fig = mdl.create_model(s, "Schachfiguren")
    oid = od.create_order(s, tom, "Schach für Tom")
    a = od.add_item(s, oid, fig, None, 1)
    od.add_item(s, oid, None, "Brett", 1)
    _job(s, "Schachfiguren", None, fig, order_item_id=a)
    o = od.order(s, oid)
    btn = coll.collect_button(s, o, "orders?archiv=1")
    assert "📚" in btn and "Aufnehmen" in btn and "Brett" in btn  # Freitext ohne Druck steht drin, ist aber nicht wählbar
    pos = coll.order_positions(s, o)
    assert [p["mid"] for p in pos] == [fig, None]
    coll.set_collected(s, [fig])
    assert "in Sammlung" in coll.collect_button(s, od.order(s, oid), "orders?archiv=1")
    assert "Schachfiguren" in idx.page(s) and "Tom" in idx.page(s)
    assert "colldlg" in od.page_orders(s, archive=True) or "Noch nichts im Archiv" in od.page_orders(s, archive=True)


def test_route_aufnehmen() -> None:
    import asyncio
    import tempfile

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from app.web import setup_routes

    s = _store()
    m = mdl.create_model(s, "Vase")
    n = mdl.create_model(s, "Vase Deckel")
    tmp = Path(tempfile.mkdtemp())

    async def run() -> tuple[int, str]:
        app = web.Application()
        (tmp / "img").mkdir(exist_ok=True)
        setup_routes(app, s, tmp / "img", None)
        async with TestClient(TestServer(app)) as c:
            r = await c.post("/collection/add", data={"mid": str(m), "back": "orders?archiv=1"}, allow_redirects=False)
            r2 = await c.post("/collection/add", data=[("mid", str(m)), ("mid", str(n)), ("one", "1"), ("card_name", "Vasen-Set")],
                              allow_redirects=False)
            assert r2.status == 303
            return r.status, r.headers.get("Location", "")

    st, loc = asyncio.run(run())
    assert st == 303 and loc.endswith("orders?archiv=1")
    assert mdl.model(s, m)["collected"] == 1
    assert [c["name"] for c in coll.cards(s)] == ["Vasen-Set"]


def test_glocke_fragt_nur_bei_offenem_auftrag() -> None:
    s = _store()
    s.set_setting("models_ready", "1")
    img = Path("/nonexistent")
    drache = mdl.create_model(s, "Drache")
    _job(s, "Drache", None, drache)
    # ähnlicher Name, kein offener Auftrag: keine Frage, still entschieden
    j = _job(s, "Drache gross", None, None, ago=60)
    assert mdl.recognize(s, j, img) is None
    assert not s.get(j)["model_hint"] and s.get(j)["model_id"]
    # mit offenem Auftrag für das Modell fragt die Glocke wie bisher
    oid = od.create_order(s, None, "Drachen")
    od.add_item(s, oid, drache, None, 2)
    k = _job(s, "Drache gross v2", None, None, ago=30)
    assert mdl.recognize(s, k, img) is not None and s.get(k)["model_hint"] == 1
    # Auftrag erledigt → offene Frage verschwindet beim nächsten Durchlauf still
    with s._lock, s._conn:
        s._conn.execute("UPDATE orders SET closed = 1 WHERE id = ?", (oid,))
    mdl.recheck_hints(s)
    assert not s.get(k)["model_hint"]


def test_teile_zu_einer_karte() -> None:
    s = _store()
    kopf, beine = mdl.create_model(s, "Ritter_Kopf"), mdl.create_model(s, "Ritter_Beine")
    _job(s, "Ritter_Kopf", None, kopf, cost=0.1, cost_filament=0.2)
    _job(s, "Ritter_Beine", None, beine, cost=0.1, cost_filament=0.3)
    assert coll.common_name(["Ritter_Kopf", "Ritter_Beine"]) == "Ritter"
    cid = coll.make_card(s, [kopf, beine])
    c = coll.card(s, cid)
    assert c["name"] == "Ritter" and [m["id"] for m in c["models"]] == [kopf, beine]
    html = idx.page(s)
    assert "🧩 Ritter" in html and "2 Teile" in html and "1× komplett gedruckt" in html
    assert f'data-href="model?id={kopf}"' not in html  # Teile stehen in der Karte, nicht einzeln
    assert coll.count(s) == 1
    oid = coll.card_again(s, cid)
    assert sorted(i["model_id"] for i in od.order(s, oid)["items"]) == [kopf, beine]
    coll.split_card(s, cid)
    assert coll.card(s, cid) is None and coll.count(s) == 2
