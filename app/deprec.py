"""Drucker abbezahlt: wie weit die Abschreibung eines Druckers ist und was Kunden davon bezahlt haben.

* Abschreibung erreicht = (Stunden vor printlog + erfasste Stunden, alle Drucke) ÷ Abschreibungsstunden
  (``life_hours`` = Ziel, bis wann der Kaufpreis drin sein soll, keine Lebensdauer). Läuft über 100 % weiter.
* Von Kunden bezahlt = Betrag vor printlog (optional) + Abschreibungsanteil bezahlter Kundenposten.
  Ist das mindestens der Kaufpreis, gilt der Drucker als abbezahlt, auch wenn das Stundenziel noch fehlt.
* Überschuss abbezahlter Drucker (was Kunden über den Kaufpreis hinaus an Abschreibung zahlen) geht je nach
  Einstellung ``deprec_share`` an die anderen: ``equal`` gleichmäßig (Standard), ``rest`` nach Restbetrag, ``off`` aus.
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
    st["paid_own"] = (st["paid_before"] or 0.0) + st["paid_log"]
    st["paid_in"] = st["paid_out"] = 0.0
    st["paid_from"] = []
    _set_paid(st)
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


SHARE_MODES = ("equal", "rest", "off")


def share_mode(store: Store) -> str:
    """Einstellung „Überschuss abbezahlter Drucker verteilen“: equal (Standard), rest oder off."""
    v = store.settings().get("deprec_share") or "equal"
    return v if v in SHARE_MODES else "equal"


def _set_paid(st: dict[str, Any]) -> None:
    buy = st["buy"]
    st["paid"] = st["paid_own"] + st["paid_in"]
    st["paid_pct"] = st["paid"] / buy * 100 if buy else None
    st["paid_off"] = bool(buy) and st["paid"] >= buy - 0.005


def share_surplus(sts: list[dict[str, Any]], mode: str) -> None:
    """Verteilt den Überschuss abbezahlter Drucker auf die anderen, bis jeder höchstens seinen Kaufpreis hat.

    ``equal``: gleiche Teile, wer voll ist, gibt den Rest weiter. ``rest``: nach Restbetrag, so werden alle
    gleichzeitig fertig. Ändert ``paid_in``/``paid_out``/``paid_from`` und damit ``paid``."""
    if mode == "off":
        return
    donors = [s for s in sts if s["buy"] and s["paid_own"] > s["buy"] + 0.005]
    pool = sum(s["paid_own"] - s["buy"] for s in donors)
    need = {id(s): s["buy"] - s["paid_own"] for s in sts if s["buy"] and s["paid_own"] < s["buy"] - 0.005}
    if pool < 0.005 or not need:
        return
    left = pool
    open_ = [s for s in sts if id(s) in need]
    while left > 0.005 and open_:
        if mode == "rest":
            tot = sum(need[id(s)] for s in open_)
            give = {id(s): min(need[id(s)], left * need[id(s)] / tot) for s in open_}
        else:
            each = left / len(open_)
            give = {id(s): min(need[id(s)], each) for s in open_}
        for s in open_:
            g = give[id(s)]
            s["paid_in"] += g
            need[id(s)] -= g
            left -= g
        open_ = [s for s in open_ if need[id(s)] > 0.005]
    used = pool - max(left, 0.0)
    for d in donors:  # anteilig nach Überschuss, damit die Summe stimmt
        d["paid_out"] = used * (d["paid_own"] - d["buy"]) / pool
    for s in sts:
        if s["paid_in"] > 0.005:
            s["paid_from"] = [d.get("name") or d["key"] for d in donors]
        _set_paid(s)


def statuses(store: Store) -> dict[str, dict[str, Any]]:
    """Status aller Drucker mit Kaufpreis und Ziel (Reihenfolge der Drucker-Einstellungen), Überschuss verteilt."""
    from .moneyflow import printer_paid
    from .ui import printer_names

    rates = store.printer_rates()
    paid = printer_paid(store)
    out: dict[str, dict[str, Any]] = {}
    for key, name in printer_names(store).items():
        r = rates.get(key) or {}
        if not (r.get("purchase_eur") and r.get("life_hours")):
            continue
        st = printer_status(store, key, r, paid)
        st["name"] = name
        out[key] = st
    share_surplus(list(out.values()), share_mode(store))
    return out


def overview(store: Store) -> list[dict[str, Any]]:
    return list(statuses(store).values())


def month_label(ts: float) -> str:
    from .i18n import t
    from .stats import MONTHS

    d = datetime.fromtimestamp(ts)
    return f"{t(MONTHS[d.month - 1])[:3]} {d.year}"
