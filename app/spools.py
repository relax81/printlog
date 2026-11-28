"""Gramm pro Filament, wenn Home Assistant nur die Gesamtmenge kennt.

Die Bambu-Integration liefert die Gramm pro AMS-Fach als Attribute von
``…_print_weight`` (``AMS 1 Tray 1`` …). Bei manchen Druckern/AMS-Einheiten
(z. B. AMS mit Kennung 32 am H3C) fehlen diese Attribute, die Automation meldet
dann nur das aktive Fach mit der ganzen Menge.

Welche Fächer der Druck benutzt hat, steht trotzdem in ``…_task_name`` (Attribut
``ams_mapping``: pro Filament ``{"ams": Einheit, "tray": Fach}``). Die Gramm pro
Fach schätzt printlog aus der Restmenge der Spulen (``remaining_weight_g`` bzw.
``remain`` in % × ``tray_weight``) vor und nach dem Druck und verteilt die
Gesamtmenge danach. Die Restmenge springt in 1-%-Schritten (10 g bei 1-kg-Spulen),
die Aufteilung ist also eine Schätzung (Kennzeichen ``est``).
"""

from __future__ import annotations

from typing import Any

from . import printers as pcfg

EXT_TRAYS = {254, 255}
SETTLE_S = 10 * 60      # Restmenge nach dem Druck: so lange nach Druckende abwarten
BEFORE_S = 60 * 60      # Restmenge vor dem Druck: so weit vor dem Start suchen


def tray_entity(cfg: dict[str, Any], ams_id: int, tray: int) -> tuple[str | None, str]:
    """Sensor des Fachs und Anzeigename (wie die Attribute der Integration)."""
    units = cfg.get("ams") or []
    if ams_id in EXT_TRAYS or tray in EXT_TRAYS:
        return cfg.get("ext"), "External"
    if 0 <= ams_id < len(units):
        n = ams_id
    elif len(units) == 1:
        n = 0  # einzige Einheit, auch wenn sie eine andere Kennung hat (AMS HT, 32 …)
    else:
        return None, ""
    return f"sensor.{units[n]}_tray_{tray + 1}", f"AMS {n + 1} Tray {tray + 1}"


def mapping(attrs: dict[str, Any]) -> list[tuple[int, int]]:
    out = []
    for m in attrs.get("ams_mapping") or []:
        try:
            out.append((int(m["ams"]), int(m["tray"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def remaining(attrs: dict[str, Any]) -> float | None:
    """Restmenge der Spule in g, None = unbekannt (Spule ohne RFID o. ä.)."""
    try:
        g = float(attrs["remaining_weight_g"])
        if g >= 0:
            return g
    except (KeyError, TypeError, ValueError):
        pass
    try:
        pct, full = float(attrs["remain"]), float(attrs.get("tray_weight") or 1000)
        if 0 <= pct <= 100 and full > 0:
            return pct / 100 * full
    except (KeyError, TypeError, ValueError):
        pass
    return None


def at(points: list[tuple[float, str, dict[str, Any]]], ts: float) -> tuple[str, dict[str, Any]] | None:
    found = None
    for t, state, attrs in points:
        if t > ts:
            break
        found = (state, attrs)
    return found


def allocate(total: float, used: list[float | None]) -> list[float]:
    """Gesamtmenge nach dem Verbrauch pro Fach verteilen (None = unbekannt)."""
    known = [u for u in used if u is not None]
    unknown = len(used) - len(known)
    s = sum(known)
    if not unknown:
        if s <= 0:
            return [round(total / len(used), 2)] * len(used)
        return [round(total * u / s, 2) for u in used]  # type: ignore[operator]
    rest = total - s
    if rest < 0:
        scale = total / s if s > 0 else 0
        return [round(u * scale, 2) if u is not None else 0.0 for u in used]
    return [round(u, 2) if u is not None else round(rest / unknown, 2) for u in used]


def needs_split(materials: list[dict[str, Any]]) -> bool:
    """Nur die Ersatzangabe der Automation (aktives Fach mit der ganzen Menge)."""
    return len(materials) == 1 and materials[0].get("slot") == "aktiv" and not materials[0].get("manual")


async def split(ha: Any, cfg: dict[str, Any], start_ts: float, end_ts: float,
                total: float) -> list[dict[str, Any]] | None:
    """Materialliste mit geschätzten Gramm pro Fach, None = nicht möglich."""
    task = pcfg.sensor(cfg, "task_name")
    if not task or not total or total <= 0:
        return None
    hist = await ha.get_history_attrs([task], start_ts, end_ts + 60)
    maps: list[tuple[int, int]] = []
    for _, _, attrs in hist.get(task, []):
        maps = mapping(attrs) or maps   # letzte bekannte Zuordnung dieses Drucks
    trays: list[tuple[str, str]] = []
    for ams_id, tray in maps:
        entity, slot = tray_entity(cfg, ams_id, tray)
        if entity is None:
            return None  # Einheit nicht zuzuordnen: lieber nichts raten
        if (entity, slot) not in trays:
            trays.append((entity, slot))
    if len(trays) < 2:
        return None
    th = await ha.get_history_attrs([e for e, _ in trays], start_ts - BEFORE_S, end_ts + SETTLE_S)
    out, used = [], []
    for entity, slot in trays:
        before, after = at(th.get(entity, []), start_ts), at(th.get(entity, []), end_ts + SETTLE_S)
        info = after or before
        if info is None:
            return None
        g0 = remaining(before[1]) if before else None
        g1 = remaining(after[1]) if after else None
        used.append(max(0.0, g0 - g1) if g0 is not None and g1 is not None else None)
        attrs = info[1]
        out.append({"slot": slot, "name": info[0] if info[0] not in ("unknown", "unavailable", "Empty") else attrs.get("name"),
                    "type": attrs.get("type"), "color": attrs.get("color"), "est": True})
    for m, g in zip(out, allocate(total, used)):
        m["grams"] = g
    return out
