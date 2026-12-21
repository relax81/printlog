"""Rolle nachträglich ändern: vor dem Abbuchen eintragen, nach dem Abbuchen umbuchen (alte +g, neue −g)."""
from __future__ import annotations

import asyncio
from typing import Any

from app import buy
from app import fmbook as fb
from tests.test_abbuchen import NOW, _job, _roll, _store


class TwoRolls:
    def __init__(self) -> None:
        self.w = {"a": 800.0, "b": 500.0}
        self.patches: list[tuple[str, dict]] = []

    async def get(self, path: str, params: dict | None = None) -> Any:
        rid = path.split("/")[3]
        return {"id": rid, "weight": self.w.get(rid), "weight_history": []}

    async def request(self, method: str, path: str, params: dict | None = None, json_body: dict | None = None) -> Any:
        rid = path.split("/")[3]
        self.patches.append((rid, json_body or {}))
        self.w[rid] = (json_body or {})["weight"]
        return {"ok": True}


def _two() -> tuple[Any, int]:
    s = _store("book", [_roll("a"), {**_roll("b"), "printer": ""}])
    jid = _job(s)
    fb.process(s)
    return s, jid


def test_vor_dem_abbuchen_wird_die_rolle_ersetzt_und_der_einkauf_folgt() -> None:
    s = _store("book", [_roll("a"), _roll("b", g=900)])
    jid = _job(s)
    fb.process(s)
    row = fb.entries(s, jid)[0]
    assert row["state"] == "ask" and row["reason"] == "multi"
    assert buy.answer(s, jid, 0, "b")
    row = fb.entries(s, jid)[0]
    assert row["roll_id"] == "b" and row["state"] in ("pending", "log")


def test_nach_dem_abbuchen_umbuchen() -> None:
    s, jid = _two()
    c = TwoRolls()
    asyncio.run(fb.send(s, c, NOW))
    row = fb.entries(s, jid)[0]
    assert row["state"] == "booked" and row["roll_id"] == "a" and c.w["a"] == 800 - 42.5
    from app import filametrics as fm
    assert any(r["id"] == "b" for r in fm.rolls(s))
    assert buy.answer(s, jid, 0, "b")  # falsche Rolle erkannt: eigentlich b
    assert fb.entries(s, jid)[0]["state"] == "move"
    c.patches.clear()
    res = asyncio.run(fb.send(s, c, NOW))
    row = fb.entries(s, jid)[0]
    assert row["state"] == "booked" and row["roll_id"] == "b" and not row.get("move_to")
    assert c.w["a"] == 800.0 and c.w["b"] == 500 - 42.5  # alte Rolle wieder voll, neue belastet
    assert [p[0] for p in c.patches] == ["a", "b"] and res["moved"] == 1
    asyncio.run(fb.send(s, c, NOW))  # nie ein zweites Mal
    assert c.w["b"] == 500 - 42.5


def test_umbuchen_nicht_wenn_neue_rolle_zu_leicht() -> None:
    s, jid = _two()
    c = TwoRolls()
    asyncio.run(fb.send(s, c, NOW))
    c.w["b"] = 10.0
    buy.answer(s, jid, 0, "b")
    c.patches.clear()
    asyncio.run(fb.send(s, c, NOW))
    row = fb.entries(s, jid)[0]
    assert row["state"] == "booked" and row["roll_id"] == "a" and not c.patches
