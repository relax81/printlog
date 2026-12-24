"""Echte QR-Codes für Bon und Etikett, ohne Zusatzpaket (Encoder aus ReportLab).

Ein QR-Code zeigt immer auf ``go?q=<Kennung>`` (PL-XXXX für Drucke, später auch
L-XXXX / A-XXXX für Lagerorte und Zubehör). ``go`` leitet auf die passende Seite
weiter, so bleibt der Code gültig, auch wenn sich Seiten-Adressen ändern.

Die Adresse (z. B. ``http://printlog.local:8095/``) kommt aus der Einstellung
„Adresse für QR-Codes“. Ist sie leer, gilt die Adresse, unter der die Seite
gerade aufgerufen wurde. Nichts davon ist im Code fest eingetragen.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from PIL import Image
from reportlab.graphics.barcode import qrencoder as _enc

INK = (35, 31, 28)
PAPER = (255, 255, 255)

# Wo der QR-Code auf dem Bon erscheint (Einstellung "qr_bon")
BON_MODES = {"intern": "Nur auf dem internen Bon", "beide": "Auf beiden Bons", "aus": "Aus (nur Ziermuster)"}


def matrix(text: str, level: str = "M") -> list[list[bool]]:
    """Module des QR-Codes (Fehlerkorrektur M, kleinste passende Version; ``level`` "L" für weniger Module)."""
    for version in range(1, 41):
        code = _enc.QRCode(version, getattr(_enc.QRErrorCorrectLevel, level))
        code.addData(text)
        try:
            code.make()
        except Exception:  # passt nicht in diese Version
            continue
        return [[bool(c) for c in row] for row in code.modules]
    raise ValueError("Text zu lang für einen QR-Code")


def image(text: str, module: int = 8, border: int = 4, fg: tuple = INK, bg: tuple = PAPER, level: str = "M") -> Image.Image:
    """QR-Code als Bild, ``module`` Pixel pro Modul, ``border`` Module Ruhezone."""
    m = matrix(text, level)
    n = len(m)
    small = Image.new("RGB", (n + 2 * border, n + 2 * border), bg)
    px = small.load()
    for r, row in enumerate(m):
        for c, dark in enumerate(row):
            if dark:
                px[c + border, r + border] = fg
    return small.resize((small.width * module, small.height * module), Image.NEAREST)


def clean_base(value: str | None) -> str | None:
    """Eingetragene Adresse prüfen: nur http(s), endet immer mit "/". Sonst None."""
    v = (value or "").strip()
    if not v:
        return None
    if "://" not in v:
        v = "http://" + v
    scheme, _, rest = v.partition("://")
    if scheme.lower() not in ("http", "https") or not rest.strip("/") or any(ch in v for ch in ' "<>'):
        return None
    return v.rstrip("/") + "/"


def request_base(request: Any) -> str:
    """Adresse der App aus der aktuellen Anfrage (beachtet Proxy-Kopfzeilen und /demo/)."""
    h = request.headers
    scheme = (h.get("X-Forwarded-Proto") or request.scheme or "http").split(",")[0].strip()
    host = (h.get("X-Forwarded-Host") or request.host or "localhost").split(",")[0].strip()
    path = request.path
    for marker in ("/export/", "/qr/"):
        if marker in path:
            path = path[: path.index(marker) + 1]
            break
    else:
        path = path[: path.rindex("/") + 1]
    return f"{scheme}://{host}{path}"


def base_url(settings: dict[str, Any], request: Any) -> str:
    return clean_base(settings.get("qr_base")) or request_base(request)


def link(base: str, code: str) -> str:
    """Link für eine Kennung, z. B. PL-7K3Q → <base>go?q=PL-7K3Q."""
    return f"{base}go?q={quote(code)}"


def bon_mode(settings: dict[str, Any]) -> str:
    mode = settings.get("qr_bon") or "intern"
    return mode if mode in BON_MODES else "intern"


def on_bon(settings: dict[str, Any], variant: str) -> bool:
    mode = bon_mode(settings)
    return mode == "beide" or (mode == "intern" and variant == "intern")
