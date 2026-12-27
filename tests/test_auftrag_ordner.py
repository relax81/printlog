"""Position im Auftrag: Modell-Link und PC-Ordner lassen sich schon beim Anlegen hinterlegen."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import orders as od  # noqa: E402
from app.db import Store  # noqa: E402


def test_ordner_an_position() -> None:
    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    oid = od.create_order(store, None, "T")
    iid = od.add_item(store, oid, None, "Teil", 1, url="https://makerworld.com/x", local_path="D:\\3D\\Siggi\\Godfather")
    it = od.order(store, oid)["items"][0]
    assert it["id"] == iid and it["local_path"] == "D:\\3D\\Siggi\\Godfather" and it["url"]
    assert od._leaf(it["local_path"]) == "Godfather"
    assert "Godfather" in od._arch_row(od.order(store, oid))
