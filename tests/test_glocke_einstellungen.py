"""Einstellungen → Glocke: schlanker Standard, einzelne Fragearten zuschaltbar, nichts geht verloren.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app.db import Store  # noqa: E402

ORIG = list(mdl.BELL_KINDS)


def _store():
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def test_standard_ist_schlank(monkeypatch):
    monkeypatch.setattr(mdl, "BELL_KINDS", ORIG)
    store = _store()
    on = {k for k, _ in ORIG if mdl.bell_on(store, k)}
    assert on == {"book", "order", "backup"}
    assert "buy" not in dict(ORIG)  # keine Einkaufspreis-Fragen


def test_neuer_druck_zaehlt_nur_wenn_eingeschaltet(monkeypatch):
    monkeypatch.setattr(mdl, "BELL_KINDS", ORIG)
    store = _store()
    store.set_setting("models_ready", "1")
    t0 = time.time()
    store.set_setting("fresh_since", f"{t0 - 3600:.0f}")
    store.insert(printer="a1", task_name="Drache", state="done", status="fertig", start_ts=t0 - 600, end_ts=t0 - 60,
                 created_at=t0 - 600, weight_g=20)
    assert mdl._hint_count(store) == 0
    store.set_setting("bell_fresh", "1")
    assert mdl._hint_count(store) == 1
    store.set_setting("bell_fresh", None)  # „Empfohlene Auswahl“
    assert mdl._hint_count(store) == 0
