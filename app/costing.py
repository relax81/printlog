"""Berechnet Drucker-, Filament- und Gesamtkosten eines Drucks.

* Drucker: Druckdauer × (Anschaffungspreis / Lebensdauer
  + Wartungskosten pro 1000 Druckstunden / 1000)
* Filament: Gramm pro Slot × €/kg. Preis nach Filamentname, sonst nach Typ.
  Bei Abbruch nur der Anteil bis zum Abbruch (Fortschritt in %).
* Strom: kommt schon fertig aus der Messung (Spalte ``cost``).
"""

from __future__ import annotations

import json
import re
from typing import Any

from .db import Store

KNOWN_TYPES = ["PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC", "PVA", "HIPS", "PET"]


def parse_materials(value: Any) -> list[dict[str, Any]]:
    """HA schickt die Liste als JSON-Text oder schon als Liste."""
    if value in (None, "", "unknown", "unavailable"):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, list):
        return []
    out = []
    for m in value:
        if not isinstance(m, dict):
            continue
        name = _clean(m.get("name"))
        mtype = _clean(m.get("type")) or guess_type(name)
        try:
            grams = float(m.get("grams") or 0)
        except (TypeError, ValueError):
            grams = 0.0
        if grams <= 0 and not name:
            continue
        out.append(
            {
                "slot": _clean(m.get("slot")),
                "name": name,
                "type": mtype,
                "color": _clean(m.get("color")),
                "grams": round(grams, 2),
                # von Hand korrigierte Menge (z. B. wenn HA 0 g gemeldet hat)
                "manual": bool(m.get("manual")),
                # unter „Bearbeiten“ hinzugefügt (lässt sich dort wieder entfernen)
                "added": bool(m.get("added")),
                # Gramm aus den Spulen-Restmengen geschätzt (HA kannte nur die Summe)
                "est": bool(m.get("est")),
            }
        )
    return out


def material_notes(job: dict[str, Any]) -> dict[int, str]:
    """Eigene Notizen je Material-Zeile (z. B. genauer Farbname), Schlüssel = Index in ``materials``."""
    raw = job.get("material_notes")
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {int(k): str(v).strip() for k, v in data.items() if str(k).isdigit() and str(v or "").strip()}


def guess_type(name: str | None) -> str | None:
    if not name:
        return None
    for t in sorted(KNOWN_TYPES, key=len, reverse=True):
        if re.search(rf"\b{t}\b", name, re.IGNORECASE):
            return t
    return None


def _clean(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return None if s.lower() in ("", "none", "unknown", "unavailable", "empty") else s


def hourly_rate(rate: dict[str, Any] | None) -> float | None:
    if not rate:
        return None
    total = 0.0
    found = False
    if rate.get("purchase_eur") and rate.get("life_hours"):
        total += rate["purchase_eur"] / rate["life_hours"]
        found = True
    if rate.get("maint_per_1000h"):
        total += rate["maint_per_1000h"] / 1000
        found = True
    return total if found else None


def deprec_stop(store: Store) -> float | None:
    """Einstellung „Ist das Ziel erreicht, nur noch Wartung rechnen“ (Standard aus).

    Gespeichert ist der Zeitpunkt des Einschaltens: Es gilt nur für Drucke ab da, ältere behalten ihre Kosten
    (und damit ihre Preise), auch wenn beim Speichern alles neu berechnet wird.
    """
    try:
        return float(store.settings().get("deprec_stop") or "")
    except ValueError:
        return None


def printer_cost(rate: dict[str, Any] | None, hours: float, hours_before: float | None = None) -> float | None:
    """Druckerkosten für ``hours`` Druckstunden.

    ``hours_before`` = Druckstunden des Druckers vor diesem Druck (nur gesetzt, wenn „nach Erreichen nur Wartung“
    an ist). Dann zählt die Abschreibung nur für die Stunden, die noch unter dem Ziel (``life_hours``) liegen.
    """
    if hourly_rate(rate) is None:
        return None
    total = 0.0
    if rate.get("purchase_eur") and rate.get("life_hours"):
        dep_hours = hours if hours_before is None else max(0.0, min(hours, rate["life_hours"] - hours_before))
        total += dep_hours * rate["purchase_eur"] / rate["life_hours"]
    if rate.get("maint_per_1000h"):
        total += hours * rate["maint_per_1000h"] / 1000
    return total


def compute(job: dict[str, Any], store: Store) -> dict[str, Any]:
    """Gibt die Kostenfelder für einen abgeschlossenen Job zurück."""
    factor = 1.0
    if job.get("status") == "abgebrochen" and job.get("progress") is not None:
        factor = max(0.0, min(1.0, job["progress"] / 100.0))

    # Drucker
    cost_printer = None
    rate = store.printer_rates().get(job["printer"])
    if hourly_rate(rate) is not None and job.get("start_ts") and job.get("end_ts") and job["end_ts"] > job["start_ts"]:
        before = None
        since = deprec_stop(store) if rate.get("purchase_eur") and rate.get("life_hours") else None
        if since is not None and job["start_ts"] >= since:
            before = (rate.get("hours_before") or 0) + store.printer_hours(job["printer"], until=job["start_ts"])
        cost_printer = round(printer_cost(rate, (job["end_ts"] - job["start_ts"]) / 3600, before) or 0, 4)

    # Filament
    materials = parse_materials(job.get("materials"))
    prices = store.material_prices()
    cost_filament = None
    filament_g = None
    if materials:
        filament_g = round(sum(m["grams"] for m in materials) * factor, 2)
        for m in materials:
            price = (prices.get(m["name"] or "") or {}).get("eur_per_kg")
            if price is None:
                price = (prices.get(m["type"] or "") or {}).get("eur_per_kg")
            if price is not None:
                cost_filament = (cost_filament or 0.0) + m["grams"] * factor / 1000 * price
        if cost_filament is not None:
            cost_filament = round(cost_filament, 4)
    elif job.get("weight_g"):
        filament_g = round(job["weight_g"] * factor, 2)

    from . import buy

    try:
        buyf = buy.apply(store, job, materials, factor, prices)
    except Exception:  # noqa: BLE001 – der Einkaufspreis ist Zugabe und darf die Kosten nie verhindern
        buyf = {"cost_buy": None, "buy_gain": None, "buy_detail": None, "buy_hint": None}

    parts = [c for c in (job.get("cost"), cost_printer, cost_filament) if c is not None]
    # Zubehör und einmalige Posten (extras.refresh legt cost_extras fest) zählen zu den Kosten.
    extras = job.get("cost_extras")
    if extras:
        parts.append(extras)
    return {
        "cost_printer": cost_printer,
        "cost_filament": cost_filament,
        "filament_g": filament_g,
        "cost_total": round(sum(parts), 4) if parts else None,
        **buyf,
    }


def recompute_all(store: Store) -> int:
    from .extras import refresh_all

    refresh_all(store)
    jobs = store.done_jobs()
    for job in jobs:
        store.update(job["id"], **compute(job, store))
    store.refresh_projects()
    return len(jobs)
