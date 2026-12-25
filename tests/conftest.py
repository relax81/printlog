"""Die Glocke fragt im Standard nur Wichtiges (Einstellungen → Glocke). Die älteren Tests prüfen die einzelnen Fragen,
darum sind dort alle Fragearten an; test_glocke_einstellungen.py prüft die echten Standardwerte."""

import pytest

from app import models as mdl


@pytest.fixture(autouse=True)
def _alle_fragen(monkeypatch):
    monkeypatch.setattr(mdl, "BELL_KINDS", [(k, True) for k, _d in mdl.BELL_KINDS])
