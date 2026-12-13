"""Laufende Drucke früh erkennen, Links vom Modell erben, falsch erkannte wieder trennen."""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import models as mdl  # noqa: E402
from app.db import Store  # noqa: E402

IMG = Path(tempfile.mkdtemp())


def _store():
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    store.set_setting("models_ready", "1")
    return store


def _done(store, name, ts, **f):
    f.setdefault("weight_g", 20)
    return store.insert(printer="a1", task_name=name, state="done", status="fertig", start_ts=ts, end_ts=ts + 600,
                        created_at=ts, **f)


def _running(store, name, ts, **f):
    return store.insert(printer="a1", task_name=name, state="running", status="läuft", start_ts=ts, created_at=ts, **f)


def test_laufend_sicher_erkannt_und_links_geerbt() -> None:
    store = _store()
    t0 = time.time() - 20 * 86400
    a = _done(store, "Wolf_scaled", t0, img_hash="ffff0000ffff0000", gcode_file="wolf.gcode.3mf",
              project_url="https://example.com/wolf", project_title="Wolf decoration", local_path="D:\\wolf")
    mdl.recognize_pending(store, IMG)
    mid = store.get(a)["model_id"]
    b = _running(store, "Wolf_scaled", time.time(), img_hash="ffff0000ffff0000", gcode_file="wolf.gcode.3mf")
    mdl.recognize_pending(store, IMG)
    jb = store.get(b)
    assert jb["model_id"] == mid and jb["model_state"] == "auto"
    assert jb["project_url"] == "https://example.com/wolf" and jb["project_title"] == "Wolf decoration"
    assert jb["local_path"] == "D:\\wolf"
    # falsch erkannt → trennen: eigenes Modell, Links weg, Name nie wieder zu diesem Modell
    new = mdl.split_off(store, b)  # „✕ Nicht dieses Modell …“ → „Ja, trennen“
    jb = store.get(b)
    assert new and new != mid and jb["model_id"] == new and jb["model_state"] == "confirmed"
    assert not jb["project_url"] and not jb["project_title"] and not jb["local_path"]
    c = _done(store, "Wolf_scaled", time.time() + 60, img_hash="ffff0000ffff0000", gcode_file="wolf.gcode.3mf")
    mdl.recognize_pending(store, IMG)
    assert store.get(c)["model_id"] == new


def test_laufend_unsicher_wartet_aufs_ende() -> None:
    store = _store()
    t0 = time.time() - 20 * 86400
    a = _done(store, "Halter gross", t0)
    mdl.recognize_pending(store, IMG)
    b = _running(store, "Halter grosss", time.time())  # nur ähnlich → kein sicherer Treffer
    mdl.recognize_pending(store, IMG)
    assert store.get(b)["model_state"] is None and store.get(b)["model_id"] is None
    c = _running(store, "Ganz neu", time.time())  # unbekannt → kein neues Modell während des Drucks
    mdl.recognize_pending(store, IMG)
    assert store.get(c)["model_state"] is None
    store.update(c, state="done", end_ts=time.time())
    mdl.recognize_pending(store, IMG)
    assert store.get(c)["model_state"] == "new"
    assert store.get(a)["model_id"]


def test_eigener_link_bleibt() -> None:
    store = _store()
    t0 = time.time() - 20 * 86400
    _done(store, "Box", t0, project_url="https://example.com/a")
    mdl.recognize_pending(store, IMG)
    b = _done(store, "Box", t0 + 100, project_url="https://example.com/b")
    mdl.recognize_pending(store, IMG)
    jb = store.get(b)
    assert jb["project_url"] == "https://example.com/b" and not jb["links_inherited"]
