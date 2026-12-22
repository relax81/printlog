"""Kundenseite: Kennzahlen, Umsatz pro Monat, „Auf einen Blick“, letzte Aufträge, Filament und öfter gedruckte Modelle."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from . import bulkpay as _bulkpay
from . import ship as _ship
from . import payhist as _payhist
from . import extras as _extras
from . import ideas as _ideas
from . import orders as _orders
from . import timeline as _tl
from .costing import parse_materials
from .db import Store, code_label
from .defects import no_charge
from .i18n import N_, t, tn
from .pages import ACT_CSS, ACT_JS, BDG_CSS, amount_due, customer_badges, overpaid, price_base
from .stats import REVENUE_CSS, _buckets, _fmt_eur, bar_chart, discount_note, tip_note
from .ui import e, fmt_date, fmt_hours, fmt_input, fmt_num, layout

PERIODS = {"": N_("Gesamt"), "jahr": N_("Dieses Jahr"), "12m": N_("Letzte 12 Monate")}
TL_N = 24  # Einträge im Verlauf (Drucke + Zahlungen)
MODELS_N = 5
MATS_N = 6

CSS = """
.kh{display:flex;gap:12px 16px;align-items:center;flex-wrap:wrap;margin:6px 0 14px}.kh h1{margin:0;font-size:28px}.kh .sp{flex:1}
.kh .tag{padding:4px 12px;border-radius:999px;border:1px solid var(--line);font-size:13px;font-weight:600}.kh small{color:var(--muted);display:block}
.kh .btns{display:flex;gap:8px;flex-wrap:wrap}.kh .bpay{font-weight:700;color:var(--warn);border-color:color-mix(in srgb,var(--warn) 45%,transparent)}
.lt .n.pos{color:var(--ok)}.lt .lnk{border:0;background:none;color:var(--muted);cursor:pointer;padding:2px 6px;min-height:0}.back{color:var(--accent);text-decoration:none}
.cg{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);gap:12px;margin-top:12px}@media(max-width:900px){.cg{grid-template-columns:1fr}}
.cg .card h3{margin:0 0 10px}.cg .card h3+.muted{margin-top:-4px}
.mrow{display:grid;grid-template-columns:minmax(90px,150px) 1fr 64px;gap:10px;align-items:center;font-size:14px;margin:6px 0}
.mrow>span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mrow .b{height:12px;border-radius:6px;background:color-mix(in srgb,var(--fg) 7%,transparent);overflow:hidden}.mrow .b i{display:block;height:100%;border-radius:6px;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 18%,transparent)}
.mrow .n{text-align:right;color:var(--muted);font-variant-numeric:tabular-nums}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;vertical-align:middle;border:1px solid color-mix(in srgb,var(--fg) 25%,transparent)}
.facts{display:grid;grid-template-columns:1fr 1fr;gap:10px}.facts>div{border:1px solid var(--line);border-radius:10px;padding:8px 12px}
.facts span{display:block;font-size:12px;color:var(--muted)}.facts b{font-size:17px}.facts small{display:block;font-size:12px;color:var(--muted)}
table.lt{width:100%;border-collapse:collapse;font-size:14px}.lt td{padding:8px 6px;border-bottom:1px solid var(--line);text-align:left;vertical-align:middle}
.lt tr:last-child td{border-bottom:0}.lt .n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.lt .d{white-space:nowrap;color:var(--muted)}
.lt a{color:var(--fg);text-decoration:none;font-weight:600}.lt a:hover{color:var(--accent)}.lt small{display:block;color:var(--muted);font-size:12px}
.cb{font-size:12px;padding:2px 8px;border-radius:999px;font-weight:600;white-space:nowrap}
.cb.ok{color:var(--ok);background:color-mix(in srgb,var(--ok) 12%,transparent)}.cb.warn{color:var(--warn);background:color-mix(in srgb,var(--warn) 12%,transparent)}
.cb.run{color:var(--run);background:color-mix(in srgb,var(--run) 12%,transparent)}.cb.gift{color:#b07cf0;background:color-mix(in srgb,#b07cf0 12%,transparent)}
.cb.none{color:var(--muted);background:color-mix(in srgb,var(--fg) 6%,transparent)}
.lt th{font-size:12px;font-weight:600;color:var(--muted);text-align:left;padding:0 6px 6px;border-bottom:1px solid var(--line)}.lt th.n{text-align:right}
.lt td.gp b{font-weight:600}.lt td.gp.pos b{color:var(--ok)}.lt td.gp.neg b{color:var(--bad)}.lt td.gp small{white-space:nowrap}
.lt .mb{display:none}
.rvk .gk{cursor:pointer}.rvk .gk:hover,.rvk .gk:focus-visible{border-color:var(--accent)}.rvk .gk u{color:var(--accent);text-decoration:none;white-space:nowrap}
.gdlg .gh{display:flex;justify-content:space-between;align-items:baseline;gap:10px}.gdlg h3{margin:0}.gdlg .gx{border:0;background:none;color:var(--muted);font-size:18px;cursor:pointer;min-height:0;padding:2px 6px}
.gdlg .gl{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:center;margin-top:4px}.gdlg .gl a{color:var(--accent);text-decoration:none;font-weight:600}
.more{display:inline-block;margin-top:8px;color:var(--accent);text-decoration:none;font-size:14px}
@media(max-width:700px){.kh .btns{width:100%}.kh .btns .btn{flex:1;text-align:center}.kh .seg{width:100%;display:flex}.kh .seg a{flex:1;text-align:center}
 .facts{gap:8px}.lt td{padding:8px 4px}.lt th{padding:0 4px 6px}.lt .gp small{font-size:11px}
 .lt .st,.lt .d,.lp th:first-child{display:none}.lt .mb{display:block;margin-top:4px}.lt small .mb{display:inline;margin:0}}
"""


def _period(key: str) -> tuple[float, float]:
    now = datetime.now()
    if key == "jahr":
        return datetime(now.year, 1, 1).timestamp(), datetime(now.year + 1, 1, 1).timestamp()
    if key == "12m":
        _k, _l, since, until = _buckets("month", date.today())
        return since.timestamp(), until.timestamp()
    return 0.0, 4102444800.0  # bis 2100


def _raw_share(store: Store, j: dict[str, Any], cache: dict[int, float | None]) -> float | None:
    """Anteil Filament + Strom an den Kosten (0–1). Anteile tragen nur Gesamtkosten: dann vom Druck/Projekt, aus dem sie stammen."""
    src = j
    if j.get("kind") == "share" and j.get("cost") is None and j.get("cost_filament") is None:
        sid = j.get("share_part") or j.get("share_of")
        if not sid:
            return None
        if sid not in cache:
            k = store.get(int(sid))
            cache[sid] = _raw_share(store, k, cache) if k and k.get("kind") != "share" else None
        return cache[sid]
    total = src.get("cost_total")
    if not total:
        return None
    return min(((src.get("cost") or 0) + (src.get("cost_filament") or 0)) / total, 1.0)


def _cost_parts(store: Store, j: dict[str, Any], cache: dict[int, dict[str, Any] | None]) -> dict[str, float] | None:
    """Kosten eines Drucks/Projekts/Anteils nach Art (Strom, Filament, Drucker, Zubehör) plus kWh und Gramm,
    auf seine Kostenbasis (price_base) umgerechnet. Anteile tragen nur Gesamtkosten: Verhältnis vom Druck/Projekt, aus dem sie stammen."""
    src: dict[str, Any] | None = j
    if j.get("kind") == "share" and j.get("cost") is None and j.get("cost_filament") is None:
        sid = j.get("share_part") or j.get("share_of")
        if not sid:
            return None
        if sid not in cache:
            k = store.get(int(sid))
            cache[sid] = k if k and k.get("kind") != "share" else None
        src = cache[sid]
    if not src or not src.get("cost_total"):
        return None
    f = (price_base(j) or 0) / src["cost_total"]
    power, fil, prn = (src.get("cost") or 0) * f, (src.get("cost_filament") or 0) * f, (src.get("cost_printer") or 0) * f
    g = src.get("filament_g") if src.get("filament_g") is not None else src.get("weight_g")
    return {"power": power, "filament": fil, "printer": prn,
            "extras": max(0.0, (price_base(j) or 0) - power - fil - prn),
            "kwh": (src.get("kwh") or 0) * f, "grams": (g or 0) * f}


def summarize(store: Store, cid: int, period: str = "") -> dict[str, Any]:
    """Alle Zahlen für die Kundenseite im Zeitraum (nach Druckstart)."""
    since, until = _period(period)
    rows = store.billing_rows("month", since, until, cid, nobill=True)
    prints = store.customer_prints(cid, since, until)
    tot: dict[str, float] = defaultdict(float)
    orders: list[dict[str, Any]] = []
    pay_days: list[float] = []
    oldest_open: float | None = None
    raw_cache: dict[int, float | None] = {}
    part_cache: dict[int, dict[str, Any] | None] = {}
    for j in rows:
        cost = (price_base(j) or 0) + _extras.work_total(j)
        qty = j.get("quantity") or 1
        tot["n"] += 1
        tot["pieces"] += qty
        # Rohkosten (nur Filament + Strom) im gleichen Verhältnis wie die berechneten Druckkosten
        raw = (price_base(j) or 0) * (_raw_share(store, j, raw_cache) or 0)
        o = {"job": j, "price": None, "state": "none", "cost": cost}
        orders.append(o)
        if j.get("customer_nobill"):
            tot["own_cost"] += cost
            tot["raw"] += raw
            o["state"] = "own"
            continue
        if j.get("state") == "done" and not no_charge(j):
            tot["qty"] += qty
            tot["delivered"] += min(j.get("delivered") or 0, qty)
        if j.get("gift"):
            tot["gift"] += cost
            tot["gift_n"] += 1
            tot["gift_raw"] += raw
            tot["gift_work"] += _extras.work_total(j)
            parts = _cost_parts(store, j, part_cache)
            if parts:
                for k, v in parts.items():
                    tot["gift_" + k] += v
            else:  # ohne Aufteilung: alles als Zubehör/Sonstiges, damit die Summe stimmt
                tot["gift_extras"] += price_base(j) or 0
            o["state"] = "gift"
            continue
        if no_charge(j):
            o["state"] = "nocharge"
            continue
        due = amount_due(j)
        if due is None:
            continue
        paid = j.get("paid") or 0
        over = overpaid(j)
        price = due + over
        tot["tip"] += over
        tot["tip_n"] += 1 if over else 0
        disc = min(j.get("discount") or 0, amount_due(j, raw=True) or 0) if (j.get("discount") or 0) > 0.004 else 0
        tot["disc"] += disc
        tot["disc_n"] += 1 if disc else 0
        tot["revenue"] += price
        tot["paid"] += paid
        tot["open"] += due - paid if paid < due - 0.005 else 0
        tot["cost"] += cost
        tot["raw"] += raw
        tot["profit"] += price - cost
        tot["billed"] += 1
        o.update(price=price, over=over, open=max(due - paid, 0), paid=paid, profit=price - cost, disc=disc)
        if paid >= due - 0.005:
            o["state"] = "paid"
            ref = j.get("end_ts") or j.get("start_ts")
            if j.get("last_pay_ts") and ref:
                pay_days.append(max(0.0, (j["last_pay_ts"] - ref) / 86400))
        else:
            o["state"] = "part" if paid > 0 else "open"
            ts = j.get("end_ts") or j.get("start_ts")
            if ts and (oldest_open is None or ts < oldest_open):
                oldest_open = ts

    # Drucke: Stunden, Filament, Fehldrucke, Modelle
    mats: dict[tuple[str, str | None], float] = defaultdict(float)
    models: dict[str, dict[str, Any]] = {}
    for p in prints:
        if p.get("start_ts") and p.get("end_ts") and p["end_ts"] > p["start_ts"]:
            tot["hours"] += (p["end_ts"] - p["start_ts"]) / 3600
        g = p["filament_g"] if p.get("filament_g") is not None else p.get("weight_g")
        tot["grams"] += g or 0
        tot["prints"] += 1
        if p.get("is_scrap"):
            tot["scrap"] += 1
            if p.get("defect") == "customer":
                tot["scrap_customer"] += 1
        for m in parse_materials(p.get("materials")):
            mats[(m.get("name") or m.get("type") or "?", m.get("color"))] += m.get("grams") or 0
        key = f'm{p["model_id"]}' if p.get("model_id") else (p.get("task_name") or "").strip().lower()
        if not key:
            continue
        md = models.setdefault(key, {"name": p.get("model_name") or p.get("task_name") or "–", "n": 0, "cost": 0.0, "last": 0.0,
                                     "model_id": p.get("model_id")})
        md["n"] += 1
        md["cost"] += p.get("cost_total") or 0
        md["last"] = max(md["last"], p.get("start_ts") or 0)
    top_models = sorted((m for m in models.values() if m["n"] >= 2), key=lambda m: (-m["n"], -m["last"]))[:MODELS_N]
    top_mats = sorted(mats.items(), key=lambda kv: -kv[1])
    first = min((j["start_ts"] for j in rows if j.get("start_ts")), default=None)
    last = max((j["start_ts"] for j in rows if j.get("start_ts")), default=None)
    return {"tot": tot, "orders": orders, "pay_days": sum(pay_days) / len(pay_days) if pay_days else None,
            "oldest_open": oldest_open, "mats": top_mats, "models": top_models, "first": first, "last": last}


def _chart(store: Store, cid: int) -> str:
    """Umsatz pro Monat (letzte 12 Monate): Selbstkosten + Gewinn, wie in der Statistik."""
    keys, labels, since, until = _buckets("month", date.today())
    vals: dict[tuple[str, str], float] = defaultdict(float)
    for j in store.billing_rows("month", since.timestamp(), until.timestamp(), cid):
        if j.get("gift") or no_charge(j):
            continue
        due = amount_due(j)
        if due is None:
            continue
        price = due + overpaid(j)
        cost = (price_base(j) or 0) + _extras.work_total(j)
        vals[(j["bucket"], "cost")] += min(cost, price)
        vals[(j["bucket"], "profit")] += max(price - cost, 0)
        if price < cost:
            vals[(j["bucket"], "loss")] += cost - price
    series = [("cost", t("Selbstkosten"), "color-mix(in srgb,var(--fg) 28%,transparent)"), ("profit", t("Gewinn"), "var(--ok)"),
              ("loss", t("Verlust"), "var(--bad)")]
    if not any(v for (_, k), v in vals.items() if k == "loss"):
        series = series[:2]
    if not any(vals.values()):
        return f'<p class="muted" style="margin:0">{t("In den letzten 12 Monaten nichts berechnet.")}</p>'
    return bar_chart(keys, labels, series, vals, _fmt_eur, 180)


def _open_badge(o: dict[str, Any], nobill: bool) -> str:
    """Noch offen (Geld oder Stück): dieselben antippbaren Zahlung/Übergabe-Pillen wie in der Druckliste."""
    j = o["job"]
    undelivered = j.get("state") == "done" and (j.get("delivered") or 0) < (j.get("quantity") or 1)
    if not nobill and o["state"] == "paid" and undelivered and not j.get("split"):
        # Bezahlt (ggf. mit Trinkgeld) bleibt stehen, dazu nur die Übergabe-Pille
        from .pages import _acts, _ho_menu, ho_icon
        label, tone, title, items = _ho_menu(j)
        return (f'<span class="tlpills">{_badge(o)}<button type="button" class="bdg st-{tone} act"{_acts(title, items)}>'
                f'{ho_icon(j)} {label}</button></span>')
    if not nobill and (o["state"] in ("open", "part") or (undelivered and o["state"] not in ("own", "nocharge", "none"))):
        pills = customer_badges(j)
        if pills:
            return f'<span class="tlpills">{pills}</span>'
    return _badge(o)


def _badge(o: dict[str, Any]) -> str:
    st = o["state"]
    if st == "paid":
        txt = t("bezahlt") + (f' +{fmt_num(o["over"], 2)}' if o.get("over") else "")
        return f'<span class="cb ok">{e(txt)}</span>'
    if st == "part":
        return f'<span class="cb run">{e(t("{v} offen", v=fmt_num(o["open"], 2, "€")))}</span>'
    if st == "open":
        return f'<span class="cb warn">{t("offen")}</span>'
    if st == "gift":
        return f'<span class="cb gift">{t("🎁 verschenkt")}</span>'
    if st == "nocharge":
        return f'<span class="cb none">{t("nicht berechnet")}</span>'
    if st == "own":
        return f'<span class="cb none">{t("Eigenbedarf")}</span>'
    return f'<span class="cb none">{t("Preis fehlt noch")}</span>'


def _extra_notes(o: dict[str, Any]) -> list[str]:
    """Kleine Zusätze zum Gewinn eines Drucks: Selbstkosten, Trinkgeld, Rabatt."""
    out = [t("Kosten {v}", v=fmt_num(o["cost"], 2, "€"))] if o["cost"] >= 0.005 else []
    if o.get("over"):
        out.append(t("inkl. {v} Trinkgeld", v=fmt_num(o["over"], 2, "€")))
    if o.get("disc"):
        out.append(t("nach {v} Rabatt", v=fmt_num(o["disc"], 2, "€")))
    return out


def _history(store: Store, cid: int, d: dict[str, Any], period: str, nobill: bool) -> str:
    """Verlauf: Drucke des Zeitraums (nach Druckstart) und Zahlungen des Zeitraums (nach Zahlungstag), neueste oben."""
    since, until = _period(period)
    pay_rows = [] if nobill else _payhist.group([
        p for p in store.payment_history(cid) if (not since or p["ts"] >= since) and (not until or p["ts"] < until)])
    by_job: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for p in ([] if nobill else store.payment_history(cid)):
        by_job[p["job_id"]].append(p)
    jobs: dict[int, dict[str, Any]] = {}
    events: list[dict[str, Any]] = []
    for o in d["orders"]:
        j = o["job"]
        jobs[j["id"]] = o
        if not j.get("start_ts"):
            continue
        pays = sorted(by_job.get(j["id"], []), key=lambda p: p["ts"])
        link = ""
        if o["state"] == "paid" and pays:
            link = t("bezahlt am {d}", d=fmt_date(pays[-1]["ts"], "dm"))
            if len(pays) > 1:
                link += " " + t("({n} Zahlungen)", n=len(pays))
        elif o["state"] == "part" and pays:
            link = (t("{v} bezahlt am {d}", v=fmt_num(o["paid"], 2, "€"), d=fmt_date(pays[-1]["ts"], "dm")) if len(pays) == 1
                    else t("{v} bezahlt, zuletzt am {d}", v=fmt_num(o["paid"], 2, "€"), d=fmt_date(pays[-1]["ts"], "dm")))
        elif o["state"] == "open":
            link = t("noch nicht bezahlt")
        dlv, qty = j.get("delivered") or 0, j.get("quantity") or 1
        if not nobill and dlv and j.get("handed_ts"):
            ho = (t("versendet am {d}", d=fmt_date(j["handed_ts"], "dm")) if dlv >= qty and _ship.parse(j)
                  else t("übergeben am {d}", d=fmt_date(j["handed_ts"], "dm")) if dlv >= qty
                  else t("{d}/{n} übergeben, zuletzt am {dt}", d=dlv, n=qty, dt=fmt_date(j["handed_ts"], "dm")))
            link = f"{link} · {ho}" if link else ho
        events.append({"kind": "print", "ts": j["start_ts"], "title": j.get("task_name") or t("Druck"),
                       "href": f'job?id={j["share_of"] if j.get("kind") == "share" and j.get("share_of") else j["id"]}',
                       "ref": code_label(j.get("code")), "price": o["price"], "profit": o.get("profit"),
                       "badge": _open_badge(o, nobill), "link": link, "extra": _extra_notes(o)})
    for g in pay_rows:
        items = g["items"]
        if len(items) > 1:
            label, action = t("Zahlung für {n} Posten", n=len(items)), _payhist._receipt_link(g)
        else:
            o = jobs.get(items[0]["job_id"])
            part = o is not None and o.get("price") is not None and items[0]["amount"] < o["price"] - 0.005
            label, action = (t("Teilzahlung") if part else t("Zahlung")), _payhist._bon_link(items[0])
        events.append({"kind": "pay", "ts": g["ts"], "label": label, "amount": g["total"], "note": g.get("note"),
                       "action": action,
                       "items": [{"title": p.get("task_name") or t("Druck"), "href": f'job?id={p["job_id"]}#ab',
                                  "ref": code_label(p.get("code")) or t("Nr. {id}", id=p["job_id"]),
                                  "printed_ts": (jobs[p["job_id"]]["job"].get("start_ts") if p["job_id"] in jobs else p.get("job_start"))}
                                 for p in items]})
    events.sort(key=lambda ev: (-ev["ts"], ev["kind"] != "pay"))
    if not events:
        return (f'<div class="card tl"><h3>{t("Verlauf")}</h3>'
                f'<p class="muted" style="margin:0">{t("Im Zeitraum keine Drucke.")}</p></div>')
    n_pr = sum(1 for ev in events if ev["kind"] == "print")
    links = [f'<a href="./?customer={cid}">{t("Alle {n} Drucke →", n=n_pr) if n_pr else t("Drucke →")}</a>']
    if pay_rows:
        links.append(f'<a href="./?view=pay&amp;customer={cid}">{t("Zahlungen in der Druckliste →")}</a>')
    return _tl.render(events[:TL_N], t("Verlauf"), profit=not nobill, pays=not nobill, more=" ".join(links), all_events=events)


def page_customer(store: Store, cid: int, period: str | None = None) -> str | None:
    c = store.customer(cid)
    if not c:
        return None
    period = period if period in PERIODS else ""
    d = summarize(store, cid, period)
    tot = d["tot"]
    nobill = bool(c.get("no_billing"))

    sub = [x for x in (c.get("contact"), c.get("note")) if x]
    if d["first"]:
        sub.append(t("erster Druck {d}", d=fmt_date(d["first"], "date_s")))
    if d["last"]:
        sub.append(t("letzter Druck {d}", d=fmt_date(d["last"], "date_s")))
    tags = ""
    if c.get("margin_pct"):
        tags += f'<span class="tag calc">{t("+{p} % Marge", p=fmt_input(c["margin_pct"]))}</span>'
    if nobill:
        tags += f'<span class="tag" title="{e(t("Keine Abrechnung: zählt in der Statistik als Eigenbedarf"))}">🏠 {t("Eigenbedarf")}</span>'
    seg = "".join(f'<a href="customer?id={cid}{"&period=" + k if k else ""}" class="{"on" if k == period else ""}">{t(v)}</a>'
                  for k, v in PERIODS.items())
    n_open = 0 if nobill else len(_bulkpay.open_items(store, cid))
    credits = [] if nobill else store.credits(cid)
    balance = round(sum(x["amount"] for x in credits), 2)
    pay_btn = _bulkpay.open_button(cid, "btn bpay") if (n_open and not (tot["open"] >= 0.005)) or (not n_open and balance > 0.005) else ""
    if not nobill and _ship.candidates(store, cid):
        pay_btn += _ship.ship_button(cid, "btn")
    head = (f'<a class="back" href="customers">← {t("alle Kunden")}</a>'
            f'<div class="kh"><div><h1>{e(c["name"])}</h1><small>{" · ".join(e(x) for x in sub)}</small></div>{tags}<span class="sp"></span>'
            f'<span class="seg">{seg}</span><span class="btns">{pay_btn}<a class="btn" href="./?customer={cid}">{t("Drucke")}</a>'
            f'<a class="btn" href="customers?edit={cid}">{t("Bearbeiten")}</a></span></div>')

    step = ""
    if n_open and tot["open"] >= 0.005:  # Handlungsbedarf oben (Designsprache): offene Posten mit großem Knopf
        step = (f'<div class="dsteps"><div class="dstep todo"><span class="mi">💶</span><div class="mt">'
                f'<b>{e(t("{name} hat noch {v} offen", name=c["name"], v=fmt_num(tot["open"], 2, "€")))}</b>'
                f'<small>{e(tn(n_open, "{n} offener Posten. Eine Zahlung lässt sich auf mehrere Posten verteilen.", "{n} offene Posten. Eine Zahlung lässt sich auf mehrere Posten verteilen."))}</small></div>'
                f'{_bulkpay.open_button(cid, "big")}</div></div>')
    n = int(tot["n"])
    pieces = int(tot["pieces"])
    kp = (f'<div><span>{t("Drucke")}</span><b>{n}</b><small>{tn(pieces, "{n} Stück", "{n} Stück")}</small></div>')
    if nobill:
        kp += f'<div><span>{t("Kosten")}</span><b>{fmt_num(tot["own_cost"], 2, "€")}</b><small>{t("Eigenbedarf, keine Abrechnung")}</small>'
        kp += f'<small class="rk calc">{t("Rohkosten {v}", v=fmt_num(tot["raw"], 2, "€"))}</small></div>'
    else:
        avg = tot["revenue"] / tot["billed"] if tot["billed"] else None
        pct = t("{p} % auf die Selbstkosten", p=fmt_num(tot["profit"] / tot["cost"] * 100, 0)) if tot["cost"] > 0 else "–"
        kp += (f'<div><span>{t("Umsatz")}</span><b>{fmt_num(tot["revenue"], 2, "€")}</b>'
               f'<small>{t("Ø {v} pro Druck", v=fmt_num(avg, 2, "€")) if avg is not None else "–"}</small></div>'
               f'<div><span>{t("Bezahlt")}</span><b>{fmt_num(tot["paid"], 2, "€")}</b>'
               f'<small>{t("{v} offen", v=fmt_num(tot["open"], 2, "€")) if tot["open"] >= 0.005 else t("nichts offen")}</small></div>'
               f'<div class="calc"><span>{t("Selbstkosten")}</span><b>{fmt_num(tot["cost"], 2, "€")}</b><small>{t("Druck, Zubehör, Arbeit")}</small>'
               f'<small class="rk calc">{t("Rohkosten {v}", v=fmt_num(tot["raw"], 2, "€"))}</small></div>'
               f'<div class="calc {"pos" if tot["profit"] >= 0 else "neg"}"><span>{t("Gewinn")}</span><b>{fmt_num(tot["profit"], 2, "€")}</b><small>{pct}{tip_note(tot["tip"])}{discount_note(tot["disc"])}</small></div>'
               + (f'<div class="pos"><span>{t("Guthaben")}</span><b>{fmt_num(balance, 2, "€")}</b>'
                  f'<small><a href="#guthaben">{t("aus zu viel Gezahltem")}</a></small></div>' if credits else "") +
               (f'<div class="gk" role="button" tabindex="0" title="{e(t("Aufschlüsselung zeigen"))}" '
                  f'onclick="document.getElementById(\'giftdlg\').showModal()" onkeydown="if(event.key===\'Enter\'||event.key===\' \')'
                  f'{{event.preventDefault();this.click()}}"><span>{t("Verschenkt")}</span>'
                  f'<b>{tn(int(tot["gift_n"]), "{n} Druck", "{n} Drucke")}</b>'
                  f'<small class="calc">{t("Kosten {v}", v=fmt_num(tot["gift"], 2, "€"))} <u>{t("Aufschlüsselung")}</u></small></div>'
                  if tot["gift_n"] else f'<div><span>{t("Verschenkt")}</span><b>–</b><small></small></div>'))

    facts = [(t("Druckstunden"), fmt_hours(tot["hours"]), tn(int(tot["prints"]), "{n} Druck", "{n} Drucke")),
             (t("Filament"), fmt_num(tot["grams"] / 1000, 2, "kg") if tot["grams"] >= 1000 else fmt_num(tot["grams"], 0, "g"), "")]
    if not nobill:
        facts.append((t("Ø Tage bis Zahlung") + "\x00" + t("Vom Druckende bis zur letzten Zahlung, gemittelt über alle bezahlten Drucke."), tn(round(d["pay_days"]), "{n} Tag", "{n} Tage") if d["pay_days"] is not None else "–",
                      t("ab Druckende bis zur letzten Zahlung")))
        if tot["tip_n"]:
            facts.append((t("Trinkgeld"), fmt_num(tot["tip"], 2, "€"),
                          t("bei {n} Drucken, im Gewinn enthalten", n=int(tot["tip_n"])) if tot["tip_n"] > 1
                          else t("bei 1 Druck, im Gewinn enthalten")))
        if tot["disc_n"]:
            facts.append((t("Rabatt"), fmt_num(tot["disc"], 2, "€"),
                          t("bei {n} Drucken, schon abgezogen", n=int(tot["disc_n"])) if tot["disc_n"] > 1
                          else t("bei 1 Druck, schon abgezogen")))
        if d["oldest_open"]:
            days = max(0, int((datetime.now().timestamp() - d["oldest_open"]) / 86400))
            facts.append((t("Ältester offener Betrag"), tn(days, "seit {n} Tag", "seit {n} Tagen"), ""))
        else:
            facts.append((t("Ältester offener Betrag"), "–", t("nichts offen")))
    sc = int(tot["scrap"])
    facts.append((t("Fehldrucke"), str(sc), t("davon {n} Kundenwunsch", n=int(tot["scrap_customer"])) if tot["scrap_customer"] else ""))
    if not nobill:
        facts.append((t("Übergeben"), t("{d} von {n} Stück", d=int(tot["delivered"]), n=int(tot["qty"])), ""))
    fc = "".join(f'<div><span>{e(a.split(chr(0))[0])}{_extras.tip(a.split(chr(0))[1]) if chr(0) in a else ""}</span><b>{e(b)}</b>{f"<small>{e(s)}</small>" if s else ""}</div>' for a, b, s in facts)

    history = _history(store, cid, d, period, nobill)

    mats = d["mats"][:MATS_N]
    mx = max((g for _, g in mats), default=0) or 1
    mat = "".join(f'<div class="mrow"><span><span class="dot" style="background:{e(col or "var(--muted)")}"></span>{e(name)}</span>'
                  f'<span class="b"><i style="width:{g / mx * 100:.0f}%;background:{e(col or "var(--muted)")}"></i></span>'
                  f'<span class="n">{fmt_num(g, 0, "g")}</span></div>' for (name, col), g in mats) \
        or f'<p class="muted" style="margin:0">{t("Keine Filamentdaten.")}</p>'
    mrows = "".join(f'<tr><td>{f"<a href=./?model={m["model_id"]}>{e(m["name"])}</a>" if m["model_id"] else e(m["name"])}'
                    f'<small>{t("zuletzt {d}", d=fmt_date(m["last"], "date_s"))}</small></td>'
                    f'<td class="n">{m["n"]}×</td><td class="n calc">{fmt_num(m["cost"], 2, "€")}</td></tr>' for m in d["models"])
    models = (f'<table class="lt"><tbody>{mrows}</tbody></table>' if mrows
              else f'<p class="muted" style="margin:0">{t("Noch nichts mehrfach gedruckt.")}</p>')

    chart_card = ("" if nobill else f'<div class="card calc"><h3>{t("Umsatz pro Monat")}</h3>'
                  f'<p class="muted" style="font-size:13px">{t("letzte 12 Monate")}</p>{_chart(store, cid)}</div>')
    oft = _orders.often_card(store, cid) or (f'<div class="card"><h3>{t("Öfter gedruckt")}</h3>'
                                              f'<p class="muted" style="font-size:13px">{t("gleiches Modell oder gleicher Name, mit Druckkosten")}</p>{models}</div>')
    credit_card = ""
    if credits:
        crows = "".join(
            f'<tr><td class="d">{fmt_date(x["ts"], "dm")}</td><td>{e(x.get("note") or "")}</td>'
            f'<td class="n {"pos" if x["amount"] > 0 else ""}">{"+" if x["amount"] > 0 else ""}{fmt_num(x["amount"], 2, "€")}</td>'
            f'<td class="n"><form method="post" action="api/credits/{x["id"]}/delete" style="margin:0" '
            f'onsubmit="return confirm({e(json.dumps(t("Diesen Eintrag löschen?")))})"><button class="lnk" title="{e(t("Löschen"))}">✕</button></form></td></tr>'
            for x in credits)
        credit_card = (f'<div class="card" id="guthaben"><h3>{t("Guthaben")}: {fmt_num(balance, 2, "€")}</h3>'
                       f'<p class="muted" style="font-size:13px">{t("Zu viel Gezahltes, das bei der nächsten Zahlung mitverwendet werden kann.")}</p>'
                       f'<table class="lt"><tbody>{crows}</tbody></table></div>')
    body = (f'<style>{REVENUE_CSS}{CSS}{_orders.CSS}{_bulkpay.CSS}{_ship.CSS}{_payhist.CSS}{_tl.CSS}{BDG_CSS}{ACT_CSS}'
            f'.tlpills{{display:inline-flex;flex-wrap:wrap;gap:4px;justify-content:flex-end}}.tlpills .bdg{{font-size:12px}}</style>{head}{step}<div class="rvk">{kp}</div>'
            f'<div class="cg" style="align-items:start"><div style="display:grid;gap:12px;align-content:start">'
            f'{_orders.customer_card(store, cid)}{_ideas.customer_box(store, cid)}</div>{oft}</div><div class="cg">'
            f'{chart_card}<div class="card"><h3>{t("Auf einen Blick")}</h3><div class="facts">{fc}</div></div>'
            f'<div class="card"><h3>{t("Filament")}</h3>{mat}</div>{credit_card}</div>'
            f'{"" if nobill else _ship.customer_card(store, cid)}'
            f'{history}'
            f'<p class="muted" style="font-size:13px;margin:12px 0 0">{t("Nach Druckstart. Preis = Endpreis oder Kosten + Kundenmarge; wurde mehr bezahlt, zählt das Gezahlte.")}</p>')
    gift_dlg = "" if nobill or not tot["gift_n"] else _gift_dialog(tot, cid)
    return layout(c["name"], "customers", body + gift_dlg + _orders.again_dialog(store) + _bulkpay.dialog(), _orders.AGAIN_JS + _bulkpay.BULKPAY_JS + _tl.JS + ACT_JS + "bindAct(()=>location.reload());")


def _gift_dialog(tot: dict[str, float], cid: int) -> str:
    """Fenster „Verschenkt“: Kosten der verschenkten Drucke nach Art (wie „Kosten im Detail“ am Auftrag), Rohkosten und Link zu den Drucken."""
    eur = lambda v: fmt_num(v, 2, "€")  # noqa: E731

    def row(cls: str, name: str, sub: str, v: float) -> str:
        return f'<div class="cdr"><i class="{cls}"></i><span>{e(name)}<small>{e(sub)}</small></span><b>{eur(v)}</b></div>'

    rows = row("c-str", t("Strom"), fmt_num(tot["gift_kwh"], 2, "kWh") if tot["gift_kwh"] else t("kein Zählerstand"), tot["gift_power"])
    rows += row("c-fil", t("Filament"), fmt_num(tot["gift_grams"], 0, "g"), tot["gift_filament"])
    rows += row("c-dru", t("Drucker"), t("Abschreibung + Wartung"), tot["gift_printer"])
    if tot["gift_extras"] > 0.004:
        rows += row("c-zub", t("Zubehör"), t("Ringe, Magnete, Posten …"), tot["gift_extras"])
    if tot["gift_work"] > 0.004:
        rows += row("c-arb", t("Arbeit"), t("Arbeit und Design zum Stundensatz"), tot["gift_work"])
    rows += f'<div class="cdr sum"><i></i><span>{e(t("Selbstkosten"))}</span><b>{eur(tot["gift"])}</b></div>'
    rows += (f'<div class="cdr rkr"><i></i><span>{e(t("Rohkosten"))}<small>{e(t("nur Filament + Strom"))}</small></span>'
             f'<b>{eur(tot["gift_raw"])}</b></div>')
    n = int(tot["gift_n"])
    return (f'<dialog id="giftdlg" class="odlg gdlg"><form method="dialog">'
            f'<div class="gh"><h3>🎁 {e(t("Verschenkt"))}</h3><button class="gx" title="{e(t("Schließen"))}">✕</button></div>'
            f'<p class="muted" style="margin:0;font-size:13px">{e(tn(n, "{n} Druck im gewählten Zeitraum", "{n} Drucke im gewählten Zeitraum"))}</p>'
            f'<div class="calc">{rows}</div>'
            f'<div class="gl"><a href="./?customer={cid}&amp;todo=verschenkt">{e(t("Diese Drucke ansehen →"))}</a>'
            f'<button class="btn">{e(t("Schließen"))}</button></div></form></dialog>')
