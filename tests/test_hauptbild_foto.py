"""Eigenes Foto als Hauptbild statt Slicer-Ansicht (Druck, Projekt, Modell); Teile behalten ihre Slicer-Grafik.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import gallery  # noqa: E402
from app import models as mdl  # noqa: E402
from app.db import Store  # noqa: E402
from app.pages import _hero_img, mosaic  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _job(store: Store, name: str, mid: int | None, ago: float = 3600) -> int:
    now = time.time()
    return store.insert(printer="h2s", task_name=name, state="done", status="fertig", start_ts=now - ago, end_ts=now - ago + 600,
                        cost_total=1.0, filament_g=10.0, quantity=1, model_id=mid, model_state="auto" if mid else None,
                        created_at=now, image=f"cover_{name}.png")


def test_projekt_nimmt_foto_eines_drucks_eigenes_zuerst() -> None:
    store = _store()
    a, b = _job(store, "A", None, 7200), _job(store, "B", None)
    pid = store.create_project([a, b], "Set")
    assert store.first_photos([pid]) == {}
    store.add_photo(a, "kid.jpg")
    assert store.first_photos([pid, a, b]) == {pid: "kid.jpg", a: "kid.jpg"}
    store.add_photo(pid, "set.jpg")
    assert store.first_photos([pid])[pid] == "set.jpg"


def test_modellfoto_ohne_setfotos_mehrerer_modelle() -> None:
    store = _store()
    m1, m2 = mdl.create_model(store, "Wolf"), mdl.create_model(store, "Sockel")
    a, b = _job(store, "Wolf", m1, 7200), _job(store, "Sockel", m2)
    pid = store.create_project([a, b], "Set")
    store.add_photo(pid, "set.jpg")
    assert gallery.model_photo(store, m1) is None  # Setfoto bleibt beim Projekt
    c, d = _job(store, "Wolf", m1, 600), _job(store, "Wolf", m1, 300)
    p2 = store.create_project([c, d], "Zwei Wölfe")
    store.add_photo(p2, "wolves.jpg")
    assert gallery.model_photo(store, m1) == "wolves.jpg"  # Projekt nur aus diesem Modell zählt
    store.add_photo(a, "wolf.jpg")
    assert gallery.model_photo(store, m1) == "wolf.jpg"
    assert gallery.model_photo(store, m2) is None


def test_hauptbild_und_mosaik() -> None:
    html = _hero_img("foto.jpg", "slicer.png")
    assert 'class="big" src="images/foto.jpg"' in html and 'class="bigalt" src="images/slicer.png"' in html
    assert "bigalt" not in _hero_img(None, "slicer.png") and "noimg" in _hero_img(None, None)
    kids = [{"image": "a.png"}, {"image": "b.png"}]
    assert "a.png" in mosaic(kids) and "b.png" in mosaic(kids)
    m = mosaic(kids, photo="set.jpg")
    assert "set.jpg" in m and "a.png" not in m and " one" in m
