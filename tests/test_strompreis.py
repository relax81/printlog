"""Eigener Strompreis (Einstellungen → Strom): geht vor HA, gilt nur für neue Drucke, rückwirkend nur auf Wunsch.

Aufruf: python -m pytest tests
"""

import asyncio
import datetime as dt
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import energy  # noqa: E402
from app.db import Store  # noqa: E402
from app.logic import Processor  # noqa: E402

T0 = 1_800_000_000.0


async def _no_image(job_id: int, entity: str) -> None:
    return None


def _druck(proc: Processor, t0: float, price: float | None) -> None:
    async def run() -> None:
        await proc.handle({"phase": "start", "printer": "h2s", "energy_kwh": 1.0, "progress": 0}, t0)
        await proc.handle({"phase": "stop", "printer": "h2s", "status": "finish", "energy_kwh": 2.0, "progress": 100}, t0 + 3600)
        final = {"phase": "final", "printer": "h2s", "energy_kwh": 2.0}
        if price is not None:
            final["price"] = price
        await proc.handle(final, t0 + 3900)
    asyncio.run(run())


def _jobs(store: Store) -> list[dict]:
    return [dict(r) for r in store._conn.execute("SELECT * FROM jobs ORDER BY id")]


def test_eigener_preis_geht_vor_und_alte_bleiben() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    proc = Processor(store, _no_image)
    _druck(proc, T0, 0.24)                    # ohne eigenen Preis: Wert aus HA
    store.set_setting("energy_price", "0.31")
    _druck(proc, T0 + 86400, 0.24)            # eigener Preis schlägt HA
    _druck(proc, T0 + 2 * 86400, None)        # auch ohne HA-Preis
    a, b, c = _jobs(store)
    assert a["price"] == 0.24 and abs(a["cost"] - 0.24) < 1e-9
    assert b["price"] == 0.31 and abs(b["cost"] - 0.31) < 1e-9
    assert c["price"] == 0.31
    store.set_setting("energy_price", None)   # leer = wieder Home Assistant
    assert energy.effective(store, 0.24) == 0.24


def test_rueckwirkend_und_nachrechnen() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    proc = Processor(store, _no_image)
    _druck(proc, T0, None)                    # ohne Preis: Strom fehlt
    _druck(proc, T0 + 10 * 86400, 0.24)
    assert energy.missing_count(store) == 1
    # Nur Preis ändern: nichts Altes wird angefasst
    assert energy.save(store, {"energy_price": "0,30"}) == 0
    assert [j["price"] for j in _jobs(store)] == [None, 0.24]
    # Häkchen: Drucke ohne Preis nachrechnen
    assert energy.save(store, {"energy_price": "0,30", "energy_fill": "1"}) == 1
    a, b = _jobs(store)
    assert a["price"] == 0.3 and abs(a["cost"] - 0.3) < 1e-9 and a["cost_total"] is not None
    assert b["price"] == 0.24
    # Rückwirkend ab Datum des zweiten Drucks
    since = dt.datetime.fromtimestamp(T0 + 10 * 86400).date().isoformat()
    assert energy.save(store, {"energy_price": "0.35", "energy_since": since}) == 1
    a, b = _jobs(store)
    assert a["price"] == 0.3 and b["price"] == 0.35
