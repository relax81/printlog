"""AMS-Backup: ein Material kam aus zwei Rollen gleicher Farbe (erst die kleine leer, dann der Rest von der nächsten)."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from app import buy
from app import fmbook as fb
from app import filametrics as fm
from tests.test_abbuchen import NOW, _job, _roll, _store


def _setup(mode: str = "book") -> tuple[Any, int]:
    big = {**_roll("big", color="#042F56", g=1016), "cost": 14}
    small = {**_roll("small", color="#042F56", g=88), "cost": 16}
    s = _store(mode, [big, small])
    buy.remember_rolls(s, [big, small])
    jid = _job(s, grams=334.4, color="#042F56FF")
    from app.costing import compute
    s.update(jid, **compute(s.get(jid), s))
    return s, jid


class Api:
    def __init__(self) -> None:
        self.w = {"big": 1016.0, "small": 88.0}
        self.patches: list[tuple[str, dict]] = []

    async def get(self, path: str, params: dict | None = None) -> Any:
        rid = path.split("/")[3]
        return {"id": rid, "weight": self.w.get(rid), "weight_history": []}

    async def request(self, method: str, path: str, params: dict | None = None, json_body: dict | None = None) -> Any:
        rid = path.split("/")[3]
        self.patches.append((rid, json_body or {}))
        self.w[rid] = (json_body or {})["weight"]
        return {"ok": True}


def test_vorschlag_kleine_rolle_zuerst() -> None:
    s, jid = _setup()
    sug = buy.suggest_split(334.4, sorted(buy.all_rolls(s).values(), key=lambda r: r["eur_kg"]))
    assert [(r["id"], g) for r, g in sug] == [("small", 88.0), ("big", 246.4)]
    # ähnliche, aber nicht gleiche Farbe: kein Vorschlag, die Glocke fragt
    other = {**buy.all_rolls(s)["big"], "color": "#0A3A66"}
    assert buy.suggest_split(334.4, [buy.all_rolls(s)["small"], other]) is None
    # kleinste Rolle reicht allein: unklar, welche zuerst dran war
    assert buy.suggest_split(50, sorted(buy.all_rolls(s).values(), key=lambda r: r["eur_kg"])) is None


def test_glocke_fragt_und_aufteilung_rechnet_gewichtet_und_bucht_je_rolle() -> None:
    s, jid = _setup()
    j = s.get(jid)
    assert buy.questions(s, j) and "Aufteilen" in buy.card(s, j, "hints") and "88 g" in buy.card(s, j, "hints")
    fb.process(s)
    assert fb.entries(s, jid)[0]["reason"] == "multi"
    assert buy.answer_split(s, jid, 0, [("small", 88.0), ("big", 246.4)])
    j = s.get(jid)
    assert j["buy_hint"] in (None, "") and buy.count(s) == 0
    assert round(j["cost_buy"], 2) == round(88 * 16 / 1000 + 246.4 * 14 / 1000, 2)
    rows = fb.entries(s, jid)
    assert sorted((r["roll_id"], r["grams"], r["state"]) for r in rows) == [("big", 246.4, "pending"), ("small", 88.0, "pending")]
    c = Api()
    asyncio.run(fb.send(s, c, NOW))
    assert c.w["small"] == 0.0 and round(c.w["big"], 1) == round(1016 - 246.4, 1)
    assert all(r["state"] == "booked" for r in fb.entries(s, jid))


def test_zurueck_auf_eine_rolle_solange_nicht_abgebucht() -> None:
    s, jid = _setup("log")
    fb.process(s)
    buy.answer_split(s, jid, 0, [("small", 88.0), ("big", 246.4)])
    assert len(fb.entries(s, jid)) == 2
    assert buy.answer(s, jid, 0, "big")
    rows = fb.entries(s, jid)
    assert [(r["roll_id"], r["part"]) for r in rows] == [("big", 0)]
    assert not buy.splits(s.get(jid))


def test_aufteilen_schon_abgebucht_bleibt_unveraendert() -> None:
    s, jid = _setup()
    fb.process(s)
    buy.answer(s, jid, 0, "big")
    asyncio.run(fb.send(s, Api(), NOW))
    assert fb.entries(s, jid)[0]["state"] == "booked"
    buy.answer_split(s, jid, 0, [("small", 88.0), ("big", 246.4)])
    rows = fb.entries(s, jid)
    assert len(rows) == 1 and rows[0]["state"] == "booked" and rows[0]["roll_id"] == "big"


def test_neue_gramm_bauen_aufteilung_und_protokoll_neu() -> None:
    """Echte Gramm ersetzen die Schätzung: 88 + Rest, Protokoll neu, nicht mehr „geschätzt“."""
    s, jid = _setup()
    fb.process(s)
    assert buy.answer_split(s, jid, 0, [("small", 88.0), ("big", 142.0)])
    mats = json.dumps([{"slot": "AMS 3H Tray 5", "name": "PLA", "type": "PLA", "color": "#042F56FF", "grams": 310.9}])
    s.update(jid, materials=mats)
    fb.process(s)  # erkennt die veralteten Zeilen von selbst
    j = s.get(jid)
    assert {x["roll"]: x["g"] for x in buy.splits(j)[0]} == {"small": 88.0, "big": 222.9}
    rows = fb.entries(s, jid)
    assert sorted((r["part"], r["grams"]) for r in rows) == [(0, 88.0), (1, 222.9)]
    assert all(r["reason"] != "est" for r in rows)

