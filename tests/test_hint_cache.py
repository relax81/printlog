from app import models as mdl
from app.db import Store


def test_hint_count_cached_until_change(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    calls = []
    real = mdl._hint_count
    monkeypatch.setattr(mdl, "_hint_count", lambda s: calls.append(1) or real(s))
    mdl.hint_count(store)
    mdl.hint_count(store)
    mdl.hint_count(store)
    assert len(calls) == 1
    store.set_setting("x", "1")
    mdl.hint_count(store)
    assert len(calls) == 2
