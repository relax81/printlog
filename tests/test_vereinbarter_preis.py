"""Vereinbarter Preis = Gesamtpreis; ändert sich die Stückzahl, bietet die Auftragsseite Anpassen oder Behalten an.

Aufruf: python -m pytest tests
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models as mdl  # noqa: E402
from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402


def _store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "t.db")


def _setup(store: Store) -> tuple[int, int]:
    cid = store.save_customer(None, "Siggi", None, None, None)
    mid = mdl.create_model(store, "Elefant")
    oid = od.create_order(store, cid, "Elefant", None, 8.0, None)
    it = od.add_item(store, oid, mid, None, 1)
    od.stamp_agreed(store, oid)  # wie beim Anlegen über die Seite
    return oid, it


def test_preis_gilt_fuer_stueckzahl_beim_vereinbaren() -> None:
    store = _store()
    oid, _ = _setup(store)
    ai = od.agreed_info(od.order(store, oid))
    assert ai and ai["then"] == 1 and ai["qty"] == 1 and ai["scaled"] is None


def test_mehr_stueck_bietet_mitwachsen_an() -> None:
    store = _store()
    oid, it = _setup(store)
    od.set_item(store, it, qty=2)
    ai = od.agreed_info(od.order(store, oid))
    assert ai["scaled"] == 16.0 and ai["each"] == 4.0 and ai["then"] == 1
    od.fix_agreed(store, oid, scale=True)
    o = od.order(store, oid)
    assert o["agreed_price"] == 16.0 and o["agreed_qty"] == 2
    assert od.agreed_info(o)["scaled"] is None


def test_behalten_bestaetigt_gesamtpreis() -> None:
    store = _store()
    oid, it = _setup(store)
    od.set_item(store, it, qty=3)
    od.fix_agreed(store, oid, scale=False)
    o = od.order(store, oid)
    assert o["agreed_price"] == 8.0 and o["agreed_qty"] == 3 and od.agreed_info(o)["scaled"] is None


def test_neuer_preis_beim_speichern_gilt_fuer_aktuelle_stueckzahl() -> None:
    store = _store()
    oid, it = _setup(store)
    od.set_item(store, it, qty=2)
    od.save_order(store, oid, agreed_price=15.0)
    o = od.order(store, oid)
    assert o["agreed_qty"] == 2 and od.agreed_info(o)["scaled"] is None
    od.save_order(store, oid, agreed_price=None)
    assert od.order(store, oid)["agreed_qty"] is None


def test_alter_auftrag_ohne_stueckzahl_fragt_nicht() -> None:
    store = _store()
    cid = store.save_customer(None, "Alt", None, None, None)
    oid = od.create_order(store, cid, "Alt", None, 8.0, None)
    od.add_item(store, oid, None, "Teil", 2)
    ai = od.agreed_info(od.order(store, oid))
    assert ai["then"] is None and ai["scaled"] is None and ai["each"] == 4.0
