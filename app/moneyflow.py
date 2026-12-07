"""Wo das Geld bleibt: Kosten nach Art (Rohkosten, Drucker, Zubehör/Arbeit) und nach Zweck.

Grundlage sind die Posten, die auch abgerechnet werden: Einzeldrucke, Projekte (mit ihren Drucken) und
Anteile aufgeteilter Drucke. Jeder Posten gehört zu genau einer Gruppe:

* ``kunden``  Kunde mit Abrechnung
* ``eigen``   Kunde mit Häkchen „Keine Abrechnung“ (Eigenbedarf, z. B. MakerWorld)
* ``gift``    verschenkt
* ``none``    ohne Kunde (noch nicht zugeordnet, Vorrat)

Gerechnet wird intern immer voll (mit Druckerkosten). Die Anzeige entscheidet, was sie hervorhebt.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .db import Store
from .defects import no_charge

GROUPS = ("kunden", "eigen", "gift", "none")


def _hours_sql() -> str:
    """Druckstunden eines Postens: beim Projekt die Summe seiner Drucke."""
    return ("CASE WHEN jobs.kind = 'project' THEN (SELECT COALESCE(SUM(k.end_ts - k.start_ts), 0) FROM jobs k "
            "WHERE k.project_id = jobs.id AND k.kind IS NULL AND k.end_ts > k.start_ts) "
            "WHEN jobs.end_ts > jobs.start_ts THEN jobs.end_ts - jobs.start_ts ELSE 0 END / 3600.0")


def item_rows(store: Store, since: float | None = None, until: float | None = None) -> list[dict[str, Any]]:
    """Alle Posten (auch ohne Kunde und mit „Keine Abrechnung“), optional nach Druckstart im Zeitraum."""
    q = (f"SELECT jobs.*, {_hours_sql()} AS hours, COALESCE(customers.no_billing, 0) AS customer_nobill, "
         f"customers.margin_pct AS customer_margin, {Store.CUSTOMER_WORK_SQL} AS customer_work, "
         f"{Store.SCRAP_SQL} AS is_scrap, {Store.PAID_SQL} AS paid, {Store.INORDER_SQL} AS in_order FROM jobs "
         "LEFT JOIN customers ON customers.id = jobs.customer_id "
         f"WHERE jobs.project_id IS NULL AND {Store.UNSPLIT_SQL} AND (jobs.kind IS NULL OR jobs.kind IN ('project', 'share'))")
    args: list[Any] = []
    if since is not None:
        q += " AND jobs.start_ts >= ? AND jobs.start_ts < ?"
        args += [since, until]
    return [dict(r) for r in store._conn.execute(q, args).fetchall()]


def _printer_map(store: Store) -> tuple[dict[int, dict[str, tuple[float, float]]], dict[str, dict[str, Any]]]:
    """Druckerkosten und Stunden je Projekt und Drucker: {projekt_id: {drucker: (kosten, stunden)}}."""
    out: dict[int, dict[str, tuple[float, float]]] = defaultdict(dict)
    for r in store._conn.execute(
            "SELECT project_id, printer, SUM(COALESCE(cost_printer, 0)) p, "
            "SUM(CASE WHEN end_ts > start_ts THEN end_ts - start_ts ELSE 0 END) / 3600.0 h "
            "FROM jobs WHERE project_id IS NOT NULL AND kind IS NULL GROUP BY 1, 2").fetchall():
        out[r["project_id"]][r["printer"] or ""] = (r["p"] or 0.0, r["h"] or 0.0)
    return out, store.printer_rates()


def _split_printer(p: float, hours: float, rate: dict[str, Any] | None) -> tuple[float, float]:
    """(Abschreibung, Wartung) aus den Druckerkosten: Wartung = Stunden × Wartungssatz, der Rest ist Abschreibung."""
    maint = min(p, hours * ((rate or {}).get("maint_per_1000h") or 0) / 1000)
    return p - maint, maint


def parts(store: Store, items: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Kostenanteile je Posten: energy, filament, dep, maint, extra (Zubehör), work, hours und dep je Drucker."""
    proj_map, rates = _printer_map(store)
    src_ids = {j["share_part"] or j["share_of"] for j in items if j.get("kind") == "share" and (j.get("share_part") or j.get("share_of"))}
    srcs: dict[int, dict[str, Any]] = {}
    if src_ids:
        marks = ", ".join("?" for _ in src_ids)
        for r in store._conn.execute(f"SELECT jobs.*, {_hours_sql()} AS hours FROM jobs WHERE jobs.id IN ({marks})", list(src_ids)):
            srcs[r["id"]] = dict(r)

    def own(j: dict[str, Any]) -> dict[str, Any]:
        p = j.get("cost_printer") or 0.0
        by_printer: dict[str, float] = {}
        maint_sum = 0.0
        if j.get("kind") == "project":
            for printer, (pp, hh) in proj_map.get(j["id"], {}).items():
                d, m = _split_printer(pp, hh, rates.get(printer))
                by_printer[printer] = by_printer.get(printer, 0) + d
                maint_sum += m
        else:
            d, maint_sum = _split_printer(p, j.get("hours") or 0, rates.get(j.get("printer") or ""))
            by_printer[j.get("printer") or ""] = d
        e, f = j.get("cost") or 0.0, j.get("cost_filament") or 0.0
        return {"energy": e, "filament": f, "dep": p - maint_sum, "maint": maint_sum,
                "extra": max((j.get("cost_total") or 0.0) - e - f - p, 0.0), "hours": j.get("hours") or 0.0, "by_printer": by_printer}

    out: dict[int, dict[str, Any]] = {}
    for j in items:
        if j.get("kind") == "share":
            src = srcs.get(j.get("share_part") or j.get("share_of") or 0)
            if not src:
                out[j["id"]] = {"energy": 0.0, "filament": 0.0, "dep": 0.0, "maint": 0.0, "extra": j.get("cost_total") or 0.0,
                                "hours": 0.0, "by_printer": {}}
            else:
                base = src.get("bill_base") if src.get("kind") == "project" and src.get("bill_base") is not None else src.get("cost_total")
                r = (j.get("cost_total") or 0) / base if base else 0.0
                s = own(src)
                out[j["id"]] = {k: (v * r if isinstance(v, float) else {pk: pv * r for pk, pv in v.items()}) for k, v in s.items()}
        else:
            out[j["id"]] = own(j)
        w = j.get("bill_work") if j.get("kind") in ("project", "share") and j.get("bill_work") is not None else j.get("cost_work")
        out[j["id"]]["work"] = w or 0.0
    return out


def group(j: dict[str, Any]) -> str:
    if not j.get("customer_id"):
        return "none"
    if j.get("customer_nobill"):
        return "eigen"
    if j.get("gift"):
        return "gift"
    return "kunden"


def billed(j: dict[str, Any]) -> bool:
    """Posten, der in Einnahmen und Gewinn zählt (wie in der Statistik „Geld“)."""
    from .pages import amount_due

    return group(j) == "kunden" and not no_charge(j) and not j.get("in_order") and amount_due(j) is not None


KEYS = ("energy", "filament", "dep", "maint", "extra", "work", "hours")


def flow(store: Store, since: float, until: float) -> dict[str, Any]:
    """Summen je Gruppe im Zeitraum, dazu für Kunden die abgerechneten Posten (wie „Geld“) und Stunden je Posten."""
    items = item_rows(store, since, until)
    pp = parts(store, items)
    groups: dict[str, dict[str, float]] = {g: defaultdict(float) for g in GROUPS}
    billed_sum: dict[str, float] = defaultdict(float)
    for j in items:
        g = groups[group(j)]
        x = pp[j["id"]]
        g["n"] += 1
        for k in KEYS:
            g[k] += x[k]
        if billed(j):
            for k in KEYS:
                billed_sum[k] += x[k]
            billed_sum["n"] += 1
    return {"groups": groups, "billed": billed_sum, "hours": {j["id"]: pp[j["id"]]["hours"] for j in items}}


def printer_paid(store: Store) -> dict[str, float]:
    """Abschreibung, die Kunden über bezahlte Posten schon eingespielt haben, je Drucker (gesamte Laufzeit).

    Teilzahlungen zählen anteilig (bezahlt ÷ Preis, höchstens ganz)."""
    from .pages import amount_due

    items = [j for j in item_rows(store) if billed(j)]
    pp = parts(store, items)
    out: dict[str, float] = defaultdict(float)
    for j in items:
        due = amount_due(j) or 0
        frac = min((j.get("paid") or 0) / due, 1.0) if due > 0.005 else 0.0
        if frac <= 0:
            continue
        for printer, d in pp[j["id"]]["by_printer"].items():
            out[printer] += d * frac
    return out
