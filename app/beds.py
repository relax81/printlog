"""Druckplatte (Build Plate) und Betttemperatur pro Druck.

Die Bambu-Lab-Integration meldet die Platte als ``sensor.<drucker>_print_bed_type``
(z. B. ``textured_plate``) und die Soll-Temperatur als ``…_bed_target_temperature``.
printlog speichert beides beim Druck, die Statistik vergleicht damit den Stromverbrauch.
"""

from __future__ import annotations

from typing import Any

from .i18n import N_, t

# Werte der Bambu-Integration → Anzeigename (wie im Bambu Studio)
LABELS = {
    "cool_plate": "Cool Plate",
    "supertack_plate": "Cool Plate SuperTack",
    "eng_plate": "Engineering Plate",
    "hot_plate": "High Temp Plate",
    "textured_plate": "Textured PEI",
}
UNKNOWN = ""
_SKIP = {"", "unknown", "unavailable", "none", "auto", "default", "not_supported"}


def label(value: str | None) -> str:
    if not value:
        return t(N_("ohne Angabe"))
    return LABELS.get(value) or value.replace("_", " ").title()


def parse(data: dict[str, Any]) -> dict[str, Any]:
    """bed_type/bed_temp aus einem Event (Blueprint) – leere/0-Werte fallen weg."""
    out: dict[str, Any] = {}
    kind = str(data.get("bed_type") or "").strip().lower()
    if kind not in _SKIP:
        out["bed_type"] = kind[:40]
    try:
        temp = float(data.get("bed_temp"))
    except (TypeError, ValueError):
        temp = 0.0
    if 0 < temp < 200:
        out["bed_temp"] = round(temp)
    return out


def fact(job: dict[str, Any]) -> str | None:
    """Kurztext für die Detailseite, z. B. „Textured PEI · 65 °C“."""
    if not job.get("bed_type") and not job.get("bed_temp"):
        return None
    parts = [label(job["bed_type"])] if job.get("bed_type") else []
    if job.get("bed_temp"):
        parts.append(f'{job["bed_temp"]:.0f} °C')
    return " · ".join(parts)
