"""Modellseite: Name als Link + ✏️ zum Umbenennen, eigene Seite pro Modell.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import modelpage  # noqa: E402
from app import models as mdl  # noqa: E402
from app.db import Store  # noqa: E402

IMG = Path(tempfile.mkdtemp())


def _setup():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_setting("models_ready", "1")
    t0 = time.time() - 86400
    j = store.insert(printer="a1", task_name="Wolfbox", state="done", status="fertig", start_ts=t0, end_ts=t0 + 600,
                     created_at=t0, weight_g=20, project_url="https://makerworld.com/de/models/1")
    mdl.recognize(store, j, IMG)
    return store, store.get(j)["model_id"]


def test_liste_name_als_link_mit_stift() -> None:
    store, mid = _setup()
    html = mdl.page_models(store)
    assert f'<a class="mttl" href="model?id={mid}">Wolfbox</a>' in html
    assert 'class="mren"' in html
    # Feld zum Umbenennen ist da, aber erst nach Klick auf ✏️ sichtbar
    assert 'class="mtin" name="name" value="Wolfbox"' in html and 'hidden><button type="button" class="mren"' in html


def test_modellseite() -> None:
    store, mid = _setup()
    html = modelpage.page_model(store, mid, IMG)
    assert html and "Wolfbox" in html
    assert 'class="mdf mdh"' in html and 'class="mren"' in html  # Umbenennen auch hier per ✏️
    assert 'name="design_mode"' in html and "makerworld.com" in html
    assert 'href="./?model=%d"' % mid in html
    assert modelpage.page_model(store, 9999, IMG) is None


def test_umbenennen_behaelt_alias() -> None:
    store, mid = _setup()
    mdl.save_model(store, mid, name="Wolfsbox groß")
    html = modelpage.page_model(store, mid, IMG)
    assert "Wolfsbox groß" in html and "wolfbox" in html  # alter Name bleibt als Alias sichtbar
