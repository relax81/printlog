"""Drucker abbezahlt: wie weit die Abschreibung eines Druckers ist und was Kunden davon bezahlt haben.

* Abschreibung erreicht = (Stunden vor printlog + erfasste Stunden, alle Drucke) ÷ Abschreibungsstunden
  (``life_hours`` = Ziel, bis wann der Kaufpreis drin sein soll, keine Lebensdauer). Läuft über 100 % weiter.
* Von Kunden bezahlt = Betrag vor printlog (optional) + Abschreibungsanteil bezahlter Kundenposten.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from .db import Store

PACE_DAYS = 90  # Tempo für die Prognose: Druckstunden der letzten 90 Tage


def printer_status(store: Store, key: str, rate: dict[str, Any] | None, paid: dict[str, float] | None = None,
                   now: float | None = None) -> dict[str, Any]:
    r = rate or {}
    now = now or time.time()
    logged = store.printer_hours(key)
    before = r.get("hours_before") or 0.0
    hours = before + logged
    goal = r.get("life_hours") or None
    buy = r.get("purchase_eur") or None
    st: dict[str, Any] = {"key": key, "logged": logged, "before": r.get("hours_before"), "hours": hours, "goal": goal,
                          "buy": buy, "pct": None, "reached_ts": None, "before_reached": False, "eta_ts": None,
                          "pace": 0.0, "hidden": bool(r.get("abs_hide")), "paid_before": r.get("paid_before"),
                          "paid_log": (paid or {}).get(key, 0.0)}
    st["paid"] = (st["paid_before"] or 0.0) + st["paid_log"]
    st["paid_pct"] = st["paid"] / buy * 100 if buy else None
    st["dep_value"] = min(hours, goal) * buy / goal if goal and buy else None
    if not goal:
        return st
    st["pct"] = hours / goal * 100
    recent = store.printer_hours(key) - store.printer_hours(key, until=now - PACE_DAYS * 86400)
    st["pace"] = recent / PACE_DAYS * 30.44  # Stunden pro Monat
    if hours >= goal:
        if before >= goal:
            st["before_reached"] = True
        else:
            cum = before
            for row in store._conn.execute(
                    f"SELECT start_ts, end_ts FROM jobs WHERE printer = ? AND {Store.REAL_SQL} AND end_ts > start_ts ORDER BY start_ts",
                    (key,)):
                h = (row["end_ts"] - row["start_ts"]) / 3600
                if cum + h >= goal:
                    st["reached_ts"] = row["start_ts"] + (goal - cum) * 3600
                    break
                cum += h
    elif st["pace"] > 0.5:
        st["eta_ts"] = now + (goal - hours) / st["pace"] * 30.44 * 86400
    return st


def overview(store: Store) -> list[dict[str, Any]]:
    """Status aller Drucker mit Kaufpreis und Ziel, in der Reihenfolge der Drucker-Einstellungen."""
    from .moneyflow import printer_paid
    from .ui import printer_names

    rates = store.printer_rates()
    names = printer_names(store)
    paid = printer_paid(store)
    out = []
    for key, name in names.items():
        r = rates.get(key) or {}
        if not (r.get("purchase_eur") and r.get("life_hours")):
            continue
        st = printer_status(store, key, r, paid)
        st["name"] = name
        out.append(st)
    return out


def month_label(ts: float) -> str:
    from .i18n import t
    from .stats import MONTHS

    d = datetime.fromtimestamp(ts)
    return f"{t(MONTHS[d.month - 1])[:3]} {d.year}"
