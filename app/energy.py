"""Strompreis: eigener Preis in den Einstellungen (Tab „Strom“) statt aus Home Assistant.

* Einstellung ``energy_price`` (€/kWh). Leer = wie bisher: Preis aus der HA-Automation
  bzw. der Entität ``PRICE_ENTITY``.
* Der Preis wird pro Druck beim Druckende gespeichert (``jobs.price``). Eine Änderung gilt
  deshalb nur für neue Drucke. Rückwirkend nur, wenn man es beim Speichern ausdrücklich will:
  ab einem Datum oder für Drucke, die noch gar keinen Preis haben.
* Der Verbrauch (kWh) kommt weiter von der Steckdose über Home Assistant.
"""

from __future__ import annotations

import datetime as _dt
import os
from typing import Any

from .costing import compute
from .db import Store
from .i18n import t, tn
from .ui import e, fmt_input, fmt_num, parse_num

KEY = "energy_price"


def own_price(store: Store) -> float | None:
    """Eigener Strompreis aus den Einstellungen, None = Home Assistant."""
    v = store.settings().get(KEY)
    try:
        p = float(v) if v not in (None, "") else None
    except ValueError:
        return None
    return p if p is not None and p >= 0 else None


def effective(store: Store, ha_price: float | None) -> float | None:
    """Preis für einen Druck, der gerade endet: eigener Preis vor dem Wert aus HA."""
    own = own_price(store)
    return own if own is not None else ha_price


def _reprice(store: Store, where: str, args: tuple, price: float) -> int:
    rows = store._conn.execute(  # noqa: SLF001 – kleine Abfrage, eigene Methode lohnt nicht
        f"SELECT * FROM jobs WHERE state = 'done' AND kwh IS NOT NULL AND {where}", args).fetchall()
    for r in rows:
        job = dict(r)
        job["price"], job["cost"] = price, round(job["kwh"] * price, 4)
        store.update(job["id"], price=price, cost=job["cost"], **compute(job, store))
    return len(rows)


def missing_count(store: Store) -> int:
    """Fertige Drucke mit Verbrauch, aber ohne Strompreis (Strom fehlt in den Kosten)."""
    return store._conn.execute(  # noqa: SLF001
        "SELECT COUNT(*) FROM jobs WHERE state = 'done' AND kwh IS NOT NULL AND price IS NULL").fetchone()[0]


def apply_missing(store: Store, price: float) -> int:
    return _reprice(store, "price IS NULL", (), price)


def apply_since(store: Store, price: float, since: _dt.date) -> int:
    ts = _dt.datetime.combine(since, _dt.time()).timestamp()
    return _reprice(store, "start_ts >= ?", (ts,), price)


def save(store: Store, form: Any) -> int:
    """Formularfelder des Tabs „Strom“ speichern. Gibt die Zahl rückwirkend geänderter Drucke zurück."""
    if "energy_price" not in form:
        return 0
    p = parse_num(form.get("energy_price"))
    store.set_setting(KEY, None if p is None else f"{p:g}")
    if p is None:
        return 0
    n = 0
    since = str(form.get("energy_since") or "").strip()
    if since:
        try:
            n += apply_since(store, p, _dt.date.fromisoformat(since))
        except ValueError:
            pass
    if form.get("energy_fill"):
        n += apply_missing(store, p)
    if n:
        store.refresh_projects()
    return n


def last_prices(store: Store, limit: int = 5) -> list[tuple[float, int, float, float]]:
    """Zuletzt verwendete Preise: (Preis, Anzahl Drucke, erster, letzter Druckstart)."""
    rows = store._conn.execute(  # noqa: SLF001
        "SELECT price, COUNT(*) n, MIN(start_ts) a, MAX(start_ts) b FROM jobs "
        "WHERE state = 'done' AND price IS NOT NULL GROUP BY price ORDER BY b DESC LIMIT ?", (limit,)).fetchall()
    return [(r["price"], r["n"], r["a"], r["b"]) for r in rows]


def settings_pane(store: Store) -> str:
    """Tab „Strom“ in den Einstellungen (Teil des großen Formulars)."""
    own = own_price(store)
    entity = e(os.environ.get("PRICE_ENTITY", "input_number.strompreis"))
    src = (t("Gerade gilt dein eigener Preis. Home Assistant liefert nur noch den Verbrauch (kWh).") if own is not None
           else t("Feld leer: Der Preis kommt wie bisher aus Home Assistant ({entity}).", entity=entity))
    miss = missing_count(store)
    fill = (f'<label class="chk"><input type="checkbox" name="energy_fill" value="1"> '
            f'{tn(miss, "Den {n} Druck ohne Strompreis damit nachrechnen", "Die {n} Drucke ohne Strompreis damit nachrechnen")}</label>'
            if miss else "")
    hist = last_prices(store)
    hist_html = ""
    if hist:
        def d(ts: float) -> str:
            return _dt.datetime.fromtimestamp(ts).strftime("%d.%m.%Y") if ts else "–"
        rows = "".join(f'<tr><td class="n" data-l="{e(t("Preis"))}">{fmt_num(p, 2 if round(p, 2) == p else 4, "€/kWh")}</td>'
                       f'<td class="n" data-l="{e(t("Drucke"))}">{n}</td><td data-l="{e(t("Zeitraum"))}">{d(a)} – {d(b)}</td></tr>'
                       for p, n, a, b in hist)
        hist_html = (f'<h2>{t("Bisher verwendete Preise")}</h2><div class="wrap" style="max-width:560px"><table class="stack">'
                     f'<thead><tr><th class="n">{t("Preis")}</th><th class="n">{t("Drucke")}</th><th>{t("Zeitraum")}</th></tr></thead>'
                     f'<tbody>{rows}</tbody></table></div>')
    return f"""<h2 style="margin-top:0">{t("Strompreis")}</h2>
<p class="muted">{t("Strom pro Druck = Verbrauch der Steckdose (kWh, aus Home Assistant) × Strompreis. Der Preis wird beim Druckende im Druck gespeichert: Eine Änderung gilt nur für neue Drucke, alte behalten ihren Preis.")}</p>
<div class="fbox"><div class="frow"><label class="flbl" for="s_eprice">⚡ {t("Strompreis")}</label><span class="fctl">
<span class="ig"><input class="num" id="s_eprice" name="energy_price" value="{e(fmt_input(own))}" inputmode="decimal" placeholder="0,30"><i>€/kWh</i></span></span>
<small class="fhint muted">{src}</small></div>
<div class="frow"><label class="flbl" for="s_esince">{t("Rückwirkend ab")}</label><span class="fctl"><input id="s_esince" name="energy_since" type="date"></span>
<small class="fhint muted">{t("Optional: Drucke ab diesem Tag bekommen beim Speichern den neuen Preis (z. B. nach einem Tarifwechsel). Leer = nur neue Drucke.")}</small></div>
{f'<div class="frow"><span class="flbl"></span><span class="fctl">{fill}</span></div>' if fill else ""}
</div>
{hist_html}"""
