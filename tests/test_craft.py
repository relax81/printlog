"""Stift-/Schneidejobs (Pen & Cut) werden nicht als 3D-Druck erfasst, echte Drucke nie verworfen.

Aufruf: python -m pytest tests
"""

import asyncio
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Store  # noqa: E402
from app.logic import Processor, is_craft_job  # noqa: E402


async def _no_image(job_id: int, entity: str) -> None:
    return None


def _run(tool, weight="0", status="finish"):
    store = Store(Path(tempfile.mkdtemp()) / "t.db")

    async def lookup(prefix):
        return tool

    proc = Processor(store, _no_image, tool_state=lookup)
    t0 = time.time() - 600
    asyncio.run(proc.handle({"phase": "start", "printer": "p1", "task_name": "X", "prefix": "pre"}, t0))
    asyncio.run(proc.handle({"phase": "stop", "printer": "p1", "status": status, "prefix": "pre",
                             "weight_g": weight, "energy_kwh": 1.0, "progress": 100}, time.time()))
    return store, store.trash_count()


def test_schneidejob_landet_im_papierkorb() -> None:
    tool = {"tool_module": "cutter", "laser_cutter_material": "Kraftpapier",
            "total_layer_count": "0", "print_weight": "0"}
    store, trashed = _run(tool)
    assert trashed == 1 and store.count_jobs() == 0


def test_material_allein_reicht_ohne_schichten() -> None:
    assert is_craft_job({"tool_module": "unknown", "laser_cutter_material": "Vinyl",
                         "total_layer_count": "0", "print_weight": "0"})


def test_echter_druck_mit_altem_werkzeug_bleibt() -> None:
    tool = {"tool_module": "cutter", "laser_cutter_material": "Vinyl",
            "total_layer_count": "2877", "print_weight": "465.5"}
    store, trashed = _run(tool, weight="465.5")
    assert trashed == 0 and store.count_jobs() == 1


def test_abgebrochener_druck_ohne_werkzeug_bleibt() -> None:
    tool = {"tool_module": "none", "laser_cutter_material": "unknown",
            "total_layer_count": "0", "print_weight": "0"}
    store, trashed = _run(tool, status="failed")
    assert trashed == 0 and store.count_jobs() == 1


def test_ha_nicht_lesbar_bleibt_druck() -> None:
    store, trashed = _run(None)
    assert trashed == 0 and store.count_jobs() == 1
