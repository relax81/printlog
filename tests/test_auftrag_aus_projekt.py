"""Projektseite: „Als Auftrag wieder drucken“ legt einen Auftrag mit einer Position pro Teil an.

Aufruf: python -m pytest tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from tests.test_platten import _job, _store  # noqa: E402


def test_auftrag_aus_projekt() -> None:
    store = _store()
    cid = store.save_customer(None, "Siggi", None, None, 0)
    names = ["Brick+VFL+Bochum_Beine", "Brick+VFL+Bochum_Haende", "Brick+VFL+Bochum_Korpus ohne Schriftzug", "hat"]
    ids = []
    for k, n in enumerate(names):
        mid = mdl.create_model(store, mdl.clean_name(n)) if k < 3 else None
        ids.append(_job(store, n, None, mid, qty=3 if "Haende" in n else 1, ago=5000 - k, customer_id=cid,
                        project_url="https://makerworld.com/de/models/1"))
    scrap = _job(store, "Brick+VFL+Bochum_Beine", None, None, ago=4000, customer_id=cid, scrap=1)
    pid = store.create_project(ids + [scrap], "VfL Bochum brickmem", cid)
    oid = od.from_project(store, pid)
    o = od.order(store, oid)
    assert o["customer_id"] == cid and o["title"] == "VfL Bochum brickmem"
    assert [(i["label"], i["qty"]) for i in o["items"]] == [("Brick+VFL+Bochum Beine", 1), ("Brick+VFL+Bochum Haende", 1),
                                                            ("Brick+VFL+Bochum Korpus ohne Schriftzug", 1), ("hat", 1)]
    assert o["items"][0]["model_id"] and o["items"][3]["model_id"] is None
    assert all(i["url"] == "https://makerworld.com/de/models/1" for i in o["items"])
    assert o["state"] == "open"  # alte Drucke zählen nicht für den neuen Auftrag
    assert od.from_project(store, ids[0]) is None  # kein Projekt
