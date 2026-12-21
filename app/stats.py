"""Statistikseite (Tag/Woche/Monat) und Monatskalender."""

from __future__ import annotations

import calendar as cal
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from . import beds
from . import buy as _buy
from . import moneyflow as _money
from . import statrange as _rng
from . import stats_flow as _flow
from .costing import parse_materials
from .db import Store
from .defects import DEFECTS, no_charge
from .i18n import N_, is_en, t, tn
from .ui import e, fmt_date, fmt_hours, fmt_num, layout, page_head, printer_names

PERIODS = {
    "day": (N_("Tag"), 30),      # letzte 30 Tage
    "week": (N_("Woche"), 12),   # letzte 12 Wochen
    "month": (N_("Monat"), 12),  # letzte 12 Monate
}
MATERIAL_ORDER = ["PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC"]
# Kosten-Grafik: gute Drucke nach Art, Fehldrucke als eigener (roter) Anteil
COST_SERIES = [("good_energy", N_("Strom")), ("good_filament", N_("Filament")), ("good_printer", N_("Drucker")),
               ("scrap_cost", N_("Fehldrucke"))]
WEEKDAYS = [N_("Mo"), N_("Di"), N_("Mi"), N_("Do"), N_("Fr"), N_("Sa"), N_("So")]
MONTHS = [N_("Januar"), N_("Februar"), N_("März"), N_("April"), N_("Mai"), N_("Juni"), N_("Juli"), N_("August"),
          N_("September"), N_("Oktober"), N_("November"), N_("Dezember")]


def _series_color(i: int) -> str:
    return f"var(--s{i % 8 + 1})"


def range_buckets(gran: str, start: date, end: date) -> tuple[list[str], list[str], datetime, datetime]:
    """Schlüssel (wie Store.bucket_sql), Beschriftungen und Zeitraum [since, until) für start..end (inklusive)."""
    keys: list[str] = []
    labels: list[str] = []
    if gran == "day":
        for i in range((end - start).days + 1):
            d = start + timedelta(days=i)
            keys.append(d.strftime("%Y-%m-%d"))
            labels.append(fmt_date(datetime(d.year, d.month, d.day), "dm"))
    elif gran == "week":
        d = start - timedelta(days=start.weekday())
        while d <= end:
            keys.append(d.strftime("%Y-%m-%d"))  # Woche heißt nach ihrem Montag
            labels.append(fmt_date(datetime(d.year, d.month, d.day), "dm"))
            d += timedelta(weeks=1)
    else:
        y, m = start.year, start.month
        while (y, m) <= (end.year, end.month):
            keys.append(f"{y}-{m:02d}")
            labels.append(f"{m:02d}/{str(y)[2:]}")
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    since = datetime.combine(start, datetime.min.time())
    until = datetime.combine(end + timedelta(days=1), datetime.min.time())
    return keys, labels, since, until


def _buckets(period: str, today: date) -> tuple[list[str], list[str], datetime, datetime]:
    """Wie früher: letzte 30 Tage, 12 Wochen bzw. 12 Monate bis heute (Kundenseite, Tests)."""
    if period == "day":
        return range_buckets("day", today - timedelta(days=PERIODS["day"][1] - 1), today)
    if period == "week":
        monday = today - timedelta(days=today.weekday())
        return range_buckets("week", monday - timedelta(weeks=PERIODS["week"][1] - 1), monday + timedelta(days=6))
    s, e_ = _rng.preset_range("12m", today)
    return range_buckets("month", s, e_)


def _nice_step(v: float) -> float:
    """Runder Achsenschritt, sodass etwa vier Teilstriche den Höchstwert abdecken."""
    import math

    if v <= 0:
        return 0.25
    raw = v / 4
    exp = 10 ** math.floor(math.log10(raw))
    for f in (1, 2, 5, 10):
        if raw <= f * exp:
            return f * exp
    return 10 * exp


def bar_chart(keys: list[str], labels: list[str], series: list[tuple[str, str, str]],
              values: dict[tuple[str, str], float], fmt: Any, height: int = 200) -> str:
    """Gestapeltes Säulendiagramm als SVG mit Tooltip pro Säule."""
    totals = [sum(values.get((k, s[0]), 0) for s in series) for k in keys]
    step_v = _nice_step(max(totals) if totals else 0)
    ticks = max(1, math.ceil((max(totals) if totals else 0) / step_v - 1e-9))
    vmax = step_v * ticks
    left, bottom, top = 50, 22, 8
    width = 640
    plot_w = width - left - 6
    plot_h = height - bottom - top
    n = len(keys)
    slot = plot_w / max(n, 1)
    bar_w = max(3.0, min(28.0, slot * 0.62))
    parts = []
    for i in range(ticks + 1):
        v = step_v * i
        y = top + plot_h - plot_h * i / ticks
        parts.append(f'<line x1="{left}" x2="{width - 6}" y1="{y:.1f}" y2="{y:.1f}" stroke="var(--grid)"/>')
        parts.append(f'<text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{e(fmt(v, True))}</text>')
    step = max(1, round(n / 8))
    for i, k in enumerate(keys):
        x = left + slot * i + (slot - bar_w) / 2
        y = top + plot_h
        tip_lines = [f"<b>{e(labels[i])}</b>"]
        for key, label, color in series:
            v = values.get((k, key), 0)
            if v <= 0:
                continue
            h = plot_h * v / vmax
            seg_h = max(h - 2, 0.8)  # 2px Abstand zwischen Segmenten
            parts.append(f'<rect x="{x:.1f}" y="{y - h + (2 if h > 3 else 0):.1f}" width="{bar_w:.1f}" '
                         f'height="{seg_h:.1f}" rx="2" fill="{color}"/>')
            y -= h
            tip_lines.append(f'<span class="sw" style="background:{color}"></span>{e(label)}: {e(fmt(v, False))}')
        if totals[i] > 0 and len(series) > 1:
            tip_lines.append(f"{e(t('Summe'))}: {e(fmt(totals[i], False))}")
        parts.append(f'<rect x="{left + slot * i:.1f}" y="{top}" width="{slot:.1f}" height="{plot_h}" '
                     f'fill="transparent" data-tip="{e("<br>".join(tip_lines))}"/>')
        if i % step == 0:
            parts.append(f'<text x="{left + slot * i + slot / 2:.1f}" y="{height - 6}" text-anchor="middle">{e(labels[i])}</text>')
    parts.append(f'<line x1="{left}" x2="{width - 6}" y1="{top + plot_h}" y2="{top + plot_h}" stroke="var(--line)"/>')
    legend = ""
    if len(series) > 1:
        legend = '<div class="legend">' + "".join(
            f'<span><span class="sw" style="background:{c}"></span>{e(lbl)}</span>' for _, lbl, c in series
        ) + "</div>"
    return (f'{legend}<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
            f'style="display:block;max-height:{height + 40}px">{"".join(parts)}</svg>')


def _fmt_h(v: float, axis: bool) -> str:
    return fmt_num(v, 0 if (axis and v == int(v)) or v >= 10 else 1, "h")


def _fmt_g(v: float, axis: bool) -> str:
    if v >= 1000 or (axis and v > 0 and v % 1000 == 0):
        return fmt_num(v / 1000, 0 if axis and v % 1000 == 0 else 2, "kg")
    return fmt_num(v, 0, "g")


def _fmt_eur(v: float, axis: bool) -> str:
    return fmt_num(v, 0 if axis and v == int(v) else 2, "€")


DEFECT_CSS = """
.fdcard .rows{display:grid;gap:9px}.fdcard .r{display:grid;grid-template-columns:minmax(120px,200px) minmax(0,1fr) 36px 80px;gap:10px;align-items:center;
 font-size:14px;text-decoration:none;color:var(--fg)}
.fdcard .r .b{height:12px;border-radius:6px;background:color-mix(in srgb,var(--fg) 7%,transparent);overflow:hidden}
.fdcard .r .b i{display:block;height:100%;background:var(--bad);border-radius:6px}.fdcard .r.na .b i{background:var(--muted)}
.fdcard .r .n{text-align:right;color:var(--muted)}.fdcard .r .c{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}
.fdk{display:grid;grid-template-columns:1fr 1fr;gap:10px}.fdk>div{border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.fdk span{display:block;font-size:13px;color:var(--muted)}.fdk b{font-size:22px;font-variant-numeric:tabular-nums}.fdk small{display:block;font-size:12px;color:var(--muted)}
.fdk .bad b{color:var(--bad)}.fdk .ok b{color:var(--ok)}.fdhint{font-size:13px;color:var(--muted);margin:12px 0 0}
@media (max-width:700px){.fdcard .r{grid-template-columns:minmax(0,1fr) 30px 70px}.fdcard .r .b{grid-column:1/-1;grid-row:2}}
"""


def _defect_cards(store: Store, since: float, until: float, cost_all: float) -> str:
    """Zwei Karten: Fehldrucke nach Ursache und was sie gekostet haben (gleicher Zeitraum wie oben)."""
    st = store.defect_stats(since, until)
    if not st["rows"]:
        return (f'<div class="card" style="margin-top:12px"><h3>{t("Fehldrucke")}</h3>'
                f'<p class="muted" style="margin:0">{t("Im Zeitraum keine Fehldrucke. 🎉")}</p></div>')
    merged: dict[str | None, dict[str, float]] = {}
    for r in st["rows"]:
        k = r["defect"] if r["defect"] in DEFECTS else None
        m = merged.setdefault(k, {"n": 0, "cost": 0.0, "charged": 0.0, "n_charged": 0, "n_full": 0})
        for f in m:
            m[f] += r[f] or 0
    order = [k for k in DEFECTS if k in merged] + ([None] if None in merged else [])
    top = max(merged[k]["cost"] for k in order) or 1
    lines = ""
    for k in order:
        m = merged[k]
        lbl = f"{DEFECTS[k][0]} {t(DEFECTS[k][1])}" if k else t("Ursache nicht angegeben")
        lines += (f'<a class="r{"" if k else " na"}" href="./?status=fd:{k or "none"}"><span>{e(lbl)}</span>'
                  f'<span class="b"><i style="width:{m["cost"] / top * 100:.1f}%"></i></span><span class="n">{int(m["n"])}×</span>'
                  f'<span class="c">{fmt_num(m["cost"], 2, "€")}</span></a>')
    n = sum(m["n"] for m in merged.values())
    cost = sum(m["cost"] for m in merged.values())
    chg = sum(m["charged"] for m in merged.values())
    n_chg = int(sum(m["n_charged"] for m in merged.values()))
    n_full = int(sum(m["n_full"] for m in merged.values()))
    share = f' · {fmt_num(cost / cost_all * 100, 1)} % {t("aller Kosten")}' if cost_all else ""
    rp = st["reprints"]
    kp = (f'<div class="bad"><span>{t("Fehldruck-Kosten")}</span><b>{fmt_num(cost, 2, "€")}</b><small>{tn(int(n), "{n} Druck", "{n} Drucke")}{share}</small></div>'
          f'<div class="ok"><span>{t("davon berechnet")}</span><b>{fmt_num(chg, 2, "€")}</b>'
          f'<small>{", ".join(x for x in (t("{n} anteilig", n=n_chg - n_full) if n_chg > n_full else "", t("{n} voll", n=n_full) if n_full else "") if x) or t("nichts berechnet")}</small></div>'
          f'<div><span>{t("Ungedeckt")}</span><b>{fmt_num(max(cost - chg, 0), 2, "€")}</b><small>{t("trägst du selbst")}</small></div>'
          f'<div><span>{t("Nachdrucke")}</span><b>{int(rp["n"] or 0)}</b><small>{t("{v} zusätzlich", v=fmt_num(rp["cost"], 2, "€"))}</small></div>')
    return (f'<style>{DEFECT_CSS}</style><div class="grid2" style="margin-top:12px"><div class="card fdcard"><h3>{t("Fehldrucke nach Ursache")}</h3><div class="rows">{lines}</div>'
            f'<p class="fdhint">{t("„Kundenwunsch geändert“ zählt nicht gegen die Erfolgsquote, es lag ja nicht am Druck.")}</p></div>'
            f'<div class="card"><h3>{t("Was Fehldrucke gekostet haben")}</h3><div class="fdk">{kp}</div></div></div>')


REVENUE_CSS = """
.rvk{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:0 0 12px}
.rvk>div{border:1px solid var(--line);border-radius:10px;padding:10px 12px}.rvk span{display:block;font-size:12px;color:var(--muted)}
.rvk b{display:block;font-size:20px;font-variant-numeric:tabular-nums}.rvk small{font-size:12px;color:var(--muted)}.rvk small.rk{display:block;margin-top:1px;opacity:.85}
.rvk .pos b{color:var(--ok)}.rvk .neg b{color:var(--bad)}
.rvt td.pos{color:var(--ok);font-weight:600}.rvt td.neg{color:var(--bad);font-weight:600}.rvt a{color:var(--fg);font-weight:600;text-decoration:none}
"""


def revenue_data(store: Store, period: str, since: float, until: float,
                 hours: dict[int, float] | None = None) -> dict[str, Any]:
    """Einnahmen und Gewinn der abgerechneten Aufträge im Zeitraum (nach Druckstart).

    Preis = was der Kunde zahlen soll (Endpreis bzw. Kosten + Kundenmarge, Fehldruck anteilig);
    wurde mehr bezahlt, zählt das Gezahlte. Gewinn = Preis − Selbstkosten (Druck, Zubehör, Arbeit).
    Verschenktes zählt mit seinen Kosten extra, Fehldrucke ohne Berechnung bringen nichts ein.
    """
    from . import extras as _extras
    from .pages import amount_due, overpaid, price_base

    tot: dict[str, float] = defaultdict(float)
    per_bucket: dict[tuple[str, str], float] = defaultdict(float)
    per_cust: dict[int, dict[str, Any]] = {}
    for j in store.billing_rows(period, since, until):
        cost = (price_base(j) or 0) + _extras.work_total(j)
        c = per_cust.setdefault(j["customer_id"], {"id": j["customer_id"], "name": j.get("customer_name") or "", "n": 0,
                                                   "revenue": 0.0, "paid": 0.0, "open": 0.0, "profit": 0.0, "gift": 0.0})
        c["n"] += 1
        if j.get("gift"):
            tot["gift"] += cost
            c["gift"] += cost
            continue
        if no_charge(j):
            continue
        due = amount_due(j)
        if due is None:
            continue
        paid = j.get("paid") or 0
        over = overpaid(j)
        price = due + over
        gain = price - cost
        tot["tip"] += over
        tot["tip_n"] += 1 if over else 0
        disc = min(j.get("discount") or 0, amount_due(j, raw=True) or 0) if (j.get("discount") or 0) > 0.004 else 0
        tot["disc"] += disc
        tot["disc_n"] += 1 if disc else 0
        for d in (tot, c):
            d["revenue"] += price
            d["paid"] += paid
            d["open"] += due - paid if paid < due - 0.005 else 0  # Rundungsreste zählen nicht
            d["profit"] += gain
        tot["cost"] += cost
        tot["n"] += 1
        h = (hours or {}).get(j["id"], 0.0)
        tot["hours"] += h
        c["hours"] = c.get("hours", 0.0) + h
        per_bucket[(j["bucket"], "cost")] += min(cost, price)
        per_bucket[(j["bucket"], "profit")] += max(gain, 0)
        if gain < 0:
            per_bucket[(j["bucket"], "loss")] += -gain
    custs = sorted((c for c in per_cust.values() if c["revenue"] or c["gift"]), key=lambda c: -c["revenue"])
    return {"tot": tot, "buckets": per_bucket, "customers": custs}


def tip_note(tip: float) -> str:
    """Zusatz unter dem Gewinn: Trinkgeld (mehr bezahlt als der Preis) steckt schon darin."""
    if tip < 0.005:
        return ""
    return f'<span class="tipn">{t("inkl. {v} Trinkgeld", v=fmt_num(tip, 2, "€"))}</span>'


def discount_note(disc: float) -> str:
    """Zusatz unter dem Gewinn: einmalige Rabatte sind schon abgezogen."""
    if disc < 0.005:
        return ""
    return f'<span class="tipn">{t("nach {v} Rabatt", v=fmt_num(disc, 2, "€"))}</span>'


def _revenue_card(keys: list[str], labels: list[str], rv: dict[str, Any], cost_card: str = "",
                  prev: dict[str, float] | None = None) -> str:
    """Tab „Geld“: Kennzahlen, Umsatz- und Kostendiagramm nebeneinander, darunter die Kunden.

    prev = Summen des Vorjahreszeitraums (Vergleich mit Vorjahr) oder None."""
    tot = rv["tot"]

    def vj(k: str) -> str:
        return _rng.delta_html(tot[k], prev.get(k, 0), lambda v: fmt_num(v, 2, "€")) if prev is not None else ""

    if not tot["n"] and not tot["gift"]:
        return (f'<div class="card"><h3>{t("Einnahmen und Gewinn")}</h3>'
                f'<p class="muted" style="margin:0">{t("Im Zeitraum keine abgerechneten Drucke.")}</p></div>'
                + (f'<div class="grid2" style="margin-top:12px">{cost_card}</div>' if cost_card else ""))
    pct = f' · {fmt_num(tot["profit"] / tot["cost"] * 100, 0, "%")} {t("auf die Selbstkosten")}' if tot["cost"] > 0 else ""
    kp = (f'<div><span>{t("Umsatz")}</span><b>{fmt_num(tot["revenue"], 2, "€")}</b>'
          f'<small>{tn(int(tot["n"]), "{n} Posten", "{n} Posten")}</small>{vj("revenue")}</div>'
          f'<div><span>{t("Bezahlt")}</span><b>{fmt_num(tot["paid"], 2, "€")}</b>'
          f'<small>{t("{v} offen", v=fmt_num(tot["open"], 2, "€"))}</small></div>'
          f'<div><span>{t("Selbstkosten")}</span><b>{fmt_num(tot["cost"], 2, "€")}</b><small>{t("Druck, Zubehör, Arbeit")}</small></div>'
          f'<div class="{"pos" if tot["profit"] >= 0 else "neg"}"><span>{t("Gewinn")}</span><b>{fmt_num(tot["profit"], 2, "€")}</b>'
          f'<small>{pct.lstrip(" ·") or "–"}{tip_note(tot["tip"])}{discount_note(tot["disc"])}</small>{vj("profit")}</div>'
          + (f'<div><span>{t("Gewinn pro Druckstunde")}</span><b>{fmt_num(tot["profit"] / tot["hours"], 2, "€")}</b>'
             f'<small>{t("{h} für Kunden", h=fmt_hours(tot["hours"]))}</small></div>' if tot.get("hours") else "")
          + (f'<div><span>{t("Verschenkt")}</span><b>{fmt_num(tot["gift"], 2, "€")}</b><small>{t("Kosten, nicht im Gewinn")}</small></div>'
             if tot["gift"] else ""))
    series = [("cost", t("Selbstkosten"), "color-mix(in srgb,var(--fg) 28%,transparent)"), ("profit", t("Gewinn"), "var(--ok)"), ("loss", t("Verlust"), "var(--bad)")]
    if not any(v for (_, k), v in rv["buckets"].items() if k == "loss"):
        series = series[:2]
    return (f'<style>{REVENUE_CSS}</style><div class="rvk">{kp}</div>'
            f'<div class="grid2"><div class="card"><h3>{t("Umsatz = Selbstkosten + Gewinn")}</h3>'
            f'{bar_chart(keys, labels, series, rv["buckets"], _fmt_eur)}</div>{cost_card}</div>'
            f'{_flow.rank_card(rv)}'
            f'<p class="muted" style="font-size:13px;margin:8px 0 0">{t("Nach Druckstart. Preis = Endpreis oder Kosten + Kundenmarge; wurde mehr bezahlt, zählt das Gezahlte. Ohne Kunden mit „Keine Abrechnung“ und ohne Fehldrucke, die nicht berechnet werden.")}</p>')


TABS_CSS = """
.sthead{display:flex;gap:12px 18px;align-items:center;flex-wrap:wrap;margin-bottom:14px}
.stper{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
.stabs{display:flex;gap:4px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:4px;
  width:max-content;max-width:100%;overflow-x:auto;scrollbar-width:none}
.stabs::-webkit-scrollbar{display:none}
.stabs button{border:0;background:none;min-height:0;padding:8px 16px;border-radius:9px;color:var(--muted);font-weight:700;white-space:nowrap;flex:0 0 auto}
.stabs button.on{background:var(--accent);color:var(--bg)}
.tpane{display:none}.tpane.on{display:block}
.tpane>:first-child,.tpane>style:first-child+*{margin-top:0!important}
.tpane>.card+.card{margin-top:12px}
@media (max-width:700px){
 .sthead{flex-direction:column;align-items:stretch;gap:10px}
 .stabs{position:sticky;top:0;z-index:5;width:auto;box-shadow:0 6px 14px rgba(0,0,0,.18)}
 .stabs button{padding:8px 10px;font-size:14px;flex:1 1 auto}
}
"""

# Tabs wie in den Einstellungen; Zeitraum-Links behalten den offenen Tab (#hash).
TABS_JS = """
(function(){const per=document.querySelectorAll('.stper a');
function stab(n){if(!document.querySelector('.tpane[data-pane="'+n+'"]'))return false;
  document.querySelectorAll('.stabs button').forEach(b=>{const on=b.dataset.tab===n;b.classList.toggle('on',on);if(on)b.scrollIntoView({block:'nearest',inline:'nearest'})});
  document.querySelectorAll('.tpane').forEach(p=>p.classList.toggle('on',p.dataset.pane===n));
  per.forEach(a=>{a.href=a.href.split('#')[0]+'#'+n});return true}
document.querySelectorAll('.stabs button').forEach(b=>b.onclick=()=>{stab(b.dataset.tab);history.replaceState(null,'','#'+b.dataset.tab)});
function fromHash(){const h=location.hash.slice(1);if(!h||stab(h))return;const el=document.getElementById(h),p=el&&el.closest('.tpane');
  if(p){stab(p.dataset.pane);el.scrollIntoView({block:'start'})}}
fromHash();addEventListener('hashchange',fromHash)})();
"""


def _first_day(store: Store) -> date | None:
    ts = store._conn.execute("SELECT MIN(start_ts) FROM jobs WHERE kind IS NULL AND start_ts > 0").fetchone()[0]
    return date.fromtimestamp(ts) if ts else None


def _totals(rows: list[dict[str, Any]]) -> dict[str, float]:
    tot: dict[str, float] = defaultdict(float)
    for r in rows:
        for k in ("n", "hours", "grams", "kwh", "cost_total", "cost_energy", "cost_filament", "ok", "failed"):
            tot[k] += r[k] or 0
    return tot


def page_stats(store: Store, period: str = "", power: str = "material", query: dict[str, str] | None = None) -> str:
    """Statistik. query = Adressparameter (r, from, to, period, vj, power), siehe statrange."""
    q = dict(query or {})
    q.setdefault("period", period or "")
    q.setdefault("power", power)
    today = date.today()
    rg = _rng.resolve(q, today, _first_day(store) if q.get("r") == "all" else None)
    period = rg.gran
    power = q.get("power") or "material"
    names = printer_names(store)
    keys, labels, since, until = range_buckets(rg.gran, rg.start, rg.end)
    rows = store.buckets(period, since.timestamp(), until.timestamp())
    mrows = store.material_buckets(period, since.timestamp(), until.timestamp())

    order = list(names) + sorted({r["printer"] for r in rows} - set(names))
    printer_series = [(p, names.get(p, p), _series_color(i)) for i, p in enumerate(order)]
    used_printers = {r["printer"] for r in rows}
    printer_series = [s for s in printer_series if s[0] in used_printers] or printer_series[:1]

    hours = {(r["bucket"], r["printer"]): r["hours"] or 0 for r in rows}
    costs: dict[tuple[str, str], float] = defaultdict(float)
    for r in rows:
        for key, _ in COST_SERIES:
            costs[(r["bucket"], key)] += r[key] or 0
    cost_series = [(k, t(lbl), "var(--bad)" if k == "scrap_cost" else _series_color(i)) for i, (k, lbl) in enumerate(COST_SERIES)]

    types_seen = {r["mtype"] for r in mrows}
    mat_order = [t for t in MATERIAL_ORDER if t in types_seen] + sorted(types_seen - set(MATERIAL_ORDER))
    if len(mat_order) > 7:  # mehr als 7 Typen: Rest unter "Andere"
        keep = set(mat_order[:6])
        mat_order = mat_order[:6] + ["Andere"]
    else:
        keep = set(mat_order)
    grams: dict[tuple[str, str], float] = defaultdict(float)
    for r in mrows:
        mt = r["mtype"] if r["mtype"] in keep else "Andere"
        grams[(r["bucket"], mt)] += r["grams"] or 0
    mat_series = ([(mt, t(mt) if mt == "Andere" else mt, _series_color(i)) for i, mt in enumerate(mat_order)]
                  or [("PLA", "PLA", "var(--s1)")])

    # Kennzahlen für den Zeitraum
    tot: dict[str, float] = defaultdict(float)
    per_printer: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        for k in ("n", "hours", "grams", "kwh", "cost_total", "cost_energy", "cost_filament", "ok", "failed"):
            tot[k] += r[k] or 0
            per_printer[r["printer"]][k] += r[k] or 0
    def _rate(d: dict[str, float]) -> float | None:
        return d["ok"] / (d["ok"] + d["failed"]) * 100 if d["ok"] + d["failed"] else None

    rate = f'{_rate(tot):.0f} %' if _rate(tot) is not None else "–"
    kpis = [
        (t("Druckstunden"), fmt_hours(tot["hours"]), "hours", fmt_hours),
        (t("Drucke"), str(int(tot["n"])), "n", lambda v: str(int(v))),
        (t("Erfolgsquote"), rate, "", None),
        (t("Filament"), fmt_num(tot["grams"] / 1000, 2, "kg"), "grams", lambda v: fmt_num(v / 1000, 2, "kg")),
        (t("Energie"), fmt_num(tot["kwh"], 1, "kWh"), "kwh", lambda v: fmt_num(v, 1, "kWh")),
        (t("Gesamtkosten"), fmt_num(tot["cost_total"], 2, "€"), "cost_total", lambda v: fmt_num(v, 2, "€")),
    ]
    prev_since = prev_until = None
    vj: dict[str, str] = {}
    if rg.compare:
        prev_since, prev_until = rg.prev_year(today)
        pt = _totals(store.buckets(rg.gran, prev_since.timestamp(), prev_until.timestamp()))
        for _l, _v, k, f in kpis:
            if k:
                vj[k] = _rng.delta_html(tot[k], pt[k], f)
        pr_ = _rate(pt)
        vj["rate"] = f'<small class="vj">{e(t("Vorjahr {v}", v=f"{pr_:.0f} %" if pr_ is not None else "–"))}</small>'
    kpi_html = "".join(f'<div class="kpi"><span class="muted">{e(lbl)}</span><b>{e(v)}</b>{vj.get(k or "rate", "")}</div>'
                       for lbl, v, k, _f in kpis[:-1])
    kpi_html += (f'<div class="kpi"><span class="muted">{e(kpis[-1][0])}</span><b>{e(kpis[-1][1])}</b>'
                 f'<small class="rk calc">{t("Rohkosten {v}", v=fmt_num(tot["cost_energy"] + tot["cost_filament"], 2, "€"))}</small>'
                 f'{vj.get("cost_total", "")}</div>')

    printer_rows = "".join(
        f'<tr><td><span class="sw" style="background:{c}"></span>{e(lbl)}</td>'
        f'<td class="n" data-l="{e(t("Drucke"))}">{int(per_printer[p]["n"])}</td><td class="n" data-l="{e(t("Stunden"))}">{fmt_hours(per_printer[p]["hours"])}</td>'
        f'<td class="n" data-l="{e(t("Erfolg"))}">{(per_printer[p]["ok"] / (per_printer[p]["ok"] + per_printer[p]["failed"]) * 100) if per_printer[p]["ok"] + per_printer[p]["failed"] else 0:.0f} %</td>'
        f'<td class="n" data-l="{e(t("Filament"))}">{fmt_num(per_printer[p]["grams"] / 1000, 2, "kg")}</td>'
        f'<td class="n" data-l="{e(t("Energie"))}">{fmt_num(per_printer[p]["kwh"], 2, "kWh")}</td>'
        f'<td class="n" data-l="{e(t("Kosten"))}">{fmt_num(per_printer[p]["cost_total"], 2, "€")}'
        f'<small class="rk calc">{t("roh {v}", v=fmt_num(per_printer[p]["cost_energy"] + per_printer[p]["cost_filament"], 2, "€"))}</small></td></tr>'
        for p, lbl, c in printer_series if p in per_printer
    ) or f'<tr><td colspan="7" class="muted">{t("Im Zeitraum noch keine Drucke.")}</td></tr>'

    hours_card = f'<div class="card"><h3>{t("Druckstunden pro Drucker")}</h3>{bar_chart(keys, labels, printer_series, hours, _fmt_h)}</div>'
    cost_card = f'<div class="card"><h3>{t("Kosten")}</h3>{bar_chart(keys, labels, cost_series, costs, _fmt_eur)}</div>'
    mat_card = f'<div class="card"><h3>{t("Verdrucktes Filament nach Material")}</h3>{bar_chart(keys, labels, mat_series, grams, _fmt_g)}</div>'
    printers_card = f"""<div class="card"><h3>{t("Drucker im Zeitraum")}</h3><div class="wrap" style="border:0">
<table class="stack"><thead><tr><th>{t("Drucker")}</th><th class="n">{t("Drucke")}</th><th class="n">{t("Stunden")}</th><th class="n">{t("Erfolg")}</th>
<th class="n">{t("Filament")}</th><th class="n">{t("Energie")}</th><th class="n">{t("Kosten")}</th></tr></thead><tbody>{printer_rows}</tbody></table></div></div>"""
    heat = f'<h2>{t("Druckstunden pro Tag, letzte 12 Monate")}</h2><div class="card">{heatmap(store)}</div>'
    power_card = _power_card(store, names, rg, power)
    defects = _defect_cards(store, since.timestamp(), until.timestamp(), tot["cost_total"])
    fl = _money.flow(store, since.timestamp(), until.timestamp())
    rv = revenue_data(store, period, since.timestamp(), until.timestamp(), fl["hours"])
    prev_rv = (revenue_data(store, period, prev_since.timestamp(), prev_until.timestamp())["tot"]
               if prev_since and prev_until else None)
    revenue = _revenue_card(keys, labels, rv, cost_card, prev_rv)
    kpis_div = f'<div class="kpis">{kpi_html}</div>'

    panes = [
        ("ov", t("Übersicht"), f'{kpis_div}{_flow.stairs_card(fl, rv)}{_flow.groups_card(fl, rv)}'
                               f'<div class="grid2">{hours_card}{mat_card}</div>{heat}'),
        ("pr", "Printers" if is_en() else "Drucker",  # „Drucker“ heißt sonst „Printer“
         f'{_flow.printers_card(store)}{printers_card}{power_card}'),
        ("fd", t("Fehldrucke"), defects),
        ("geld", t("Geld"), revenue + _buy.stats_card(store, since.timestamp(), until.timestamp())),
    ]
    tabs = "".join(f'<button type="button" role="tab" data-tab="{k}" class="{"on" if i == 0 else ""}">{e(lbl)}</button>'
                   for i, (k, lbl, _) in enumerate(panes))
    panes_html = "".join(f'<section class="tpane{" on" if i == 0 else ""}" data-pane="{k}">{h}</section>'
                         for i, (k, _, h) in enumerate(panes))
    body = f"""<style>{TABS_CSS}{_rng.RANGE_CSS}{_flow.FLOW_CSS}</style>{page_head(t("Statistik"))}<div class="sthead"><div class="stabs" role="tablist">{tabs}</div>
{_rng.header(rg, today)}</div>
{panes_html}"""
    return layout(t("Statistik"), "stats", f'<div class="calc">{body}</div>', TABS_JS + _rng.RANGE_JS + _flow.FLOW_JS)


def power_data(store: Store, by: str = "material") -> list[dict[str, Any]]:
    """Ø Leistung je Drucker und Hauptmaterial (by="material") bzw. Druckplatte (by="plate").

    Nur Drucke mit echtem Zählerstand (Start und Ende), mindestens 10 Minuten, keine Fehldrucke/Abbrüche:
    Aufheizen ohne Druck würde den Schnitt verzerren. Material = Typ mit den meisten Gramm.
    Die Zeile mit leerem Schlüssel ("") ist der Schnitt über alle Drucke des Druckers.
    """
    rows = store._conn.execute(
        "SELECT printer, materials, kwh, bed_type, bed_temp, (end_ts - start_ts) / 3600.0 h FROM jobs "
        f"WHERE state = 'done' AND {Store.REAL_SQL} AND start_kwh IS NOT NULL AND end_kwh IS NOT NULL AND kwh > 0 "
        f"AND end_ts > start_ts + 600 AND NOT {Store.SCRAP_SQL}"
    ).fetchall()
    out: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        if by == "plate":
            col = r["bed_type"] or "?"
        else:
            by_type: dict[str, float] = defaultdict(float)
            for m in parse_materials(r["materials"]):
                by_type[m.get("type") or "?"] += m.get("grams") or 0
            col = max(by_type, key=lambda k: by_type[k]) if by_type else "?"
        for key in ((r["printer"], col), (r["printer"], "")):
            d = out[key]
            d["n"] += 1
            d["h"] += r["h"]
            d["kwh"] += r["kwh"]
            if r["bed_temp"]:
                d["temp_sum"] += r["bed_temp"]
                d["temp_n"] += 1
    return [{"printer": p, "col": c, **v} for (p, c), v in out.items()]


def _power_card(store: Store, names: dict[str, str], rg: Any, by: str) -> str:
    by = "plate" if by == "plate" else "material"
    data = power_data(store, by)
    if not data:
        return ""
    cell = {(d["printer"], d["col"]): d for d in data}
    printers = [p for p in names if (p, "") in cell] + sorted({d["printer"] for d in data} - set(names))
    seen = {d["col"] for d in data if d["col"]}
    if by == "plate":
        cols = [k for k in beds.LABELS if k in seen] + sorted(seen - set(beds.LABELS) - {"?"}) + (["?"] if "?" in seen else [])
        head_lbl = {c: beds.label(None if c == "?" else c) for c in cols}
    else:
        cols = [m for m in MATERIAL_ORDER if m in seen] + sorted(seen - set(MATERIAL_ORDER))
        head_lbl = {c: c for c in cols}

    def td(p: str, c: str) -> str:
        d = cell.get((p, c))
        lbl = e(head_lbl.get(c) or t("Alle"))
        if not d or d["h"] <= 0:
            return f'<td class="n muted" data-l="{lbl}">–</td>'
        w = d["kwh"] / d["h"] * 1000
        sub = tn(int(d["n"]), "{n} Druck · {h}", "{n} Drucke · {h}", h=fmt_hours(d["h"]))
        if by == "plate" and d.get("temp_n"):
            sub += f' · {d["temp_sum"] / d["temp_n"]:.0f} °C'
        weak = " muted" if d["h"] < 3 else ""
        return (f'<td class="n{weak}" data-l="{lbl}"><b>{w:.0f} W</b>'
                f'<small class="muted" style="display:block">{e(sub)}</small></td>')

    head = "".join(f'<th class="n">{e(head_lbl[c])}</th>' for c in cols)
    body = "".join(
        f'<tr><td>{e(names.get(p, p))}</td>{td(p, "")}{"".join(td(p, c) for c in cols)}</tr>' for p in printers)
    seg = "".join(f'<a href="stats?{e(rg.query(power=k if k == "plate" else ""))}#power" class="{"on" if k == by else ""}">{t(lbl)}</a>'
                  for k, lbl in (("material", N_("Material")), ("plate", N_("Druckplatte"))))
    note = (t("Platte und Betttemperatur speichert printlog ab dem Blueprint-Update; ältere Drucke stehen unter „ohne Angabe“.")
            if by == "plate" else t("Material = Hauptmaterial nach Gramm."))
    return f"""<div class="card" id="power"><div style="display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap">
<h3 style="margin:0">{t("Ø Leistung nach Drucker und Druckplatte") if by == "plate" else t("Ø Leistung nach Drucker und Material")}</h3><span class="seg">{seg}</span></div>
<p class="muted" style="margin:8px 0">{t("Alle bisher gemessenen Drucke (Steckdose Start bis Ende, inkl. Aufheizen), ohne Fehldrucke und Drucke unter 10 Minuten.")} {note} {t("Grau: weniger als 3 Stunden Daten.")}</p>
<div class="wrap" style="border:0"><table class="stack"><thead><tr><th>{t("Drucker")}</th><th class="n">{t("Alle")}</th>{head}</tr></thead>
<tbody>{body}</tbody></table></div></div>"""

def heatmap(store: Store) -> str:
    today = date.today()
    start = today - timedelta(days=364)
    start -= timedelta(days=start.weekday())  # mit Montag beginnen
    since = datetime.combine(start, datetime.min.time()).timestamp()
    until = datetime.combine(today + timedelta(days=1), datetime.min.time()).timestamp()
    per_day: dict[str, float] = defaultdict(float)
    count: dict[str, int] = defaultdict(int)
    for r in store.buckets("day", since, until):
        per_day[r["bucket"]] += r["hours"] or 0
        count[r["bucket"]] += r["n"]
    vmax = max(per_day.values(), default=0)
    cells = []
    d = start
    while d <= today:
        k = d.strftime("%Y-%m-%d")
        h = per_day.get(k, 0)
        if h > 0:
            level = 0.25 + 0.75 * min(h / vmax, 1) if vmax else 0.25
            style = f'background:color-mix(in srgb, var(--s1) {level * 100:.0f}%, var(--grid))'
        else:
            style = ""
        tip = (f'{fmt_date(datetime(d.year, d.month, d.day), "date")}: {fmt_hours(h) if h else t("kein Druck")}'
               + (" · " + tn(count[k], "{n} Druck", "{n} Drucke") if count.get(k) else ""))
        link = f'<a href="./?day={k}" title=""><i style="{style}" data-tip="{e(tip)}"></i></a>' if h else f'<i data-tip="{e(tip)}"></i>'
        cells.append(link)
        d += timedelta(days=1)
    return (f'<div class="heat">{"".join(cells)}</div>'
            f'<div class="legend" style="margin-top:6px"><span>{t("weniger")}</span>'
            + "".join(f'<i style="display:inline-block;width:12px;height:12px;border-radius:3px;'
                      f'background:color-mix(in srgb, var(--s1) {p}%, var(--grid))"></i>' for p in (0, 25, 50, 75, 100))
            + f'<span>{t("mehr")}</span></div>')


# ---- Kalender -------------------------------------------------------------------

def view_switch(view: str) -> str:
    """Oben im Kalender: zurück zu den Ansichten der Druckliste und Umschalter „Monat | Drucker“."""
    from .pages import I_GRID, I_MONTH, I_TABLE

    back = ('<style>.calv a{display:inline-flex;align-items:center;gap:6px}@media (max-width:640px){.calv .t{display:none}}</style>'
            f'<span class="seg vseg calv"><a href="./?view=table" title="{e(t("Tabelle"))}">{I_TABLE}<span class="t">{e(t("Tabelle"))}</span></a>'
            f'<a href="./?view=gallery" title="{e(t("Galerie"))}">{I_GRID}<span class="t">{e(t("Galerie"))}</span></a>'
            f'<a href="calendar" class="on" title="{e(t("Kalender"))}">{I_MONTH}<span class="t">{e(t("Kalender"))}</span></a></span>')
    return back + (f'<span class="seg"><a href="calendar" class="{"on" if view != "printers" else ""}">{e(t("Monat"))}</a>'
                   f'<a href="calendar?view=printers" class="{"on" if view == "printers" else ""}">{e(t("Drucker"))}</a></span>')


def page_calendar(store: Store, month: str | None, view: str | None = None, rng: str | None = None,
                  day: str | None = None, live: dict[str, Any] | None = None) -> str:
    if view == "printers":
        from . import printplan

        try:
            d = date.fromisoformat(day) if day else None
        except ValueError:
            d = None
        html, script = printplan.view(store, rng or "day", d, live, switch=view_switch(view))
        return layout(t("Kalender"), "calendar", html, script)
    today = date.today()
    try:
        first = datetime.strptime(month, "%Y-%m").date() if month else today.replace(day=1)
    except ValueError:
        first = today.replace(day=1)
    days_in = cal.monthrange(first.year, first.month)[1]
    grid_start = first - timedelta(days=first.weekday())
    last = first.replace(day=days_in)
    grid_end = last + timedelta(days=6 - last.weekday())

    since = datetime.combine(grid_start, datetime.min.time()).timestamp()
    until = datetime.combine(grid_end + timedelta(days=1), datetime.min.time()).timestamp()
    jobs = store.list_jobs(limit=5000, since=since, until=until, real="1")
    photos = store.first_photos([j["id"] for j in jobs])
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for j in jobs:
        if j["start_ts"]:
            by_day[datetime.fromtimestamp(j["start_ts"]).strftime("%Y-%m-%d")].append(j)

    cells = [f'<div class="h">{t(d)}</div>' for d in WEEKDAYS]
    d = grid_start
    while d <= grid_end:
        k = d.strftime("%Y-%m-%d")
        js = by_day.get(k, [])
        cls = "d" + (" out" if d.month != first.month else "") + (" today" if d == today else "")
        info = ""
        if js:
            hours = sum((j["end_ts"] - j["start_ts"]) / 3600 for j in js if j["end_ts"] and j["start_ts"] and j["end_ts"] > j["start_ts"])
            cost = sum(j.get("cost_total") or 0 for j in js)
            thumbs = "".join(
                f'<img src="images/{e(photos.get(j["id"]) or j["image"])}" alt="" loading="lazy">'
                for j in js[:6] if photos.get(j["id"]) or j.get("image")
            )
            info = (f'<span class="cc">{len(js)}</span><div class="cl">{tn(len(js), "{n} Druck", "{n} Drucke")}</div>'
                    f'<div class="muted cl">{fmt_hours(hours)} · <span class="calc">{fmt_num(cost, 2, "€")}</span></div>'
                    f'<div class="thumbs">{thumbs}</div>')
            tip = "<br>".join(e(j["task_name"] or "–") for j in js[:10])
            cells.append(f'<a class="{cls}" href="./?day={k}" data-tip="{e(tip)}"><b>{d.day}</b>{info}</a>')
        else:
            cells.append(f'<div class="{cls}"><b>{d.day}</b></div>')
        d += timedelta(days=1)

    prev_m = (first - timedelta(days=1)).strftime("%Y-%m")
    next_m = (last + timedelta(days=1)).strftime("%Y-%m")
    month_jobs = [j for j in jobs if j["start_ts"] and datetime.fromtimestamp(j["start_ts"]).month == first.month]
    total = sum(j.get("cost_total") or 0 for j in month_jobs)
    body = f"""<div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:12px">{view_switch("month")}
<a href="calendar?month={prev_m}">←</a><h2 style="margin:0">{t(MONTHS[first.month - 1])} {first.year}</h2>
<a href="calendar?month={next_m}">→</a><a href="calendar" class="muted">{t("heute")}</a>
<span class="muted">{tn(len(month_jobs), "{n} Druck", "{n} Drucke")} · <span class="calc">{fmt_num(total, 2, "€")}</span></span></div>
<div class="cal">{"".join(cells)}</div>
<p class="muted">{t("Ein Klick auf einen Tag zeigt dessen Drucke in der Tabelle.")}</p>"""
    return layout(t("Kalender"), "calendar", body)


__all__ = ["page_stats", "page_calendar", "parse_materials"]
