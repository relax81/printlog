"""QR-Code auf Bon und Etikett: Adresse, Einstellung, Bilder.

Aufruf: python -m pytest tests
"""

import io
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from app import qr  # noqa: E402
from app.export import label_png  # noqa: E402


def test_clean_base() -> None:
    assert qr.clean_base("") is None
    assert qr.clean_base("printlog.local:8095") == "http://printlog.local:8095/"
    assert qr.clean_base("https://example.org/pl/") == "https://example.org/pl/"
    assert qr.clean_base("ftp://x") is None
    assert qr.clean_base('http://a"b') is None


def test_request_base_and_link() -> None:
    req = SimpleNamespace(headers={}, scheme="http", host="pl:8095", path="/demo/export/3/bon-intern.png")
    assert qr.request_base(req) == "http://pl:8095/demo/"
    req = SimpleNamespace(headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "pl.example"}, scheme="http",
                          host="x", path="/export/3/etikett.png")
    assert qr.base_url({}, req) == "https://pl.example/"
    assert qr.base_url({"qr_base": "http://h:1"}, req) == "http://h:1/"
    assert qr.link("http://h/", "PL-7K3Q") == "http://h/go?q=PL-7K3Q"


def test_bon_mode() -> None:
    assert qr.on_bon({}, "intern") and not qr.on_bon({}, "kunde")
    assert qr.on_bon({"qr_bon": "beide"}, "kunde")
    assert not qr.on_bon({"qr_bon": "aus"}, "intern")
    assert qr.bon_mode({"qr_bon": "quatsch"}) == "intern"


def test_matrix_finder_patterns() -> None:
    m = qr.matrix("http://h/go?q=PL-7K3Q")
    n = len(m)
    assert n >= 21 and (n - 17) % 4 == 0
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):  # Suchmuster in drei Ecken
        assert all(m[r0][c0 + i] and m[r0 + 6][c0 + i] for i in range(7))
        assert m[r0 + 3][c0 + 3] and not m[r0 + 1][c0 + 1]


def test_label_png() -> None:
    job = {"id": 5, "code": "7K3Q", "task_name": "Sehr langer Name " * 8}
    img = Image.open(io.BytesIO(label_png(job, "http://h/go?q=PL-7K3Q")))
    assert img.height == 300 and 300 < img.width <= 920
