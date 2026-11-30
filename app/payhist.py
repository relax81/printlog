"""Zahlungshistorie: alle Zahlungen (Ansicht „Zahlungen“ in der Druckliste) und pro Kunde (Kundenseite).

Eine Buchung „Zahlung für alle“ steht als eine Zeile mit ihren Posten darunter. Neue Buchungen tragen dafür
eine gemeinsame Kennung (payments.batch); ältere werden über Kunde, Notiz und fast gleiche Zeit zusammengefasst.
Zu jeder Zahlung gibt es den Bon zum Zahlungstag (nur Zahlungen bis dahin), zu einer Sammelzahlung eine Quittung.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .db import Store, code_label
from .i18n import t, tn
from .stats import MONTHS
from .ui import e, fmt_date, fmt_num

I_PAY = ('<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
         'stroke-linejoin="round" aria-hidden="true"><rect x="3" y="6" width="18" height="12" rx="2"/><path d="M3 10h18M7 15h3"/></svg>')

GAP_S = 3  # ältere Sammelzahlungen ohne Kennung: Zahlungen innerhalb weniger Sekunden gehören zusammen


def group(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Zahlungen (neueste zuerst) zu Buchungen zusammenfassen."""
    out: list[dict[str, Any]] = []
    by_batch: dict[str, dict[str, Any]] = {}
    for p in rows:
        if p.get("batch"):
            g = by_batch.get(p["batch"])
            if g:
                g["items"].append(p)
                continue
        last = out[-1] if out else None
        if (not p.get("batch") and last and not last["batch"] and last["customer_id"] == p.get("customer_id")
                and (last["note"] or "") == (p.get("note") or "") and abs(last["items"][-1]["ts"] - p["ts"]) <= GAP_S
                and p["job_id"] not in {x["job_id"] for x in last["items"]}):
            last["items"].append(p)
            continue
        g = {"batch": p.get("batch"), "customer_id": p.get("customer_id"), "customer_name": p.get("customer_name"),
             "note": p.get("note"), "items": [p]}
        out.append(g)
        if p.get("batch"):
            by_batch[p["batch"]] = g
    for g in out:
        g["items"].sort(key=lambda x: (x["ts"], x["id"]))
        g["ts"] = max(x["ts"] for x in g["items"])
        g["total"] = round(sum(x["amount"] for x in g["items"]), 2)
    out.sort(key=lambda g: -g["ts"])
    return out


def _bon_link(p: dict[str, Any]) -> str:
    return (f'<a class="btn pb" href="export/{p["job_id"]}/bon-kunde.png?asof={int(p["ts"])}" target="_blank" rel="noopener" '
            f'title="{e(t("Bon mit dem Stand vom {d}", d=fmt_date(p["ts"], "date")))}">🧾 {t("Bon")}</a>')


def _receipt_link(g: dict[str, Any]) -> str:
    ids = ",".join(str(p["id"]) for p in g["items"])
    return (f'<a class="btn pb" href="export/quittung.png?ids={ids}" target="_blank" rel="noopener" '
            f'title="{e(t("Quittung über alle Posten dieser Zahlung"))}">🧾 {t("Quittung")}</a>')


def _item(p: dict[str, Any]) -> str:
    ref = code_label(p.get("code")) or t("Nr. {id}", id=p["job_id"])
    disc = (f' · <span class="ok">{t("−{v} Rabatt", v=fmt_num(p["discount"], 2, "€"))}</span>'
            if (p.get("discount") or 0) > 0.004 else "")
    return (f'<a href="job?id={p["job_id"]}#ab"><b>{e(p.get("task_name") or t("Druck"))}</b></a>'
            f'<span class="muted"><span class="pid">{e(ref)}</span>{disc}</span>')


def _row(g: dict[str, Any], show_customer: bool) -> str:
    many = len(g["items"]) > 1
    when = f'<span class="pd"><b>{fmt_date(g["ts"], "date_s")}</b><span class="muted">{datetime.fromtimestamp(g["ts"]).strftime("%H:%M")}</span></span>'
    cust = ""
    if show_customer:
        cust = (f'<a class="pc" href="customer?id={g["customer_id"]}">{e(g["customer_name"] or "?")}</a>'
                if g["customer_id"] else f'<span class="pc muted">{t("ohne Kunde")}</span>')
    note = f'<span class="pn muted">{e(g["note"] or "")}</span>'
    amt = f'<b class="pa calc">{fmt_num(g["total"], 2, "€")}</b>'
    if not many:
        p = g["items"][0]
        return (f'<div class="ph1{" nc" if not show_customer else ""}">{when}{cust}<span class="pw">{_item(p)}</span>{note}{amt}'
                f'<span class="pact">{_bon_link(p)}</span></div>')
    subs = "".join(f'<div class="psub"><span class="pw">{_item(p)}</span><b class="calc">{fmt_num(p["amount"], 2, "€")}</b>'
                   f'<span class="pact">{_bon_link(p)}</span></div>' for p in g["items"])
    what = (f'<span class="pw"><b>{t("Zahlung für {n} Posten", n=len(g["items"]))}</b>'
            f'<span class="muted">▸ {t("Posten zeigen")}</span></span>')
    return (f'<details class="pg"><summary class="ph1{" nc" if not show_customer else ""}">{when}{cust}{what}{note}{amt}'
            f'<span class="pact">{_receipt_link(g)}</span></summary>{subs}</details>')


def _listing(groups: list[dict[str, Any]], show_customer: bool, every: list[dict[str, Any]] | None = None) -> str:
    out = []
    month = None
    for g in groups:
        d = datetime.fromtimestamp(g["ts"])
        key = (d.year, d.month)
        if key != month:
            month = key
            s = sum(x["total"] for x in (every or groups) if (datetime.fromtimestamp(x["ts"]).year, datetime.fromtimestamp(x["ts"]).month) == key)
            out.append(f'<div class="pm"><b>{t(MONTHS[d.month - 1])} {d.year}</b>'
                       f'<span class="calc">{fmt_num(s, 2, "€")}</span></div>')
        out.append(_row(g, show_customer))
    return "".join(out)


def _period(month: str | None) -> tuple[float | None, float | None]:
    if not month:
        return None, None
    try:
        start = datetime.strptime(month, "%Y-%m")
    except ValueError:
        return None, None
    end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start.timestamp(), end.timestamp()


def view(store: Store, f: dict[str, str | None]) -> str:
    """Ansicht „Zahlungen“ der Druckliste. Filter: Suche, Kunde, Monat (Monat der Zahlung)."""
    cust = f.get("customer") or ""
    since, until = _period(f.get("month"))
    rows = store.payment_history(int(cust) if cust.isdigit() else None, since, until, f.get("q"))
    groups = group(rows)
    if not groups:
        return f'<div class="oempty">{t("Keine Zahlungen gefunden.")}</div>'
    total = sum(g["total"] for g in groups)
    n_cust = len({g["customer_id"] for g in groups})
    multi = sum(1 for g in groups if len(g["items"]) > 1)
    kpis = (f'<div class="kpis okpis"><div class="kpi"><span>{t("Eingenommen")}</span><b class="calc">{fmt_num(total, 2, "€")}</b>'
            f'<small>{t("im Zeitraum") if since else t("insgesamt")}</small></div>'
            f'<div class="kpi"><span>{t("Zahlungen")}</span><b>{len(groups)}</b>'
            f'<small>{tn(multi, "davon {n} für mehrere Posten", "davon {n} für mehrere Posten") if multi else t("je ein Posten")}</small></div>'
            f'<div class="kpi"><span>{t("Kunden")}</span><b>{n_cust}</b><small>{t("haben gezahlt")}</small></div>'
            f'<div class="kpi"><span>{t("Ø pro Zahlung")}</span><b class="calc">{fmt_num(total / len(groups), 2, "€")}</b><small>&nbsp;</small></div></div>')
    hint = t("Monat und Kunde filtern nach der Zahlung. „Bon“ zeigt den Stand vom Zahlungstag, „Quittung“ alle Posten einer Zahlung für mehrere Posten.")
    return f'{kpis}<div class="phl">{_listing(groups, not cust.isdigit())}</div><p class="ohint">{hint}</p>'


def customer_section(store: Store, customer_id: int, limit: int = 12) -> str:
    """Abschnitt „Zahlungen“ auf der Kundenseite (neueste zuerst, Link zur ganzen Liste)."""
    groups = group(store.payment_history(customer_id))
    if not groups:
        return ""
    more = (f'<a href="./?view=pay&amp;customer={customer_id}">{t("Alle {n} Zahlungen →", n=len(groups))}</a>'
            if len(groups) > limit else f'<a href="./?view=pay&amp;customer={customer_id}">{t("In der Druckliste öffnen →")}</a>')
    return (f'<div class="card pcard" id="zahlungen" style="margin-top:12px"><div class="phd"><h3>{t("Zahlungen")}</h3>{more}</div>'
            f'<div class="phl">{_listing(groups[:limit], False, groups)}</div></div>')


CSS = """
.phl{background:var(--card);border:1px solid var(--line);border-radius:16px;overflow:hidden}
.pcard .phl{border:0;border-radius:0;background:none}
.pcard .phd{display:flex;align-items:baseline;justify-content:space-between;gap:10px;flex-wrap:wrap}
.pcard .phd a{font-size:14px}
.pm{display:flex;justify-content:space-between;gap:10px;padding:9px 16px;font-size:13px;color:var(--muted);
 background:color-mix(in srgb,var(--bg) 45%,var(--card));border-bottom:1px solid var(--line)}
.pm b{color:var(--fg)}.pm span{font-weight:700;color:var(--fg);font-variant-numeric:tabular-nums}
.ph1{display:grid;grid-template-columns:92px 160px minmax(0,1fr) minmax(0,.8fr) 100px 128px;gap:12px;align-items:center;
 padding:10px 16px;border-bottom:1px solid var(--line)}
.ph1.nc{grid-template-columns:92px minmax(0,1fr) minmax(0,.8fr) 100px 128px}
.pg>summary{list-style:none;cursor:pointer}.pg>summary::-webkit-details-marker{display:none}
.pg[open]>summary .pw .muted{visibility:hidden}
.pd{display:grid;line-height:1.25;font-size:14px}.pd .muted{font-size:12px}
.pc{font-weight:700;color:var(--fg);text-decoration:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pw{display:grid;min-width:0;line-height:1.3}.pw a{color:var(--fg);text-decoration:none}.pw b{overflow-wrap:anywhere}
.pw .muted{font-size:13px}.pw .ok{color:var(--ok)}
.pn{font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pa{text-align:right;font-size:16px;font-variant-numeric:tabular-nums}
.pact{display:flex;justify-content:flex-end}.pact .btn.pb{min-height:32px;padding:0 10px;font-size:13px;white-space:nowrap}
.psub{display:grid;grid-template-columns:minmax(0,1fr) 100px 128px;gap:12px;align-items:center;padding:8px 16px 8px 292px;
 border-bottom:1px solid var(--line);background:color-mix(in srgb,var(--bg) 25%,var(--card))}
.pg:has(>summary.nc) .psub{padding-left:120px}
.psub b.calc{text-align:right;font-variant-numeric:tabular-nums}
.phl>:last-child,.phl>.pg:last-child>:last-child{border-bottom:0}
@media(max-width:900px){
 .ph1,.ph1.nc{grid-template-columns:72px minmax(0,1fr) auto;row-gap:4px}
 .ph1 .pc{grid-column:2}.ph1 .pw{grid-column:2}.ph1 .pn{grid-column:2;white-space:normal}
 .ph1 .pd{grid-row:1/span 3;align-self:start}.ph1 .pa{grid-column:3;grid-row:1}.ph1 .pact{grid-column:3;grid-row:2/span 2;align-self:start}
 .psub,.pg:has(>summary.nc) .psub{grid-template-columns:minmax(0,1fr) auto;padding-left:100px}.psub .pact{grid-column:1/-1;justify-content:flex-start}
}
"""
