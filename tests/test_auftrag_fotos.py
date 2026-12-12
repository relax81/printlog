"""Fotos über Auftrag und Modell hinweg, Link Auftrag ↔ Modell und Bericht als PDF (app/gallery.py, app/report.py).

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import gallery  # noqa: E402
from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app import report  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _job(store: Store, name: str, mid: int | None, ago: float = 3600, **extra) -> int:
    now = time.time()
    f = dict(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - ago, end_ts=now - ago + 3600,
             cost_total=1.5, cost_work=0.0, filament_g=30.0, quantity=1, model_id=mid, model_state="auto" if mid else None,
             created_at=now, project_url="https://makerworld.com/de/models/123")
    f.update(extra)
    return store.insert(**f)


def _setup():
    store = _store()
    cid = store.save_customer(None, "Verein", None, None, None)
    mid = mdl.create_model(store, "Ritter")
    oid = od.create_order(store, cid, "Ritter für den Spieleabend", None, None, "Blau/Gelb")
    it = od.add_item(store, oid, mid, None, 2)
    a = _job(store, "Ritter", mid, ago=7200)
    b = _job(store, "Ritter", mid, ago=3600)
    od.link(store, a, it)
    od.link(store, b, it)
    return store, mid, oid, a, b


def test_fotos_vom_auftrag_landen_am_druck_und_zeigen_sich_am_modell() -> None:
    store, mid, oid, a, b = _setup()
    o = od.order(store, oid)
    assert gallery.order_target(store, o) == b  # neuester zugeordneter Druck
    store.add_photo(a, "photo_a.jpg")
    store.add_photo(b, "photo_b.jpg")
    other = _job(store, "Anderes", None)
    store.add_photo(other, "photo_x.jpg")
    files = [p["file"] for p in gallery.photos(store, gallery.order_jobs(store, o))]
    assert sorted(files) == ["photo_a.jpg", "photo_b.jpg"]  # nur Fotos der eigenen Drucke
    assert sorted(p["file"] for p in gallery.photos(store, gallery.model_jobs(store, mid))) == ["photo_a.jpg", "photo_b.jpg"]
    html = gallery.order_box(store, o)
    assert "photo_a.jpg" in html and f"api/jobs/{b}/photos?back=order%3Fid%3D{oid}%23oph" in html
    strip, form = gallery.model_strip(store, mid, f"models#m{mid}")
    assert "photo_b.jpg" in strip and f'form="gu{mid}"' in strip and f'id="gu{mid}"' in form


def test_foto_im_projekt_bleibt_sichtbar() -> None:
    store, mid, oid, a, b = _setup()
    proj = store.insert(kind="project", printer="", state="done", status="fertig", task_name="Ritter", created_at=time.time())
    store.update(a, project_id=proj)
    store.update(b, project_id=proj)
    store.add_photo(proj, "photo_p.jpg")
    o = od.order(store, oid)
    assert gallery.order_target(store, o) == proj  # Druck steckt im Projekt: Foto ans Projekt
    assert [p["file"] for p in gallery.photos(store, gallery.order_jobs(store, o))] == ["photo_p.jpg"]
    assert [p["file"] for p in gallery.photos(store, gallery.model_jobs(store, mid))] == ["photo_p.jpg"]


def test_ohne_druck_kein_upload() -> None:
    store = _store()
    oid = od.create_order(store, None, "Neu", None, None, None)
    od.add_item(store, oid, None, "Freitext", 1)
    o = od.order(store, oid)
    assert gallery.order_target(store, o) is None
    assert "erste Druck" in gallery.order_box(store, o) and "api/jobs/" not in gallery.order_box(store, o)


def test_rueckweg_nur_innerhalb_der_app() -> None:
    assert gallery.safe_back("order?id=3#oph") == "order?id=3#oph"
    assert gallery.safe_back("models?q=x#m4") == "models?q=x#m4"
    for bad in ("https://example.com", "//evil", "job?id=1", "", None, "order?id=1//x"):
        assert gallery.safe_back(bad) is None


def test_links_auftrag_und_modell() -> None:
    store, mid, oid, a, b = _setup()
    html = od.page_order(store, od.order(store, oid))
    assert f"models?q=Ritter#m{mid}" in html  # 🧩 Modell an der Position
    assert f"export/order/{oid}.pdf" in html and "prices=0" in html and "costs=raw" in html and "costs=both" in html
    page = mdl.page_models(store)
    assert f'href="order?id={oid}"' in page and "Ritter für den Spieleabend" in page
    assert f"export/model/{mid}.pdf" in page
    # auch einzeln gedruckte Teile (eigenes Modell, Druck im Auftrag) zeigen ihren Auftrag
    part = mdl.create_model(store, "Ritter Schild")
    j = _job(store, "Ritter Schild", part)
    store.update(j, order_item_id=od.order(store, oid)["items"][0]["id"])
    assert oid in [o["id"] for o in mdl.order_links(store)[part]]


def test_bericht_pdf_auftrag_und_modell() -> None:
    store, mid, oid, a, b = _setup()
    store.update(b, scrap=1)
    o = od.order(store, oid)
    img = Path(tempfile.mkdtemp())
    d = report.order_data(store, o, img, "http://printlog.local/")
    assert d["title"] == "Ritter für den Spieleabend" and d["note"] == "Blau/Gelb"
    assert d["links"][0]["url"].startswith("https://makerworld.com") and d["links"][-1]["url"] == f"http://printlog.local/order?id={oid}"
    row = d["rows"][0]
    assert [p["bad"] for p in row["prints"]] == [False, True]  # Fehldruck rot in der Zeile
    assert any("€" in v for _k, v in d["tiles"])
    pdf = report.render(d)
    assert pdf.startswith(b"%PDF")
    d2 = report.order_data(store, o, img, "http://printlog.local/", prices=False)
    assert not any("€" in v for _k, v in d2["tiles"]) and report.render(d2).startswith(b"%PDF")
    d3 = report.order_data(store, o, img, "http://printlog.local/", raw=True)
    assert d3["money"] == ["raw"] and d3["sums"]["cost"] < d["sums"]["cost"] + 0.001 and report.render(d3).startswith(b"%PDF")
    d4 = report.order_data(store, o, img, "http://printlog.local/", both=True)
    assert d4["money"] == ["raw", "cost"] and "raw" in d4["sums"] and report.render(d4).startswith(b"%PDF")
    m = report.model_data(store, mid, img, "http://printlog.local/")
    assert m and m["title"] == "Ritter" and "models?q=Ritter" in m["links"][-1]["url"]
    assert report.render(m).startswith(b"%PDF")
    assert report.model_data(store, 9999, img, "x/") is None
