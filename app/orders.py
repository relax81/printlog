"""Aufträge: was ein Kunde bestellt hat, mit Positionen und Stückzahl – von der Bestellung bis zur Abrechnung.

* **Auftrag** = Kunde + Titel + optional „bis“ (Datum) und vereinbarter Preis. **Positionen** sind Modelle
  (siehe app/models.py) oder Freitext für etwas, das noch nie gedruckt wurde.
* **Drucke** gehören über ``jobs.order_item_id`` zu einer Position. Fertige Drucke zählen ihre Stückzahl zur
  Position, Fehldrucke zählen nicht, laufende Drucke machen die Position „in Arbeit“. Beim Zuordnen bekommt der
  Druck den Kunden des Auftrags.
* **Stand**: offen → in Arbeit → fertig (alle Positionen gedruckt) → abgerechnet („Zur Abrechnung“ fasst die Drucke
  zu einem Projekt zusammen, der vereinbarte Preis wird Endpreis) → Archiv, sobald bezahlt und übergeben.
* **Schätzung** aus den letzten Drucken eines Modells: Stück pro Platte, Druckzeit und Gramm pro Platte, Kosten
  pro Stück. Daraus „noch zu drucken“ und ein Preis mit Kundenmarge.
* **Favoriten** (★ am Modell) und „Wieder drucken für …“ legen schnell einen Auftrag an.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

from . import alloc as _alloc
from . import calc as _calc
from . import extras as _extras
from . import gallery as _gallery
from . import partfail as _partfail
from . import parts as _parts
from . import plates as _plates
from .db import Store, code_label
from .defects import fail_parts, partial
from .i18n import N_, is_en, t, tn
from .ui import e, fmt_date, fmt_hours, fmt_input, fmt_num, layout

log = logging.getLogger(__name__)

STATES = {"open": N_("Offen"), "running": N_("In Arbeit"), "done": N_("Fertig · abrechnen"), "billed": N_("Abgerechnet"),
          "archived": N_("Archiv")}
STATE_SHORT = {"open": N_("offen"), "running": N_("in Arbeit"), "done": N_("fertig"), "billed": N_("abgerechnet"),
               "archived": N_("erledigt")}
OFTEN = 2        # „Bestellt oft“ ab so vielen Drucken für einen Kunden
STATS_N = 6      # Schätzung aus den letzten N guten Drucken eines Modells


# ---- Lesen ------------------------------------------------------------------------

def code_of(o: dict[str, Any]) -> str | None:
    """PL-Nummer eines Auftrags: abgerechnet die seines Projekts/Drucks (Bons und Etiketten tragen sie), sonst die eigene."""
    b = o.get("billed")
    return (b.get("code") if b else None) or o.get("code")


def order(store: Store, oid: int) -> dict[str, Any] | None:
    r = store._conn.execute(
        "SELECT o.*, c.name AS customer_name, c.margin_pct AS customer_margin, c.work_margin AS customer_work, "
        "COALESCE(c.no_billing, 0) AS customer_nobill FROM orders o LEFT JOIN customers c ON c.id = o.customer_id WHERE o.id = ?",
        (oid,)).fetchone()
    return _full(store, [dict(r)])[0] if r else None


def all_orders(store: Store, customer_id: int | None = None) -> list[dict[str, Any]]:
    """Alle Aufträge mit Positionen, Fortschritt und Stand (fällig zuerst, ohne Termin danach)."""
    sql = ("SELECT o.*, c.name AS customer_name, c.margin_pct AS customer_margin, c.work_margin AS customer_work, "
           "COALESCE(c.no_billing, 0) AS customer_nobill FROM orders o LEFT JOIN customers c ON c.id = o.customer_id")
    args: list[Any] = []
    if customer_id is not None:
        sql += " WHERE o.customer_id = ?"
        args.append(customer_id)
    sql += " ORDER BY o.due IS NULL, o.due, o.created_at"
    return _full(store, [dict(r) for r in store._conn.execute(sql, args)])


def _full(store: Store, orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not orders:
        return orders
    ids = [o["id"] for o in orders]
    marks = ", ".join("?" for _ in ids)
    its = [dict(r) for r in store._conn.execute(
        "SELECT i.*, m.name AS model_name, m.fav AS model_fav, "
        "COALESCE((SELECT image FROM jobs j WHERE j.model_id = i.model_id AND j.image IS NOT NULL AND j.kind IS NULL ORDER BY j.start_ts DESC LIMIT 1), i.thumb) AS image "
        f"FROM order_items i LEFT JOIN models m ON m.id = i.model_id WHERE i.order_id IN ({marks}) ORDER BY i.id", ids)]
    jobs = linked_jobs(store, [i["id"] for i in its])
    stats = model_stats(store, [i["model_id"] for i in its if i["model_id"]])
    by_order: dict[int, list[dict[str, Any]]] = {}
    for i in its:
        js = jobs.get(i["id"], [])
        i["jobs"] = js
        i["done"] = max(0, sum((j.get("quantity") or 1) for j in js if j["state"] == "done" and not j["is_scrap"]) + (i["adjust"] or 0))
        i["running"] = [j for j in js if j["state"] != "done"]
        i["label"] = i["model_name"] or i["name"] or t("Position")
        i["stats"] = stats.get(i["model_id"]) if i["model_id"] else None
        i["pl"] = _plates.summary(store, i)
        if i["pl"]:  # pro Platte: Sätze statt Stück
            i["done"] = i["pl"]["sets_done"]
        by_order.setdefault(i["order_id"], []).append(i)
    rate = _extras.rates(store.settings())[0] or 0.0
    for o in orders:
        o["items"] = by_order.get(o["id"], [])
        o["state"] = _state(store, o)
        o["work_rate"] = rate
        o["private"] = is_private(o)
        o["paused"] = o["state"] in ("open", "running") and pause_active(o)
    return orders


def linked_jobs(store: Store, item_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = {}
    if not item_ids:
        return out
    marks = ", ".join("?" for _ in item_ids)
    for r in store._conn.execute(
            f"SELECT jobs.*, {Store.SCRAP_SQL} AS is_scrap FROM jobs WHERE jobs.kind IS NULL AND jobs.order_item_id IN ({marks}) "
            "ORDER BY jobs.start_ts DESC, jobs.id DESC", item_ids):
        out.setdefault(r["order_item_id"], []).append(dict(r))
    return _alloc.linked(store, item_ids, out)  # Stück verteilt: jede Position sieht ihren Anteil


def _settled(store: Store, job: dict[str, Any], customer_id: int | None = None) -> bool:
    """Abgerechneter Druck/Projekt bezahlt und übergeben (oder keine Abrechnung nötig)? Bei aufgeteilten
    Drucken zählt der Anteil des Auftragskunden (der Rest liegt im Vorrat)."""
    from .pages import amount_due, has_billing

    if job.get("project_id"):
        job = store.get(job["project_id"]) or job
    if job.get("split"):
        shares = [x for x in store.shares([job["id"]]).get(job["id"], []) if x.get("share_kind") != "out"]
        if not customer_id:  # Auftrag ohne festen Kunden (z. B. aus einem aufgeteilten Projekt): alle Kundenanteile zählen
            return all(_settled(store, x) for x in shares if x.get("customer_id"))
        mine = [x for x in shares if x.get("customer_id") == customer_id]
        return bool(mine) and all(_settled(store, x) for x in mine)
    if not has_billing(job):
        return True
    due = amount_due(job)
    paid = job.get("gift") or due is None or (job.get("paid") or 0) >= due - 0.005
    return bool(paid) and (job.get("delivered") or 0) >= (job.get("quantity") or 1)


def _state(store: Store, o: dict[str, Any]) -> str:
    if o.get("closed"):
        return "archived"
    if o.get("billed_job"):
        bj = store.get(o["billed_job"])
        if bj:
            o["billed"] = bj
            if bj.get("split") and not o.get("customer_id"):  # ganz in den Vorrat: kein Kundenanteil aus dem Aufteilen
                o["to_stock"] = not any(x.get("share_kind") in ("split", "project") for x in store.shares([bj["id"]]).get(bj["id"], []))
            return "archived" if _settled(store, bj, o.get("customer_id")) else "billed"
    its = o["items"]
    if its and all(i["done"] >= i["qty"] for i in its):
        return "done"
    if any(i["done"] > 0 or i["running"] for i in its):
        return "running"
    return "open"


def model_stats(store: Store, model_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Je Modell aus den letzten guten Drucken: Stück pro Platte, Minuten und Gramm pro Platte, Kosten pro Stück."""
    out: dict[int, dict[str, Any]] = {}
    for mid in dict.fromkeys(model_ids):
        rows = [dict(r) for r in store._conn.execute(
            f"SELECT quantity, start_ts, end_ts, filament_g, weight_g, cost_total, cost_work FROM jobs "
            f"WHERE model_id = ? AND kind IS NULL AND state = 'done' AND NOT {Store.SCRAP_SQL} "
            "ORDER BY start_ts DESC LIMIT ?", (mid, STATS_N))]
        if not rows:
            continue
        mins = [(r["end_ts"] - r["start_ts"]) / 60 for r in rows if r["start_ts"] and r["end_ts"] and r["end_ts"] > r["start_ts"]]
        grams = [g for g in ((r["filament_g"] if r["filament_g"] is not None else r["weight_g"]) for r in rows) if g]
        cost = [r["cost_total"] / (r["quantity"] or 1) for r in rows if r["cost_total"] is not None]
        work = [(r["cost_work"] or 0) / (r["quantity"] or 1) for r in rows if r["cost_total"] is not None]
        out[mid] = {
            "per_plate": max(1, int(rows[0]["quantity"] or 1)),
            "min": sum(mins) / len(mins) if mins else None,
            "g": sum(grams) / len(grams) if grams else None,
            "piece_cost": sum(cost) / len(cost) if cost else None,
            "piece_work": sum(work) / len(work) if work else 0.0,
            "n": len(rows),
        }
    return out


def own_work(o: dict[str, Any]) -> dict[str, Any]:
    """Arbeit am ganzen Auftrag (⏱ Arbeit): Vorbereitung einmalig, Nachbearbeitung pro Satz/Stück oder einmalig.
    ``min``/``cost`` = ganzer Auftrag, ``min_done``/``cost_done`` = bisher (Nachbearbeitung pro Satz nur für
    gedruckte Sätze; Vorbereitung und „einmalig“ zählen gleich)."""
    qty = sum(i["qty"] for i in o["items"])
    done = sum(min(i["done"], i["qty"]) for i in o["items"])
    prep, post, once = o.get("prep_min") or 0.0, o.get("post_min") or 0.0, bool(o.get("post_once"))
    plan = prep + (post if once else post * qty)
    sofar = prep + (post if once else post * done)
    rate = o.get("work_rate") or 0.0
    return {"prep": prep, "post": post, "once": once, "qty": qty, "min": plan, "min_done": sofar,
            "cost": round(plan / 60 * rate, 4), "cost_done": round(sofar / 60 * rate, 4), "rate": rate}


def estimate(o: dict[str, Any]) -> dict[str, Any]:
    """Stück, Restdruckzeit, Platten und Preis eines Auftrags (geschätzt aus den Modellen)."""
    qty = sum(i["qty"] for i in o["items"])
    done = sum(min(i["done"], i["qty"]) for i in o["items"])
    rest_min, plates, cost, work, missing = 0.0, 0, 0.0, 0.0, 0
    grams: float | None = 0.0  # geschätzte Gramm des ganzen Auftrags (None = nicht für alles bekannt)
    for i in o["items"]:
        if i.get("pl"):
            sm = i["pl"]
            grams = None if grams is None or sm.get("grams") is None else grams + sm["grams"]
            plates += sm["n_open"]
            rest_min += sm["rest_min"]
            missing += sm["missing"] + (1 if sm["cost_missing"] else 0)
            cost += sm["cost"]
            work += sm["work"]
            continue
        s = i.get("stats") or {}
        pp = int(s.get("per_plate") or i.get("per_plate") or 1)
        rest = max(i["qty"] - i["done"], 0)
        p = math.ceil(rest / pp) if rest else 0
        plates += p
        g1 = s.get("g") or i.get("est_g")
        grams = None if grams is None or not g1 else grams + g1 * math.ceil(i["qty"] / pp)
        m = s.get("min") or i.get("est_min")
        if p and m:
            rest_min += p * m
        elif p:
            missing += 1
        if s.get("piece_cost") is not None:
            cost += i["qty"] * s["piece_cost"]
            work += i["qty"] * (s.get("piece_work") or 0)
        elif i.get("est_cost") is not None:  # Freitext mit Kalkulation: Kosten pro Platte ÷ Stück pro Platte
            cost += i["qty"] * i["est_cost"] / pp
        else:
            missing += 0 if i["qty"] <= i["done"] else 1
    ow = own_work(o)
    if ow["min"]:  # Arbeit am Auftrag ersetzt die aus früheren Drucken geschätzte Arbeit
        work = ow["cost"]
    price = None
    if cost or work:
        price = _extras.sell_price(cost, work, o.get("customer_margin") or 0, bool(o.get("customer_work")))
    spent = sum((j.get("cost_total") or 0) + (j.get("cost_work") or 0) for i in o["items"] for j in i["jobs"]) + ow["cost_done"]
    n_jobs = sum(len(i["jobs"]) for i in o["items"])
    # Alles gedruckt: Preis aus den echten Kosten statt aus der Schätzung (Slicer/frühere Drucke)
    actual = bool(qty and done >= qty and n_jobs)
    if actual:
        base = sum((j.get("cost_total") or 0) for i in o["items"] for j in i["jobs"])
        price = _extras.sell_price(base, spent - base, o.get("customer_margin") or 0, bool(o.get("customer_work")))
    hours = sum((j["end_ts"] - j["start_ts"]) / 3600 for i in o["items"] for j in i["jobs"]
                if j.get("start_ts") and j.get("end_ts") and j["end_ts"] > j["start_ts"])
    return {"qty": qty, "done": done, "rest_min": rest_min, "plates": plates, "price": price, "missing": missing,
            "cost_est": cost + work, "spent": spent, "hours": hours, "n_jobs": n_jobs, "actual": actual,
            "grams_est": grams or None}


def price_label(o: dict[str, Any], est: dict[str, Any]) -> str:
    """Herkunft des geschätzten Preises: aus echten Kosten (alles gedruckt) oder geschätzt, „mit Kundenmarge“ nur mit Marge."""
    if est["price"] is None:
        return t("noch keine Daten")
    if o.get("customer_margin"):
        return t("echte Kosten + Kundenmarge") if est.get("actual") else t("geschätzt, mit Kundenmarge")
    return t("echte Kosten, ohne Marge") if est.get("actual") else t("geschätzt, ohne Marge")


# ---- Kosten im Detail (aufklappbar unter den Kennzahlen) ---------------------------------

def attach_billed(store: Store, o: dict[str, Any]) -> None:
    """Nach „Zur Abrechnung“: Drucke, die nur im abgerechneten Projekt stecken (z. B. dort per „Druck hinzufügen“),
    als ``o["extra_jobs"]`` anhängen, damit Auftrag und Projekt dieselben Drucke und Kosten zeigen."""
    b = o.get("billed") if o.get("state") in ("billed", "archived") else None
    if not b or b.get("kind") != "project":
        o["extra_jobs"] = []
        return
    linked = {j["id"] for i in o["items"] for j in i["jobs"]}
    kids = store.children([b["id"]]).get(b["id"], [])
    # Aufgeteilter Druck einer Position (Rest im Vorrat): im Auftrag zählt nur sein Anteil, nicht der ganze Druck
    o["share_sub"] = {}
    for k in kids:
        if k.get("kind") == "share" and k.get("share_of") in linked:
            o["share_sub"].setdefault(k["share_of"], []).append(k)
    o["extra_jobs"] = [k for k in kids if k["id"] not in linked and not (k.get("kind") == "share" and k.get("share_of") in linked)]


def actual_costs(o: dict[str, Any]) -> dict[str, Any]:
    """Tatsächliche Kosten aller zugeordneten Drucke, nach Art aufgeteilt (wie das Kosten-Popup der Druckliste).
    Nach der Abrechnung über ein Projekt zählen auch dessen übrige Drucke und sein eigenes Zubehör/seine eigene Arbeit
    (dorthin wandert die ⏱ Arbeit des Auftrags) – so stimmen Auftrag und Projekt überein."""
    sub = o.get("share_sub") or {}
    js = [x for i in o["items"] for j in i["jobs"] for x in (sub.get(j["id"], []) if j.get("split") and o.get("extra_jobs") is not None
                                                            and (o.get("billed") or {}).get("kind") == "project" else [j])]
    js += list(o.get("extra_jobs") or [])
    s = {"kwh": 0.0, "grams": 0.0, "power": 0.0, "filament": 0.0, "printer": 0.0, "extras": 0.0, "work": 0.0,
         "fail": 0.0, "n_fail": 0, "n": len(js), "has_kwh": False}
    for j in js:
        s["power"] += j.get("cost") or 0
        s["filament"] += j.get("cost_filament") or 0
        s["printer"] += j.get("cost_printer") or 0
        s["extras"] += j.get("cost_extras") or 0
        s["work"] += j.get("cost_work") or 0
        if j.get("kwh") is not None:
            s["kwh"] += j["kwh"]
            s["has_kwh"] = True
        g = j.get("filament_g") if j.get("filament_g") is not None else j.get("weight_g")
        s["grams"] += g or 0
        full = (j.get("cost_total") or 0) + (j.get("cost_work") or 0)
        if j.get("is_scrap"):
            s["fail"] += full
            s["n_fail"] += 1
        elif partial(j):
            s["fail"] += full * min(max(j.get("fail_share") or 0, 0), 1)
            s["n_fail"] += 1
    b = o.get("billed") if o.get("state") in ("billed", "archived") else None
    proj_extras = 0.0
    if b and b.get("kind") == "project":
        proj_extras = b.get("cost_extras") or 0.0
        s["own"] = b.get("cost_work") or 0.0
    elif o.get("work_moved"):
        s["own"] = 0.0  # steckt schon in der Arbeit des abgerechneten Drucks
    else:
        s["own"] = own_work(o)["cost_done"]
    s["extras"] += proj_extras
    s["work"] += s["own"]
    s["base"] = sum((j.get("cost_total") or 0) for j in js) + proj_extras
    s["total"] = s["base"] + s["work"]
    s["raw"] = s["power"] + s["filament"]
    return s


def cost_detail(store: Store, o: dict[str, Any], est: dict[str, Any], price: float | None, price_sub: str, all_sets: bool) -> str:
    """Aufklappbarer Kasten „Kosten im Detail“: Strom, Filament, Drucker, Zubehör, Arbeit, Rohkosten, Margen und Gewinn
    der bisher gedruckten Drucke, daneben die Schätzung für den ganzen Auftrag. Im Diskret-Modus ausgeblendet (.calc)."""
    from .pages import margins
    a = actual_costs(o)
    if not a["n"] and not a["own"] and not est["price"]:
        return ""
    eur = lambda v: fmt_num(v, 2, "€")  # noqa: E731

    def row(cls: str, name: str, sub: str, v: float) -> str:
        return f'<div class="cdr"><i class="{cls}"></i><span>{e(name)}<small>{e(sub)}</small></span><b>{eur(v)}</b></div>'

    left = ""
    if a["n"]:
        left += row("c-str", t("Strom"), fmt_num(a["kwh"], 3, "kWh") if a["has_kwh"] else t("kein Zählerstand"), a["power"])
        left += row("c-fil", t("Filament"), fmt_num(a["grams"], 1, "g"), a["filament"])
        left += row("c-dru", t("Drucker"), t("Abschreibung + Wartung"), a["printer"])
        if a["extras"] > 0.004:
            left += row("c-zub", t("Zubehör"), t("Ringe, Magnete, Posten …"), a["extras"])
        if a["work"] - a["own"] > 0.004:
            left += row("c-arb", t("Arbeit"), t("Arbeit und Design zum Stundensatz"), a["work"] - a["own"])
        if a["own"] > 0.004:
            left += row("c-arb", t("Arbeit am Auftrag"), t("⏱ Vorbereitung + Nachbearbeitung"), a["own"])
        left += f'<div class="cdr sum"><i></i><span>{e(t("Selbstkosten"))}</span><b>{eur(a["total"])}</b></div>'
        if a["n_fail"]:
            left += (f'<div class="cdr sub"><i></i><span>{e(tn(a["n_fail"], "davon {n} Fehldruck", "davon {n} Fehldrucke"))}</span>'
                     f'<b class="bad">{eur(a["fail"])}</b></div>')
        n = est["done"] or 0
        unit = t("Satz") if all_sets else t("Stk.")
        per = (lambda v: " · " + t("{v}/{u}", v=eur(v / n), u=unit)) if n > 1 else (lambda v: "")
        if a["extras"] > 0.004:
            tot = a["raw"] + a["extras"]
            left += (f'<div class="cdr rkr"><i></i><span>{e(t("Rohkosten"))}<small>{e(t("nur Filament + Strom"))}</small></span><b>{eur(a["raw"])}</b></div>'
                     f'<div class="cdr rkr"><i></i><span>{e(t("+ Zubehör"))}</span><b>{eur(a["extras"])}</b></div>'
                     f'<div class="cdr rkr rks"><i></i><span>{e(t("= Roh mit Zubehör"))}<small>{e(per(tot).lstrip(" ·"))}</small></span><b>{eur(tot)}</b></div>')
        else:
            left += (f'<div class="cdr rkr"><i></i><span>{e(t("Rohkosten"))}<small>{e(t("nur Filament + Strom") + per(a["raw"]))}</small></span>'
                     f'<b>{eur(a["raw"])}</b></div>')
    else:
        left = f'<p class="muted">{e(t("Noch nichts gedruckt."))}</p>'
        if a["own"] > 0.004:
            left += row("c-arb", t("Arbeit am Auftrag"), t("⏱ Vorbereitung + Nachbearbeitung"), a["own"])

    # Preise: Kundenmarge, sonst die allgemeinen Margen – auf die tatsächlichen Kosten
    right, hint_gain = "", ""
    nobill = bool(o.get("customer_nobill")) and not o.get("gift")
    if nobill:  # Eigenbedarf: keine Margen, kein Preis, kein Gewinn
        right += (f'<div class="cdr"><i></i><span>{e(t("Keine Abrechnung"))}<small>{e(t("kein Preis, kein Gewinn"))}</small></span>'
                  f'<b>–</b></div>')
        if est.get("cost_est") and not est.get("actual"):
            right += (f'<div class="cdr"><i></i><span>{e(t("Geschätzt, ganzer Auftrag"))}<small>{e(t("Selbstkosten"))}</small></span>'
                      f'<b>{eur(est["cost_est"])}</b></div>')
    elif a["n"]:
        if o.get("customer_margin"):
            mg = [(t("Kundenmarge"), o["customer_margin"], bool(o.get("customer_work")))]
        else:
            mg = [(m[0], m[1], m.work) for m in margins(store)]
        for name, pct, wo in mg:
            p = _extras.sell_price(a["base"], a["work"], pct, wo)
            right += (f'<div class="cdr"><i></i><span>{e(name)} <small class="pct">+{fmt_input(pct)} %</small>'
                      f'<small>{e(t("auf die Kosten bisher"))}</small></span><b>{eur(p)}</b></div>')
    if not nobill and not est.get("actual") and (est["price"] is not None or est.get("cost_est")):
        right += (f'<div class="cdr"><i></i><span>{e(t("Geschätzt, ganzer Auftrag"))}'
                  f'<small>{e(t("Selbstkosten {v}", v=eur(est["cost_est"])))}</small></span>'
                  f'<b>{eur(est["price"]) if est["price"] is not None else "–"}</b></div>')
    if est.get("actual") and est.get("cost_est") and a["n"]:
        # Alles gedruckt: Schätzung von vorher (Slicer/frühere Drucke) als Rückblick neben den echten Werten
        dc = a["total"] - est["cost_est"]
        diff = t("echt {v}", v=("+" if dc >= 0 else "−") + eur(abs(dc)))
        if est.get("grams_est") and a["grams"]:
            dg = a["grams"] - est["grams_est"]
            diff += " · " + ("+" if dg >= 0 else "−") + fmt_num(abs(dg), 0, "g")
        sub = t("Selbstkosten") + (" · " + fmt_num(est["grams_est"], 0, "g") if est.get("grams_est") else "") + " · " + diff
        right += (f'<div class="cdr"><i></i><span>{e(t("Schätzung vorher"))}<small>{e(sub)}</small></span>'
                  f'<b>{eur(est["cost_est"])}</b></div>')
    if o.get("gift"):
        right += (f'<div class="cdr sum"><i></i><span>🎁 {e(t("Geschenk"))}<small>{e(t("Kosten, nicht im Gewinn"))}</small></span>'
                  f'<b class="bad">−{eur(a["total"])}</b></div>')
    elif price is not None:
        right += f'<div class="cdr sum"><i></i><span>{e(t("Preis"))}<small>{e(price_sub)}</small></span><b class="acc">{eur(price)}</b></div>'
        # Noch nicht alles gedruckt: Gewinn gegen die geschätzten Selbstkosten des ganzen Auftrags (sonst wirkt er zu hoch)
        early = est["done"] < est["qty"] and o.get("state") not in ("billed", "archived") and est.get("cost_est")
        base = max(est["cost_est"], a["total"]) if early else a["total"]
        if a["n"] or early:
            gain = price - base
            pct = f' · {fmt_num(gain / base * 100, 0, "%")} {t("auf die Selbstkosten")}' if base > 0 else ""
            sub = t("Preis − geschätzte Selbstkosten") if early else t("Preis − Selbstkosten bisher")
            right += (f'<div class="cdr gain"><i></i><span>{e(t("Gewinn") + (" ≈" if early else ""))}<small>{e(sub + pct)}</small></span>'
                      f'<b class="{"ok" if gain >= 0 else "bad"}">{eur(gain)}</b></div>')
            hint_gain = (t("Gewinn ≈ {v}", v=eur(gain)) if early else t("Gewinn {v}", v=eur(gain)))
    summ = t("Kosten im Detail")
    hint = " · ".join(x for x in (t("Selbstkosten {v}", v=eur(a["total"])) if a["n"] or a["own"] else "", hint_gain) if x) or t("Schätzung")
    return (f'<details class="ocd calc"><summary><b>{e(summ)}</b><small>{e(hint)}</small><span class="sp"></span>▾</summary>'
            f'<div class="cdg"><div><h4>{e(t("Bisher gedruckt"))}<small>{e(tn(a["n"], "{n} Druck", "{n} Drucke"))}</small></h4>{left}</div>'
            f'<div><h4>{e(t("Eigenbedarf") if nobill else t("Preis und Gewinn"))}</h4>{right}</div></div></details>')


def top_customers(store: Store) -> dict[int, tuple[int, str, int]]:
    """Je Modell der Kunde, für den es am häufigsten gedruckt wurde → (Kunden-ID, Name, Anzahl)."""
    out: dict[int, tuple[int, str, int]] = {}
    for r in store._conn.execute(
            "SELECT j.model_id, j.customer_id, c.name, COUNT(*) n, MAX(j.start_ts) last FROM jobs j JOIN customers c ON c.id = j.customer_id "
            "WHERE j.kind IS NULL AND j.model_id IS NOT NULL GROUP BY j.model_id, j.customer_id ORDER BY n DESC, last DESC"):
        out.setdefault(r["model_id"], (r["customer_id"], r["name"], r["n"]))
    return out


def often(store: Store, cid: int) -> list[dict[str, Any]]:
    """„Bestellt oft“: Modelle, die für den Kunden mindestens OFTEN-mal gedruckt wurden, und Favoriten, die er schon hatte."""
    rows = [dict(r) for r in store._conn.execute(
        "SELECT m.id, m.name, m.fav, COUNT(j.id) n, MAX(j.start_ts) last, SUM(COALESCE(j.cost_total, 0)) cost, "
        "(SELECT j2.quantity FROM jobs j2 WHERE j2.model_id = m.id AND j2.customer_id = ? AND j2.kind IS NULL ORDER BY j2.start_ts DESC LIMIT 1) last_qty, "
        "(SELECT image FROM jobs j3 WHERE j3.model_id = m.id AND j3.image IS NOT NULL AND j3.kind IS NULL ORDER BY j3.start_ts DESC LIMIT 1) image "
        "FROM models m JOIN jobs j ON j.model_id = m.id AND j.kind IS NULL AND j.customer_id = ? WHERE m.hidden IS NULL "
        "GROUP BY m.id HAVING n >= ? OR m.fav = 1 ORDER BY m.fav DESC, n DESC, last DESC", (cid, cid, OFTEN))]
    return rows


def open_orders(store: Store) -> list[dict[str, Any]]:
    """Aufträge, die noch nicht abgerechnet sind (für „Wieder drucken“ und das Zuordnen)."""
    return [o for o in all_orders(store) if o["state"] in ("open", "running", "done")]


def item_of_job(store: Store, job: dict[str, Any]) -> dict[str, Any] | None:
    if not job.get("order_item_id"):
        return None
    r = store._conn.execute(
        "SELECT i.*, o.title, o.customer_id, c.name AS customer_name FROM order_items i JOIN orders o ON o.id = i.order_id "
        "LEFT JOIN customers c ON c.id = o.customer_id WHERE i.id = ?", (job["order_item_id"],)).fetchone()
    return dict(r) if r else None


def running_estimate(store: Store, job: dict[str, Any]) -> dict[str, Any] | None:
    """Geschätzte Kosten eines Drucks, solange er läuft (echte Werte gibt es erst am Druckende).

    Kommt aus dem Auftrag, dem der Druck zugeordnet ist: Platte(n) des Drucks aus der Kalkulation bzw. Slicer-Datei
    (Gramm, Filamente, Druckzeit), gerechnet mit dem Drucker, auf dem er wirklich läuft. Ohne erkennbare Platte die
    Werte der Position (Freitext) oder der einzigen Platte. None, wenn nichts bekannt ist."""
    if job.get("kind") or job.get("cost_total") is not None or job.get("state") == "done":
        return None
    item = item_of_job(store, job)
    if not item:
        return None
    plates = _plates.plates_of(store, item)
    nums = [p["plate"] for p in plates]
    pick: list[int] = []
    if plates:
        cols = [c for c in _parts.job_cols(job, _parts.context(store, item.get("model_id")))[0] if c in nums]
        if cols and (len(cols) == 1 or same_file(item.get("slicer_file"), job.get("gcode_file"))):
            pick = cols
        if not pick:
            g = guess_plate(store, {**item, "pl": {"plates": plates}}, job)
            pick = [g] if g else []
        if not pick and len(plates) == 1:
            pick = nums
    calc = _calc.stored(item)
    on = _calc.on_plates(calc) if calc else []
    rows: list[dict[str, Any]] = []
    for n in pick:
        if 0 < n <= len(on):  # Platte aus der Kalkulation (Slicer-Datei, MakerWorld …): echte Filamente
            rows.append({**on[n - 1], "on": True, "printer": job.get("printer"), "n": None})
        else:
            p = next(x for x in plates if x["plate"] == n)
            if p.get("min") or p.get("g"):
                rows.append({"minutes": p.get("min"), "fil": [{"type": "PLA", "grams": p.get("g") or 0}]})
    if not pick and (item.get("est_min") or item.get("est_g")):
        rows.append({"minutes": item.get("est_min"), "fil": [{"type": "PLA", "grams": item.get("est_g") or 0}]})
    if not rows:
        return None
    q = _calc.quote(store, {"plates": rows, "printer": job.get("printer")})
    sel = next((r for r in q["rows"] if r["key"] == job.get("printer")), None)
    if sel is None:  # Drucker (noch) ohne Kennzahlen: nur Filament sicher
        sel = {"energy": None, "printer": None, "filament": q["filament"], "total": q["filament"]}
    names = [next((p["name"] for p in plates if p["plate"] == n), "") for n in pick]
    return {"total": sel["total"], "energy": sel["energy"], "printer": sel["printer"], "filament": sel["filament"],
            "grams": q["grams"] or None, "minutes": q["minutes"] or None,
            "plates": [x for x in names if x] if len(plates) > 1 else [],
            "src": "slicer" if item.get("slicer_file") else "calc"}


def counts(store: Store) -> dict[str, int]:
    out = {k: 0 for k in STATES}
    for o in all_orders(store):
        out[o["state"]] += 1
    return out


# ---- Ändern ------------------------------------------------------------------------

def _due(text: Any) -> str | None:
    s = str(text or "").strip()
    try:
        return date.fromisoformat(s).isoformat() if s else None
    except ValueError:
        return None


def create_order(store: Store, customer_id: int | None, title: str | None = None, due: Any = None,
                 agreed_price: float | None = None, note: str | None = None, gift: bool = False) -> int:
    if gift:
        agreed_price = None
    with store._lock, store._conn:
        cur = store._conn.execute(
            "INSERT INTO orders (customer_id, title, due, agreed_price, note, gift, created_at, code) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (customer_id, (title or "").strip()[:120] or None, _due(due), agreed_price, (note or "").strip() or None,
             1 if gift else None, time.time(), store.new_code()))
        return int(cur.lastrowid)


def total_qty(store: Store, oid: int) -> int:
    r = store._conn.execute("SELECT COALESCE(SUM(qty), 0) FROM order_items WHERE order_id = ?", (oid,)).fetchone()
    return int(r[0] or 0)


def stamp_agreed(store: Store, oid: int) -> None:
    """Merkt sich, für wie viele Stück der vereinbarte Preis gilt (aktuelle Summe der Positionen)."""
    with store._lock, store._conn:
        store._conn.execute("UPDATE orders SET agreed_qty = CASE WHEN agreed_price IS NULL THEN NULL ELSE ? END WHERE id = ?",
                            (total_qty(store, oid) or None, oid))


def agreed_info(o: dict[str, Any]) -> dict[str, Any] | None:
    """Vereinbarter Preis (immer Gesamtpreis): Stückzahl jetzt, Stückpreis und ob sich die Stückzahl seit der
    Vereinbarung geändert hat (then = Stückzahl damals, scaled = Preis bei gleichem Stückpreis)."""
    p = o.get("agreed_price")
    if p is None or o.get("gift"):
        return None
    qty = sum(i["qty"] for i in o.get("items") or [])
    then = o.get("agreed_qty")
    info: dict[str, Any] = {"price": p, "qty": qty, "each": round(p / qty, 2) if qty else None, "then": then, "scaled": None}
    if then and qty and then != qty and o.get("state") not in ("billed", "archived"):
        info["scaled"] = round(p / then * qty, 2)
    return info


def fix_agreed(store: Store, oid: int, scale: bool) -> None:
    """Nach geänderter Stückzahl: Preis mitwachsen lassen (gleicher Stückpreis) oder als Gesamtpreis bestätigen."""
    o = order(store, oid)
    info = agreed_info(o) if o else None
    if not info:
        return
    if scale and info["scaled"] is not None:
        with store._lock, store._conn:
            store._conn.execute("UPDATE orders SET agreed_price = ? WHERE id = ?", (info["scaled"], oid))
    stamp_agreed(store, oid)


def save_order(store: Store, oid: int, **f: Any) -> None:
    allowed = {k: v for k, v in f.items() if k in ("customer_id", "title", "due", "agreed_price", "note", "closed", "gift")}
    if "gift" in allowed:
        allowed["gift"] = 1 if allowed["gift"] else None
        if allowed["gift"]:
            allowed["agreed_price"] = None
    if "due" in allowed:
        allowed["due"] = _due(allowed["due"])
    if "title" in allowed:
        allowed["title"] = (allowed["title"] or "").strip()[:120] or None
    if not allowed:
        return
    sets = ", ".join(f"{k} = ?" for k in allowed)
    old = store._conn.execute("SELECT agreed_price, agreed_qty FROM orders WHERE id = ?", (oid,)).fetchone()
    with store._lock, store._conn:
        store._conn.execute(f"UPDATE orders SET {sets} WHERE id = ?", [*allowed.values(), oid])
    # neuer oder geänderter Preis gilt für die Stückzahl von jetzt
    if "agreed_price" in allowed and (old is None or old[1] is None or old[0] != allowed["agreed_price"]):
        stamp_agreed(store, oid)
    if "customer_id" in allowed and allowed["customer_id"]:
        ids = [r[0] for r in store._conn.execute(
            "SELECT j.id FROM jobs j JOIN order_items i ON i.id = j.order_item_id WHERE i.order_id = ?", (oid,))]
        store.assign_customer(ids, allowed["customer_id"])


# ---- Privat, Priorität, Pause ------------------------------------------------------

PRIO = {1: N_("🔥 Eilig"), 0: N_("Normal"), -1: N_("💤 Wenn Zeit")}


def is_private(o: dict[str, Any]) -> bool:
    """Privat = ohne Kunde (z. B. für den Vorrat) oder Kunde mit „Keine Abrechnung“ (Eigenbedarf). Ein 🎁 Geschenk
    folgt seinem Kunden: an einen echten Kunden bleibt es bei den Kunden."""
    return not o.get("customer_id") or bool(o.get("customer_nobill"))


def prio_rank(o: dict[str, Any]) -> int:
    """Sortierstufe: 0 = 🔥 Eilig, 1 = normal, 2 = 💤 Wenn Zeit."""
    p = o.get("priority") or 0
    return 0 if p > 0 else 2 if p < 0 else 1


def pause_active(o: dict[str, Any], today: date | None = None) -> bool:
    """⏸️ Wartet: gesetzt und noch nicht vorbei. Endet von selbst am Tag „ab“ oder sobald ein Druck des Auftrags
    nach dem Pausieren gestartet ist (dann ist das Material offenbar da)."""
    since = o.get("paused_at")
    if not since:
        return False
    until = o.get("pause_until")
    if until:
        try:
            if date.fromisoformat(str(until)[:10]) <= (today or date.today()):
                return False
        except ValueError:
            pass
    return not any((j.get("start_ts") or 0) > since for i in o.get("items") or [] for j in i.get("jobs") or [])


def set_priority(store: Store, oid: int, prio: int) -> None:
    val = 1 if prio > 0 else -1 if prio < 0 else None
    with store._lock, store._conn:
        store._conn.execute("UPDATE orders SET priority = ? WHERE id = ?", (val, oid))


def set_pause(store: Store, oid: int, reason: Any = None, until: Any = None) -> None:
    """Auftrag pausieren (⏸️ Wartet), Grund frei (vorbelegt „Filament“), optional ab welchem Tag es weitergeht."""
    why = str(reason or "").strip()[:60] or t("Filament")
    with store._lock, store._conn:
        store._conn.execute("UPDATE orders SET paused_at = ?, pause_reason = ?, pause_until = ? WHERE id = ?",
                            (time.time(), why, _due(until), oid))


def set_planned(store: Store, oid: int, on: bool) -> None:
    """Auftrag im Drucker-Zeitstrahl einplanen (Kalender → Drucker) bzw. wieder herausnehmen."""
    with store._lock, store._conn:
        store._conn.execute("UPDATE orders SET planned = ? WHERE id = ?", (1 if on else None, oid))


def resume(store: Store, oid: int) -> None:
    with store._lock, store._conn:
        store._conn.execute("UPDATE orders SET paused_at = NULL, pause_reason = NULL, pause_until = NULL WHERE id = ?", (oid,))


def add_item(store: Store, oid: int, model_id: int | None, name: str | None, qty: int, **extra: Any) -> int:
    """Position anlegen. extra: url, n_plates, per_plate, est_min, est_g, est_cost (alles optional)."""
    iid = _add_item(store, oid, model_id, name, qty)
    f = {k: v for k, v in extra.items() if v not in (None, "")}
    if f.get("n_plates"):
        f["n_plates"] = max(1, min(int(f["n_plates"]), _plates.MAX_PLATES))
        if not model_id:
            f["by_plate"] = 1 if f["n_plates"] > 1 else None
    if f:
        cur = store._conn.execute("SELECT url FROM order_items WHERE id = ?", (iid,)).fetchone()
        if cur and cur["url"] and "url" in f:  # Modell war schon im Auftrag: vorhandenen Link behalten
            f.pop("url")
        set_item(store, iid, **f)
    return iid


def clean_url(v: Any) -> str | None:
    u = str(v or "").strip()
    if not u:
        return None
    if not u.lower().startswith(("http://", "https://")):
        u = "https://" + u
    return u[:500]


def parse_minutes(v: Any) -> float | None:
    """Druckzeit „1:30“, „1,5“ (Stunden) oder „90 min“ → Minuten."""
    s = str(v or "").strip().lower().replace(",", ".")
    if not s:
        return None
    m = re.fullmatch(r"(\d+):(\d{1,2})(?:\s*h)?", s)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(min|m)", s)
    if m:
        return float(m.group(1))
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(h|std)?", s)
    if m:
        return float(m.group(1)) * 60
    return None


def _add_item(store: Store, oid: int, model_id: int | None, name: str | None, qty: int) -> int:
    if model_id and not store._conn.execute("SELECT 1 FROM models WHERE id = ?", (model_id,)).fetchone():
        model_id = None
    qty = max(1, min(int(qty or 1), 9999))
    if model_id:  # gleiches Modell schon im Auftrag: Stückzahl erhöhen
        r = store._conn.execute("SELECT id, qty FROM order_items WHERE order_id = ? AND model_id = ?", (oid, model_id)).fetchone()
        if r:
            set_item(store, r["id"], qty=r["qty"] + qty)
            return int(r["id"])
    by_plate = 1 if _plates.has_plates(store, model_id) else None
    with store._lock, store._conn:
        cur = store._conn.execute(
            "INSERT INTO order_items (order_id, model_id, name, qty, by_plate, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (oid, model_id, None if model_id else (name or "").strip()[:120] or t("Position"), qty, by_plate, time.time()))
        return int(cur.lastrowid)


def set_item(store: Store, item_id: int, **f: Any) -> None:
    allowed = {k: v for k, v in f.items() if k in ("qty", "adjust", "name", "model_id", "est_min", "est_g", "est_cost", "per_plate", "by_plate", "n_plates", "url", "local_path",
                                                          "slicer_file", "slicer_keep", "thumb")}
    if "qty" in allowed:
        allowed["qty"] = max(1, min(int(allowed["qty"] or 1), 9999))
    if not allowed:
        return
    sets = ", ".join(f"{k} = ?" for k in allowed)
    with store._lock, store._conn:
        store._conn.execute(f"UPDATE order_items SET {sets} WHERE id = ?", [*allowed.values(), item_id])


ITEM_COPY = ("model_id", "name", "qty", "est_min", "est_g", "per_plate", "by_plate", "n_plates", "url", "local_path", "est_cost", "calc",
             "slicer_file", "thumb")


def copy_order(store: Store, oid: int, customer_id: int | None, title: str | None = None) -> int | None:
    """„↻ Nochmal“: neuer Auftrag mit denselben Positionen (Stückzahl, Platten, Schätzung, Link, Teile, Farben,
    Auswahl pro Satz). Nicht mit: Drucke, Zahlungen, Termin, vereinbarter Preis und eine behaltene Slicer-Datei
    (die gehört weiter zum alten Auftrag; der Dateiname bleibt für die Zuordnung)."""
    o = store._conn.execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
    if not o:
        return None
    new = create_order(store, customer_id, title if title is not None else o["title"], None, None, o["note"], gift=bool(o["gift"]))
    set_work(store, new, prep_min=o["prep_min"], post_min=o["post_min"], post_once=o["post_once"])  # ⏱ Arbeit kommt mit
    have = {r["name"] for r in store._conn.execute("PRAGMA table_info(order_items)")}
    cols = [c for c in ITEM_COPY if c in have]
    pi_cols = [r["name"] for r in store._conn.execute("PRAGMA table_info(plate_info)") if r["name"] not in ("id", "item_id", "model_id")]
    with store._lock, store._conn:
        for it in store._conn.execute("SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (oid,)).fetchall():
            row = {c: it[c] for c in cols}
            if row["model_id"] and not store._conn.execute("SELECT 1 FROM models WHERE id = ?", (row["model_id"],)).fetchone():
                row["model_id"] = None
            if not row["model_id"] and not row["name"]:
                row["name"] = t("Position")
            vals = list(row.values())
            cur = store._conn.execute(f"INSERT INTO order_items (order_id, {', '.join(cols)}, created_at) VALUES (?, {', '.join('?' for _ in cols)}, ?)",
                                      (new, *vals, time.time()))
            iid = int(cur.lastrowid)
            store._conn.execute(f"INSERT INTO plate_info (item_id, {', '.join(pi_cols)}) SELECT ?, {', '.join(pi_cols)} "
                                "FROM plate_info WHERE item_id = ?", (iid, it["id"]))
            store._conn.execute("INSERT INTO plate_colors (item_id, plate, colors) SELECT ?, plate, colors FROM plate_colors WHERE item_id = ?",
                                (iid, it["id"]))
            # Auswahl pro Satz übernehmen, „aus Vorrat“ nicht (der Vorrat von damals ist verbraucht)
            store._conn.execute("INSERT INTO plate_cells (item_id, set_no, plate, state) SELECT ?, set_no, plate, state FROM plate_cells "
                                "WHERE item_id = ? AND state != 'stock'", (iid, it["id"]))
    return new


def delete_item(store: Store, item_id: int) -> None:
    _plates.forget_item(store, item_id)
    _alloc.forget_items(store, [item_id])
    with store._lock, store._conn:
        store._conn.execute("UPDATE jobs SET order_item_id = NULL WHERE order_item_id = ?", (item_id,))
        store._conn.execute("DELETE FROM order_items WHERE id = ?", (item_id,))


def delete_order(store: Store, oid: int) -> None:
    """Auftrag löschen: Drucke bleiben, sind danach nur keinem Auftrag mehr zugeordnet."""
    its = [r["id"] for r in store._conn.execute("SELECT id FROM order_items WHERE order_id = ?", (oid,)).fetchall()]
    for iid in its:
        _plates.forget_item(store, iid)
    _alloc.forget_items(store, its)
    with store._lock, store._conn:
        store._conn.execute("UPDATE jobs SET order_item_id = NULL WHERE order_item_id IN (SELECT id FROM order_items WHERE order_id = ?)", (oid,))
        store._conn.execute("DELETE FROM order_items WHERE order_id = ?", (oid,))
        store._conn.execute("DELETE FROM orders WHERE id = ?", (oid,))


def link(store: Store, job_id: int, item_id: int | None, state: str = "confirmed") -> bool:
    """Druck einer Position zuordnen (None = lösen). Der Druck bekommt den Kunden des Auftrags."""
    job = store._conn.execute("SELECT id, kind FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not job or job["kind"]:
        return False
    cid = None
    if item_id is not None:
        r = store._conn.execute("SELECT o.customer_id FROM order_items i JOIN orders o ON o.id = i.order_id WHERE i.id = ?",
                                (item_id,)).fetchone()
        if not r:
            return False
        cid = r[0]
    with store._lock, store._conn:
        store._conn.execute("UPDATE jobs SET order_item_id = ?, order_state = ?, order_cands = NULL WHERE id = ?",
                            (item_id, state if item_id is not None else "none", job_id))
        # Teile, die am Druck ohne Auftrag eingetragen waren, gelten nicht mehr: im Auftrag zählen dessen Teile.
        # War nur ein Teil misslungen, ist es wieder die ganze Platte, bis du dort die guten Teile wählst.
        store._conn.execute("UPDATE jobs SET scrap = CASE WHEN fail_parts IS NOT NULL THEN 1 ELSE scrap END, fail_names = NULL, "
                            "fail_parts = NULL, fail_share = NULL, fail_src = NULL WHERE id = ? AND fail_names IS NOT NULL", (job_id,))
    if cid:
        store.assign_customer([job_id], cid)
    if item_id is not None:
        _prefill(store, job_id, item_id)
        adopt_models(store)
    return True


def _prefill(store: Store, job_id: int, item_id: int) -> None:
    """Stück pro Platte vorbelegen, wenn am Druck noch keine Stückzahl steht; Projektlink der Position übernehmen."""
    j = store._conn.execute("SELECT quantity, model_id, gcode_plate, project_url, local_path FROM jobs WHERE id = ?", (job_id,)).fetchone()
    it = store._conn.execute("SELECT i.model_id, i.per_plate, i.url, i.local_path, i.name, m.name AS model_name FROM order_items i "
                             "LEFT JOIN models m ON m.id = i.model_id WHERE i.id = ?", (item_id,)).fetchone()
    if j and it and it["url"] and not j["project_url"]:
        store.update(job_id, project_url=it["url"], project_title=it["name"] or it["model_name"])
    if j and it and it["local_path"] and not j["local_path"]:
        store.update(job_id, local_path=it["local_path"])
    if not j or j["quantity"] is not None:
        return
    mid = j["model_id"] or (it["model_id"] if it else None)
    pp = per_plate(store, mid, j["gcode_plate"]) if mid else (it["per_plate"] if it else None)
    if pp and pp > 1:
        store.update(job_id, quantity=int(pp))


def per_plate(store: Store, model_id: int | None, plate: int | None = None) -> int | None:
    """Stück pro Platte vom letzten guten Druck des Modells, bei bekannter Plattennummer von dieser Platte."""
    if not model_id:
        return None
    if plate:
        ps = _plates.plate_stats(store, model_id).get(int(plate))
        if ps:
            return ps["pieces"]
    return (model_stats(store, [model_id]).get(model_id) or {}).get("per_plate")


def adopt_models(store: Store) -> None:
    """Freitext-Position bekommt das Modell, sobald ihr erster Druck einem Modell zugeordnet ist.

    Hat die Position mehrere Platten, nur von einem Druck aus ihrer Slicer-Datei bzw. einem Modell gleichen Namens:
    ein einzeln gedrucktes Teil („…_Beine“) ist nicht der ganze Satz."""
    rows = store._conn.execute(
        "SELECT i.id, i.name, i.slicer_file, i.n_plates, (SELECT COUNT(*) FROM plate_info p WHERE p.item_id = i.id) AS np "
        "FROM order_items i WHERE i.model_id IS NULL").fetchall()
    for r in rows:
        jobs = store._conn.execute(
            "SELECT j.model_id, j.gcode_file, m.name AS model_name FROM jobs j JOIN models m ON m.id = j.model_id "
            "WHERE j.order_item_id = ? AND j.kind IS NULL AND j.model_state IN ('auto', 'confirmed', 'new') ORDER BY j.start_ts",
            (r["id"],)).fetchall()
        multi = (r["np"] or 0) > 1 or (r["n_plates"] or 0) > 1 or bool(r["slicer_file"])
        mid = None
        for j in jobs:
            if not multi or _whole(r, j["gcode_file"], j["model_name"]):
                mid = j["model_id"]
                break
        if not mid:
            continue
        with store._lock, store._conn:
            store._conn.execute("UPDATE order_items SET model_id = ? WHERE id = ?", (mid, r["id"]))
        _plates.adopt(store, r["id"], mid)


def _whole(item: Any, gcode_file: Any, model_name: Any) -> bool:
    """Steht dieser Druck bzw. dieses Modell für die ganze Position (gleiche Slicer-Datei oder gleicher Name)?"""
    from . import models as mdl

    if item["slicer_file"] and same_file(item["slicer_file"], gcode_file):
        return True
    a, b = mdl.normalize(item["name"]), mdl.normalize(model_name)
    return bool(a) and bool(b) and (a == b or same_file(item["slicer_file"], model_name))


def repair_adopted(store: Store) -> None:
    """Einmalig: Positionen mit eigener Slicer-Datei, die das Modell eines einzeln gedruckten Teils übernommen hatten,
    wieder zu Freitext machen; ihre Platten kommen vom Modell zurück an die Position."""
    if store.settings().get("repair_adopt_v95"):
        return
    rows = store._conn.execute(
        "SELECT i.id, i.name, i.slicer_file, i.model_id, m.name AS model_name FROM order_items i JOIN models m ON m.id = i.model_id "
        "WHERE i.slicer_file IS NOT NULL AND i.slicer_file != ''").fetchall()
    for r in rows:
        files = [x[0] for x in store._conn.execute(
            "SELECT gcode_file FROM jobs WHERE order_item_id = ? AND model_id = ?", (r["id"], r["model_id"]))]
        if any(_whole(r, f, r["model_name"]) for f in files) or _whole(r, None, r["model_name"]):
            continue
        others = store._conn.execute("SELECT COUNT(*) FROM order_items WHERE model_id = ? AND id != ?",
                                     (r["model_id"], r["id"])).fetchone()[0]
        with store._lock, store._conn:
            cols = [c["name"] for c in store._conn.execute("PRAGMA table_info(plate_info)") if c["name"] not in ("id", "model_id", "item_id")]
            cl = ", ".join(cols)
            store._conn.execute(f"INSERT INTO plate_info (item_id, model_id, {cl}) SELECT ?, NULL, {cl} FROM plate_info WHERE model_id = ?",
                                (r["id"], r["model_id"]))
            if not others:
                store._conn.execute("DELETE FROM plate_info WHERE model_id = ?", (r["model_id"],))
            store._conn.execute("UPDATE order_items SET model_id = NULL WHERE id = ?", (r["id"],))
    store.set_setting("repair_adopt_v95", "1")


def candidates(store: Store, o: dict[str, Any], limit: int = 12, q: str | None = None) -> list[dict[str, Any]]:
    """Drucke ohne Auftrag zum Zuordnen: passendes Modell zuerst, dann gleicher Kunde, dann die neuesten.
    Mit Suche ``q`` (Name, Datei oder PL-Nummer) auch ältere Drucke."""
    mids = [i["model_id"] for i in o["items"] if i["model_id"]] or [-1]
    marks = ", ".join("?" for _ in mids)
    where, args = "jobs.start_ts >= ?", [o["created_at"] - 60 * 86400]
    q = (q or "").strip()
    if q:
        like = "%" + q.replace("%", "").replace("_", "\\_") + "%"
        where, args = ("(jobs.task_name LIKE ? ESCAPE '\\' OR jobs.gcode_file LIKE ? ESCAPE '\\' OR jobs.code LIKE ? ESCAPE '\\')",
                       [like, like, like.replace("PL-", "").replace("pl-", "")])
        limit = max(limit, 40)
    rows = store._conn.execute(
        f"SELECT jobs.id, jobs.code, jobs.task_name, jobs.gcode_file, jobs.gcode_plate, jobs.parts, jobs.start_ts, jobs.state, jobs.quantity, "
        f"jobs.printer, jobs.printer_name, jobs.model_id, jobs.image, jobs.customer_id, {Store.SCRAP_SQL} AS is_scrap FROM jobs "
        f"WHERE jobs.kind IS NULL AND jobs.order_item_id IS NULL AND {where} "
        f"ORDER BY (jobs.state != 'done') DESC, (jobs.model_id IN ({marks})) DESC, (jobs.customer_id IS NOT NULL AND jobs.customer_id = ?) DESC, jobs.start_ts DESC LIMIT ?",
        [*args, *mids, o.get("customer_id") or -1, limit]).fetchall()
    return [dict(r) for r in rows]


def guess_plate(store: Store, item: dict[str, Any], job: dict[str, Any]) -> int | None:
    """Welche Platte der Position ist dieser Druck? Plattenname im Druck- oder Dateinamen („…_Beine“ → „Beine“),
    sonst die Teile des Drucks, wenn sie zu den Platten passen."""
    from . import parts as _parts

    sm = item.get("pl")
    if not sm:
        return None
    nums = [p["plate"] for p in sm["plates"]]
    best = _plates.name_plate(sm["plates"], job)
    if best:
        return best
    if same_file(item.get("slicer_file"), job.get("gcode_file")) or (item.get("model_id") and item["model_id"] == job.get("model_id")):
        cols = [c for c in _parts.job_cols(job, _parts.context(store, item.get("model_id")))[0] if c in nums]
        if len(cols) == 1:
            return cols[0]
    return None


def target_select(store: Store, items: list[dict[str, Any]], job: dict[str, Any], pre: str | None = None,
                  with_order: bool = False) -> str:
    """Auswahl Position (und bei „pro Platte“ die Platte) für einen Druck: Wert „item“ oder „item:platte“."""
    if not pre:
        for i in items:
            if i["model_id"] and i["model_id"] == job.get("model_id"):
                pre = str(i["id"])
                break
        for i in items:
            g = guess_plate(store, i, job)
            if g:
                pre = f'{i["id"]}:{g}'
                break
        pre = pre or (str(items[0]["id"]) if items else "")
    out = ""
    for i in items:
        lab = i["label"]
        if with_order and i.get("order"):
            lab = f'{i["order"].get("title") or t("Auftrag")} · {i["order"].get("customer_name") or t("ohne Kunde")} – {lab}'
        opt = lambda v, txt: f'<option value="{v}"{" selected" if v == pre else ""}>{e(txt)}</option>'  # noqa: E731
        if i.get("pl"):
            out += f'<optgroup label="{e(lab)}">' + opt(str(i["id"]), t("Platte automatisch"))
            out += "".join(opt(f'{i["id"]}:{p["plate"]}', t("Platte {n}: {name}", n=p["plate"], name=p["name"]) + _parts_hint(p)) for p in i["pl"]["plates"])
            out += "</optgroup>"
        else:
            out += opt(str(i["id"]), lab)
    return f'<select name="target" aria-label="{e(t("Position und Platte"))}">{out}</select>'


def _pick_cards(store: Store, job: dict[str, Any], orders_: list[dict[str, Any]], good_ids: set[int],
                pre: str) -> str:
    """Karten der Auftragsauswahl am Druck: Auftrag mit Kunde, Stand und Fortschritt, Positionen (bei „pro Platte“
    die Platten) als Chips zum Antippen – echte Radioknöpfe, funktioniert ohne Skript."""
    html = ""
    for o in orders_:
        st = o["state"]
        done = sum(min(i["done"], i["qty"]) for i in o["items"])
        need = sum(i["qty"] for i in o["items"])
        key = " ".join([o.get("title") or "", o.get("customer_name") or ""] + [i["label"] for i in o["items"]]).lower()
        who = o.get("customer_name") or t("ohne Kunde")
        sub = " · ".join(x for x in ["👤 " + who, fmt_date(o.get("created_at"), "date_s")] if x)
        chips = ""
        for i in o["items"]:
            hit = i["id"] in good_ids
            prog = f'<small>{i["done"]}/{i["qty"]}</small>'

            def chip(v: str, txt: str, cls: str = "", tip: str = "") -> str:
                return (f'<label class="ji{cls}{" same" if hit else ""}"{f" title={chr(34)}{e(tip)}{chr(34)}" if tip else ""}><input type="radio" name="target" value="{v}"'
                        f'{" checked" if v == pre else ""}><span>{e(txt)}</span>{prog if not cls else ""}</label>')
            if i.get("pl"):
                chips += (f'<div class="jpl"><span class="jpln">{e(i["label"])} {prog}</span>' + chip(str(i["id"]), t("Platte automatisch"), " pl")
                          + "".join(chip(f'{i["id"]}:{p["plate"]}', t("Platte {n}: {name}", n=p["plate"], name=p["name"]), " pl", _parts_tip(p))
                                    for p in i["pl"]["plates"]) + '</div>')
            else:
                chips += chip(str(i["id"]), i["label"])
        cls = " same" if any(i["id"] in good_ids for i in o["items"]) else ""
        pill = f'<span class="jst {st}">{"✓ " if st == "done" else ""}{e(t(STATES[st]) if st != "done" else t("Fertig"))} · {done}/{need}</span>'
        html += (f'<div class="jg{cls}{" fin" if st == "done" else ""}" data-k="{e(key)}"><div class="jh"><b>{e(o.get("title") or t("Auftrag"))}</b>{pill}'
                 f'<small>{e(sub)}</small></div>{chips}</div>')
    return html


def job_link_box(store: Store, job: dict[str, Any]) -> str:
    """Druck-Details: „📋 Zu Auftrag …“ – neuer Auftrag aus diesem Druck oder ein vorhandener Auftrag zum Zuordnen
    eines Drucks ohne Auftrag. Offene Aufträge als Karten (passendes Modell und Kunde des Drucks zuerst, vorausgewählt),
    fertige darunter eingeklappt. Ohne Aufträge nur der Knopf „📋 Neuer Auftrag“."""
    if job.get("kind") or job.get("order_item_id"):
        return ""
    new_btn = (f'<form method="post" action="orders/from_job" class="jnew"><input type="hidden" name="job" value="{job["id"]}">'
               f'<button class="btn sm{{cls}}" title="{e(t("Legt einen Auftrag mit Name, Kunde, Modell-Link und Platte dieses Drucks an und ordnet den Druck zu."))}">'
               f'{{label}}</button></form>')
    orders_ = [o for o in all_orders(store) if o["state"] in ("open", "running", "done") and o["items"]]
    if not orders_:
        return new_btn.replace("{cls}", "").replace("{label}", "📋 " + e(t("Neuer Auftrag")))
    good = matches(store, job, [{**i, "order": o} for o in orders_ if o["state"] != "done" for i in o["items"]])
    good_ids = {i["id"] for i in good}
    cust = job.get("customer_id")
    model_hit = {i["order_id"] for i in good}

    def rank(o: dict[str, Any]) -> tuple:
        return (o["id"] not in model_hit, not (cust and o.get("customer_id") == cust), -(o.get("created_at") or 0))
    live = sorted([o for o in orders_ if o["state"] != "done"], key=rank)
    fin = sorted([o for o in orders_ if o["state"] == "done"], key=rank)
    # Vorauswahl: passende Position im besten Auftrag (Platte erraten), sonst nichts – lieber bewusst tippen
    pre = ""
    if live and live[0]["id"] in model_hit:
        it = next(i for i in good if i["order_id"] == live[0]["id"])
        g = guess_plate(store, it, job)
        pre = f'{it["id"]}:{g}' if g else str(it["id"])
    cards = _pick_cards(store, job, live, good_ids, pre)
    if fin:
        cards += (f'<details class="jfin"><summary>{e(t("Fertige Aufträge ({n})", n=len(fin)))}</summary>'
                  f'<small class="muted">{e(t("Schon komplett gedruckt – ein weiterer Druck zählt als Extra-Stück."))}</small>'
                  + _pick_cards(store, job, fin, good_ids, pre) + '</details>')
    search = (f'<input type="search" class="jq" placeholder="{e(t("Auftrag, Kunde oder Modell suchen …"))}" aria-label="{e(t("Auftrag suchen"))}" '
              "oninput=\"const w=this.value.trim().toLowerCase().split(/\\s+/).filter(Boolean),f=this.form;"
              "f.querySelectorAll('.jg').forEach(g=>g.hidden=!w.every(x=>g.dataset.k.includes(x)));"
              "const d=f.querySelector('.jfin');if(d&&w.length)d.open=true\">") if len(orders_) > 5 else ""
    return (f'<details class="jord"><summary class="btn sm">📋 {e(t("Zu Auftrag …"))}</summary><div class="jordf">'
            + new_btn.replace("{cls}", " primary").replace("{label}", "＋ " + e(t("Neuer Auftrag aus diesem Druck")))
            + f'<span class="jor muted">{e(t("oder einem vorhandenen Auftrag zuordnen:"))}</span>'
            f'<form method="post" action="orders/answer" class="jordg"><input type="hidden" name="job" value="{job["id"]}">'
            f'<input type="hidden" name="back" value="job?id={job["id"]}">{search}<div class="jlist">{cards}</div>'
            f'<small class="muted">{e(t("🧩 = passt zu diesem Druck. Der Druck bekommt den Kunden des Auftrags."))}</small>'
            f'<button class="btn sm primary">{e(t("Zuordnen"))}</button></form></div></details>')


def from_job(store: Store, job_id: int) -> int | None:
    """„📋 Neuer Auftrag aus diesem Druck“ (laufend oder fertig): Auftrag mit einer Position anlegen – Modell bzw.
    Name, Kunde, Projektlink und Slicer-Dateiname kommen vom Druck – und den Druck gleich zuordnen, bei Modellen mit
    Platten auf die passende Platte. Weitere Platten derselben Datei landen danach von selbst im Auftrag."""
    job = store.get(job_id)
    if not job or job.get("kind") or job.get("order_item_id"):
        return None
    mid = job.get("model_id")
    if mid and not store._conn.execute("SELECT 1 FROM models WHERE id = ?", (mid,)).fetchone():
        mid = None
    mname = store._conn.execute("SELECT name FROM models WHERE id = ?", (mid,)).fetchone()[0] if mid else None
    name = (job.get("project_title") or mname or job.get("task_name") or t("Position")).strip()
    oid = create_order(store, job.get("customer_id"), name, gift=bool(job.get("gift")))
    qty = 1 if _plates.has_plates(store, mid) else int(job.get("quantity") or 1)
    iid = add_item(store, oid, mid, job.get("task_name") or name, qty, url=clean_url(job.get("project_url")),
                   per_plate=qty if qty > 1 else None)  # „4 Stück“ auf einer Platte = 1 Platte, nicht 4
    if job.get("gcode_file"):
        set_item(store, iid, slicer_file=job["gcode_file"])
    o = order(store, oid)
    item = next((i for i in (o or {}).get("items", []) if i["id"] == iid), None)
    plate = guess_plate(store, item, job) if item else None
    if not plate and item and item.get("pl") and str(job.get("gcode_plate") or "").isdigit():
        nums = {p["plate"] for p in item["pl"]["plates"]}
        plate = int(job["gcode_plate"]) if int(job["gcode_plate"]) in nums else None
    link_to(store, job_id, iid, plate)
    return oid


def parse_target(v: Any) -> tuple[int | None, int | None]:
    m = re.fullmatch(r"(\d+)(?::(\d+))?", str(v or ""))
    return (int(m[1]), int(m[2]) if m[2] else None) if m else (None, None)


def link_to(store: Store, job_id: int, item_id: int, plate: int | None) -> bool:
    """Zuordnen und, wenn gewählt, die Platte als Teile des Drucks festlegen."""
    from . import parts as _parts

    if not link(store, job_id, item_id):
        return False
    if plate:
        _parts.set_job(store, job_id, [plate])
    return True


# ---- ✂ Stück eines Drucks verteilen (andere Aufträge, Vorrat), siehe app/alloc.py --------

def item_stock(store: Store, o: dict[str, Any], i: dict[str, Any]) -> dict[str, Any] | None:
    """Für die Positionszeile: wie viele Stück ihrer Drucke in den Vorrat bzw. an andere Aufträge gehen."""
    stock = away = 0
    for j in i["jobs"]:
        if j.get("alloc_item"):
            continue
        for r in j.get("dist") or []:
            if r["item_id"]:
                away += r["qty"]
            else:
                stock += r["qty"]
    return {"stock": stock, "away": away} if stock or away else None


def _dist_ctl(store: Store, j: dict[str, Any], i: dict[str, Any], act: str, labels: dict[int, str],
              opts: list[dict[str, Any]]) -> str:
    """✂ an einer Druckzeile: Stück des Drucks auf diesen Auftrag, andere Aufträge und den Vorrat verteilen."""
    if j.get("state") != "done" or j.get("is_scrap") or i.get("pl"):
        return ""
    q = int(j.get("full_qty") or j.get("quantity") or 1)
    dist = j.get("dist") or []
    if q < 2 and not dist:
        return ""
    here = int(j.get("quantity") or 1)
    home = j.get("order_item_id")
    # Ziele außer dieser Position: Vorrat, Heimat (wenn hier ein Anteil), übrige Anteile
    dests: list[tuple[str, str, int]] = [("stock", "📦 " + t("Vorrat"), sum(r["qty"] for r in dist if not r["item_id"]))]
    if j.get("alloc_item") and home:
        dests.append((f"i{home}", labels.get(home) or t("Auftrag"), q - sum(r["qty"] for r in dist)))
    for r in dist:
        if r["item_id"] and r["item_id"] != i["id"]:
            dests.append((f"i{r['item_id']}", labels.get(r["item_id"]) or t("Auftrag"), r["qty"]))
    away = q - here
    tip = t("Stück dieses Drucks verteilen: in den Vorrat oder an einen anderen Auftrag. Jeder Auftrag zahlt nur sein Stück.")

    def stepper(name: str, v: int) -> str:
        return (f'<span class="ostkn"><button type="button" onclick="this.nextElementSibling.stepDown()">−</button>'
                f'<input type="number" name="{name}" min="0" max="{q}" value="{v}" inputmode="numeric" aria-label="{e(t("Stück"))}">'
                f'<button type="button" onclick="this.previousElementSibling.stepUp()">+</button></span>')

    # Ziel „anderer Auftrag“: Suchliste (Vorlage einmal pro Seite, siehe dist_picker), ohne schon verwendete Positionen
    ex = ",".join([str(i["id"])] + [k[1:] for k, _l, _v in dests if k.startswith("i")])
    new = (f'<div class="odpick" data-m="{j.get("model_id") or ""}" data-ex="{ex}"><b class="odt">{e(t("An anderen Auftrag"))}</b>'
           f'<div class="odbar"><input type="search" class="odq" placeholder="{e(t("Auftrag, Kunde oder Modell suchen …"))}" '
           f'aria-label="{e(t("Auftrag suchen"))}">{stepper("new_n", 1)}</div><div class="odslot"></div>'
           f'<input type="hidden" name="new_item" class="odv"></div>') if opts else ""
    rows = "".join(f'<label class="ostkr"><span>{e(lab)}</span>{stepper("d_" + k, v)}</label>' for k, lab, v in dests)
    return (f'<details class="ostk"><summary class="{"on" if away else ""}" title="{e(tip)}">✂{(" " + str(away)) if away else ""}</summary>'
            f'<form method="post" action="{act}" class="ostkf"><input type="hidden" name="do" value="dist"><input type="hidden" name="job" value="{j["id"]}">'
            f'<input type="hidden" name="item" value="{i["id"]}">'
            f'<b>{e(t("Stück verteilen"))}</b><small>{e(t("{n} Stk. gedruckt. Hier bleibt, was nicht verteilt ist.", n=q))}</small>'
            f'{rows}{new}<button class="btn sm primary">{e(t("Übernehmen"))}</button></form></details>')


def dist_picker(opts: list[dict[str, Any]]) -> str:
    """Vorlage der Auftragsliste für ✂ (einmal pro Seite): Aufträge mit Kunde und Datum, darunter ihre Positionen
    zum Antippen. Ohne Suche nur die letzten 8 Aufträge, gleiches Modell wie der Druck immer zuerst."""
    groups: dict[int, dict[str, Any]] = {}
    for c in opts:
        g = groups.setdefault(c["order_id"], {"c": c, "items": []})
        g["items"].append(c)
    html = ""
    for g in groups.values():
        c = g["c"]
        key = " ".join([c.get("title") or "", c.get("customer") or ""] + [x.get("label") or "" for x in g["items"]]).lower()
        sub = " · ".join(x for x in [("👤 " + c["customer"]) if c.get("customer") else "", fmt_date(c.get("created_at"), "date_s")] if x)
        html += (f'<div class="odg" data-k="{e(key)}"><div class="odh"><b>{e(c.get("title") or t("Auftrag"))}</b><small>{e(sub)}</small></div>'
                 + "".join(f'<button type="button" class="odi" data-id="{x["id"]}" data-m="{x.get("model_id") or ""}">{e(x.get("label") or t("Position"))}</button>'
                           for x in g["items"]) + '</div>')
    js = ("document.addEventListener('toggle',ev=>{const d=ev.target;if(!d.classList||!d.classList.contains('ostk')||!d.open)return;"
          "const p=d.querySelector('.odpick');if(!p||p.dataset.ok)return;p.dataset.ok=1;const s=p.querySelector('.odslot');"
          "s.append(document.getElementById('odtpl').content.cloneNode(true));const ex=(p.dataset.ex||'').split(','),m=p.dataset.m;"
          "s.querySelectorAll('.odi').forEach(b=>{if(ex.includes(b.dataset.id))b.remove();else if(m&&b.dataset.m===m){b.classList.add('same');b.closest('.odg').classList.add('same')}});"
          "s.querySelectorAll('.odg').forEach(g=>{if(!g.querySelector('.odi'))g.remove()});"
          "[...s.querySelectorAll('.odg.same')].reverse().forEach(g=>s.prepend(g));"
          "const q=p.querySelector('.odq'),more=s.querySelector('.odmore'),none=s.querySelector('.odnone');s.append(more,none);"
          "const f=()=>{const w=q.value.trim().toLowerCase().split(/\\s+/).filter(Boolean);let n=0,all=0;"
          "s.querySelectorAll('.odg').forEach(g=>{all++;const hit=w.every(x=>g.dataset.k.includes(x));const show=w.length?hit:n<8;g.hidden=!show;if(show)n++});"
          "none.hidden=n>0;more.hidden=!!w.length||all<=n;more.textContent=more.dataset.t.replace('{n}',all-n)};"
          "q.addEventListener('input',f);f();"
          "s.addEventListener('click',e=>{const b=e.target.closest('.odi');if(!b)return;s.querySelectorAll('.odi.on').forEach(x=>x.classList.remove('on'));"
          "b.classList.add('on');p.querySelector('.odv').value=b.dataset.id})},true);")
    return (f'<template id="odtpl">{html}<p class="odmore muted" data-t="{e(t("{n} ältere Aufträge – zum Finden suchen"))}"></p>'
            f'<p class="odnone muted" hidden>{e(t("Kein Auftrag gefunden."))}</p></template><script>{js}</script>')


def save_dist(store: Store, job_id: int, item_id: int, form: Any) -> str | None:
    """Formular von ✂: Werte d_stock / d_i<Position> / new_item+new_n, gesehen von Position ``item_id``."""
    j = store.get(job_id)
    if not j:
        return None
    q = int(j.get("quantity") or 1)
    home = j.get("order_item_id")
    num = lambda v: max(0, int(float(str(v or "0").replace(",", ".") or 0)))  # noqa: E731
    vals: dict[int | None, int] = {}
    for k in form.keys():
        if k == "d_stock":
            vals[None] = vals.get(None, 0) + num(form.get(k))
        elif k.startswith("d_i") and k[3:].isdigit():
            vals[int(k[3:])] = vals.get(int(k[3:]), 0) + num(form.get(k))
    ni = str(form.get("new_item") or "")
    if ni.isdigit() and num(form.get("new_n")):
        vals[int(ni)] = vals.get(int(ni), 0) + num(form.get("new_n"))
    if item_id != home:  # hier ist ein Anteil: was nicht verteilt ist, bleibt hier; die Heimat bekommt ihren Wert
        vals[item_id] = q - sum(v for k, v in vals.items() if k != item_id)
        if vals[item_id] < 0:
            return t("Mehr verteilt als gedruckt ({n} Stk.).", n=q)
    return _alloc.set_dist(store, job_id, [{"item_id": k, "qty": v} for k, v in vals.items() if k != home])


def surplus(o: dict[str, Any]) -> int:
    """Mehr gedruckt als bestellt (nur Aufträge mit einer Position und Kunde): so viele Stück gehen in den Vorrat."""
    if len(o["items"]) != 1 or not o.get("customer_id") or o["items"][0].get("pl"):
        return 0
    i = o["items"][0]
    printed = sum((j.get("quantity") or 1) for j in i["jobs"] if j["state"] == "done" and not j["is_scrap"])
    return max(0, printed - i["qty"])


def stock_plan(store: Store, o: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Kalkulation „davon Vorrat“: welche Drucke (ganz oder teilweise) beim Abrechnen in den Vorrat gehen.

    Pro Platte mit Vorrat-Sätzen werden die neuesten fertigen Drucke dieser Platte genommen (erst die zusätzlichen, dann
    die der Sätze). Ein Druck ergibt ``spp`` Sätze dieser Teile; Teile pro Satz = Stückzahl ÷ spp. Gibt
    [{job, stock_pieces, order_pieces}] und Hinweise zurück."""
    from . import parts as _parts

    out: list[dict[str, Any]] = []
    notes: list[str] = []
    seen: set[int] = set()

    def take(jobs: list[dict[str, Any]], need: int, spp: int, name: str, check: Any = None) -> None:
        for j in jobs:
            if need <= 0:
                break
            if j["id"] in seen or j.get("is_scrap") or (check and not check(j)):
                continue
            qty = int(j.get("quantity") or 1)
            per = qty / spp
            v = min(need, spp)
            pieces = int(round(v * per))
            if pieces <= 0:
                continue
            seen.add(j["id"])
            need -= v
            out.append({"job": j, "stock_pieces": min(pieces, qty), "order_pieces": max(qty - pieces, 0)})
        if need > 0:
            notes.append(t("„{p}“: {n} Satz für den Vorrat noch nicht gedruckt", p=name, n=need) if need == 1 else
                         t("„{p}“: {n} Sätze für den Vorrat noch nicht gedruckt", p=name, n=need))

    for i in o["items"]:
        sm = i.get("pl")
        if not sm:
            # Eine Platte (Kalkulation mit „davon Vorrat“, Freitext-Position): die neuesten fertigen Drucke der Position
            row = None if i.get("model_id") else store._conn.execute(
                "SELECT stock, spp FROM plate_info WHERE item_id = ? AND stock > 0 AND "
                "(SELECT COUNT(*) FROM plate_info x WHERE x.item_id = plate_info.item_id) = 1", (i["id"],)).fetchone()
            if row:
                jobs = sorted((j for j in i["jobs"] if j["state"] == "done"), key=lambda j: -(j.get("start_ts") or 0))
                take(jobs, int(row["stock"]), max(1, int(row["spp"] or 1)), i["label"])
            continue
        ctx = _parts.context(store, i.get("model_id"))
        for p in sm["plates"]:
            need = p.get("stock") or 0
            if need <= 0:
                continue
            nr = p["plate"]
            jobs = list(reversed(sm["grid"].get("extra_jobs", {}).get(nr) or []))
            jobs += sorted((c["job"] for (sn, pn), c in sm["grid"]["cells"].items() if pn == nr and c["state"] == "done" and c.get("job")),
                           key=lambda j: -(j.get("start_ts") or 0))
            # Druck mit Teilen mehrerer Platten: nicht automatisch aufteilen
            take(jobs, need, max(1, p.get("spp") or 1), p["name"],
                 lambda j, nr=nr: not (cols := list(_parts.job_cols(j, ctx)[0])) or cols == [nr])
    return out, notes


def bill(store: Store, oid: int, stock: bool = False) -> tuple[int | None, str | None]:
    """„Zur Abrechnung“: Drucke zum Projekt zusammenfassen (ein einzelner Druck bleibt einzeln), vereinbarter
    Preis wird Endpreis. Mit ``stock`` geht der Überschuss in den Vorrat: Der Kunde bekommt einen Anteil mit der
    bestellten Stückzahl. Gibt (Projekt-/Druck-ID, Fehlermeldung) zurück."""
    o = order(store, oid)
    if not o:
        return None, None
    jobs = [j for i in o["items"] for j in i["jobs"]]
    if not jobs:
        return None, t("Noch kein Druck zugeordnet.")
    if any(j["state"] != "done" for j in jobs):
        return None, t("Ein Druck läuft noch.")
    # ✂ verteilte Drucke (app/alloc.py): bekommen nach dem Abrechnen nur ihren Anteil im Projekt
    portioned = {j["id"] for j in jobs if j.get("alloc_item") or j.get("dist")}
    plan, stock_notes = stock_plan(store, o)
    planned = {x["job"]["id"] for x in plan if not x["job"].get("project_id") and not x["job"].get("split") and x["job"]["id"] not in portioned}
    plan = [x for x in plan if x["job"]["id"] in planned]
    jobs = [j for j in jobs if j["id"] not in planned and j["id"] not in portioned]  # Vorrat-Drucke kommen nicht (ganz) ins Projekt
    ids = sorted({j["id"] for j in jobs})
    projects = {j.get("project_id") for j in jobs}
    # Alles in den Vorrat (ohne Kunde): die Drucke werden ein Projekt, das ganz im Vorrat liegt
    all_stock = bool(plan) and not o.get("customer_id") and not any(x["order_pieces"] for x in plan) and all(j.get("is_scrap") for j in jobs)
    if all_stock:
        target: int | None = store.create_project(sorted(planned | set(ids)), name=o.get("title") or t("Auftrag"))
    elif not ids:
        target = store.new_project(o.get("title") or t("Auftrag"))
    elif len(ids) == 1 and not jobs[0].get("project_id") and not any(x["order_pieces"] for x in plan) and not portioned:
        target = ids[0]
    elif len(projects) == 1 and None not in projects:
        target = projects.pop()
    else:
        target = store.create_project(ids, name=o.get("title") or t("Auftrag"), customer_id=o.get("customer_id"))
    if not target:
        return None, t("Abrechnen hat nicht geklappt.")
    if o.get("customer_id"):
        store.assign_customer([target], o["customer_id"])
    if o.get("gift"):
        store.update(target, gift=1)
    elif o.get("agreed_price") is not None:
        store.update(target, final_price=o["agreed_price"])
    tj = store.get(target) or {}
    if tj.get("kind") == "project" and o["items"]:
        # Stückzahl = Summe der Positionen (Sätze bei „pro Platte“), damit „x von y übergeben“ zum Auftrag passt
        store.update(target, quantity=sum(i["qty"] for i in o["items"]))
    with store._lock, store._conn:
        store._conn.execute("UPDATE payments SET job_id = ? WHERE order_id = ? AND job_id = 0", (target, oid))
    notes: list[str] = list(stock_notes)
    if all_stock:
        if not any(i.get("pl") for i in o["items"]):  # eine Platte: Vorrat in Stück statt Durchgängen
            store.update(target, quantity=sum(int(x["job"].get("quantity") or 1) for x in plan))
        err = store.set_split(target, [])
        if err:
            log.warning("Auftrag %s in den Vorrat: %s", oid, err)
            notes.append(t("Nicht in den Vorrat gelegt: {e}", e=t(err)))
        plan = []
    tgt = store.get(target) or {}
    for x in plan:  # „davon Vorrat“: Druck aufteilen, Rest gehört zum Projekt des Auftrags
        jid = x["job"]["id"]
        rows = []
        if x["order_pieces"]:
            rows = [{"project_id": target, "qty": x["order_pieces"]}] if tgt.get("kind") == "project" else \
                   [{"customer_id": o.get("customer_id"), "qty": x["order_pieces"]}] if o.get("customer_id") else []
        err = store.set_split(jid, rows)
        if err:
            log.warning("Vorrat aus Auftrag %s: %s", oid, err)
            notes.append(t("Druck {c} nicht in den Vorrat gelegt: {e}", c=code_label(x["job"].get("code")), e=t(err)))
    for i in o["items"]:
        if i.get("pl") and i["pl"]["n_stock"]:
            notes += _plates.book_stock(store, i, o.get("customer_id"), free=bool(o.get("gift")) or o.get("agreed_price") is not None)
    extra = surplus(o) if stock else 0
    if extra:
        tj = store.get(target) or {}
        if tj.get("kind") == "project":
            store.update(target, quantity=o["items"][0]["qty"] + extra)
        err = store.set_split(target, [{"sid": None, "customer_id": o["customer_id"], "qty": o["items"][0]["qty"]}])
        if err:
            log.warning("Überschuss in den Vorrat: %s", err)
    _move_work(store, o, target)
    with store._lock, store._conn:
        store._conn.execute("UPDATE orders SET billed_job = ?, done_at = COALESCE(done_at, ?) WHERE id = ?", (target, time.time(), oid))
    for jid in sorted(portioned):  # jetzt abgerechnet: Anteil dieses Auftrags als Stück im Projekt
        err = _alloc.sync(store, jid)
        if err:
            notes.append(err)
    return target, ("; ".join(notes) or None)


# ---- ⏱ Arbeit am ganzen Auftrag ------------------------------------------------------------
# Liegt bis „Zur Abrechnung“ am Auftrag (orders.prep_min/post_min/post_once) und zählt dort in „Kosten bisher“,
# den geschätzten Preis und „Kosten im Detail“. Beim Abrechnen kommt sie in den Kasten „Arbeit & Zubehör“ des
# Projekts (bzw. Drucks) dazu, einmal (work_moved), danach ändert man sie dort.

def set_work(store: Store, oid: int, **f: Any) -> None:
    allowed = {k: v for k, v in f.items() if k in ("prep_min", "post_min", "post_once")}
    for k in ("prep_min", "post_min"):
        if k in allowed:
            allowed[k] = None if not allowed[k] or allowed[k] <= 0 else round(allowed[k], 2)
    if "post_once" in allowed:
        allowed["post_once"] = 1 if allowed["post_once"] else None
    if not allowed:
        return
    with store._lock, store._conn:
        store._conn.execute(f"UPDATE orders SET {', '.join(f'{k} = ?' for k in allowed)} WHERE id = ?", [*allowed.values(), oid])


def _move_work(store: Store, o: dict[str, Any], target: int) -> None:
    """Arbeit des Auftrags zur Arbeit des Projekts/Drucks addieren (Nachbearbeitung passend umgerechnet)."""
    ow = own_work(o)
    if o.get("work_moved") or not ow["min"]:
        return
    tj = store.get(target) or {}
    tq = tj.get("quantity") or 1
    f: dict[str, Any] = {}
    if ow["prep"]:
        f["prep_min"] = round((tj.get("prep_min") or 0) + ow["prep"], 2)
    if ow["post"]:
        total = ow["post"] if ow["once"] else ow["post"] * ow["qty"]
        if tj.get("post_min"):
            f["post_min"] = round(tj["post_min"] + (total if tj.get("post_once") else total / tq), 2)
        elif not ow["once"] and tq == ow["qty"]:
            f["post_min"], f["post_once"] = ow["post"], None
        else:
            f["post_min"], f["post_once"] = round(total, 2), 1
    if f:
        store.update(target, **f)
        _extras.refresh(store, target)
    with store._lock, store._conn:
        store._conn.execute("UPDATE orders SET work_moved = 1 WHERE id = ?", (o["id"],))


def work_box(store: Store, o: dict[str, Any]) -> str:
    """Box „⏱ Arbeit“ auf der Auftragsseite: dieselben Felder wie „Neu gedruckt“ und „Arbeit & Zubehör“."""
    ow = own_work(o)
    eur = lambda m: fmt_num(m / 60 * ow["rate"], 2, "€") if ow["rate"] else "–"  # noqa: E731
    head = (f' <small class="muted">{e(fmt_hours(ow["min"] / 60))}<span class="calc"> · {eur(ow["min"])}</span></small>'
            if ow["min"] else "")
    if o.get("work_moved"):
        b = o.get("billed") or {}
        where = (f'<a href="job?id={b["id"]}#zk">{e(b.get("task_name") or "")} · {e(code_label(b.get("code")))}</a>' if b.get("id")
                 else e(t("den Auftrag")))
        return (f'<div class="obox owkb" id="owk"><h3>⏱ {e(t("Arbeit"))}{head}</h3>'
                f'<p class="muted" style="margin:0;font-size:13px">{e(t("Beim Abrechnen übernommen. Ändern unter „Arbeit & Zubehör“ von:"))} {where}</p></div>')
    act = f'orders/{o["id"]}/work'
    all_sets = bool(o["items"]) and all(i.get("pl") for i in o["items"])
    unit = t("Satz") if all_sets else ("piece" if is_en() else "Stück")
    once = ow["once"]
    post_total = ow["post"] if once else ow["post"] * ow["qty"]
    post_sub = (t("einmalig für alles") if once else
                t("{m} × {n} {u} = {s}", m=fmt_input(round(ow["post"], 1)) + " min", n=ow["qty"],
                  u=t("Stk.") if is_en() and unit == "piece" else unit, s=fmt_input(round(post_total, 1)) + " min"))
    rate_hint = (t("Stundensatz {a} (Einstellungen → Arbeitszeit).", a=fmt_num(ow["rate"], 2, "€/h")) if ow["rate"]
                 else t("Noch kein Stundensatz: in den Einstellungen unter „Arbeitszeit“ eintragen."))
    rows = (f'<div class="zk owk"><div class="ar"><div class="l"><b>{e(t("Vorbereitung"))}</b><small>{e(t("einmalig für den ganzen Auftrag · Slicen, Platten, Drucke starten"))}</small></div>'
            f'{_extras._stepper(act, "prep_min", o.get("prep_min"), 5, t("Vorbereitung"))}<div class="v calc">{eur(ow["prep"])}</div></div>'
            f'<div class="ar"><div class="l"><b>{e(t("Nachbearbeitung"))}{_extras.tip(t("Zeit pro Stück nach dem Druck, z. B. Stützen entfernen, Entgraten, Zusammenbauen. „pro Stück“ wird mit der Stückzahl multipliziert, „einmalig“ zählt nur einmal für den ganzen Druck."))}</b><small>{e(post_sub)}</small>'
            f'<form class="mini" method="post" action="{act}"><input type="hidden" name="field" value="post_once">'
            f'<button name="value" value="0" class="{"" if once else "on"}">{e(t("pro {u}", u=unit))}</button>'
            f'<button name="value" value="1" class="{"on" if once else ""}">{e(t("einmalig"))}</button></form></div>'
            f'{_extras._stepper(act, "post_min", o.get("post_min"), 1 if not once else 5, t("Nachbearbeitung"))}<div class="v calc">{eur(post_total)}</div></div>'
            f'<div class="muted zh2">{e(rate_hint)} {e(t("Zählt in „Kosten bisher“ und im Preis. Nach „Zur Abrechnung“ änderst du sie im Tab „Arbeit & Zubehör“."))}</div></div>')
    return (f'<details class="obox odepd" id="owk"{" open" if ow["min"] else ""}><summary><h3>⏱ {e(t("Arbeit"))}{head}'
            f'<span class="sp"></span><span class="btn sm">{e(t("Arbeit eintragen"))}</span></h3></summary>{rows}</details>')


def reopen(store: Store, oid: int) -> None:
    """Wieder öffnen: nicht mehr erledigt, Abrechnung gelöst (Projekt und Preis bleiben bestehen)."""
    with store._lock, store._conn:
        store._conn.execute("UPDATE orders SET closed = NULL, billed_job = NULL WHERE id = ?", (oid,))


def again(store: Store, model_id: int, customer_id: int | None, qty: int, into: int | None = None,
          due: Any = None) -> int:
    """„Wieder drucken für …“: Modell als Position in einen offenen Auftrag oder einen neuen Auftrag."""
    if into and store._conn.execute("SELECT 1 FROM orders WHERE id = ?", (into,)).fetchone():
        oid = into
    else:
        m = store._conn.execute("SELECT name FROM models WHERE id = ?", (model_id,)).fetchone()
        oid = create_order(store, customer_id, m["name"] if m else None, due)
    add_item(store, oid, model_id, None, qty)
    return oid


# ---- Automatik: Druckstart/-ende einem Auftrag zuordnen --------------------------------
#
# Läuft im Sweeper (jede Minute). Ein Druck ohne Auftrag wird mit den offenen Positionen verglichen: gleiches Modell
# (beim Start über Name, Druckdatei und Platte, nach dem Ende über die Modell-Erkennung) oder bei Freitext ein gleicher
# bzw. ähnlicher Name. Passt genau eine Position, ordnet printlog den Druck zu („auto“); passen mehrere oder ist
# „immer fragen“ eingestellt, fragt die Glocke. Nur Drucke ab dem Einschalten der Funktion (``orders_since``).

AUTO_MODES = {"auto": N_("Automatisch, bei Zweifel fragen"), "ask": N_("Immer fragen"), "off": N_("Aus (nur von Hand)")}


def auto_mode(store: Store) -> str:
    m = store.settings().get("order_auto") or "auto"
    return m if m in AUTO_MODES else "auto"


def _open_items(store: Store) -> list[dict[str, Any]]:
    out = []
    for o in all_orders(store):
        if o["state"] not in ("open", "running"):
            continue
        for i in o["items"]:
            if i.get("pl"):
                if i["pl"]["n_open"]:
                    out.append({**i, "order": o})
            elif i["done"] + sum((j.get("quantity") or 1) for j in i["running"]) < i["qty"]:
                out.append({**i, "order": o})
    return out


def matches(store: Store, job: dict[str, Any], items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Offene Positionen, zu denen der Druck passt (fällig zuerst)."""
    from . import models as mdl

    items = _open_items(store) if items is None else items
    if not items:
        return []
    mid = job.get("model_id") if job.get("model_state") in ("auto", "confirmed", "tentative", "new") else None
    weak = None  # Modell nur vermutet (z. B. Dateiname mit Zusatz): nie automatisch, aber nachfragen
    if not mid:
        cands = mdl.candidates(store, job)
        if cands and cands[0][1] >= mdl.TENTATIVE:
            mid = cands[0][0]
        elif cands and cands[0][1] >= mdl.SUGGEST:
            weak = cands[0][0]
    name = mdl.normalize(job.get("task_name"))
    out = []
    for i in items:
        if i["model_id"] and i["model_id"] == mid:
            pass
        elif i["model_id"] and i["model_id"] == weak:
            i = {**i, "weak": True}
        elif not i["model_id"] and name and (mdl.normalize(i["name"]) == name or mdl.similar(mdl.normalize(i["name"]), name)):
            pass
        elif not i["model_id"] and same_file(i.get("slicer_file"), job.get("gcode_file")):
            pass  # Druck aus der hochgeladenen Slicer-Datei
        else:
            continue
        if i.get("pl") and not _plates.needs_job(store, i, job):  # pro Platte: nur, wenn diese Teile noch gebraucht werden
            continue
        out.append(i)
    out.sort(key=lambda i: (i["order"].get("due") is None, i["order"].get("due") or "", i["order"]["created_at"]))
    return out


def same_file(a: Any, b: Any) -> bool:
    """Gleiche Druckdatei? „Ritter.gcode.3mf“ = „Ritter_plate_2.gcode.3mf“ = „ritter.3mf“."""
    def key(v: Any) -> str:
        n = str(v or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
        n = re.sub(r"\.(gcode\.3mf|3mf|gcode)$", "", n)
        n = re.sub(r"[_ -]*plate[_ -]*\d+$", "", n)
        return re.sub(r"[^a-z0-9äöüß]+", "", n)
    ka, kb = key(a), key(b)
    return bool(ka) and ka == kb


def slicer_tokens(store: Store, item_ids: list[int] | None = None, order_id: int | None = None) -> list[str]:
    """Kennzeichen behaltener Slicer-Dateien von Positionen bzw. eines Auftrags (zum Löschen der Dateien)."""
    if order_id is not None:
        rows = store._conn.execute("SELECT slicer_keep FROM order_items WHERE order_id = ? AND slicer_keep IS NOT NULL", (order_id,))
    else:
        ids = list(item_ids or [])
        if not ids:
            return []
        rows = store._conn.execute(f"SELECT slicer_keep FROM order_items WHERE id IN ({', '.join('?' for _ in ids)}) "
                                   "AND slicer_keep IS NOT NULL", ids)
    return [r["slicer_keep"] for r in rows]


def used_slicer_tokens(store: Store) -> set[str]:
    return {r["slicer_keep"] for r in store._conn.execute("SELECT slicer_keep FROM order_items WHERE slicer_keep IS NOT NULL")}


def match_pending(store: Store) -> list[str]:
    """Neue Drucke zuordnen oder nachfragen. Gibt Hinweistexte für neue Fragen zurück."""
    mode = auto_mode(store)
    if mode == "off":
        return []
    cfg = store.settings()
    if not cfg.get("orders_since"):
        store.set_setting("orders_since", f"{time.time():.0f}")
        return []
    rows = [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, {Store.SCRAP_SQL} AS is_scrap FROM jobs WHERE kind IS NULL AND order_item_id IS NULL "
        "AND order_state IS NULL AND start_ts >= ? ORDER BY start_ts", (float(cfg["orders_since"]),))]
    if not rows:
        return []
    items = _open_items(store)
    hints = []
    for j in rows:
        if j["state"] == "done" and j["is_scrap"]:
            store.update(j["id"], order_state="none")
            continue
        found = matches(store, j, items)
        if not found:
            if j["state"] == "done" and j.get("model_state"):  # nach der Modell-Erkennung: endgültig nichts
                store.update(j["id"], order_state="none")
            continue
        if len(found) == 1 and mode == "auto" and not found[0].get("weak"):
            link(store, j["id"], found[0]["id"], state="auto")
            items = _open_items(store)
            continue
        store.update(j["id"], order_state="ask", order_cands=json.dumps([i["id"] for i in found[:4]]))
        hints.append(t("„{job}“ – für welchen Auftrag?", job=j.get("task_name") or "?"))
    adopt_models(store)
    return hints


def answer(store: Store, job_id: int, item_id: int | None) -> None:
    """Antwort auf die Frage der Glocke: Position oder kein Auftrag."""
    if item_id:
        link(store, job_id, item_id)
    else:
        with store._lock, store._conn:
            store._conn.execute("UPDATE jobs SET order_state = 'none', order_cands = NULL WHERE id = ?", (job_id,))


def item_exists(store: Store, item_id: int) -> bool:
    return store._conn.execute("SELECT 1 FROM order_items WHERE id = ?", (item_id,)).fetchone() is not None


def _ask_sql(store: Store) -> tuple[str, tuple[Any, ...]]:
    """Offene „Für welchen Auftrag?“-Fragen. Drucke, die noch in „Neu gedruckt“ warten, fehlen hier: dort steht
    dieselbe Frage schon (Feld „Auftrag / Projekt“), die Glocke soll nicht doppelt fragen."""
    from . import fresh

    return (f"jobs.kind IS NULL AND jobs.order_state = 'ask' AND jobs.order_item_id IS NULL AND NOT ({fresh.OPEN_SQL})",
            (fresh._since(store),))


def open_questions(store: Store) -> list[dict[str, Any]]:
    where, args = _ask_sql(store)
    return [dict(r) for r in store._conn.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY start_ts DESC", args)]


def question_count(store: Store) -> int:
    where, args = _ask_sql(store)
    return int(store._conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {where}", args).fetchone()[0])


def hint_cards(store: Store, back: str = "hints") -> str:
    """Karten für die Seite „Hinweise“: „Druck gestartet – für welchen Auftrag?“."""
    from .ui import printer_names

    names = printer_names(store)
    out = ""
    for j in open_questions(store):
        try:
            ids = [int(x) for x in json.loads(j.get("order_cands") or "[]")]
        except (ValueError, TypeError):
            ids = []
        its = []
        for iid in ids:
            r = store._conn.execute(
                "SELECT i.id, i.qty, i.order_id, COALESCE(m.name, i.name) AS label, o.title, c.name AS customer FROM order_items i "
                "JOIN orders o ON o.id = i.order_id LEFT JOIN models m ON m.id = i.model_id LEFT JOIN customers c ON c.id = o.customer_id "
                "WHERE i.id = ?", (iid,)).fetchone()
            if r:
                its.append(dict(r))
        prog = {i["id"]: i for o in all_orders(store) for i in o["items"]}
        opts = ""
        for k, i in enumerate(its):
            p = prog.get(i["id"])
            done = f'{p["done"]}/{p["qty"]}' if p else str(i["qty"])
            opts += (f'<form method="post" action="orders/answer"><input type="hidden" name="job" value="{j["id"]}">'
                     f'<input type="hidden" name="item" value="{i["id"]}"><input type="hidden" name="back" value="{e(back)}">'
                     f'<button class="btn{" primary" if k == 0 else ""}">{e(i.get("customer") or t("ohne Kunde"))} · {e(i.get("title") or i["label"])} <i>{done}</i></button>'
                     f'{"<small>" + e(t("fällig zuerst")) + "</small>" if k == 0 and len(its) > 1 else ""}</form>')
        opts += (f'<form method="post" action="orders/answer"><input type="hidden" name="job" value="{j["id"]}">'
                 f'<input type="hidden" name="back" value="{e(back)}"><button class="btn">{e(t("Kein Auftrag (Vorrat / eigen)"))}</button></form>')
        img = f'<img src="images/{e(j["image"])}" alt="" loading="lazy">' if j.get("image") else '<span class="ph"></span>'
        running = j["state"] != "done"
        sub = (t("gestartet {d}", d=fmt_date(j.get("start_ts"), "dm_hm")) if running else fmt_date(j.get("start_ts"), "dm_hm"))
        sub += " · " + names.get(j["printer"], j.get("printer_name") or j["printer"])
        if j.get("quantity"):
            sub += " · " + t("{n} Stk.", n=j["quantity"])
        q = t("Druck gestartet – für welchen Auftrag?") if running else t("Für welchen Auftrag war dieser Druck?")
        out += (f'<div class="mhint ord"><a class="mhj" href="job?id={j["id"]}">{img}<span><b>{e(j.get("task_name") or t("Druck"))}</b>'
                f'<small>{e(sub)}</small></span></a><div class="mhq"><b>📋 {e(q)}</b><div class="mhopts">{opts}</div></div></div>')
    return out


# ---- Anzeige: Bausteine ------------------------------------------------------------

def _due_chip(o: dict[str, Any]) -> str:
    if not o.get("due") or o["state"] in ("billed", "archived"):
        return ""
    try:
        d = date.fromisoformat(o["due"])
    except ValueError:
        return ""
    days = (d - date.today()).days
    cls = "late" if days < 0 else "soon" if days <= 7 else ""
    txt = t("überfällig seit {d}", d=fmt_date(datetime(d.year, d.month, d.day), "dm")) if days < 0 \
        else t("bis {d}", d=fmt_date(datetime(d.year, d.month, d.day), "dm"))
    return f'<span class="odue {cls}">{e(txt)}</span>'


def _img(item: dict[str, Any], cls: str = "") -> str:
    if item.get("image"):
        return f'<img class="{cls}" src="images/{e(item["image"])}" alt="" loading="lazy">'
    return f'<span class="{cls} oph">{"🧩" if item.get("model_id") else "💡"}</span>'


def _bar(done: int, qty: int, running: bool) -> str:
    pct = min(100, done / qty * 100) if qty else 0
    cls = "ok" if done >= qty else "run" if running else ""
    return f'<span class="obar"><i class="{cls}" style="width:{pct:.0f}%"></i></span>'


def _live(item: dict[str, Any], names: dict[str, str]) -> str:
    j = item["running"][0]
    who = names.get(j["printer"], j.get("printer_name") or j["printer"])
    return f'<span class="olive">{e(t("läuft auf {p}", p=who))}</span>'


def _status_chip(state: str) -> str:
    return f'<span class="ost {state}">{e(t(STATE_SHORT[state]))}</span>'


def who_label(o: dict[str, Any]) -> str:
    """Für wen: Kunde, „📦 Vorrat“ (ganz in den Vorrat abgerechnet), „aufgeteilt“ oder „ohne Kunde“."""
    if o.get("customer_name"):
        return str(o["customer_name"])
    if o.get("to_stock"):
        return t("📦 Vorrat")
    return t("aufgeteilt") if (o.get("billed") or {}).get("split") else t("ohne Kunde")


def _card(o: dict[str, Any], names: dict[str, str]) -> str:
    pos = ""
    live = ""
    for i in o["items"]:
        run = bool(i["running"])
        if i.get("pl"):
            sm = i["pl"]
            pos += (f'<div class="opos">{_img(i)}<div class="n"><s>{e(i["label"])}</s>{_bar(sm["n_done"], sm["n_print"] or 1, run)}</div>'
                    f'<b class="c" title="{e(t("Sätze fertig · Platten gedruckt"))}">{i["done"]}/{i["qty"]} <small>▦ {sm["n_done"]}/{sm["n_print"]}</small></b></div>')
            if run and not live:
                live = _live(i, names)
            continue
        pos += (f'<div class="opos">{_img(i)}<div class="n"><s>{e(i["label"])}</s>{_bar(i["done"], i["qty"], run)}</div>'
                f'<b class="c">{i["done"]}/{i["qty"]}</b></div>')
        if run and not live:
            live = _live(i, names)
    if not o["items"]:
        pos = f'<p class="muted ofoot">{e(t("Noch keine Positionen."))}</p>'
    foot = ""
    if live:
        foot += f'<div class="ofoot">{live}</div>'
    if o["state"] in ("done", "billed"):
        est = estimate(o)
        price = o.get("agreed_price") if o.get("agreed_price") is not None else est["price"]
        if o.get("gift") or o.get("customer_nobill"):
            price = None
        elif o["state"] == "billed" and o.get("billed"):
            from .pages import amount_due
            price = amount_due(o["billed"])  # echter Preis des Projekts statt Schätzung
        bits = []
        if o["state"] == "billed":
            bits.append(e(t("abgerechnet")))
        if o.get("gift"):
            bits.append(f'<span class="ogift">{e(t("🎁 Geschenk"))}</span>')
        elif price is not None:
            bits.append(f'<b class="calc">{fmt_num(price, 2, "€")}</b>')
        foot += f'<div class="ofoot">{" · ".join(bits)}</div>'
    title = e(o.get("title") or "")
    who = who_label(o)
    flag = flag_menu(o, "orders") if o["state"] in ("open", "running") else ""
    cls = o["state"] + (" priv" if o.get("private") else "") + (" hi" if prio_rank(o) == 0 else "") + (" paused" if o.get("paused") else "")
    gift = f'<span class="opri gift">{e(t("🎁 Geschenk"))}</span>' if o.get("gift") and o["state"] in ("open", "running") else ""
    href = f"order?id={o['id']}"
    # Notiz in 1–2 Zeilen, ganze Notiz beim Darüberfahren
    note = (f'<div class="onl" title="{e(o["note"])}">📝 {e(o["note"])}</div>' if o.get("note") else "")
    return (f'<div class="ocard {cls}" data-href="{href}"><div class="oh"><b><a href="{href}">{e(who)}</a></b>'
            f'<span class="sp"></span>{gift}{flag}{_due_chip(o)}</div>{f"<div class=ot>{title}</div>" if title else ""}{note}'
            f'{pause_strip(o, "orders")}{pos}{foot}</div>')


def _prio_pill(o: dict[str, Any]) -> str:
    r = prio_rank(o)
    if r == 1:
        return ""
    return f'<span class="opri {"hi" if r == 0 else "lo"}">{e(t(PRIO[1 if r == 0 else -1]))}</span>'


def flag_menu(o: dict[str, Any], back: str) -> str:
    """Pille 🔥/💤 (bei normal ein dezentes ⚑) mit Menü: Priorität in drei Stufen und ⏸️ Wartet (Grund, ab Datum)."""
    act = f"orders/{o['id']}/flag"
    hid = f'<input type="hidden" name="back" value="{e(back)}">'
    cur = o.get("priority") or 0
    hints = {1: t("zuerst drucken"), 0: t("nach Termin"), -1: t("füllt Lücken")}
    opts = "".join(f'<button name="prio" value="{v}" class="o{" on" if cur == v else ""}">{e(t(PRIO[v]))}<small>{e(hints[v])}</small></button>'
                   for v in (1, 0, -1))
    if o.get("paused"):
        pause = (f'<form method="post" action="{act}">{hid}<input type="hidden" name="do" value="resume">'
                 f'<button class="o go">▶ {e(t("Weiter"))}<small>{e(t("Pause beenden"))}</small></button></form>')
    else:
        pause = (f'<form method="post" action="{act}" class="oflp">{hid}<input type="hidden" name="do" value="pause">'
                 f'<label>{e(t("Wartet auf"))}<input name="reason" value="{e(t("Filament"))}" maxlength="60"></label>'
                 f'<label>{e(t("ab (optional)"))}<input type="date" name="until"></label>'
                 f'<button class="btn sm owait">⏸️ {e(t("Pausieren"))}</button></form>')
    summ = (_prio_pill(o) or f'<span class="opri none" title="{e(t("Priorität / Pause"))}">⚑</span>') + (
        f'<span class="opri none" title="{e(t("Im Zeitstrahl eingeplant"))}">📅</span>' if o.get("planned") else "")
    plan = (f'<form method="post" action="{act}">{hid}<input type="hidden" name="do" value="plan">'
            f'<input type="hidden" name="on" value="{0 if o.get("planned") else 1}">'
            f'<button class="o{" on" if o.get("planned") else ""}">📅 {e(t("Im Zeitstrahl eingeplant") if o.get("planned") else t("Im Zeitstrahl einplanen"))}'
            f'<small>{e(t("Kalender → Drucker"))}</small></button></form>')
    return (f'<details class="oflg"><summary aria-label="{e(t("Priorität / Pause"))}">{summ}</summary><div class="oflm">'
            f'<div class="h">{e(t("Priorität"))}</div><form method="post" action="{act}">{hid}<input type="hidden" name="do" value="prio">{opts}</form>'
            f'<div class="h">{e(t("⏸️ Wartet"))}</div>{pause}'
            f'<div class="h">{e(t("Zeitstrahl"))}</div>{plan}</div></details>')


def pause_strip(o: dict[str, Any], back: str) -> str:
    """Gut sichtbarer Streifen „⏸️ Wartet auf Filament · ab 17.12.“ mit ▶ Weiter."""
    if not o.get("paused"):
        return ""
    txt = t("Wartet auf {x}", x=o.get("pause_reason") or t("Filament"))
    if o.get("pause_until"):
        try:
            d = date.fromisoformat(str(o["pause_until"])[:10])
            txt += " · " + t("ab {d}", d=fmt_date(datetime(d.year, d.month, d.day), "dm"))
        except ValueError:
            pass
    return (f'<div class="opause"><span>⏸️ <b>{e(txt)}</b></span><form method="post" action="orders/{o["id"]}/flag">'
            f'<input type="hidden" name="back" value="{e(back)}"><input type="hidden" name="do" value="resume">'
            f'<button class="btn sm">▶ {e(t("Weiter"))}</button></form></div>')


def _custlist(store: Store) -> str:
    opts = "".join(f'<option value="{e(c["name"])}">' for c in store.customers())
    return f'<datalist id="custlist">{opts}</datalist>'


def _modellist(store: Store) -> str:
    rows = store._conn.execute(
        "SELECT m.id, m.name, m.fav FROM models m LEFT JOIN jobs j ON j.model_id = m.id AND j.kind IS NULL "
        "WHERE m.hidden IS NULL GROUP BY m.id ORDER BY m.fav DESC, MAX(j.start_ts) DESC NULLS LAST").fetchall()
    opts = "".join(f'<option value="{e(r["name"])}">{"★" if r["fav"] else ""}</option>' for r in rows)
    return f'<datalist id="modellist">{opts}</datalist>'


def model_by_name(store: Store, name: str) -> int | None:
    r = store._conn.execute("SELECT id FROM models WHERE name = ? COLLATE NOCASE", (name.strip(),)).fetchone()
    return int(r[0]) if r else None


# ---- Seite „Aufträge“ (Übersicht) ---------------------------------------------------

def page_orders(store: Store, customer_id: int | None = None, archive: bool = False) -> str:
    from .ui import printer_names

    names = printer_names(store)
    orders = all_orders(store, customer_id)
    cust = store.customer(customer_id) if customer_id else None
    chips = (f'<a href="orders" class="{"" if cust else "on"}">{e(t("Alle Kunden"))}</a>'
             + (f'<a class="on" href="orders?c={customer_id}">{e(cust["name"])} ✕</a>' if cust else ""))
    from .ui import page_head
    from . import ideas as _ideas

    n_active = sum(1 for o in (all_orders(store) if customer_id else orders) if o["state"] != "archived")
    head = page_head(t("Aufträge"), f'<span class="ochips">{chips}</span><a class="btn" href="calc">🧮 {e(t("Kalkulieren"))}</a>'
                     f'<a class="btn primary" href="order?new=1{f"&c={customer_id}" if customer_id else ""}">＋ {e(t("Auftrag"))}</a>',
                     mid=_ideas.seg(store, "orders", n_active)).replace("<h1>", '<h1 class="hx">', 1)
    if archive:
        rows = [o for o in orders if o["state"] == "archived"]
        rows.sort(key=lambda o: -(o.get("done_at") or o["created_at"]))
        from . import collection as _coll

        back = "orders?archiv=1" + (f"&c={customer_id}" if customer_id else "")
        lst = "".join(_arch_row(o, _gallery.photos(store, _gallery.order_jobs(store, o)), _coll.collect_button(store, o, back))
                      for o in rows) or f'<p class="muted">{e(t("Noch nichts im Archiv."))}</p>'
        srch = (f'<input type="search" class="oasrch" placeholder="{e(t("Suchen: Titel, Kunde, Modell …"))}" aria-label="{e(t("Suchen"))}"'
                f' autocomplete="off"{" autofocus" if rows else ""}>'
                f'<span class="oaview" role="group" aria-label="{e(t("Ansicht"))}">'
                f'<button type="button" data-v="list" class="on" title="{e(t("Liste"))}">☰\u00a0{e(t("Liste"))}</button>'
                f'<button type="button" data-v="grid" title="{e(t("Kacheln mit großen Fotos"))}">▦\u00a0{e(t("Kacheln"))}</button></span>' if rows else "")
        body = (f'{head}<p><a href="orders{f"?c={customer_id}" if customer_id else ""}">← {e(t("Zur Übersicht"))}</a></p>'
                f'<h3>{e(t("Archiv"))}</h3><p class="muted oaintro">{e(t("Mit ↻ Nochmal drucken wird ein alter Auftrag zur Vorlage: gleiche Positionen, neuer Kunde oder Titel."))}</p>'
                f'<div class="oatools">{srch}</div><div class="oarch">{lst}</div><p class="muted oanone" hidden>{e(t("Nichts gefunden."))}</p>'
                f'{_coll.collect_dialog()}')
        return layout(t("Aufträge"), "orders", f'<style>{CSS}{_ideas.SEG_CSS}{_coll.COLLECT_CSS}</style>{body}', ARCH_JS + _coll.COLLECT_JS)
    cols = {"open": [], "running": [], "done": []}
    for o in orders:
        if o["state"] in ("open", "running"):
            cols[o["state"]].append(o)
        elif o["state"] in ("done", "billed"):
            cols["done"].append(o)
    n_arch = sum(1 for o in orders if o["state"] == "archived")
    first = "running" if cols["running"] else "open" if cols["open"] else "done"
    colors = {"open": "var(--muted)", "running": "var(--run)", "done": "var(--ok)"}
    seg_l = {"open": t("Offen"), "running": t("In Arbeit"), "done": t("Fertig")}
    seg = "".join(f'<button type="button" data-k="{k}" class="{"on" if k == first else ""}">{e(seg_l[k])} {len(v)}</button>'
                  for k, v in cols.items())
    board = ""
    for k, v in cols.items():
        v.sort(key=prio_rank)  # 🔥 Eilig nach oben, 💤 Wenn Zeit nach unten, sonst wie bisher nach Termin
        mine = [o for o in v if not o.get("private")]
        priv = [o for o in v if o.get("private")]
        cards = "".join(_card(o, names) for o in mine)
        if priv:
            cards += (f'<div class="oprivh" title="{e(t("Ohne Kunde oder Kunde mit „Keine Abrechnung“"))}">🏠 {e(t("Privat"))} <i>{len(priv)}</i></div>'
                      + "".join(_card(o, names) for o in priv))
        extra = ""
        if k == "open":
            extra = f'<a class="oadd" href="order?new=1{f"&c={customer_id}" if customer_id else ""}">＋ {e(t("Auftrag"))}</a>'
        if k == "done":
            extra = (f'<a class="oarchl" href="orders?archiv=1{f"&c={customer_id}" if customer_id else ""}">'
                     f'{e(t("Archiv ({n})", n=n_arch))} →</a>')
        if not cards and k != "open":
            cards = f'<p class="muted oempty">{e(t("Nichts hier."))}</p>'
        board += (f'<div class="ocol{" on" if k == first else ""}" data-k="{k}"><h3><span class="d" style="background:{colors[k]}"></span>'
                  f'{e(t(STATES[k]))}<i>{len(v)}</i></h3>{cards}{extra}</div>')
    intro = e(t("Ein Auftrag ist das, was ein Kunde bestellt hat, mit einer oder mehreren Positionen. Ordne Drucke zu, dann zählt printlog die Stück mit; sind alle gedruckt, geht es mit einem Tipp in die Abrechnung. Über ⚑ an der Karte: 🔥 Eilig, 💤 Wenn Zeit oder ⏸️ Wartet (z. B. auf Filament)."))
    body = (f'{head}<p class="muted ointro">{intro}</p><div class="oseg">{seg}</div><div class="oboard">{board}</div>')
    return layout(t("Aufträge"), "orders", f'<style>{CSS}{_ideas.SEG_CSS}</style>{body}', BOARD_JS)


def _arch_row(o: dict[str, Any], photos: list[dict[str, Any]] | None = None, coll: str = "") -> str:
    """Eine Zeile im Archiv (als Liste oder Kachel, per CSS umgeschaltet): eigene Fotos des Auftrags zuerst,
    dann Modellbilder, dazu Anzahl Fotos und die Projektlinks."""
    photos = photos or []
    its = ", ".join(f'{i["label"]} {i["done"]}/{i["qty"]}' for i in o["items"])
    when = fmt_date(o.get("done_at") or o["created_at"], "date_s")
    imgs = list(dict.fromkeys([p["file"] for p in photos] + [i["image"] for i in o["items"] if i.get("image")]))[:4]
    pics = "".join(f'<img src="images/{e(x)}" alt="" loading="lazy">' for x in imgs) or '<span class="ph">📋</span>'
    nph = (f'<span class="oanph" title="{e(tn(len(photos), "{n} Foto", "{n} Fotos"))}">📷\u00a0{len(photos)}</span>' if photos else "")
    links = _arch_links(o)
    find = " ".join([o.get("title") or "", o.get("customer_name") or "", *(i["label"] for i in o["items"]),
                     *(h for _, h, _ in links), *(i.get("local_path") or "" for i in o["items"])]).casefold()
    folders = "".join(f'<span class="oaurls"><a href="order?id={o["id"]}" title="{e(i["local_path"])}">📂\u00a0{e(_leaf(i["local_path"]))}</a></span>'
                      for i in o["items"] if i.get("local_path"))
    return (f'<div class="oarow" data-s="{e(find)}"><a class="oalnk" href="order?id={o["id"]}"><span class="oapic n{len(imgs)}">{pics}{nph}</span>'
            f'<span class="oatxt"><b>{e(o.get("title") or "–")}</b>'
            f'<small>{when} · {e(who_label(o))} · {e(its)}</small></span>{_status_chip(o["state"])}</a>'
            f'{_arch_link_html(o, links)}{folders}'
            f'{coll}<a class="btn oaagain" href="order?id={o["id"]}&again=1#oagain" title="{e(t("Neuer Auftrag mit denselben Positionen"))}">↻\u00a0{e(t("Nochmal drucken"))}</a></div>')



def _leaf(path: str) -> str:
    """Letzter Ordner-/Dateiname eines Windows- oder Unix-Pfads."""
    return re.split(r"[\\/]", path.rstrip("\\/"))[-1] or path


def _host(url: str) -> str:
    return re.sub(r"^www\.", "", re.sub(r"^https?://", "", url).split("/")[0])


def _arch_links(o: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Projektlinks eines Auftrags (MakerWorld, Printables …) als (url, host, Positionsname), jeder Link einmal.
    Hat eine Position keinen eigenen Link, zählt der Projektlink ihrer Drucke."""
    out: dict[str, tuple[str, str, str]] = {}
    for i in o["items"]:
        urls = [i["url"]] if i.get("url") else [j["project_url"] for j in i.get("jobs", []) if j.get("project_url")][:1]
        for u in urls:
            if str(u).startswith(("http://", "https://")) and u not in out:
                out[u] = (u, _host(u), i["label"])
    return list(out.values())


def _arch_link_html(o: dict[str, Any], links: list[tuple[str, str, str]]) -> str:
    """Kleine 🔗-Pillen im Archiv: ein Link zeigt die Domain, mehrere zeigen den Positionsnamen (Domain im Tooltip);
    ab dem vierten geht es über „+n“ zur Auftragsseite."""
    if not links:
        return ""
    one = len(links) == 1
    pills = "".join(f'<a href="{e(u)}" target="_blank" rel="noopener noreferrer" title="{e(lbl)} · {e(h)}">🔗\u00a0{e(h if one else lbl)}</a>'
                    for u, h, lbl in links[:3])
    if len(links) > 3:
        pills += f'<a href="order?id={o["id"]}" class="more">+{len(links) - 3}</a>'
    return f'<span class="oaurls">{pills}</span>'


ARCH_JS = r"""
(()=>{const a=document.querySelector('.oarch'),bs=[...document.querySelectorAll('.oaview button')];if(!a||!bs.length)return;
 const set=v=>{a.classList.toggle('grid',v==='grid');bs.forEach(b=>b.classList.toggle('on',b.dataset.v===v))};
 let v='list';try{v=localStorage.getItem('oaview')||'list'}catch(_){}set(v);
 bs.forEach(b=>b.onclick=()=>{set(b.dataset.v);try{localStorage.setItem('oaview',b.dataset.v)}catch(_){}})})();
(()=>{const q=document.querySelector('.oasrch');if(!q)return;const rows=[...document.querySelectorAll('.oarow')],none=document.querySelector('.oanone');
 const norm=x=>x.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'');rows.forEach(r=>r._s=norm(r.dataset.s||''));
 q.addEventListener('input',()=>{const w=norm(q.value.trim()).split(/\s+/).filter(Boolean);let n=0;
  rows.forEach(r=>{const ok=w.every(x=>r._s.includes(x));r.hidden=!ok;n+=ok});none.hidden=n>0})})();
"""

BOARD_JS = r"""
document.querySelectorAll('.oseg button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('.oseg button').forEach(x=>x.classList.toggle('on',x===b));
  document.querySelectorAll('.ocol').forEach(c=>c.classList.toggle('on',c.dataset.k===b.dataset.k))});
document.querySelectorAll('.ocard[data-href]').forEach(c=>c.addEventListener('click',ev=>{
  if(ev.target.closest('a,details,form,button,input'))return;location.href=c.dataset.href}));
document.addEventListener('click',ev=>{document.querySelectorAll('details.oflg[open]').forEach(d=>{if(!d.contains(ev.target))d.open=false})});
"""


# ---- Seite „Auftrag“ ----------------------------------------------------------------

def _src_chips(i: dict[str, Any], act: str) -> str:
    """„＋ Modell-Link“ und „＋ Ordner“ als Chips (leer gestrichelt, gefüllt mit Domain bzw. Ordnername und ✎ zum Ändern).
    Antippen öffnet ein kleines Eingabefeld, das nur dieses eine Feld der Position speichert."""
    from .pages import local_link

    def one(field: str, icon: str, add: str, ph: str, val: str | None, shown: str, href: str, ext: bool) -> str:
        form = (f'<form method="post" action="{act}" class="mkf"><input type="hidden" name="do" value="item">'
                f'<input type="hidden" name="item" value="{i["id"]}"><input name="{field}" value="{e(val or "")}" placeholder="{e(ph)}" '
                f'{"type=url " if field == "url" else ""}spellcheck="false" aria-label="{e(add)}"><button class="btn sm primary">{e(t("Speichern"))}</button></form>')
        if not val:
            return f'<details class="mkc"><summary class="mkchip">{icon} {e(add)}</summary>{form}</details>'
        tgt = ' target="_blank" rel="noopener noreferrer"' if ext else ""
        cp = f' onclick="navigator.clipboard&&navigator.clipboard.writeText(this.dataset.copy)" data-copy="{e(val)}"' if not ext else ""
        return (f'<span class="mkc on"><a class="mkchip on" href="{e(href)}"{tgt}{cp} title="{e(val)}">{icon} {e(shown)}{" ↗" if ext else ""}</a>'
                f'<details class="mked"><summary class="mkchip on" title="{e(t("Ändern"))}">✎</summary>{form}</details></span>')

    url, lp = i.get("url"), i.get("local_path")
    return (f'<div class="mkrow">'
            + one("url", "🔗", t("＋ Modell-Link"), "https://makerworld.com/…", url, _host(url) if url else "", url or "", True)
            + one("local_path", "📂", t("＋ Ordner"), t("z. B. D:\\3D-Druck\\Projekte\\Halter"), lp, _leaf(lp) if lp else "", local_link(lp) if lp else "", False)
            + '</div>')


def _item_more(i: dict[str, Any] | None = None, printers: list[tuple[str, str]] | None = None, store: Store | None = None) -> str:
    """Zusatzfelder einer Position: Projektlink und, für Freitext, eine Schnellkalkulation (Platten, Stück pro Platte,
    Druckzeit, Gramm, Drucker, Kosten je Platte) mit Screenshot-Einfügen direkt im Formular."""
    i = i or {}
    est = i.get("est_min")
    est_txt = f"{int(est // 60)}:{int(round(est % 60)):02d}" if est else ""
    link = (f'<label class="w">{e(t("Modell-Link (MakerWorld, Printables …)"))}<input name="url" type="url" value="{e(i.get("url") or "")}" '
            f'placeholder="https://makerworld.com/…"><small class="muted">{e(t("Ist die Position leer, wird der Titel der Seite übernommen."))}</small></label>')
    folder = (f'<label class="w">{e(t("Ordner oder Datei auf dem PC (Windows-Pfad)"))}<input name="local_path" value="{e(i.get("local_path") or "")}" '
              f'placeholder="{e(t("z. B. D:\\3D-Druck\\Projekte\\Halter"))}" spellcheck="false"></label>')
    link += folder
    if i.get("model_id"):
        return link
    cost, grams = i.get("est_cost"), i.get("est_g")
    opts = "".join(f'<option value="{e(k)}">{e(n)}</option>' for k, n in printers or [])
    more = (f'<label>{e(t("Platten pro Satz"))}<input name="n_plates" inputmode="numeric" class="num" value="{i.get("n_plates") or ""}" placeholder="1"></label>'
            f'<label>{e(t("Stück pro Platte"))}<input name="per_plate" inputmode="numeric" class="num" value="{i.get("per_plate") or ""}" placeholder="1"></label>'
            f'<label>{e(t("Druckzeit je Platte"))}<input name="est" value="{e(est_txt)}" placeholder="{e(t("z. B. 1:30"))}"></label>'
            f'<label>{e(t("Gramm je Platte"))}<input name="est_g" inputmode="decimal" class="num" value="{fmt_input(grams) if grams else ""}" placeholder="{e(t("z. B. 8"))}"></label>'
            + (f'<label>{e(t("Drucker"))}<select name="est_printer">{opts}</select></label>' if opts else "")
            + f'<label>{e(t("Kosten je Platte"))}<input name="est_cost" inputmode="decimal" class="num" value="{fmt_input(round(cost, 2)) if cost is not None else ""}" placeholder="€"></label>')
    open_ = " open" if i or est else ""
    sc = _calc.stored(i) if store is not None and i else None
    calc_box = (f'<div class="kqcalc">{_calc.table_html(store, sc)}</div>'
                f'<input type="hidden" name="calc" value="{e(json.dumps(sc, ensure_ascii=False))}">') if sc and store is not None else ""
    hide = ' style="display:none"' if calc_box else ""
    return (f'{link}<details class="w omore kq"{open_}><summary>{e(t("Schätzung und Kosten (für Neues)"))}</summary>'
            f'<div class="kqsrc"><label class="btn sm kqfile">📋 {e(t("Screenshot einfügen"))}<input type="file" accept="image/*" hidden></label>'
            f'<button type="button" class="btn sm kqslc" title="{e(t("Geslicte Datei aus Bambu Studio oder OrcaSlicer (.gcode.3mf) oder G-Code: Platten, Zeit, Filament und Teile werden ausgelesen"))}">📄 {e(t("Slicer-Datei"))}</button>'
            f'<small class="muted">{e(t("Bambu Studio oder MakerWorld: Strg+V, hierher ziehen oder auswählen. Oder die Werte unten eintragen."))}</small>'
            f'<button type="button" class="btn sm lnk kcalc">🧮 {e(t("Ausführlich kalkulieren"))}</button></div>'
            f'<div class="kqmsg muted"></div>'
            f'{calc_box}<div class="omg"{hide}>{more}</div>'
            f'<small class="muted kqnote"{hide}>{e(t("Kosten je Platte rechnet sich aus Zeit, Gramm und Drucker, du kannst sie auch selbst eintragen. Sobald ein Druck da ist, zählen dessen Werte."))}</small></details>')


def _calc_printers(store: Store) -> list[tuple[str, str]]:
    return [(p["key"], p["name"]) for p in _calc.params(store)["printers"]]


def _gift_box(on: bool = False) -> str:
    """Häkchen „Geschenk“: Auftrag ohne Preis, nie offen; beim Abrechnen wird das Projekt als verschenkt markiert."""
    return (f'<label class="w ogiftbox"><input type="checkbox" name="gift" value="1"{" checked" if on else ""} onchange="this.form.agreed.disabled=this.checked">'
            f'<span><b>🎁 {e(t("Geschenk"))}</b><small>{e(t("Wird verschenkt: kein Preis, zählt nirgends als offen. Kosten bleiben in der Statistik."))}</small></span></label>')


def _tile(src: str, icon: str, title: str, sub: str) -> str:
    return f'<button type="button" class="ntile" data-src="{src}"><i>{icon}</i><b>{e(title)}</b><small>{e(sub)}</small></button>'


def page_new(store: Store, customer_id: int | None = None) -> str:
    """Neuer Auftrag: 1 Was wird gedruckt? (Quellen als Kacheln, nicht eingeklappt), 2 Für wen und bis wann?, 3 Preis mit
    Häkchen „Geschenk“, darunter Notiz. Die Kacheln öffnen den Rechner; übernommen wird die Platten-Tabelle."""
    c = store.customer(customer_id) if customer_id else None
    tiles = (_tile("slc", "📄", t("Slicer-Datei"), t(".gcode.3mf oder .gcode, hierher ziehen"))
             + _tile("shot", "📋", t("Screenshot"), t("Bambu Studio oder MakerWorld, Strg+V"))
             + _tile("link", "🔗", t("MakerWorld-Link"), t("Profile, Platten, Gramm"))
             + _tile("hand", "✏️", t("Von Hand"), t("Zeit, Gramm, Drucker")))
    what = (f'<section class="card ncard n1"><h3><i>1</i>{e(t("Was wird gedruckt?"))}</h3>'
            f'<span class="orow2"><input name="item" list="modellist" autocomplete="off" aria-label="{e(t("Position"))}" '
            f'placeholder="{e(t("Modell oder Freitext …"))}"><input name="qty" inputmode="numeric" value="1" class="num" aria-label="{e(t("Stück"))}"></span>'
            f'<div class="ndrop"><div class="ntiles">{tiles}</div>'
            f'<div class="nfoot"><small class="muted nkeeptxt" data-on="{e(t("Datei bleibt an der Position und ist dort herunterladbar."))}" '
            f'data-off="{e(t("Datei wird nach dem Einlesen gelöscht."))}">{e(t("Datei wird nach dem Einlesen gelöscht."))}</small>'
            f'<label class="nkeep"><input type="checkbox" class="nkeepin"> {e(t("Datei behalten"))}</label></div></div>'
            f'<div class="kqslot"></div>'
            f'<a class="nold" href="orders?archiv=1{f"&c={customer_id}" if customer_id else ""}">↻ {e(t("Alten Auftrag wiederholen"))} →</a>'
            f'<small class="muted nhint">{e(t("Ein bekanntes Modell aus der Liste braucht keine Schätzung. Für Neues: Kachel wählen, danach steht hier die Tabelle mit allen Platten (Teile, Drucker, Zeit, Gramm, Kosten)."))}</small>'
            f'<div class="oform nmore">{_item_more(None, _calc_printers(store))}</div></section>')
    who = (f'<section class="card ncard n2"><h3><i>2</i>{e(t("Für wen und bis wann?"))}</h3>'
           f'<label>{e(t("Kunde"))}<input name="customer" list="custlist" value="{e(c["name"]) if c else ""}" autocomplete="off" '
           f'placeholder="{e(t("Name (neu oder vorhanden)"))}"></label>'
           f'<label>{e(t("Titel"))}<input name="title" maxlength="120" placeholder="{e(t("z. B. Nachbestellung Herbst"))}"></label>'
           f'<label>{e(t("Bis"))}<input type="date" name="due"></label></section>')
    price = (f'<section class="card ncard n3"><h3><i>3</i>{e(t("Preis"))}</h3>'
             f'<div class="nprice" hidden><span>{e(t("Kalkuliert:"))} <b class="ncost"></b> {e(t("Kosten"))}</span>'
             f'<button type="button" class="btn lnk ntakep"></button></div>'
             f'<label>{e(t("Vereinbarter Preis (gesamt)"))}<input name="agreed" class="nagreed" inputmode="decimal" placeholder="{e(t("optional, €"))}"></label>'
             f'{_gift_box()}</section>')
    note = (f'<section class="card ncard n4"><label>{e(t("Notiz"))}<textarea name="note" rows="4" class="onotes" '
            f'placeholder="{e(t("Wünsche, Farben, Maße, Absprachen …"))}"></textarea></label>'
            f'<div class="obtns"><a class="btn" href="orders">{e(t("Abbrechen"))}</a><button class="btn primary">{e(t("Auftrag anlegen"))}</button></div></section>')
    form = (f'<form method="post" action="orders" class="nform"><div class="ngrid">{what}<div class="ncol">{who}{price}</div></div>{note}</form>'
            f'{_custlist(store)}{_modellist(store)}{_calc.dialog(store)}')
    body = f'<a class="back" href="orders">← {e(t("alle Aufträge"))}</a><h2>＋ {e(t("Neuer Auftrag"))}</h2>{form}'
    return layout(t("Neuer Auftrag"), "orders", f'<style>{CSS}{_calc.CSS}{NEW_CSS}</style>{body}',
                  _calc.CALC_JS + _calc.DIALOG_JS + _calc.QUICK_JS + NEW_JS)


NEW_CSS = """
.ocode{font-family:ui-monospace,monospace;font-size:12.5px;font-weight:700;padding:1px 7px;border:1px solid var(--line);border-radius:999px}
.orepm a.btn{display:block;text-align:left}
.nform{margin:8px 0 14px}.ngrid{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);gap:16px;align-items:start}
.ncol{display:grid;gap:16px;grid-template-columns:minmax(0,1fr)}.ncard input,.ncard textarea,.ncard select{min-width:0;max-width:100%;box-sizing:border-box}.ncard{padding:16px 18px;display:grid;grid-template-columns:minmax(0,1fr);gap:12px;margin:0}.n4{margin-top:16px}
.ncard h3{display:flex;align-items:center;gap:10px;margin:0;font-size:13px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.ncard h3 i{font-style:normal;display:inline-grid;place-items:center;width:24px;height:24px;border-radius:50%;
 background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent);font-size:12.5px;letter-spacing:0}
.ncard label{display:flex;flex-direction:column;gap:5px;font-size:13px;color:var(--muted);font-weight:600}
.ncard input,.ncard textarea{font:inherit;color:var(--fg)}.n1 .orow2{display:grid;grid-template-columns:minmax(0,1fr) 80px;gap:10px}
.ndrop{border:2px dashed color-mix(in srgb,var(--accent) 55%,transparent);border-radius:14px;padding:12px;
 background:color-mix(in srgb,var(--accent) 5%,transparent);display:grid;gap:10px}.ndrop.kdrop{background:color-mix(in srgb,var(--accent) 14%,transparent)}
.ntiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.ntile{font:inherit;color:var(--fg);background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 8px;cursor:pointer;
 display:flex;flex-direction:column;align-items:center;gap:4px;text-align:center;min-width:0}
.ntile:hover,.ntile:focus-visible{border-color:var(--accent);outline:none}.ntile i{font-style:normal;font-size:26px;line-height:1.2}
.ntile b{font-size:14.5px}.ntile small{color:var(--muted);font-size:12px;line-height:1.35}
.nfoot{display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap}.nfoot small{flex:1 1 200px}
.ncard label.nkeep{flex-direction:row;align-items:center;gap:6px;color:var(--fg);font-weight:500}
.nhint{font-size:12.5px}.nold{font-size:13.5px;justify-self:start}.nmore .kqfile,.nmore .kqslc{display:none}.ntakep{color:var(--accent);font-weight:600}.nprice.off{opacity:.45}.kqslot:empty{display:none}.kqslot+.nhint{display:none}.kqslot:empty+.nhint{display:block}
.nmore.oform{padding:0;margin:0;grid-template-columns:1fr;background:none;border:0}
.nprice{display:flex;align-items:center;gap:6px 12px;flex-wrap:wrap;font-size:13.5px}.nprice[hidden]{display:none}.nprice span{flex:1 1 auto}
.ncard .nagreed{font-size:20px;font-weight:700;padding:10px 12px}.ncard .nagreed:disabled{opacity:.45;text-decoration:line-through}
.ogiftbox{border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.ncard label.ogiftbox,.oform label.ogiftbox{flex-direction:row;align-items:flex-start;gap:10px;color:var(--fg);font-weight:500;cursor:pointer}
.ogiftbox input{margin-top:3px;width:18px;height:18px}.ogiftbox span{display:grid;gap:2px}.ogiftbox small{color:var(--muted);font-size:12.5px;font-weight:400}
.ogiftbox:has(input:checked){border-color:#b07cf0;background:color-mix(in srgb,#b07cf0 10%,transparent)}
.n4 .obtns{display:flex;justify-content:flex-end;gap:10px}.ogift{color:#b07cf0;font-weight:600}
@media (max-width:900px){.ngrid{grid-template-columns:minmax(0,1fr)}.ncol{min-width:0}}
@media (max-width:560px){.ncard{padding:14px}.ntiles{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.ntile{padding:10px 6px}
 .ntile i{font-size:22px}.ntile small{font-size:11.5px}.ndrop{padding:8px}.n1 .orow2{grid-template-columns:minmax(0,1fr) 64px}
 .n4 .obtns .btn{flex:1}}
"""

# Neuer Auftrag: Kacheln öffnen den Rechner-Dialog (Slicer-Datei, Screenshot, Link, von Hand), Datei oder Bild auf die
# Fläche ziehen bzw. einfügen, „Datei behalten“, kalkulierten Preis übernehmen, Geschenk sperrt den Preis.
NEW_JS = r"""
(()=>{const f=document.querySelector('form.nform'),dlg=document.getElementById('kdlg');if(!f||!dlg||!dlg.openFor)return;
 const k=f.querySelector('.kcalc'),keep=f.querySelector('.nkeepin'),kt=f.querySelector('.nkeeptxt'),drop=f.querySelector('.ndrop');
 const lang=document.documentElement.lang||'de';
 function go(){dlg.openFor(k);const C=dlg.calc(),kk=dlg.querySelector('.kkeepin');if(kk)kk.checked=keep.checked;return C}
 keep.onchange=()=>{kt.textContent=keep.checked?kt.dataset.on:kt.dataset.off};
 f.querySelectorAll('.ntile').forEach(b=>b.onclick=()=>{const C=go(),s=b.dataset.src;
  if(s==='slc')C.pickSlicer();else if(s==='shot')dlg.querySelector('.kshotin').click();
  else if(s==='link')dlg.querySelector('.kurlin').focus();else{const h=dlg.querySelector('.khand');if(h)h.click()}});
 const isSlc=x=>/\.(3mf|gcode|gco|g)$/i.test(x.name);
 drop.addEventListener('dragover',ev=>{ev.preventDefault();drop.classList.add('kdrop')});
 drop.addEventListener('dragleave',ev=>{if(!drop.contains(ev.relatedTarget))drop.classList.remove('kdrop')});
 drop.addEventListener('drop',ev=>{ev.preventDefault();drop.classList.remove('kdrop');const fs=[...ev.dataTransfer.files];
  const s=fs.find(isSlc);if(s){go().slicerFile(s);return}const i=fs.find(x=>x.type.startsWith('image/'));if(i)go().ocrFile(i)});
 document.addEventListener('paste',ev=>{if(dlg.open)return;const a=document.activeElement;if(a&&/^(INPUT|TEXTAREA)$/.test(a.tagName)&&a.type!=='checkbox'){
   const it0=[...(ev.clipboardData||{}).items||[]].find(i=>i.type&&i.type.startsWith('image/'));if(!it0)return}
  const it=[...(ev.clipboardData||{}).items||[]].find(i=>i.type&&i.type.startsWith('image/'));if(!it)return;
  ev.preventDefault();ev.stopImmediatePropagation();go().ocrFile(it.getAsFile())},true);
 const box=f.querySelector('.nprice'),ag=f.querySelector('.nagreed'),gift=f.querySelector('input[name=gift]'),tp=f.querySelector('.ntakep');
 const eur=v=>{let x=v.toFixed(2);return lang==='en'?x:x.replace('.',',')};
 f.addEventListener('kcalc',ev=>{const Q=ev.detail;if(!Q){box.hidden=true;return}
  f.querySelector('.ncost').textContent=PLCalc.eur(Q.cost);box.hidden=false;
  if(Q.price!=null){tp.hidden=false;tp.textContent=_t("{p} übernehmen").replace('{p}',PLCalc.eur(Q.price));tp.onclick=()=>{ag.value=eur(Q.price)}}else tp.hidden=true});
 const sync=()=>{ag.disabled=gift.checked;box.classList.toggle('off',gift.checked)};gift.onchange=sync;sync()})();
"""


def share_button(o: dict[str, Any]) -> str:
    """📤 Teilen am Auftrag: nach der Abrechnung Bon (Kunde/intern) und Etikett des abgerechneten Projekts bzw. Drucks,
    immer der Bericht in seinen Varianten. Gleiches Menü wie auf der Druck-/Projektseite (SHARE_JS)."""
    from .pages import _share_button, report_item

    oid = o["id"]
    billed = o.get("billed") if o.get("state") in ("billed", "archived") else None
    ref = {"id": f"A{oid}", "task_name": o.get("title") or t("Auftrag"), "code": (billed or {}).get("code") or o.get("code")}
    extra = [report_item(f"export/order/{oid}.pdf", ref, t("Fotos, Platten, Drucke, Kosten, Links und QR-Codes"))]
    return _share_button(billed, extra, pdf=False)


def _due_edit(o: dict[str, Any], act: str) -> str:
    """Termin-Chip: Antippen öffnet den Datumswähler, Auswahl speichert sofort (leer = kein Termin)."""
    chip = _due_chip(o) or f'<span class="odue none">📅 {e(t("＋ Termin"))}</span>'
    return (f'<form method="post" action="{act}" class="oduef" title="{e(t("Termin ändern"))}"><input type="hidden" name="do" value="field">'
            f'<input type="hidden" name="f" value="due">{chip}<input type="date" name="v" value="{e(o.get("due") or "")}" aria-label="{e(t("Termin"))}"></form>')


def _gift_edit(o: dict[str, Any], act: str) -> str:
    """Geschenk-Chip im Kopf neben dem Termin: antippen schaltet um (vorher lag das nur unter ⋯ → Alles bearbeiten)."""
    on = bool(o.get("gift"))
    q = ""
    if not on and o.get("agreed_price") is not None:  # Geschenk löscht den vereinbarten Preis: vorher fragen
        q = f' data-q="{e(t("Als Geschenk markieren? Der vereinbarte Preis {p} wird entfernt.", p=fmt_num(o["agreed_price"], 2, "€")))}"'
    tip = t("Doch berechnen") if on else t("Als Geschenk markieren: kein Preis, zählt nirgends als offen")
    lab = f'🎁 {t("Geschenk")} ✕' if on else f'🎁 {t("Geschenk?")}'
    return (f'<form method="post" action="{act}" class="ogiftf"{q}><input type="hidden" name="do" value="field">'
            f'<input type="hidden" name="f" value="gift"><input type="hidden" name="v" value="{0 if on else 1}">'
            f'<button class="ogch{" on" if on else ""}" title="{e(tip)}" aria-pressed="{"true" if on else "false"}">{e(lab)}</button></form>')


def _price_edit(o: dict[str, Any], act: str) -> str:
    """In der Preis-Kachel: vereinbarten Preis direkt eintragen/ändern; bei Geschenk „Doch berechnen“."""
    hid = f'<input type="hidden" name="do" value="field">'
    if o.get("gift"):
        return (f'<div class="opred"><form method="post" action="{act}">{hid}<input type="hidden" name="f" value="gift"><input type="hidden" name="v" value="0">'
                f'<button class="lnk">✕ {e(t("Doch berechnen"))}</button></form></div>')
    has = o.get("agreed_price") is not None
    form = (f'<form method="post" action="{act}" class="opref" hidden>{hid}<input type="hidden" name="f" value="agreed">'
            f'<input name="v" inputmode="decimal" value="{fmt_input(o["agreed_price"]) if has else ""}" placeholder="0,00" aria-label="{e(t("Vereinbarter Preis (gesamt)"))}">'
            f'<span>€</span><button class="btn sm primary">✓</button><button type="button" class="btn sm opx">✕</button>'
            f'<small class="muted">{e(t("gesamt, leer = kein fester Preis"))}</small></form>')
    btn = (f'<button type="button" class="lnk opeb">✎ {e(t("Preis ändern"))}</button>' if has
           else f'<button type="button" class="lnk opeb">＋ {e(t("Preis vereinbaren"))}</button>')  # Geschenk: Chip im Kopf
    return f'<div class="opred">{btn}</div>{form}'


def note_box(o: dict[str, Any], act: str) -> str:
    """Notiz direkt auf der Auftragsseite: antippen, tippen, speichert von selbst."""
    n = o.get("note") or ""
    shown = (f'<span class="tx">{e(n)}</span>' if n else f'<span class="tx emp">{e(t("Notiz hinzufügen …"))}</span>')
    return (f'<div class="onbox{"" if n else " empty"}" data-act="{e(act)}" tabindex="0" role="button" aria-label="{e(t("Notiz bearbeiten"))}">'
            f'<span class="ic">📝</span>{shown}<span class="st"></span>'
            f'<textarea hidden rows="3" aria-label="{e(t("Notiz"))}">{e(n)}</textarea></div>')


def page_order(store: Store, o: dict[str, Any], saved: str | None = None, show_link: bool = False,
               q: str | None = None, pre: str | None = None, again: bool = False) -> str:
    from .ui import printer_names

    names = printer_names(store)
    oid = o["id"]
    act = f"orders/{oid}"
    est = estimate(o)
    st = o["state"]
    attach_billed(store, o)
    meta = []
    live = st not in ("billed", "archived")  # Kunde, Termin und Preis direkt ändern, solange nicht abgerechnet
    if live:
        # Kunden-Chip: dieselbe Schnellauswahl wie auf der Druckseite, ↗ führt zur Kundenseite
        if o.get("customer_id"):
            meta.append(f'<span role="button" tabindex="0" class="tag kset ocust" data-cur="{o["customer_id"]}" '
                        f'title="{e(t("Kunde ändern"))}">{"🏠" if o.get("customer_nobill") else "👤"} {e(o.get("customer_name") or "")}</span>'
                        f'<a class="ocgo" href="customer?id={o["customer_id"]}" title="{e(t("Zur Kundenseite"))}" aria-label="{e(t("Zur Kundenseite"))}">↗</a>')
        else:
            meta.append(f'<span role="button" tabindex="0" class="kchip ocust">👤 {e(t("＋ Kunde"))}</span>')
        if o.get("customer_margin"):
            meta.append(f'<span class="calc">{e(t("+{p} %", p=fmt_input(o["customer_margin"])))}</span>')
    elif o.get("customer_id"):
        meta.append(f'<a href="customer?id={o["customer_id"]}">{e(o.get("customer_name") or "")}</a>')
        if o.get("customer_margin"):
            meta.append(f'<span class="calc">{e(t("+{p} %", p=fmt_input(o["customer_margin"])))}</span>')
    else:
        meta.append(e(who_label(o)))
    meta.append(e(t("angelegt {d}", d=fmt_date(o["created_at"], "date_s"))))
    oc = code_of(o)
    if oc:  # PL-Nummer: Suche und QR-Codes finden den Auftrag darüber
        meta.insert(0, f'<span class="ocode" title="{e(t("Auftrags-ID: tippe sie in die Suche, um den Auftrag wiederzufinden"))}">{e(code_label(oc))}</span>')
    billed_row = o.get("billed") if st in ("billed", "archived") else None
    raw_link = (f'<a class="btn lnk" href="job?id={billed_row["id"]}&amp;raw=1" title="{e(t("Abrechnungszeile mit Bearbeiten, Drucke hinzufügen und Auflösen"))}">'
                f'📦 {e(t("Abrechnungszeile öffnen"))}</a>') if billed_row else ""
    # Offene Aufträge: Kunde, Titel, Termin, Preis, Geschenk und Notiz stehen direkt auf der Seite, das Sammelformular nur noch
    # für abgerechnete/erledigte Aufträge (dort gibt es die Chips nicht)
    all_edit = ("" if live else f'<button type="button" class="btn lnk" data-tgl="oedit" title="{e(t("Alle Angaben in einem Formular"))}">'
                f'✏️ {e(t("Alles bearbeiten"))}</button>')
    src_row = _src_chips(o["items"][0], act) if len(o["items"]) == 1 else ""  # mehrere Positionen: Chips an jeder Position
    # Kopf wie auf der Druckseite: Zurück links, kleine Knöpfe rechts, darunter Titel
    from . import collection as _coll

    coll = (_coll.collect_button(store, o, f"order?id={oid}").replace('class="btn ocoll', 'class="btn sm ocoll', 1)
            if st in ("done", "billed", "archived") else "")
    head = (f'<div class="dtop"><a class="back" href="orders">← {e(t("alle Aufträge"))}</a><span class="dact">'
            f'{coll}{share_button(o)}'
            f'<details class="orep omore"><summary class="btn sm" title="{e(t("Mehr"))}" aria-label="{e(t("Mehr"))}">⋯</summary>'
            f'<div class="orepm">{raw_link}{all_edit}'
            f'<button type="button" class="btn lnk" data-tgl="oagain" title="{e(t("Neuer Auftrag mit denselben Positionen"))}">↻ {e(t("Nochmal drucken"))}</button>'
            f'<form method="post" action="{act}" class="odel" data-q="{e(t("Auftrag löschen? Die Drucke bleiben erhalten."))}">'
            f'<input type="hidden" name="do" value="delete"><button class="btn lnk danger" title="{e(t("Auftrag löschen"))}">🗑 {e(t("Löschen"))}</button></form></div></details></span></div>'
            f'<div class="odh"><div><h2 id="otit">{e(o.get("title") or t("Auftrag"))}<button type="button" class="oten" title="{e(t("Titel ändern"))}" aria-label="{e(t("Titel ändern"))}">✎</button></h2>'
            f'<form method="post" action="{act}" class="otitf" hidden><input type="hidden" name="do" value="field"><input type="hidden" name="f" value="title">'
            f'<input name="v" maxlength="120" required value="{e(o.get("title") or "")}" aria-label="{e(t("Titel"))}"><button class="btn sm primary">✓</button>'
            f'<button type="button" class="btn sm otx">✕</button></form>'
            f'<div class="meta">{" · ".join(meta)} {_due_edit(o, act) if live else _due_chip(o)}{" " + _gift_edit(o, act) if live and not (o.get("customer_nobill") and not o.get("gift")) else ""} {_status_chip(st)}{flag_menu(o, f"order?id={oid}") if st in ("open", "running") else ""}</div>{src_row}</div></div>'
            f'{pause_strip(o, f"order?id={oid}")}')
    if saved:
        head += f'<p class="osaved">{e(saved if saved != "1" else t("Gespeichert."))}</p>'

    # Bearbeiten (eingeklappt)
    c_name = o.get("customer_name") or ""
    n_items = len(o["items"])
    edit = (f'<form method="post" action="{act}" id="oagain" class="oform card oagainf"{"" if again else " hidden"}><input type="hidden" name="do" value="again">'
            f'<p class="w"><b>↻ {e(t("Nochmal als neuer Auftrag"))}</b><br><small class="muted">'
            f'{e(tn(n_items, "{n} Position wird übernommen, mit Stückzahl, Platten, Schätzung und Link. Drucke, Zahlungen, Termin und Preis fangen neu an.", "{n} Positionen werden übernommen, mit Stückzahl, Platten, Schätzung und Link. Drucke, Zahlungen, Termin und Preis fangen neu an."))}</small></p>'
            f'<label>{e(t("Kunde"))}<input name="customer" list="custlist" value="{e(c_name)}" autocomplete="off"></label>'
            f'<label>{e(t("Titel"))}<input name="title" maxlength="120" value="{e(o.get("title") or "")}"></label>'
            f'<div class="w obtns"><button type="button" class="btn" data-tgl="oagain">{e(t("Abbrechen"))}</button>'
            f'<button class="btn primary">{e(t("Auftrag anlegen"))}</button></div></form>')
    edit += (f'<form method="post" action="{act}" id="oedit" class="oform card" hidden><input type="hidden" name="do" value="save">'
            f'<label>{e(t("Kunde"))}<input name="customer" list="custlist" value="{e(c_name)}" autocomplete="off"></label>'
            f'<label>{e(t("Titel"))}<input name="title" maxlength="120" value="{e(o.get("title") or "")}"></label>'
            f'<label>{e(t("Bis"))}<input type="date" name="due" value="{e(o.get("due") or "")}"></label>'
            f'<label>{e(t("Vereinbarter Preis (gesamt)"))}<input name="agreed" inputmode="decimal" value="{fmt_input(o.get("agreed_price")) if o.get("agreed_price") is not None else ""}" placeholder="{e(t("optional, €"))}"{" disabled" if o.get("gift") else ""}></label>'
            f'{_gift_box(bool(o.get("gift")))}'
            f'<label class="w">{e(t("Notiz"))}<textarea name="note" rows="6" class="onotes">{e(o.get("note") or "")}</textarea></label>'
            f'<div class="w obtns"><button class="btn primary">{e(t("Speichern"))}</button></div></form>')

    # Kennzahlen
    price = o.get("agreed_price")
    price_sub = t("vereinbart") if price is not None else price_label(o, est)
    ai = agreed_info(o)
    agreed_fix = ""
    if ai and st not in ("billed", "archived"):
        # vereinbarter Preis ist immer der Gesamtpreis: Stückpreis dazuschreiben, damit klar ist, wofür er gilt
        if ai["each"] is not None and ai["qty"] > 1:
            price_sub = t("vereinbart, gesamt für {n} Stk. · {p}/Stk.", n=ai["qty"], p=fmt_num(ai["each"], 2, "€"))
        elif ai["qty"]:
            price_sub = t("vereinbart, gesamt für {n} Stk.", n=ai["qty"])
        if ai["scaled"] is not None:
            btn = lambda mode, label: (f'<form method="post" action="{act}"><input type="hidden" name="do" value="agreed">'  # noqa: E731
                                       f'<input type="hidden" name="mode" value="{mode}"><button class="btn sm{" primary" if mode == "scale" else ""}">{e(label)}</button></form>')
            agreed_fix = (f'<div class="oagfix"><span>⚠ {e(t("Vereinbart für {a} Stk., jetzt {b} Stk.", a=ai["then"], b=ai["qty"]))}</span>'
                          f'<div class="b">{btn("scale", t("{p} (gleicher Stückpreis)", p=fmt_num(ai["scaled"], 2, "€")))}'
                          f'{btn("keep", t("{p} bleibt", p=fmt_num(ai["price"], 2, "€")))}</div></div>')
    if price is None:
        price = est["price"]
    if st == "billed" and o.get("billed"):
        from .pages import amount_due
        price, price_sub = amount_due(o["billed"]), t("Endpreis")
    nobill = bool(o.get("customer_nobill")) and not o.get("gift")
    if o.get("gift"):
        price, price_sub = None, t("Geschenk, wird nicht berechnet")
    elif nobill:
        price, price_sub = None, t("Eigenbedarf")
    price_ed = _price_edit(o, act) if live and not nobill else ""
    pct = est["done"] / est["qty"] * 100 if est["qty"] else 0
    rest = (f'~ {fmt_hours(est["rest_min"] / 60)}' if est["rest_min"] else ("–" if est["plates"] else "✓"))
    rest_sub = (tn(est["plates"], "{n} Platte", "{n} Platten") if est["plates"] else t("alles gedruckt"))
    if est["missing"] and est["plates"]:
        rest_sub += " · " + t("ohne Schätzung: {n}", n=est["missing"])
    all_sets = bool(o["items"]) and all(i.get("pl") for i in o["items"])
    # Eigenbedarf („Keine Abrechnung“): statt Preis die Rohkosten (Filament + Strom, ohne Drucker); Kunde ohne Marge: klein darunter
    ac = actual_costs(o)
    raw_tot = ac["raw"] + ac["extras"]
    raw_sub = t("Filament + Strom + Zubehör, ohne Drucker") if ac["extras"] > 0.004 else t("Filament + Strom, ohne Drucker")
    raw_line = ""
    if nobill:
        last_tile = (f'<div class="calc"><small>{e(t("Rohkosten"))}</small><b class="acc">{fmt_num(raw_tot, 2, "€") if ac["n"] else "–"}</b>'
                     f'<em>{e(t("Eigenbedarf") + " · " + raw_sub)}</em></div>')
    else:
        last_tile = (f'<div class="calc"><small>{e(t("Preis"))}</small><b class="acc">{fmt_num(price, 2, "€") if price is not None else ("🎁" if o.get("gift") else "–")}</b>'
                     f'<em>{e(price_sub)}</em>{agreed_fix}{price_ed}</div>')
        if not o.get("customer_margin") and ac["n"]:
            raw_line = f'<em class="rkl rk" title="{e(raw_sub)}">{e(t("Rohkosten {v}, ohne Drucker", v=fmt_num(raw_tot, 2, "€")))}</em>'
    # Druckzeit bisher steht klein unter der Stückzahl (eine Kachel weniger)
    xj = o["extra_jobs"]
    n_jobs = est["n_jobs"] + len(xj)
    from .pages import print_hours
    hours = est["hours"] + print_hours(xj) if xj else est["hours"]
    done_sub = f'{pct:.0f} %' + (f' · {tn(n_jobs, "{n} Druck", "{n} Drucke")} · {fmt_hours(hours)}' if n_jobs else "")
    kp = (f'<div class="okp"><div><small>{e(t("Sätze") if all_sets else t("Stück"))}</small><b>{est["done"]} / {est["qty"]}</b><em>{e(done_sub)}</em></div>'
          f'<div><small>{e(t("Noch zu drucken"))}</small><b>{rest}</b><em>{e(rest_sub)}</em></div>'
          f'<div class="calc"><small>{e(t("Kosten bisher"))}</small><b>{fmt_num(ac["total"], 2, "€")}</b><em>{e(t("Druck, Zubehör, Arbeit"))}</em>{raw_line}</div>'
          f'{last_tile}</div>')
    cdet = cost_detail(store, o, est, price, price_sub, all_sets)  # steht im Tab Abrechnung

    # Drucke je Position: eine Zeile pro Druck, Name öffnet immer die Druckseite
    # ✂ Verteilen: Namen der beteiligten Positionen und mögliche Ziele (nur wenn ein Druck mehrere Stück hat)
    dlabels: dict[int, str] = {}
    dopts: list[dict[str, Any]] = []
    if any((j.get("full_qty") or j.get("quantity") or 1) > 1 or j.get("dist") for i in o["items"] for j in i["jobs"]):
        dopts = [c for c in _alloc.choices(store) if c["order_id"] != oid]
        dlabels = {c["id"]: (c["title"] or t("Auftrag")) + " · " + (c["label"] or "") for c in dopts}
        ids = {r["item_id"] for i in o["items"] for j in i["jobs"] for r in (j.get("dist") or []) if r["item_id"]} | \
              {j.get("order_item_id") for i in o["items"] for j in i["jobs"] if j.get("alloc_item")}
        for r in store._conn.execute(f"SELECT i.id, COALESCE(m.name, i.name) AS label, o.title FROM order_items i JOIN orders o ON o.id = i.order_id "
                                     f"LEFT JOIN models m ON m.id = i.model_id WHERE i.id IN ({','.join(str(int(x)) for x in ids if x) or '0'})"):
            dlabels[r["id"]] = (r["title"] or t("Auftrag")) + " · " + (r["label"] or "")
    job_lines: dict[int, str] = {}
    plate_lines: dict[int, str] = {}  # Druckzeilen, die unter ihrer Platte in der Tabelle stehen
    for i in o["items"]:
        pctx = _parts.context(store, i.get("model_id")) if i.get("pl") else None
        pnames = {p["plate"]: p["name"] for p in i["pl"]["plates"]} if i.get("pl") else {}
        jl = ""
        by_plate, covered = _plate_jobs(i)  # Drucke, die schon in der Platten-Tabelle stehen, nicht doppelt auflisten
        for j in i["jobs"]:
            pchip = ""
            if pctx is not None and (j.get("gcode_plate") or j.get("parts")):
                cols, src = _parts.job_cols(j, pctx)
                bad = set(fail_parts(j)) if partial(j) and not j.get("fail_names") else set()
                if cols and bad:  # misslungene Teile durchgestrichen
                    lab_h = ", ".join(f'<s class="tfx">{e(pnames.get(c) or t("Platte {n}", n=c))}</s>' if c in bad
                                      else e(pnames.get(c) or t("Platte {n}", n=c)) for c in cols)
                else:
                    lab_h = e(_parts.describe(cols, pnames) if cols else t("Platte {n}", n=j.get("gcode_plate")))
                auto_w = src == "job" and j.get("parts_ask") == _parts.AUTO_WEIGHT and j.get("gcode_plate")
                tip = (t("Laut Drucker Platte {n}, am Gewicht erkannt", n=j["gcode_plate"]) if auto_w else t("Was ist auf dieser Platte?"))
                pchip = (f' <details class="pjm"><summary title="{e(tip)}">▦ {lab_h}'
                         f'{" ⚖" if auto_w else " ✎" if src == "job" else ""} ▾</summary>{_parts.editor(store, j, i, f"order?id={oid}#od", pctx)}</details>')
            elif j.get("gcode_plate"):
                pchip = " · " + e(t("Platte {n}", n=j["gcode_plate"]))
            dnote = ""
            if j.get("alloc_item"):
                dnote = " · " + e(t("{n} von {m} Stk., gedruckt für „{a}“", n=j.get("quantity") or 1, m=j.get("full_qty") or 1,
                                    a=j.get("home_title") or t("Auftrag")))
            elif j.get("dist"):
                dnote = " · " + e(t("{n} von {m} Stk. hier", n=j.get("quantity") or 0, m=j.get("full_qty") or 1))
            stj = (f'<span class="ost running">{e(t("läuft"))}</span>' if j["state"] != "done" else
                   f'<span class="ost bad">{e(t("Fehldruck"))}</span>' if j["is_scrap"] else
                   f'<a class="ost bad" href="job?id={j["id"]}#fd" title="{e(t("Teil-Fehldruck: einzelne Teile misslungen"))}">⚠ {e(t("teilweise"))}</a>' if partial(j) else
                   f'<span class="ost done">{e(t("fertig"))}</span>')
            line = (f'<div class="ojl"><span class="d">{fmt_date(j.get("start_ts"), "dm_hm")}</span>'
                   f'<span><a href="job?id={j["id"]}">{e(j.get("task_name") or t("Druck"))}</a> <small class="muted">{e(code_label(j.get("code")))}{dnote}</small>{pchip}</span>'
                   f'<span>{e(names.get(j["printer"], j.get("printer_name") or j["printer"]))}</span>'
                   f'<span class="n">{e(t("{n} Stk.", n=j.get("quantity") or 1))}{_dist_ctl(store, j, i, act, dlabels, dopts)}</span>{stj}'
                   f'<form method="post" action="{act}"><input type="hidden" name="do" value="{"unalloc" if j.get("alloc_item") else "unlink"}">'
                   f'<input type="hidden" name="job" value="{j["id"]}"><input type="hidden" name="item" value="{i["id"]}">'
                   f'<button class="btn lnk" title="{e(t("Zuordnung lösen"))}">✕</button></form></div>')
            if j["id"] in covered:
                plate_lines[j["id"]] = line
            else:
                jl += line
        job_lines[i["id"]] = jl
    extra_lines = ""
    for j in o["extra_jobs"]:  # nur im abgerechneten Projekt, keiner Position zugeordnet
        stj = (f'<span class="ost running">{e(t("läuft"))}</span>' if j["state"] != "done" else
               f'<span class="ost bad">{e(t("Fehldruck"))}</span>' if j.get("is_scrap") else
               f'<span class="ost done">{e(t("fertig"))}</span>')
        extra_lines += (f'<div class="ojl ox"><span class="d">{fmt_date(j.get("start_ts"), "dm_hm")}</span>'
                        f'<span><a href="job?id={j["id"]}">{e(j.get("task_name") or t("Druck"))}</a> <small class="muted">{e(code_label(j.get("code")))}</small></span>'
                        f'<span>{e(names.get(j["printer"], j.get("printer_name") or j["printer"]))}</span>'
                        f'<span class="n">{e(t("{n} Stk.", n=j.get("quantity") or 1))}</span>{stj}'
                        f'<form method="post" action="{act}"><input type="hidden" name="do" value="unextra">'
                        f'<input type="hidden" name="job" value="{j["id"]}">'
                        f'<button class="btn lnk" title="{e(t("Aus dem Auftrag lösen"))}">✕</button></form></div>')

    # Positionen
    prs = _calc_printers(store)
    rows = ""
    for i in o["items"]:
        s = i.get("stats") or {}
        sub = []
        if i.get("pl"):
            sub.append(tn(len(i["pl"]["plates"]), "{n} Platte pro Satz", "{n} Platten pro Satz"))
            if i.get("model_fav"):
                sub.append("★ " + t("Favorit"))
        elif i["model_id"]:
            pp = s.get("per_plate")
            if pp:
                sub.append(tn(pp, "{n} Stk. pro Platte", "{n} Stk. pro Platte"))
            if s.get("min"):
                sub.append("~" + fmt_hours(s["min"] / 60))
            if i.get("model_fav"):
                sub.append("★ " + t("Favorit"))
        else:
            sub.append(t("Freitext, noch kein Modell"))
        run = bool(i["running"])
        state_txt = _live(i, names) if run else (f'<span class="muted">{e(t("fertig"))}</span>' if i["done"] >= i["qty"]
                                                  else f'<span class="muted">{e(tn(i["pl"]["n_open"], "noch {n} Platte", "noch {n} Platten"))}</span>' if i.get("pl")
                                                  else f'<span class="muted">{e(t("noch nicht gedruckt") if not i["done"] else t("{n} fehlen", n=i["qty"] - i["done"]))}</span>')
        # Titel öffnet wie die Druckzeilen darunter die Druckseite (bei genau einem Druck), sonst kein Sprung woandershin
        stk = item_stock(store, o, i)
        if stk and stk["stock"]:
            state_txt += f' <span class="ostk1">· 📦 {e(tn(stk["stock"], "{n} Stk. in den Vorrat", "{n} Stk. in den Vorrat"))}</span>'
        if stk and stk["away"]:
            state_txt += f' <span class="ostk1">· ✂ {e(tn(stk["away"], "{n} Stk. an anderen Auftrag", "{n} Stk. an andere Aufträge"))}</span>'
        model_link = (f'<a href="job?id={i["jobs"][0]["id"]}">{e(i["label"])}</a>' if len(i["jobs"]) == 1 else e(i["label"]))
        if i["model_id"]:  # direkter Weg zum Modell (dort dieselben Fotos, Design, Nochmal drucken)
            sub.append(f'\x00<a class="omdl" href="model?id={i["model_id"]}" title="{e(t("Details: Fotos, Platten, Drucke"))}">🧩 {e(t("Modell"))}</a>')
        if i.get("slicer_file"):
            sf = e(i["slicer_file"])
            sub.append(f'\x00<a href="slicer/{e(i["slicer_keep"])}" download title="{e(t("Behaltene Slicer-Datei herunterladen"))}">📄 {sf}</a>'
                       if i.get("slicer_keep") else f'\x00<span title="{e(t("Aus dieser Slicer-Datei geschätzt; Drucke dieser Datei werden der Position zugeordnet"))}">📄 {sf}</span>')
        rows += (f'<div class="oprow">{_img(i, "big")}<div class="nm"><b>{model_link}</b><small>{" · ".join(x[1:] if x.startswith(chr(0)) else e(x) for x in sub)}'
                 f' <button type="button" class="btn lnk oied" data-tgl="oi{i["id"]}" title="{e(t("Position bearbeiten"))}">✏️</button></small>{_src_chips(i, act) if len(o["items"]) > 1 else ""}</div>'
                 f'<div class="pg">{_bar(i["pl"]["n_done"] if i.get("pl") else i["done"], (i["pl"]["n_print"] or 1) if i.get("pl") else i["qty"], run)}<small>{state_txt}</small></div>'
                 f'<b class="c">{i["done"]} / {i["qty"]}{"<small> " + e(t("Sätze")) + "</small>" if i.get("pl") else ""}</b>'
                 f'<form method="post" action="{act}" class="oqty"><input type="hidden" name="do" value="qty"><input type="hidden" name="item" value="{i["id"]}">'
                 f'<button name="d" value="-1" class="btn" title="{e(t("Stückzahl verringern"))}">−</button>'
                 f'<button name="d" value="1" class="btn" title="{e(t("Stückzahl erhöhen"))}">＋</button></form>'
                 f'<form method="post" action="{act}" class="odel" data-q="{e(t("Position entfernen? Zugeordnete Drucke bleiben erhalten."))}">'
                 f'<input type="hidden" name="do" value="del_item"><input type="hidden" name="item" value="{i["id"]}">'
                 f'<button class="btn" title="{e(t("Position entfernen"))}">✕</button></form></div>')
        if job_lines.get(i["id"]):
            rows += f'<div class="ojls">{job_lines[i["id"]]}</div>'
        rows += (f'<form method="post" action="{act}" class="oform oitem card" id="oi{i["id"]}" hidden><input type="hidden" name="do" value="item">'
                 f'<input type="hidden" name="item" value="{i["id"]}">'
                 + (f'<label class="w">{e(t("Name"))}<input name="name" maxlength="120" value="{e(i.get("name") or "")}"></label>' if not i["model_id"] else "")
                 + f'{_item_more(i, prs, store)}<div class="w obtns"><button class="btn primary">{e(t("Speichern"))}</button></div></form>')
        rows += _plate_box(store, o, i, act, plate_lines)
    if not rows:
        rows = f'<p class="muted">{e(t("Noch keine Positionen. Füge ein Modell oder Freitext hinzu."))}</p>'
    add = (f'<form method="post" action="{act}" class="oaddf"><input type="hidden" name="do" value="add">'
           f'<input name="item" list="modellist" autocomplete="off" placeholder="{e(t("Modell oder Freitext …"))}">'
           f'<input name="qty" inputmode="numeric" value="1" class="num" aria-label="{e(t("Stück"))}">'
           f'<input name="url" type="url" class="ourl" placeholder="🔗 {e(t("Link (optional)"))}" aria-label="{e(t("Modell-Link (MakerWorld, Printables …)"))}">'
           f'<button type="button" class="btn kcalc" data-order="{o["id"]}" title="{e(t("Position kalkulieren: MakerWorld-Link, Screenshot oder von Hand"))}">🧮 {e(t("Kalkulieren"))}</button>'
           f'<button class="btn primary">＋ {e(t("Position"))}</button></form>')
    if extra_lines:
        rows += (f'<div class="oprow oxrow"><span class="big oph">＋</span><div class="nm"><b>{e(t("Weitere Drucke"))}</b>'
                 f'<small>{e(t("im abgerechneten Auftrag, keiner Position zugeordnet"))}</small></div></div><div class="ojls">{extra_lines}</div>')
    cand = ""
    if show_link and o["items"]:
        for c in candidates(store, o, q=q):
            sel = target_select(store, o["items"], c, pre)
            img = f'<img src="images/{e(c["image"])}" alt="" loading="lazy">' if c.get("image") else '<span class="oph"></span>'
            cand += (f'<form method="post" action="{act}" class="ocand"><input type="hidden" name="do" value="link"><input type="hidden" name="job" value="{c["id"]}">'
                     f'{img}<span><b>{e(c.get("task_name") or t("Druck"))}</b><small>{fmt_date(c.get("start_ts"), "dm_hm")} · '
                     f'{e(names.get(c["printer"], c.get("printer_name") or c["printer"]))} · {e(t("{n} Stk.", n=c.get("quantity") or 1))}'
                     f'{" · " + e(t("Fehldruck")) if c["is_scrap"] else ""}</small></span>'
                     f'{sel}<button class="btn">{e(t("Zuordnen"))}</button></form>')
        search = (f'<form method="get" action="order" class="osearch"><input type="hidden" name="id" value="{oid}"><input type="hidden" name="link" value="1">'
                  + (f'<input type="hidden" name="plate" value="{e(pre)}">' if pre else "")
                  + f'<input type="search" name="q" value="{e(q or "")}" placeholder="{e(t("Ältere Drucke suchen: Name, Datei oder PL-Nummer"))}">'
                  f'<button class="btn">{e(t("Suchen"))}</button></form>')
        hint = (f'<p class="muted ohint">{e(t("Bei Positionen pro Platte wählst du rechts die Platte. Steht ihr Name im Druck, ist sie schon gewählt."))}</p>'
                if any(i.get("pl") for i in o["items"]) else "")
        cand = (f'<div class="ocands" id="ocands"><h4>{e(t("Drucke zum Zuordnen"))}</h4>{search}{hint}{cand or "<p class=muted>" + e(t("Keine passenden Drucke gefunden.")) + "</p>"}'
                f'<a href="order?id={oid}">{e(t("Fertig"))}</a></div>')
    link_btn = (f'<a class="btn sm" href="order?id={oid}&link=1#ocands">＋ {e(t("Druck zuordnen"))}</a>' if o["items"] and not show_link else "")
    # Eine Liste: Positionen mit ihren Drucken darunter (früher eigener Kasten „Zugeordnete Drucke“)
    items = f'<div class="obox" id="od"><h3>{e(t("Positionen"))}<span class="sp"></span>{link_btn}</h3>{rows}{add}{cand}</div>'
    jobs_box = dist_picker(dopts) if dopts else ""
    # Zeitleiste wie auf der Projektseite: je Drucker eine Spur, zeigt, was parallel lief
    from .pages import _timeline
    all_jobs = [j for i in o["items"] for j in i["jobs"]] + o["extra_jobs"]
    if len(all_jobs) > 1:
        jobs_box += _timeline(all_jobs, names)

    # Abschluss
    if st in ("billed", "archived") and o.get("billed"):
        from .pages import customer_badges
        b = o["billed"]
        # dieselben Zahlungs-/Übergabe-Pillen wie in der Druckliste, damit beide Wege gleich weit führen
        pills = customer_badges(b)
        pills = f'<span class="obdg">{pills}</span>' if pills else ""
        fin = (f'<div class="ofin ok"><span class="ic">🧾</span><div>{e(t("Abgerechnet über"))} '
               f'<a href="job?id={b["id"]}">{e(b.get("task_name") or "")} · {e(code_label(b.get("code")))}</a>. '
               f'<a href="#ab">{e(t("Zahlung und Übergabe"))} →</a></div>{pills}'
               f'<form method="post" action="{act}"><input type="hidden" name="do" value="reopen"><button class="btn">{e(t("Wieder öffnen"))}</button></form></div>')
    elif st == "archived":
        fin = (f'<div class="ofin"><span class="ic">✓</span><div>{e(t("Als erledigt markiert."))}</div><span class="sp"></span>'
               f'<form method="post" action="{act}"><input type="hidden" name="do" value="reopen"><button class="btn">{e(t("Wieder öffnen"))}</button></form></div>')
    else:
        ready = st == "done"
        txt = (t("Alles gedruckt. Nach „Zur Abrechnung“ stehen Endpreis, Zahlung und Übergabe im Tab Abrechnung.")
               if ready else t("Sind alle Positionen gedruckt, rückt der Auftrag in „Fertig · abrechnen“. Abrechnen geht auch vorher."))
        if o.get("gift"):
            txt = (t("Alles gedruckt. Als Geschenk ist nichts zu kassieren: „Abschließen“ fasst die Platten zu einem Eintrag zusammen, danach kannst du übergeben oder versenden.")
                   if ready else t("Als Geschenk ist nichts zu kassieren. Sind alle Positionen gedruckt, fasst „Abschließen“ die Platten zu einem Eintrag zusammen."))
        elif o.get("agreed_price") is not None:
            txt += " " + t("Der vereinbarte Preis {p} wird Endpreis.", p=fmt_num(o["agreed_price"], 2, "€"))
        n_extra = surplus(o)
        extra = (f'<label class="ostock"><input type="checkbox" name="stock" value="1" checked> '
                 f'{e(t("{n} Stück mehr gedruckt – in den Vorrat", n=n_extra))}</label>'
                 if n_extra else "")
        fin = (f'<div class="ofin{" dstep todo" if ready else ""}"><span class="ic">🧾</span><div>{e(txt)}</div><span class="sp"></span>'
               f'<form method="post" action="{act}"><input type="hidden" name="do" value="close"><button class="btn">{e(t("Ohne Abrechnung erledigt"))}</button></form>'
               f'<form method="post" action="{act}" class="obill"><input type="hidden" name="do" value="bill">{extra}'
               f'<button class="{"big" if ready else "btn"}">{e(t("🎁 Abschließen") if o.get("gift") else "💶 " + t("Zur Abrechnung"))}</button></form></div>')
    note = note_box(o, act)
    fin = f'<div id="fin">{fin}</div>'
    # Tab Abrechnung: nach „Zur Abrechnung“ dieselben Bausteine wie auf der Projekt-/Druckseite (Endpreis, Zahlung,
    # Übergabe, Rabatt, Aufteilung), davor die Anzahlung; darunter immer „Kosten im Detail“.
    from . import split as _split
    from . import storage as _storage
    from .pages import (ACT_CSS, ACT_JS, BDG_CSS, DETAIL_CSS, PROJ_CSS, KPICK_CSS, KPICK_JS, SHARE_CSS, SHARE_JS, _deal_box,
                        billable, customer_picker)
    billed = o.get("billed") if st in ("billed", "archived") else None
    extra_html = extra_js = extra_css = ""
    if billed:
        bid = billed["id"]
        kids = store.children([bid]).get(bid, []) if billed.get("kind") == "project" else []
        if billable(billed):
            deal = _deal_box(billed, store.handovers(bid), store.payments(bid), back=f"order?id={oid}")
        elif billed.get("split"):  # aufgeteilt: jeder Anteil rechnet in der Aufteilung darüber selbst ab
            deal = ""
        else:
            deal = (f'<div class="obox"><p class="muted" style="margin:0">{e(t("Hier gibt es nichts abzurechnen: ohne Kunde, Eigenbedarf oder Fehldruck."))} '
                    f'<a href="job?id={bid}">{e(t("Zur Druckseite"))}</a></p></div>')
        if billed.get("split"):
            _split.attach(store, [billed], {bid: kids})
            deal = _split.split_box(store, billed, kids) + deal
        ab = deal
        extra_html = customer_picker(store.customers()) + _storage.picker_data(store) + _split.dialogs(store, billed, kids)
        extra_css = KPICK_CSS + _split.SPLIT_CSS + _storage.LOC_CSS
        extra_js = KPICK_JS + _storage.LPICK_JS + _storage.LPICK_RELOAD_JS + _split.SPLIT_JS
    else:
        # Kunden-Chip im Kopf nutzt dieselbe Schnellauswahl wie die Druckseite
        extra_html = customer_picker(store.customers())
        extra_css = KPICK_CSS
        extra_js = KPICK_JS + OEDIT_JS
        ab = deposit_box(store, o, act) + (
            f'<p class="muted ohint">{e(t("Endpreis, Zahlung und Übergabe gibt es hier, sobald du „Zur Abrechnung“ gewählt hast (Übersicht, unten)."))}</p>')
    ab += cdet
    n_ph = len(_gallery.photos(store, _gallery.order_jobs(store, o)))
    tabs = (f'<div class="tabs otabs" role="tablist"><button type="button" data-tab="ov" class="on">{e(t("Übersicht"))}</button>'
            f'<button type="button" data-tab="ab">{e(t("Abrechnung"))}</button>'
            f'<button type="button" data-tab="zk">{e(t("Arbeit & Zubehör") if billed else t("Arbeit"))}</button>'
            f'<button type="button" data-tab="ph">{e(t("Fotos ({n})", n=n_ph))}</button></div>')
    if billed:  # Arbeit & Zubehör des abgerechneten Projekts/Drucks gleich hier pflegen, Speichern führt zurück
        bq = "?back=" + quote(f"order?id={oid}", safe="")
        zk = re.sub(r'action="(api/jobs/\d+/(?:work|extras|mounted))"', lambda m: f'action="{m.group(1)}{bq}"',
                    _extras.box(store, billed) + _extras.picker(store, billed))
        zk += (f'<p class="muted ohint">{e(t("Gilt für alles, was über diesen Auftrag abgerechnet wurde."))} '
               f'{e(t("Die ⏱ Arbeit des Auftrags steckt schon darin."))}</p>' if o.get("work_moved") else "")
        extra_js += _extras.box_js(billed)
    else:
        zk = work_box(store, o)
    panes = (f'<section class="pane on" data-pane="ov">{items}{jobs_box}{fin}</section>'
             f'<section class="pane" data-pane="ab">{ab}</section>'
             f'<section class="pane" data-pane="zk">{zk}</section>'
             f'<section class="pane" data-pane="ph">{_gallery.order_box(store, o)}</section>')
    from .filneed import order_warning

    filw = order_warning(store, oid) if live else ""
    body = f'{head}{edit}{note}{filw}{kp}{tabs}{panes}{_custlist(store)}{_modellist(store)}{extra_html}{_coll.collect_dialog() if coll else ""}'
    return layout(o.get("title") or t("Auftrag"), "orders",
                  f'<style>{DETAIL_CSS}{PROJ_CSS}{CSS}{_extras.BOX_CSS}{_calc.CSS}{_parts.CSS}{BDG_CSS}{ACT_CSS}{SHARE_CSS}{_gallery.CSS}{_coll.COLLECT_CSS}{extra_css}</style>{body}{_calc.dialog(store)}',
                  _coll.COLLECT_JS + ORDER_JS + OTAB_JS + _gallery.JS + REP_JS + SHARE_JS + _calc.CALC_JS + _calc.DIALOG_JS + _calc.QUICK_JS + ACT_JS
                  + extra_js + "bindAct(()=>location.reload());")


# Tabs der Auftragsseite: #ov/#ab/#zk/#ph wählt den Tab, ein anderer Anker (z. B. #od, #dep, #oph) öffnet den Tab,
# in dem er steht, und springt hin.
OTAB_JS = r"""
(function(){const bs=document.querySelectorAll('.otabs button');if(!bs.length)return;
 function tab(n){bs.forEach(b=>b.classList.toggle('on',b.dataset.tab===n));
   document.querySelectorAll('.pane[data-pane]').forEach(p=>p.classList.toggle('on',p.dataset.pane===n))}
 bs.forEach(b=>b.onclick=()=>{tab(b.dataset.tab);history.replaceState(null,'','#'+b.dataset.tab)});
 function fromHash(){const h=decodeURIComponent(location.hash.slice(1));if(!h)return;
   if([...bs].some(b=>b.dataset.tab===h)){tab(h);return}
   let el=null;try{el=document.getElementById(h)}catch(_){}const p=el&&el.closest('.pane[data-pane]');
   if(p){tab(p.dataset.pane);setTimeout(()=>el.scrollIntoView({block:'start'}),0)}}
 fromHash();addEventListener('hashchange',fromHash);
 document.addEventListener('click',ev=>{const a=ev.target.closest('a[href^="#"]');if(!a)return;const h=a.getAttribute('href').slice(1);
   if([...bs].some(b=>b.dataset.tab===h)){ev.preventDefault();tab(h);history.replaceState(null,'','#'+h)}});
})();
"""



REP_JS = r"""
document.addEventListener('click',ev=>document.querySelectorAll('details.orep[open]').forEach(d=>{if(!d.contains(ev.target))d.open=false}));
document.addEventListener('click',ev=>{const m=ev.target.closest('.orepm');if(m&&ev.target.closest('a,button'))m.parentElement.open=false});
"""


# ---- Platten pro Position (siehe app/plates.py) ------------------------------------------

def _swatches(colors: list[str], want: bool = False) -> str:
    cls, tip = ("osw want", t("gewünschte Farbe") + " ") if want else ("osw", "")
    return "".join(f'<i class="{cls}" style="background:{e(c)}" title="{e(tip + c)}"></i>' for c in colors[:4])


def _parts_tip(p: dict[str, Any]) -> str:
    """Hover-Text einer Platte beim Zuordnen: welche Teile darauf sind (steht sonst nur in der Platten-Tabelle)."""
    parts = p.get("parts")
    return t("Teile:") + " " + parts if parts and parts != p.get("name") else ""


def _parts_hint(p: dict[str, Any]) -> str:
    """Kurzfassung der Teile hinter dem Plattennamen in Auswahllisten."""
    tip = _parts_tip(p)
    return " – " + (tip if len(tip) <= 70 else tip[:68] + "…") if tip else ""


def _job_title(j: dict[str, Any]) -> str:
    n = j.get("task_name") or str(j.get("gcode_file") or "").rsplit("/", 1)[-1] or "?"
    return n if len(n) <= 48 else n[:46] + "…"


def _plate_jobs(i: dict[str, Any]) -> tuple[dict[int, list[dict[str, Any]]], set[int]]:
    """Pro Platte die Drucke dieser Position, die in ihren Feldern stehen (gedruckt, laufend, Fehldruck, Extra).
    Zweiter Wert: Ids aller so verteilten Drucke. Ohne „pro Platte“ leer."""
    out: dict[int, list[dict[str, Any]]] = {}
    sm = i.get("pl")
    if not sm:
        return out, set()
    seen: set[int] = set()
    cells = sm["grid"]["cells"]
    qty = int(i["qty"])
    for p in sm["plates"]:
        n = p["plate"]
        found = []
        for s in range(1, qty + 1):
            c = cells[(s, n)]
            found += [x for x in (c.get("job"), c.get("miss")) if x]
        found += (sm["grid"].get("extra_jobs", {}).get(n) or [])
        for j in found:
            if j["id"] not in seen:
                seen.add(j["id"])
                out.setdefault(n, []).append(j)
    ids = {j["id"] for j in i["jobs"]}
    for n in out:
        out[n] = [j for j in out[n] if j["id"] in ids]
    return out, {k for k in seen if k in ids}


def _plate_picks(store: Store, o: dict[str, Any], i: dict[str, Any], per: int = 3) -> dict[int, list[dict[str, Any]]]:
    """Fürs Plattenmenü: pro Platte bis zu ``per`` Drucke ohne Auftrag. Zuerst die, die zu dieser Platte passen
    (Name „…_Beine“ oder Teile), dann die neuesten, die keiner anderen Platte zugeordnet werden."""
    out: dict[int, list[dict[str, Any]]] = {}
    cands = [dict(c, guess=guess_plate(store, i, c)) for c in candidates(store, o, limit=12)]
    cands = [c for c in cands if not c["is_scrap"]]
    for p in i["pl"]["plates"]:
        mine = [c for c in cands if c["guess"] == p["plate"]]
        rest = [c for c in cands if c["guess"] is None]
        out[p["plate"]] = (mine + rest)[:per]
    return out


def _plate_box(store: Store, o: dict[str, Any], i: dict[str, Any], act: str, jlines: dict[int, str] | None = None) -> str:
    """Unter einer Position: Tabelle Platte × Satz, oder der Knopf zum Einschalten."""
    hid = f'<input type="hidden" name="item" value="{i["id"]}">'
    sm = i.get("pl")
    if not sm:
        if i["model_id"] and _plates.has_plates(store, i["model_id"]):
            n = len(_plates.model_plate_numbers(store, i["model_id"]))
            return (f'<form method="post" action="{act}" class="opon"><input type="hidden" name="do" value="by_plate">{hid}'
                    f'<input type="hidden" name="on" value="1"><span class="muted">{e(tn(n, "Dieses Modell hat {n} Platte.", "Dieses Modell hat {n} Platten."))}</span>'
                    f'<button class="btn sm">▦ {e(t("Pro Platte verfolgen"))}</button></form>')
        if i["model_id"]:
            return ""
        return (f'<form method="post" action="{act}" class="opon"><input type="hidden" name="do" value="plates">{hid}'
                f'<input type="hidden" name="on" value="1"><span class="muted">{e(t("Mehrere Platten pro Satz?"))}</span>'
                f'<input name="n_plates" inputmode="numeric" class="num" placeholder="{e(t("Anzahl"))}" aria-label="{e(t("Anzahl Platten"))}" '
                f'value="{i.get("n_plates") or ""}"><button class="btn sm">▦ {e(t("Pro Platte verfolgen"))}</button></form>')
    plates, g, qty = sm["plates"], sm["grid"]["cells"], int(i["qty"])
    from .ui import printer_colors, printer_names
    names = printer_names(store)
    pcols = printer_colors(store)
    by_pr: dict[str, list[int]] = {}  # Drucker → [offene Platten, Restminuten] für die Leiste über der Tabelle
    head = "".join(f'<th class="c">{e(t("Satz {n}", n=s))}</th>' for s in range(1, qty + 1))
    has_x = any(p.get("extra", 0) > 0 for p in plates)  # eigene Spalte für Extra-Drucke (z. B. Ersatzteile)
    if has_x:
        head += f'<th class="c">{e(t("Extra"))}</th>'
    order = [p for p in plates if not p["grp"]]
    groups: dict[str, list[dict[str, Any]]] = {}
    for p in plates:
        if p["grp"]:
            groups.setdefault(p["grp"], []).append(p)
    body = ""
    pjobs, _cov = _plate_jobs(i)
    picks = _plate_picks(store, o, i) if any(c["state"] == "open" for c in g.values()) else {}

    # Wie viele Platten deckt ein gedruckter Druck ab? (ein Druck für mehrere Platten: Werte anteilig)
    job_cells: dict[int, int] = {}
    for c in g.values():
        if c["state"] == "done" and c.get("job"):
            job_cells[c["job"]["id"]] = job_cells.get(c["job"]["id"], 0) + 1

    # Kosten oder Rohkosten (Filament + Strom) an den Platten: beide Werte stehen da, der Umschalter blendet einen aus
    rates = {pr["key"]: pr.get("rate") or 0 for pr in _calc.params(store)["printers"]}

    def money(total: float | None, raw: float | None, approx: bool = False) -> str:
        pre = "≈ " if approx else ""
        tv = e(pre + fmt_num(total, 2, "€")) if total is not None else "–"
        rv = e(pre + fmt_num(raw, 2, "€")) if raw is not None else "–"
        return (f'<span class="cv t">{tv}</span><span class="cv r" title="{e(t("Rohkosten: nur Filament + Strom"))}">{rv}</span>')

    def est_raw(p: dict[str, Any]) -> float | None:
        """Rohkosten der Schätzung: aus früheren Drucken, sonst Kalkulation minus Druckerkosten (Abschreibung + Wartung)."""
        if p.get("raw") is not None:
            return p["raw"]
        if p.get("cost") is None or not p.get("est_printer") or p["est_printer"] not in rates:
            return None
        return max(p["cost"] - rates[p["est_printer"]] * (p.get("min") or 0) / 60, 0)

    def real_vals(p: dict[str, Any]) -> str:
        """Echte Werte der gedruckten Felder dieser Platte (Ø bei mehreren Sätzen), grün markiert."""
        js = [g[(s, p["plate"])]["job"] for s in range(1, qty + 1) if g[(s, p["plate"])]["state"] == "done" and g[(s, p["plate"])].get("job")]
        if not js:
            return ""
        k = lambda j: job_cells.get(j["id"], 1) or 1  # noqa: E731
        mins = [(j["end_ts"] - j["start_ts"]) / 60 / k(j) for j in js if j.get("start_ts") and j.get("end_ts") and j["end_ts"] > j["start_ts"]]
        grams = [gr / k(j) for j in js for gr in [j.get("filament_g") if j.get("filament_g") is not None else j.get("weight_g")] if gr]
        cost = [((j.get("cost_total") or 0) + (j.get("cost_work") or 0)) / k(j) for j in js if j.get("cost_total") is not None]
        raw = [((j.get("cost") or 0) + (j.get("cost_filament") or 0)) / k(j) for j in js if j.get("cost_total") is not None]
        avg = lambda xs: sum(xs) / len(xs)  # noqa: E731
        vals = [e(x) for x in ([fmt_hours(avg(mins) / 60)] if mins else []) + ([fmt_num(avg(grams), 0, "g")] if grams else [])]
        if cost:
            vals.append(money(avg(cost), avg(raw)))
        if not vals:
            return ""
        tip = t("Echte Werte aus dem Druck") + (" · " + t("Ø aus {n} Drucken", n=len(js)) if len(js) > 1 else "")
        return (f'<span class="pv real" title="{e(tip)}">✓ {e(t("echt"))}</span> {"Ø " if len(js) > 1 else ""}{" · ".join(vals)}')

    def row(p: dict[str, Any]) -> str:
        meta = []
        real = real_vals(p)
        est_bits = []  # fertiges HTML
        if p["min"]:
            est_bits.append(e("~" + fmt_hours(p["min"] / 60)))
        if p["g"]:
            est_bits.append(e(fmt_num(p["g"], 0, "g")))
        if p.get("est") and p["cost"] is not None:  # Schätzung aus der Kalkulation: Kosten dazu
            est_bits.append(money(p["cost"], est_raw(p), approx=True))
        if (p["pieces"] or 1) > 1:
            meta.append(t("{n} Stk.", n=p["pieces"]))
        printed = any(g[(s, p["plate"])]["state"] in ("done", "running") or "miss" in g[(s, p["plate"])]
                      for s in range(1, qty + 1))
        if real:  # gedruckt: echte Werte vorn (grün), Schätzung klein und gestrichelt dahinter
            est_html = (f' <span class="pv est" title="{e(t("Schätzung vor dem Druck"))}">{e(t("Schätzung"))} {" · ".join(est_bits)}</span>'
                        if est_bits else "")
            lead = real + est_html
        else:
            lead = " · ".join(est_bits)
            if not p["n"]:  # „noch nie gedruckt“ nur, wenn auch im Auftrag nichts gedruckt ist
                txt = (t("Schätzung") if p.get("est") and printed else t("Schätzung, noch nie gedruckt") if p.get("est")
                       else "" if printed else t("noch nie gedruckt"))
                if txt:
                    meta.append(txt)
        tds = ""
        need = done = stock = 0
        for s in range(1, qty + 1):
            c = g[(s, p["plate"])]
            st = c["state"]
            if st in ("done", "running"):
                j = c["job"]
                lab = (f'✓ {e(t("fertig"))}' if st == "done" else
                       f'⏳ {e(t("läuft"))} <small>{e(names.get(j["printer"], j.get("printer_name") or j["printer"]))}</small>')
                mv = "".join(f'<button name="move" value="{j["id"]}:{q["plate"]}">→ {e(t("Platte {n}: {name}", n=q["plate"], name=q["name"]))}</button>'
                             for q in plates if q["plate"] != p["plate"])
                menu = (f'<a class="pmlink0" href="job?id={j["id"]}">🔍 {e(t("Druck ansehen"))}</a>'
                        + (f'<b class="pmh">{e(t("Dieser Druck gehört zu einer anderen Platte:"))}</b>{mv}' if mv else ""))
                tds += (f'<td class="c"><details class="pcm"><summary class="pc {st}" title="{e(fmt_date(j.get("start_ts"), "dm_hm"))} · {e(t("Zu anderer Platte umhängen"))}">{lab} <i>▾</i></summary>'
                        f'<div class="pmenu">{menu}</div></details></td>')
            else:
                lab = {"open": f'○ {e(t("offen"))}', "stock": f'📦 {e(t("aus Vorrat"))}',
                       "skip": f'— {e(t("nicht gewählt") if p["grp"] else t("nicht nötig"))}'}[st]
                miss = c.get("miss") if st == "open" else None
                split = False
                if miss:  # Fehldruck bzw. Teil-Fehldruck: dieses Teil muss (noch einmal) gedruckt werden
                    lab = f'✕ {e(t("Fehldruck") if miss.get("is_scrap") else t("misslungen"))} · {e(t("offen"))}'
                    own = _partfail.own_names(miss) if partial(miss) else []
                    if len(own) > 1:  # Teile am Druck eingetragen: gute mit ✓, misslungene mit ✕ offen
                        bad = set(fail_parts(miss))
                        lab = "".join(f'<span class="sb">{e(n)} ✕ {e(t("offen"))}</span>' if k + 1 in bad
                                      else f'<span class="sg">{e(n)} ✓</span>' for k, n in enumerate(own))
                        split = True
                if p["grp"]:
                    taken = any(g[(s, o["plate"])]["state"] in ("done", "running") for o in plates
                                if o["grp"] == p["grp"] and o["plate"] != p["plate"])
                    opts = [] if taken else [("print", f'✓ {e(t("Für Satz {n} wählen", n=s))}')]
                    opts.append(("stock", f'📦 {e(t("Aus Vorrat nehmen"))}'))
                    if st != "skip":
                        opts.append(("skip", f'— {e(t("Nicht nötig"))}'))
                else:
                    opts = [("print", f'○ {e(t("Drucken"))}'), ("stock", f'📦 {e(t("Aus Vorrat nehmen"))}'),
                            ("skip", f'— {e(t("Nicht nötig"))}')]
                cur = {"open": "print"}.get(st, st)
                menu = "".join(f'<button name="cell" value="{s}:{p["plate"]}:{k}"{" class=on disabled" if k == cur else ""}>{lab2}</button>'
                               for k, lab2 in opts)
                if miss:
                    menu += (f'<a class="pmlink" href="job?id={miss["id"]}#fd">⚠ {e(t("Fehldruck {ref} ansehen", ref=code_label(miss.get("code")) or "") if miss.get("is_scrap") else t("Teil-Fehldruck {ref} ansehen", ref=code_label(miss.get("code")) or ""))}</a>')
                if st == "open":
                    for j in picks.get(p["plate"], []):
                        when = fmt_date(j.get("start_ts"), "dm_hm")
                        menu += (f'<button class="pmjob" name="pick" value="{j["id"]}:{p["plate"]}" '
                                 f'title="{e(t("Diesen Druck für Platte {n} zuordnen", n=p["plate"]))}">{"⏳" if j["state"] != "done" else "📋"} {e(_job_title(j))}'
                                 f' <small>{e(when)}{" · " + e(t("passt zur Platte")) if j.get("guess") == p["plate"] else ""}</small></button>')
                    menu += (f'<a class="pmlink" href="order?id={o["id"]}&link=1&plate={i["id"]}:{p["plate"]}#ocands">'
                             f'🔗 {e(t("Vorhandenen Druck zuordnen …"))}</a>')
                tip = (t("Misslungen in {ref} ({d}), noch einmal drucken", ref=code_label(miss.get("code")) or "", d=fmt_date(miss.get("start_ts"), "dm"))
                       if miss else t("Ändern"))
                tds += (f'<td class="c"><details class="pcm"><summary class="pc {st}{" miss" if miss else ""}{" split" if split else ""}" title="{e(tip)}">{lab} <i>▾</i></summary>'
                        f'<div class="pmenu">{menu}</div></details></td>')
            need += st in ("done", "running", "open")
            done += st == "done"
            stock += st == "stock"
        pr, plan = _plate_printer(p, [g[(s, p["plate"])] for s in range(1, qty + 1)])
        if pr:
            n_open = sum(g[(s, p["plate"])]["state"] == "open" for s in range(1, qty + 1))
            acc = by_pr.setdefault(pr, [0, 0])
            acc[0] += n_open
            acc[1] += n_open * (p["min"] or 0)
        ex = p.get("extra", 0)
        if has_x:  # Extra-Spalte: offen, solange nicht alle Extra-Drucke fertig sind
            k = sm["grid"].get("extra_open", {}).get(p["plate"], 0) if ex > 0 else 0
            xj = (sm["grid"].get("extra_jobs", {}).get(p["plate"]) or [])
            if ex <= 0:
                tds += '<td class="c"></td>'
            elif k:
                tds += (f'<td class="c"><span class="pc open" title="{e(t("Extra-Drucke dieser Teile, z. B. Ersatzteile"))}">'
                        f'○ {e(t("{a} von {b} offen", a=k, b=ex))}</span></td>')
            else:
                lab = f'✓ {e(t("fertig"))}' + (f' <small>{ex}×</small>' if ex > 1 else "")
                tds += (f'<td class="c"><a class="pc done" href="job?id={xj[-1]["id"]}">{lab}</a></td>' if xj
                        else f'<td class="c"><span class="pc done">{lab}</span></td>')
        if ex > 0:  # aus der Kalkulation: diese Platte öfter als Sätze
            k = sm["grid"].get("extra_open", {}).get(p["plate"], 0)
            need += ex
            done += ex - k
            meta.append(t("+{n} extra", n=ex) + (" " + t("({n} offen)", n=k) if k else " ✓"))
        if p.get("stock"):
            meta.append("📦 " + tn(p["stock"], "{n} Satz für den Vorrat", "{n} Sätze für den Vorrat")
                        + (" · " + tn(p["spp"], "{n} Satz je Druck", "{n} Sätze je Druck") if (p.get("spp") or 1) > 1 else ""))
        right = f'{done} / {need}' if need else ""
        if not p["grp"]:  # Platte öfter drucken als Sätze, z. B. Ersatzteile zum Beipacken
            xm = (f'<button class="pxb" name="xtra" value="p{p["plate"]}-" title="{e(t("Ein Extra-Druck weniger"))}">−</button>'
                  if ex > 0 or (ex < 0 and qty + ex > 1) else "")
            right += (f'<span class="pxs">{xm}<button class="pxb" name="xtra" value="p{p["plate"]}+" '
                      f'title="{e(t("Diese Teile einmal extra drucken, z. B. als Ersatzteil"))}">＋</button></span>')
        if stock:
            st_info = _plates.stock_for(store, i.get("model_id"), p)
            have = st_info["pieces"] // (p["pieces"] or 1)
            right += (" · " if right else "") + f'<span class="{"bad" if have < stock else ""}">📦 {e(t("{a} von {b} im Vorrat", a=stock, b=have))}</span>'
        part = ""
        if p.get("part_model_id"):
            pm = store._conn.execute("SELECT name FROM models WHERE id = ?", (p["part_model_id"],)).fetchone()
            if pm:
                part = f' <span class="ptag">🔗 {e(pm["name"])}</span>'
        img = f'<img class="pimg" src="images/{e(p["thumb"])}" alt="" loading="lazy">' if p.get("thumb") else ""
        parts = f'<small class="pparts">{e(t("Teile:"))} {e(p["parts"])}</small>' if p.get("parts") and p["parts"] != p["name"] else ""
        pill, attr = "", ""
        if pr:
            tip = t("geplant: {p}", p=names.get(plan, plan)) if plan and plan != pr else t("Drucker")
            pill = (f' <span class="ppr" style="--pc:{pcols.get(pr, "var(--muted)")}" title="{e(tip)}"><i></i>'
                    f'{e(names.get(pr, pr))}</span>')
            attr = f' data-pr="{e(pr)}" class="hpr" style="--pc:{pcols.get(pr, "var(--muted)")}"'
        tr = (f'<tr{attr}><td><div class="pl"><span class="pnr">{p["plate"]}</span>{img}<div><b>{e(p["name"])}</b>{pill}{part}{parts}'
              f'<small>{lead}{" · " if lead and meta else ""}{e(" · ".join(meta))} {_swatches(p["want"], True) if p["want"] else _swatches(p["colors"])}</small></div></div></td>{tds}<td class="pr">{right}</td></tr>')
        tr = tr.replace("<button ", f'<button form="cf{i["id"]}" ')  # Tabelle steht nicht im Formular: darunter eigene Formulare (✕, ✂ …)
        ls = "".join((jlines or {}).get(j["id"], "") for j in pjobs.get(p["plate"], []))
        if ls:
            attr2 = f' data-pr="{e(pr)}" class="pjr"' if pr else ' class="pjr"'
            tr += f'<tr{attr2}><td colspan="{qty + 2 + has_x}" class="pjs">{ls}</td></tr>'
        return tr

    for p in order:
        body += row(p)
    for gname, ps in groups.items():
        body += f'<tr class="pgrp"><td colspan="{qty + 2 + has_x}">{e(t("Auswahl „{g}“ · eine pro Satz", g=gname))}</td></tr>'
        for p in ps:
            body += row(p)
    tot = [t("Sätze fertig {a} / {b}", a=sm["sets_done"], b=qty), t("Teile gedruckt {a} / {b}", a=sm["n_done"], b=sm["n_print"])]
    if sm["n_open"]:
        tot.append(t("noch zu drucken: {n}", n=tn(sm["n_open"], "{n} Teil", "{n} Teile")) +
                   (f' · ~{fmt_hours(sm["rest_min"] / 60)}' if sm["rest_min"] else ""))
    if sm["n_stock"]:
        tot.append(t("aus Vorrat: {n}", n=sm["n_stock"]))
    pfil = ""
    if len(by_pr) >= 2:  # mehrere Drucker: Leiste zum Herausheben, rein in der Ansicht
        chips = "".join(
            f'<button type="button" class="pfc" data-pf="{e(k)}" style="--pc:{pcols.get(k, "var(--muted)")}"><i></i>{e(names.get(k, k))}'
            f'<small>{e(tn(n, "{n} offen", "{n} offen") if n else t("fertig"))}{" · ~" + e(fmt_hours(m / 60)) if m else ""}</small></button>'
            for k, (n, m) in sorted(by_pr.items(), key=lambda kv: list(names).index(kv[0]) if kv[0] in names else 99))
        pfil = (f'<div class="pfil" data-pfil="pb{i["id"]}"><span class="muted">{e(t("Drucker:"))}</span>'
                f'<button type="button" class="pfc on" data-pf="">{e(t("Alle"))}</button>{chips}</div>')
    table = (f'<form method="post" action="{act}" id="cf{i["id"]}"><input type="hidden" name="do" value="cell">{hid}</form>'
             f'<table class="pm"><tr><th>{e(t("Teil"))}</th>{head}<th>{e(t("je Teil"))}</th></tr>{body}</table>')
    # Platten bearbeiten
    grps = sorted({p["grp"] for p in plates if p["grp"]})
    clist = (f'<datalist id="pcl{i["id"]}">' + "".join(f'<option value="{e(c)}">{e(n)}</option>' for c, n in _plates.known_colors(store))
             + "</datalist>")
    glist = f'<datalist id="pg{i["id"]}">' + "".join(f'<option value="{e(x)}">' for x in grps) + "</datalist>"
    erows = ""
    for p in plates:
        erows += (f'<div class="perow"><span class="pnr">{p["plate"]}</span><input type="hidden" name="plate" value="{p["plate"]}">'
                  f'<input name="pname_{p["plate"]}" maxlength="80" value="{e(p["name"]) if p["named"] else ""}" placeholder="{e(t("Platte {n}", n=p["plate"]))}" aria-label="{e(t("Name"))}">'
                  f'<input name="pgrp_{p["plate"]}" maxlength="40" value="{e(p["grp"] or "")}" list="pg{i["id"]}" placeholder="{e(t("Auswahlgruppe (leer = immer)"))}" aria-label="{e(t("Auswahlgruppe"))}">'
                  f'{_part_input(store, i, p)}{_color_input(p, i["id"])}</div>')
    n_in = ""
    if not i["model_id"] or i.get("n_plates"):
        n_in = (f'<label class="pn">{e(t("Anzahl Platten"))} <input name="n_plates" inputmode="numeric" class="num" value="{i.get("n_plates") or len(plates)}"></label>')
    scope = t("Gilt für alle Aufträge mit diesem Modell.") if i["model_id"] else t("Gilt für diese Position.")
    edit = (f'<form method="post" action="{act}" class="pedit" id="pe{i["id"]}" hidden><input type="hidden" name="do" value="plates">{hid}'
            f'<p class="muted">{e(t("Platten mit gleicher Auswahlgruppe (z. B. „Design“) stehen zur Wahl: pro Satz wird eine davon gedruckt."))} {e(scope)} {e(t("Die Farbe gilt nur für diesen Auftrag."))}</p>'
            f'{erows}{glist}{clist}{n_in}<div class="obtns"><button class="btn primary">{e(t("Speichern"))}</button></div></form>'
            f'<div class="poff" id="po{i["id"]}" hidden>{_split_merge(i, plates, act, hid)}<form method="post" action="{act}"><input type="hidden" name="do" value="by_plate">{hid}'
            f'<input type="hidden" name="on" value="0"><button class="btn lnk">{e(t("Nicht mehr pro Platte verfolgen"))}</button></form></div>')
    return (f'<div class="pbox" id="pb{i["id"]}"><div class="ptot">{" · ".join(e(x) for x in tot)}<span class="sp"></span>'
            f'<span class="cvsw" role="group" aria-label="{e(t("Kosten an den Platten"))}">'
            f'<button type="button" data-cv="t" onclick="localStorage.setItem(\'plcv\',\'t\');document.documentElement.classList.remove(\'plraw\')">{e(t("Kosten"))}</button>'
            f'<button type="button" data-cv="r" title="{e(t("Rohkosten: nur Filament + Strom"))}" onclick="localStorage.setItem(\'plcv\',\'r\');document.documentElement.classList.add(\'plraw\')">{e(t("Rohkosten"))}</button></span>'
            f'<script>if(localStorage.getItem("plcv")==="r")document.documentElement.classList.add("plraw")</script>'
            f'<button type="button" class="btn sm" data-tgl="pe{i["id"]}" data-tgl2="po{i["id"]}">✏️ {e(t("Teile bearbeiten"))}</button></div>'
            f'{_stock_hint(store, i)}{pfil}<div class="pscroll">{table}</div>{edit}</div>')


def _split_merge(i: dict[str, Any], plates: list[dict[str, Any]], act: str, hid: str) -> str:
    """Teil aufteilen (z. B. „Arme+Beine“ → „Arme“, „Beine“) oder zwei Teile zusammenlegen. Nur bei Modellen."""
    if not i.get("model_id") or not plates:
        return ""
    opts = "".join(f'<option value="{p["plate"]}">{p["plate"]} · {e(p["name"])}</option>' for p in plates)
    split = (f'<form method="post" action="{act}" class="pmerge"><input type="hidden" name="do" value="split_part">{hid}'
             f'<span>✂ {e(t("Teil aufteilen"))}</span><select name="part" aria-label="{e(t("Teil"))}">{opts}</select>'
             f'<input name="name_a" maxlength="80" placeholder="{e(t("Name Teil 1, z. B. Arme"))}" aria-label="{e(t("Name Teil 1"))}">'
             f'<input name="name_b" maxlength="80" placeholder="{e(t("Name Teil 2, z. B. Beine"))}" aria-label="{e(t("Name Teil 2"))}">'
             f'<button class="btn sm">{e(t("Aufteilen"))}</button></form>')
    merge = ""
    if len(plates) >= 2:
        opts2 = "".join(f'<option value="{p["plate"]}"{" selected" if k == 1 else ""}>{p["plate"]} · {e(p["name"])}</option>'
                        for k, p in enumerate(plates))
        merge = (f'<form method="post" action="{act}" class="pmerge"><input type="hidden" name="do" value="merge_part">{hid}'
                 f'<span>🔗 {e(t("Zusammenlegen"))}</span><select name="keep" aria-label="{e(t("Teil"))}">{opts}</select>'
                 f'<span>+</span><select name="drop" aria-label="{e(t("Teil"))}">{opts2}</select>'
                 f'<input name="name" maxlength="80" placeholder="{e(t("Neuer Name (optional)"))}" aria-label="{e(t("Name"))}">'
                 f'<button class="btn sm">{e(t("Zusammenlegen"))}</button></form>')
    return (f'<p class="muted">{e(t("Druckst du die Figur anders aufgeteilt, passe hier die Teile an. Gilt für alle Aufträge mit diesem Modell."))}</p>'
            f'{split}{merge}')


def _color_input(p: dict[str, Any], iid: int) -> str:
    """Optionale Wunschfarbe dieser Platte (nur diese Position); leer = Farbe des letzten Drucks."""
    val = ", ".join(p["want"])
    first = (p["want"] or p["colors"] or ["#888888"])[0]
    return (f'<span class="pcol"><input name="pcol_{p["plate"]}" maxlength="40" value="{e(val)}" list="pcl{iid}" '
            f'placeholder="🎨 {e(t("Farbe (optional)"))}" aria-label="{e(t("Farbe"))}" '
            f'title="{e(t("Nur für diesen Auftrag. Leer = Farbe des letzten Drucks. Mehrere mit Komma."))}">'
            f'<input type="color" value="{e(first)}" aria-label="{e(t("Farbe wählen"))}" data-pcol="pcol_{p["plate"]}"></span>')


def _part_input(store: Store, item: dict[str, Any], p: dict[str, Any]) -> str:
    """Gemeinsames Teil: Die Platte entspricht einem eigenen Modell (z. B. „Kopf + Hände“), dessen Vorrat alle nutzen."""
    name = ""
    if p.get("part_model_id"):
        r = store._conn.execute("SELECT name FROM models WHERE id = ?", (p["part_model_id"],)).fetchone()
        name = r["name"] if r else ""
    return (f'<input name="ppart_{p["plate"]}" maxlength="120" value="{e(name)}" list="modellist" '
            f'placeholder="🔗 {e(t("Gemeinsames Teil (optional)"))}" aria-label="{e(t("Gemeinsames Teil"))}">')


def _stock_hint(store: Store, item: dict[str, Any]) -> str:
    """Vorschlag „aus Vorrat“ für Platten mit offenen Feldern, deren Teile schon im Vorrat liegen."""
    out = ""
    act = f"orders/{item['order_id']}"
    for sg in _plates.suggestions(store, item, item.get("pl")):
        hid = (f'<input type="hidden" name="do" value="use_stock"><input type="hidden" name="item" value="{item["id"]}">'
               f'<input type="hidden" name="plate" value="{sg["plate"]}">')
        per = sg["per"]
        good, all_ = sg["match"] // per, sg["pieces"] // per
        what = f'<b>{e(sg["name"])}</b>' + (f' <span class="ptag">🔗 {e(t("gemeinsam"))}</span>' if sg["shared"] else "")
        if sg["n_sets"]:
            txt = t("liegt {n}× im Vorrat.", n=good) + " " + tn(sg["n_sets"], "Für {n} Satz aus dem Vorrat nehmen?",
                                                                  "Für {n} Sätze aus dem Vorrat nehmen?")
            btn = f'<button class="btn sm">📦 {e(t("Ja, {n} nehmen", n=sg["n_sets"]))}</button>'
            other = (f' <span class="muted">{e(t("Dazu {n}× in anderer Farbe", n=all_ - good))} {_swatches(sg["other_colors"])}</span>'
                     if all_ > good else "")
            out += f'<form method="post" action="{act}" class="psug">{hid}💡 {what} {_swatches(sg["colors"])} {e(txt)}{other}{btn}</form>'
        elif all_:
            k = min(all_, sg["n_open"])
            txt = t("liegt nur in anderer Farbe im Vorrat ({n}×).", n=all_)
            btn = (f'<input type="hidden" name="n" value="{k}"><button class="btn sm">📦 '
                   f'{e(t("Trotzdem {n} nehmen", n=k))}</button>')
            out += f'<form method="post" action="{act}" class="psug">{hid}🎨 {what} {e(txt)} {_swatches(sg["other_colors"])}{btn}</form>'
    return out

def _plate_printer(p: dict[str, Any], cells: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    """Drucker einer Platte: läuft gerade > zuletzt fertig gedruckt > aus der Kalkulation. Dazu der geplante."""
    plan = p.get("est_printer") or None
    jobs = [c["job"] for c in cells if c.get("job") and c["state"] == "running"]
    jobs = jobs or sorted((c["job"] for c in cells if c.get("job") and c["state"] == "done"),
                          key=lambda j: j.get("start_ts") or 0, reverse=True)
    return (jobs[0].get("printer") if jobs else None) or plan, plan


ORDER_JS = r"""
document.querySelectorAll('[data-pfil]').forEach(bar=>{const box=document.getElementById(bar.dataset.pfil);
 bar.querySelectorAll('[data-pf]').forEach(b=>b.onclick=()=>{const k=b.dataset.pf;bar.querySelectorAll('[data-pf]').forEach(x=>x.classList.toggle('on',x===b));
  box.querySelectorAll('tr[data-pr],tr:not([data-pr]):not(:first-child)').forEach(r=>r.classList.toggle('pdim',!!k&&r.dataset.pr!==k))})});
document.querySelectorAll('[data-tgl]').forEach(b=>b.onclick=()=>{const el=document.getElementById(b.dataset.tgl);el.hidden=!el.hidden;
 const o=b.dataset.tgl2&&document.getElementById(b.dataset.tgl2);if(o)o.hidden=el.hidden});
document.querySelectorAll('input[data-pcol]').forEach(c=>{c.addEventListener('input',()=>{const f=c.form.elements[c.dataset.pcol];if(f)f.value=c.value.toUpperCase()});
const f=c.form.elements[c.dataset.pcol];if(f)f.addEventListener('input',()=>{const m=f.value.match(/#?([0-9a-f]{6})/i);if(m)c.value='#'+m[1].toLowerCase()})});
document.querySelectorAll('details.pcm').forEach(d=>d.addEventListener('toggle',()=>{if(d.open)document.querySelectorAll('details.pcm[open]').forEach(o=>{if(o!==d)o.open=false})}));
document.addEventListener('click',ev=>{if(!ev.target.closest('details.pcm'))document.querySelectorAll('details.pcm[open]').forEach(o=>o.open=false)});
document.querySelectorAll('form.odel,form.ogiftf[data-q]').forEach(f=>f.addEventListener('submit',ev=>{if(!confirm(f.dataset.q))ev.preventDefault()}));
"""


OEDIT_JS = r"""
// Auftragsseite: Felder direkt ändern (Kunde, Titel, Termin, Preis, Notiz) statt über das Bearbeiten-Formular
(()=>{const act=document.querySelector('.onbox')?.dataset.act;if(!act)return;
 const post=(fd,fetchOnly)=>{fd.append('do','field');return fetch(act,{method:'POST',body:fd,headers:fetchOnly?{'X-Fetch':'1'}:{}})};
 const reload=()=>{const u=new URL(location.href);u.searchParams.delete('saved');u.hash='';location.replace(u)};
 // Kunde
 document.querySelectorAll('.ocust').forEach(c=>{const go=ev=>{ev.preventDefault();if(!KP)return;
   KP.open(c,{title:document.getElementById('otit')?.firstChild?.textContent||'',prefix:_t("Kunde für")+' ',cur:c.dataset.cur,
    onpick:async fd=>{fd.append('f','customer');await post(fd,true);reload()}})};
  c.addEventListener('click',go);c.addEventListener('keydown',ev=>{if(ev.key==='Enter'||ev.key===' ')go(ev)})});
 // Titel
 const h=document.getElementById('otit'),tf=document.querySelector('.otitf');
 if(h&&tf){h.querySelector('.oten').onclick=()=>{h.hidden=true;tf.hidden=false;const i=tf.querySelector('input[name=v]');i.focus();i.select()};
  tf.querySelector('.otx').onclick=()=>{tf.hidden=true;h.hidden=false};
  tf.addEventListener('keydown',ev=>{if(ev.key==='Escape'){tf.hidden=true;h.hidden=false}})}
 // Termin: Chip öffnet den Datumswähler, Auswahl speichert
 document.querySelectorAll('.oduef').forEach(f=>{const i=f.querySelector('input[type=date]');
  f.querySelector('.odue').onclick=()=>{try{i.showPicker()}catch(_){i.focus()}};
  i.addEventListener('change',()=>f.submit())});
 // Preis
 document.querySelectorAll('.opeb').forEach(b=>{const tile=b.closest('div.calc'),f=tile.querySelector('.opref'),ed=tile.querySelector('.opred');
  b.onclick=()=>{ed.hidden=true;f.hidden=false;const i=f.querySelector('input[name=v]');i.focus();i.select()};
  f.querySelector('.opx').onclick=()=>{f.hidden=true;ed.hidden=false}});
 // Notiz: antippen → Textfeld, speichert beim Tippen (kurz verzögert) und beim Verlassen
 const nb=document.querySelector('.onbox');if(!nb)return;
 const ta=nb.querySelector('textarea'),tx=nb.querySelector('.tx'),stt=nb.querySelector('.st');let timer=null,last=ta.value;
 const save=async()=>{clearTimeout(timer);const v=ta.value;if(v===last)return;const fd=new FormData();fd.append('f','note');fd.append('v',v);
  stt.textContent=_t("speichert …");try{const r=await post(fd,true);if(r.ok){last=v;stt.textContent='✓ '+_t("gespeichert")}else stt.textContent=_t("Nicht gespeichert")}
  catch(_){stt.textContent=_t("Nicht gespeichert")}};
 const open=()=>{if(nb.classList.contains('ed'))return;nb.classList.add('ed');ta.hidden=false;ta.style.height='';ta.style.height=Math.max(ta.scrollHeight,80)+'px';ta.focus();
  ta.setSelectionRange(ta.value.length,ta.value.length)};
 const close=async()=>{await save();nb.classList.remove('ed');ta.hidden=true;const v=ta.value.trim();
  tx.textContent=v||_t("Notiz hinzufügen …");tx.classList.toggle("emp",!v);nb.classList.toggle('empty',!v)};
 nb.addEventListener('click',ev=>{if(ev.target!==ta)open()});
 nb.addEventListener('keydown',ev=>{if(ev.target===nb&&(ev.key==='Enter'||ev.key===' ')){ev.preventDefault();open()}});
 ta.addEventListener('input',()=>{stt.textContent='';ta.style.height='';ta.style.height=Math.max(ta.scrollHeight,80)+'px';clearTimeout(timer);timer=setTimeout(save,800)});
 ta.addEventListener('blur',close);
 ta.addEventListener('keydown',ev=>{if(ev.key==='Escape'){ev.preventDefault();ta.blur()}});
 addEventListener('beforeunload',()=>{if(ta.value!==last){const fd=new FormData();fd.append('do','field');fd.append('f','note');fd.append('v',ta.value);navigator.sendBeacon(act,fd)}});
})();
"""


# ---- Kundenseite: Karte „Aufträge“ ---------------------------------------------------

def customer_card(store: Store, cid: int) -> str:
    orders = all_orders(store, cid)
    live = [o for o in orders if o["state"] != "archived"]
    arch = sorted((o for o in orders if o["state"] == "archived"), key=lambda o: -(o.get("done_at") or o["created_at"]))[:2]
    rows = ""
    for o in live + arch:
        est = estimate(o)
        its = " · ".join(f'{i["label"]} {i["done"]}/{i["qty"]}' for i in o["items"][:3])
        run = any(i["running"] for i in o["items"])
        rows += (f'<a class="corow" href="order?id={o["id"]}"><span><b>{e(o.get("title") or t("Auftrag"))}</b><small>{e(its)}</small></span>'
                 f'{_bar(est["done"], est["qty"] or 1, run)}<span>{_due_chip(o)}</span>{_status_chip(o["state"])}</a>')
    if not rows:
        rows = f'<p class="muted" style="margin:0">{e(t("Noch keine Aufträge."))}</p>'
    more = (f'<a class="more" href="orders?c={cid}">{e(t("Alle {n} Aufträge →", n=len(orders)))}</a>' if len(orders) > len(live) + len(arch) else "")
    return (f'<div class="card"><h3 class="coh">📋 {e(t("Aufträge"))}<span class="sp"></span>'
            f'<a class="btn" href="order?new=1&c={cid}">＋ {e(t("Auftrag"))}</a></h3>{rows}{more}</div>')


def often_card(store: Store, cid: int) -> str:
    rows = ""
    for m in often(store, cid)[:6]:
        img = f'<img src="images/{e(m["image"])}" alt="" loading="lazy">' if m.get("image") else '<span class="oph">🧩</span>'
        rows += (f'<div class="cfv">{img}<span><b>{"<i class=ostar>★</i> " if m["fav"] else ""}<a href="./?model={m["id"]}">{e(m["name"])}</a></b>'
                 f'<small>{e(t("zuletzt {d}", d=fmt_date(m["last"], "date_s")))}'
                 f'{" · " + e(t("{n} Stk.", n=m["last_qty"])) if m.get("last_qty") else ""}</small></span>'
                 f'<span class="n">{m["n"]}×<small class="calc">{fmt_num(m["cost"], 2, "€")}</small></span>'
                 f'<button type="button" class="btn oagain" data-model="{m["id"]}" data-customer="{cid}">↻ {e(t("Nochmal drucken"))}</button></div>')
    if not rows:
        return ""
    return (f'<div class="card"><h3>★ {e(t("Bestellt oft"))}</h3>{rows}'
            f'<p class="muted" style="font-size:12.5px;margin:8px 0 0">{e(t("Ab {n} Drucken für diesen Kunden oder als Favorit markiert (★ auf der Seite Modelle).", n=OFTEN))}</p></div>')


# ---- Druckseite: Chip ----------------------------------------------------------------

def from_project(store: Store, pid: int) -> int | None:
    """„Als Auftrag wieder drucken“: neuer Auftrag für den Kunden des Projekts, eine Position pro Modell mit 1 Stück
    (bei Modellen mit mehreren Platten: 1 Satz). Drucke ohne Modell werden Freitext-Positionen. Fehldrucke zählen nicht."""
    from . import models as mdl

    p = store.get(pid)
    if not p or p.get("kind") != "project":
        return None
    kids = [k for k in store.children([pid]).get(pid, []) if not k.get("is_scrap") and k.get("kind") is None]
    if not kids:
        return None
    oid = create_order(store, p.get("customer_id"), p.get("task_name"), None)
    seen: set[Any] = set()
    for k in kids:
        mid = k.get("model_id") if k.get("model_state") not in ("suggest", "critical") else None
        name = mdl.clean_name(k.get("task_name")) or t("Position")
        key = mid or name.lower()
        if key in seen:
            continue
        seen.add(key)
        url = k.get("project_url") or p.get("project_url")
        add_item(store, oid, mid, None if mid else name, 1, url=url)
    return oid


def order_of_project(store: Store, pid: int) -> dict[str, Any] | None:
    """Auftrag, über den ein Projekt abgerechnet wurde oder zu dem seine Drucke gehören."""
    r = store._conn.execute(
        "SELECT o.id, o.title FROM orders o WHERE o.billed_job = ? UNION ALL "
        "SELECT o.id, o.title FROM jobs k JOIN order_items i ON i.id = k.order_item_id JOIN orders o ON o.id = i.order_id "
        "WHERE k.project_id = ? LIMIT 1", (pid, pid)).fetchone()
    return dict(r) if r else None


def job_chip(store: Store, job: dict[str, Any]) -> str:
    if job.get("kind") == "project":
        po = order_of_project(store, job["id"])
        if not po:
            return ""
        return (f'<a class="bdg" href="order?id={po["id"]}" title="{e(t("Gehört zu diesem Auftrag"))}">'
                f'📋 {e(po.get("title") or t("Auftrag"))}</a>')
    it = item_of_job(store, job)
    if not it:
        if job.get("order_state") == "ask":
            return f'<a class="bdg" href="hints" title="{e(t("Passt zu mehreren Aufträgen"))}">📋 {e(t("Auftrag?"))}</a>'
        return ""
    return (f'<a class="bdg" href="order?id={it["order_id"]}" title="{e(t("Gehört zu diesem Auftrag"))}">'
            f'📋 {e(it.get("title") or t("Auftrag"))}{" · " + e(t("automatisch")) if job.get("order_state") == "auto" else ""}</a>')


# ---- „Wieder drucken für …“ (Dialog auf Modelle- und Kundenseite) --------------------

def again_dialog(store: Store) -> str:
    """Dialog + Daten. Knöpfe mit ``class="oagain" data-model=… [data-customer=…]`` öffnen ihn."""
    mids = [r[0] for r in store._conn.execute("SELECT id FROM models")]
    stats = model_stats(store, mids)
    tops = top_customers(store)
    mrows = {r["id"]: dict(r) for r in store._conn.execute(
        "SELECT m.id, m.name, (SELECT image FROM jobs j WHERE j.model_id = m.id AND j.image IS NOT NULL AND j.kind IS NULL "
        "ORDER BY j.start_ts DESC LIMIT 1) image, (SELECT MAX(start_ts) FROM jobs j WHERE j.model_id = m.id AND j.kind IS NULL) last FROM models m")}
    last_qty: dict[str, int] = {}
    for r in store._conn.execute(
            "SELECT model_id, customer_id, quantity FROM jobs WHERE kind IS NULL AND model_id IS NOT NULL AND customer_id IS NOT NULL "
            "ORDER BY start_ts"):
        last_qty[f'{r["model_id"]}:{r["customer_id"]}'] = r["quantity"] or 1
    models = {}
    for mid, m in mrows.items():
        s = stats.get(mid) or {}
        top = tops.get(mid)
        models[mid] = {"name": m["name"], "img": m.get("image") or "", "pp": s.get("per_plate") or 1, "min": s.get("min"),
                       "g": s.get("g"), "c": s.get("piece_cost"), "w": s.get("piece_work") or 0,
                       "last": fmt_date(m["last"], "date_s") if m.get("last") else "", "top": top[0] if top else None}
    custs = {c["id"]: {"name": c["name"], "m": c.get("margin_pct") or 0, "wm": bool(c.get("work_margin"))} for c in store.customers()}
    opens = [{"id": o["id"], "c": o.get("customer_id"), "t": o.get("title") or t("Auftrag"),
              "s": ", ".join(f'{i["label"]} {i["done"]}/{i["qty"]}' for i in o["items"][:2])} for o in open_orders(store)]
    data = json.dumps({"models": models, "custs": custs, "orders": opens, "last": last_qty}, ensure_ascii=False).replace("</", "<\\/")
    return (f'<script type="application/json" id="againdata">{data}</script>'
            f'<dialog id="againdlg" class="odlg"><form method="post" action="orders/again">'
            f'<input type="hidden" name="model"><div class="hd"><img alt=""><span><b></b><small></small></span></div>'
            f'<label>{e(t("Für wen?"))}<input name="customer" list="custlist" autocomplete="off" placeholder="{e(t("Kunde (leer = Vorrat/eigen)"))}"></label>'
            f'<label>{e(t("Wie viele?"))}<span class="ostep"><button type="button" data-d="-1">−</button><input name="qty" inputmode="numeric" value="1">'
            f'<button type="button" data-d="1">＋</button></span><small class="oest"></small></label>'
            f'<label>{e(t("In welchen Auftrag?"))}<select name="into"><option value="">{e(t("Neuer Auftrag"))}</option></select></label>'
            f'<label class="duel">{e(t("Bis"))}<input type="date" name="due"></label>'
            f'<div class="obtns"><button type="button" class="btn" value="cancel" formmethod="dialog" data-close>{e(t("Abbrechen"))}</button>'
            f'<button class="btn primary">＋ {e(t("Zum Auftrag"))}</button></div></form></dialog>{_custlist(store)}')


AGAIN_JS = r"""
(()=>{const dlg=document.getElementById('againdlg');if(!dlg)return;let D={};try{D=JSON.parse(document.getElementById('againdata').textContent)}catch(_){}
  const f=dlg.querySelector('form'),cu=f.customer,q=f.qty,into=f.into,est=dlg.querySelector('.oest');let M=null,mid=null;
  const eur=v=>v.toLocaleString(document.documentElement.lang,{style:'currency',currency:'EUR'});
  const hm=m=>{const h=Math.floor(m/60),mm=Math.round(m%60);return h+':'+String(mm).padStart(2,'0')+' h'};
  const cid=()=>{const n=cu.value.trim().toLowerCase();for(const k in D.custs)if(D.custs[k].name.toLowerCase()===n)return +k;return null};
  function calc(){if(!M)return;const n=Math.max(1,parseInt(q.value)||1),pl=Math.ceil(n/M.pp),c=cid(),C=c?D.custs[c]:null;const bits=[];
    bits.push(pl+' '+(pl===1?_t("Platte"):_t("Platten")));if(M.min)bits.push('~'+hm(pl*M.min));if(M.g)bits.push('~'+Math.round(pl*M.g)+' g');
    if(M.c!=null){const pct=C?C.m:0,base=n*M.c,w=n*M.w;bits.push('~'+eur(C&&C.wm?(base+w)*(1+pct/100):base*(1+pct/100)+w))}
    est.textContent=bits.join(' · ');
    const keep=into.value;into.length=1;(D.orders||[]).filter(o=>!c||o.c===c).forEach(o=>{const op=document.createElement('option');op.value=o.id;
      op.textContent=o.t+(o.s?' ('+o.s+')':'');into.append(op)});into.value=[...into.options].some(o=>o.value===keep)?keep:'';
    dlg.querySelector('.duel').hidden=!!into.value}
  function open(b){mid=b.dataset.model;M=D.models[mid];if(!M)return;f.model.value=mid;
    const hd=dlg.querySelector('.hd'),im=hd.querySelector('img');im.hidden=!M.img;if(M.img)im.src='images/'+M.img;
    hd.querySelector('b').textContent='↻ '+M.name;
    hd.querySelector('small').textContent=_t("{n} Stk. pro Platte").replace('{n}',M.pp)+(M.last?' · '+_t("zuletzt {d}").replace('{d}',M.last):'');
    const c=b.dataset.customer||M.top;cu.value=c&&D.custs[c]?D.custs[c].name:'';
    q.value=(c&&D.last[mid+':'+c])||M.pp||1;into.value='';calc();dlg.showModal()}
  document.querySelectorAll('.oagain').forEach(b=>b.addEventListener('click',()=>open(b)));
  dlg.querySelectorAll('[data-d]').forEach(b=>b.onclick=()=>{q.value=Math.max(1,(parseInt(q.value)||1)+ +b.dataset.d*(M?M.pp:1));calc()});
  dlg.querySelector('[data-close]').onclick=()=>dlg.close();
  [cu,q,into].forEach(x=>x.addEventListener('input',calc));into.addEventListener('change',calc)})();
"""


CSS = """
.mkrow{display:flex;gap:8px 10px;flex-wrap:wrap;margin:10px 0 2px;align-items:center}.mkc{position:relative;display:inline-flex;gap:4px;align-items:center}
.mkchip{display:inline-flex;align-items:center;gap:6px;list-style:none;cursor:pointer;border:1.5px dashed color-mix(in srgb,var(--accent) 60%,transparent);color:var(--accent);
 border-radius:999px;padding:4px 12px;font-size:13.5px;font-weight:600;background:color-mix(in srgb,var(--accent) 6%,transparent);text-decoration:none;min-height:var(--ctl-sm,30px)}
.mkchip::-webkit-details-marker{display:none}.mkchip.on{border-style:solid;border-color:var(--line);color:var(--fg);background:var(--card);font-weight:500}
.mked>summary{padding:4px 9px;color:var(--muted)}.mked>summary:hover,.mkchip:hover{border-color:var(--accent)}
.mkc details{position:relative}.mkf{position:absolute;z-index:20;left:0;top:calc(100% + 6px);display:flex;gap:6px;width:min(440px,86vw);padding:10px;
 background:var(--card);border:1px solid var(--line);border-radius:12px;box-shadow:0 8px 24px rgba(0,0,0,.35)}
.mkf input:not([type=hidden]){flex:1;min-width:0;font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:8px 10px}
.mkc>.mkf{position:absolute}.mkc:not(.on)>summary~.mkf{position:absolute}

.orep{position:relative;display:inline-block}.orep>summary{list-style:none;cursor:pointer}.orep>summary::-webkit-details-marker{display:none}
.orepm{position:absolute;right:0;top:calc(100% + 4px);background:var(--card);border:1px solid var(--line);border-radius:10px;padding:6px;display:flex;
  flex-direction:column;gap:2px;z-index:20;min-width:150px;box-shadow:0 6px 20px rgba(0,0,0,.12)}
.orepm a,.orepm .btn{padding:8px 10px;border-radius:8px;text-decoration:none;color:var(--fg);font-weight:600;font-size:14px;white-space:nowrap}.orepm a:hover,.orepm .btn:hover{background:var(--bg)}
.orepm .btn{border:0;background:none;text-align:left;width:100%;justify-content:flex-start;height:auto;min-height:0}.orepm form{margin:0}.orepm .btn.danger{color:var(--bad,#c0392b)}
.omdl{text-decoration:none;font-weight:600;white-space:nowrap}
.oph1{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:4px 0 2px}.oph1 h2{margin:0}.oph1 .sp,.odh .sp,.ofin .sp,.obox h3 .sp,.coh .sp{flex:1}
.ochips{display:flex;gap:6px;flex-wrap:wrap}.ochips a{border:1px solid var(--line);border-radius:999px;padding:5px 12px;font-size:13.5px;font-weight:600;color:var(--muted);text-decoration:none;background:var(--card)}
.ochips a.on{background:color-mix(in srgb,var(--accent) 20%,var(--card));color:var(--fg);border-color:color-mix(in srgb,var(--accent) 55%,var(--line))}
.ointro{margin:4px 0 14px;font-size:14px}
.oboard{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;align-items:start}
.ocol{background:color-mix(in srgb,var(--card) 55%,var(--bg));border:1px solid var(--line);border-radius:16px;padding:10px}
.ocol>h3{margin:2px 4px 10px;font-size:13px;letter-spacing:.05em;text-transform:uppercase;color:var(--muted);display:flex;gap:8px;align-items:center}
.ocol>h3 i{font-style:normal;background:var(--line);color:var(--fg);border-radius:999px;padding:1px 8px;font-size:12px;letter-spacing:0}
.ocol>h3 .d{width:9px;height:9px;border-radius:50%}
.ocard{display:block;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:11px 13px;margin-bottom:9px;color:var(--fg);text-decoration:none}
.ocard:hover{border-color:color-mix(in srgb,var(--accent) 50%,var(--line))}
.ocard.running{box-shadow:inset 3px 0 0 var(--run)}.ocard.done{box-shadow:0 0 0 2px var(--warn);background:color-mix(in srgb,var(--warn) 8%,var(--card))}
.ocard .oh{display:flex;gap:8px;align-items:baseline}.ocard .oh b{font-size:15px}.ocard .oh .sp{flex:1}
.ocard .ot{color:var(--muted);font-size:13px;margin:1px 0 6px}
.ocard[data-href]{cursor:pointer}.ocard .oh b a{color:inherit;text-decoration:none}
.opri{font-size:11.5px;font-weight:700;border-radius:999px;padding:2px 8px;white-space:nowrap;display:inline-block}
.opri.hi{background:color-mix(in srgb,var(--bad) 18%,var(--card));color:var(--bad)}
.opri.lo{background:var(--line);color:var(--muted)}
.opri.gift{background:color-mix(in srgb,#e0739a 18%,var(--card));color:#d0507f}
.opri.none{color:var(--muted);background:none;padding:0 4px;font-size:14px;opacity:.55}.oflg:hover .opri.none,.oflg[open] .opri.none{opacity:1}
.ocard.hi{box-shadow:inset 3px 0 0 var(--bad)}
.ocard.priv{background:color-mix(in srgb,var(--card) 60%,var(--bg));border-style:dashed}.ocard.priv .oh b{color:var(--muted)}
.ocard.paused{border:2px solid var(--warn);box-shadow:none}
.oprivh{display:flex;align-items:center;gap:8px;margin:14px 4px 8px;font-size:12.5px;font-weight:700;color:var(--muted);letter-spacing:.04em;text-transform:uppercase}
.oprivh:after{content:"";flex:1;height:1px;background:var(--line)}
.oprivh i{font-style:normal;background:var(--line);color:var(--fg);border-radius:999px;padding:1px 7px;font-size:11.5px;letter-spacing:0}
.oflg{position:relative;display:inline-block}.oflg>summary{list-style:none;cursor:pointer}.oflg>summary::-webkit-details-marker{display:none}
.oflm{position:absolute;right:0;top:calc(100% + 6px);z-index:30;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:6px;
 box-shadow:0 8px 24px rgba(0,0,0,.18);min-width:230px;text-align:left;font-weight:400;letter-spacing:0;text-transform:none}
.oflm .h{font-size:12px;color:var(--muted);padding:6px 10px 4px;font-weight:600}
.oflm form{margin:0}.oflm button.o{display:flex;width:100%;gap:8px;align-items:center;border:0;background:none;color:var(--fg);
 padding:8px 10px;border-radius:8px;font:600 14px inherit;cursor:pointer;text-align:left}
.oflm button.o small{color:var(--muted);font-weight:400;font-size:12px;margin-left:auto}
.oflm button.o:hover{background:var(--bg)}.oflm button.o.on{background:color-mix(in srgb,var(--accent) 16%,var(--card))}
.oflp{display:flex;flex-direction:column;gap:6px;padding:2px 10px 8px}.oflp label{display:flex;flex-direction:column;gap:3px;font-size:12.5px;color:var(--muted)}
.oflp input{width:100%;box-sizing:border-box}
.btn.owait{background:var(--warn);color:#fff;border-color:var(--warn)}
.opause{display:flex;align-items:center;gap:8px;justify-content:space-between;margin:6px 0 8px;padding:7px 8px 7px 11px;border-radius:9px;
 background:color-mix(in srgb,var(--warn) 22%,var(--card));color:var(--warn);font-size:13.5px;border-left:4px solid var(--warn)}
.opause b{font-weight:800}.opause form{margin:0}.opause .btn{white-space:nowrap}
.odh+.opause{margin:10px 0 4px;font-size:15px;padding:10px 12px 10px 14px}
.opos{display:grid;grid-template-columns:30px minmax(0,1fr) auto;gap:8px;align-items:center;padding:4px 0}
.opos img,.opos .oph{width:30px;height:30px;border-radius:7px;object-fit:cover;background:var(--bg)}
.oph{display:grid;place-items:center;font-size:15px;border:1px dashed var(--line);box-sizing:border-box}
.opos .n{min-width:0;font-size:13.5px}.opos s{text-decoration:none;display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.opos .c{font-variant-numeric:tabular-nums;font-size:13px;padding-left:6px}
.obar{display:block;height:6px;border-radius:4px;background:var(--line);overflow:hidden;margin-top:3px}.obar i{display:block;height:100%;background:var(--accent)}
.obar i.run{background:var(--run)}.obar i.ok{background:var(--ok)}
.ofoot{margin-top:7px;font-size:12.5px;color:var(--muted)}
.olive{color:var(--run);font-weight:700}.olive:before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--run);margin-right:6px;
 box-shadow:0 0 0 3px color-mix(in srgb,var(--run) 30%,transparent)}
.odue{font-size:12px;font-weight:700;border-radius:999px;padding:2px 8px;background:var(--line);color:var(--fg);white-space:nowrap}
.odue.soon{background:color-mix(in srgb,var(--warn) 22%,var(--card));color:var(--warn)}.odue.late{background:color-mix(in srgb,var(--bad) 20%,var(--card));color:var(--bad)}
.ost{font-size:12px;font-weight:700;border-radius:999px;padding:2px 9px;white-space:nowrap;background:var(--line);color:var(--fg)}
.ost.running{background:color-mix(in srgb,var(--run) 20%,var(--card));color:var(--run)}
.obill{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.ostock{font-size:13px;display:flex;gap:6px;align-items:center}
.ost.done{background:color-mix(in srgb,var(--ok) 18%,var(--card));color:var(--ok)}.ost.billed{background:color-mix(in srgb,#b07cf0 20%,var(--card));color:#b07cf0}
.ost.archived{color:var(--muted)}.ost.bad{background:color-mix(in srgb,var(--bad) 18%,var(--card));color:var(--bad)}
.oadd{display:block;border:1px dashed var(--line);border-radius:12px;padding:9px;text-align:center;color:var(--muted);font-weight:600;font-size:14px;text-decoration:none}
.oarchl{display:block;margin:6px 4px 2px;font-size:13px}.oempty{margin:4px 4px 8px;font-size:13.5px}
.oseg{display:none}
.oarch{display:flex;flex-direction:column;gap:6px}.oarow{display:flex;gap:10px;align-items:center;background:var(--card);
 border:1px solid var(--line);border-radius:12px;padding:8px 10px 8px 8px}.oarow[hidden]{display:none}
.oalnk{flex:1;min-width:0;display:grid;grid-template-columns:48px minmax(0,1fr) auto;gap:12px;align-items:center;color:var(--fg);text-decoration:none}
.oarow small{display:block;color:var(--muted)}.oaagain{flex:0 0 auto;white-space:nowrap}
.oaurls{flex:0 1 auto;min-width:0;display:flex;flex-wrap:wrap;justify-content:flex-end;gap:4px;max-width:40%}
.oaurls a{font-size:12.5px;line-height:1;padding:6px 9px;border:1px solid var(--line);border-radius:999px;color:var(--fg);text-decoration:none;
 white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:200px}.oaurls a:hover{border-color:var(--accent)}.oaurls a.more{color:var(--muted)}
.oapic{width:48px;height:48px;border-radius:8px;overflow:hidden;display:grid;gap:1px;background:var(--line)}
.oapic img{width:100%;height:100%;object-fit:cover;display:block;min-height:0}.oapic.n2,.oapic.n3,.oapic.n4{grid-template-columns:1fr 1fr}
.oapic.n3 img:first-child{grid-row:span 2}.oapic .ph{display:grid;place-items:center;background:var(--card);font-size:20px}
.oatools{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 10px}.oasrch{flex:1 1 240px;max-width:480px;margin:0;font:inherit}
.oaview{display:inline-flex;border:1px solid var(--line);border-radius:999px;overflow:hidden;background:var(--card)}
.oaview button{border:0;background:none;color:var(--muted);font:inherit;font-size:13.5px;font-weight:600;padding:6px 12px;cursor:pointer;min-height:0}
.oaview button.on{background:color-mix(in srgb,var(--accent) 20%,var(--card));color:var(--fg)}
.oapic{position:relative}.oanph{display:none}
.oarch.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
.oarch.grid .oarow{flex-direction:column;flex-wrap:nowrap !important;align-items:stretch;padding:0;overflow:hidden;gap:8px;min-width:0}
.oarch.grid .oatxt small{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.oarch.grid .oaurls a{max-width:100%}.oarch.grid .oalnk,.oarch.grid .oatxt,.oarch.grid .oaurls{min-width:0}
.oarch.grid .oalnk{display:flex;flex-direction:column;gap:8px;align-items:stretch}
.oarch.grid .oapic{width:100%;height:auto;aspect-ratio:4/3;border-radius:0;display:block;background:var(--bg)}
.oarch.grid .oapic img{position:absolute;inset:0}.oarch.grid .oapic img:not(:first-child){display:none}
.oarch.grid .oapic .ph{height:100%;font-size:40px}
.oarch.grid .oanph{display:block;position:absolute;right:8px;bottom:8px;background:rgba(0,0,0,.6);color:#fff;font-size:12px;font-weight:700;border-radius:999px;padding:3px 8px}
.oarch.grid .oatxt{padding:0 12px}.oarch.grid .oalnk .ost{display:none}
.oarch.grid .oaurls{max-width:none;justify-content:flex-start;padding:0 12px}
.oarch.grid .oaagain{margin:auto 12px 12px;justify-content:center}.oaintro{margin:-4px 0 10px;font-size:13.5px}
@media (max-width:560px){.oarow{flex-wrap:wrap}.oarch:not(.grid) .oaurls{order:3;flex-basis:100%;max-width:none;justify-content:flex-start;padding-left:50px}
 .oarch.grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.oarch.grid .oaagain{font-size:13px;padding:6px 8px}.oalnk{grid-template-columns:40px minmax(0,1fr)}.oalnk .ost{display:none}.oapic{width:40px;height:40px}}
.odh{display:flex;align-items:flex-start;gap:12px;flex-wrap:wrap;margin:6px 0 12px}.odh h2{margin:0;font-size:26px}
.obox#owk{border-top:4px solid var(--s2)}.zk.owk{background:none;border:0;border-radius:0;padding:0;margin:0}.owk .ar:last-of-type{border-bottom:0}.owk .mini{margin:6px 0 0}.owkb h3{margin:0 0 4px}
.odepd>summary{list-style:none;cursor:pointer}.odepd>summary::-webkit-details-marker{display:none}.odepd>summary h3{margin:0;display:flex;align-items:center;gap:8px}.odepd[open]>summary .btn{display:none}.odepd[open]>summary h3{margin-bottom:10px}
.oempty1 h3{margin:0;flex-wrap:wrap;row-gap:8px}.oempty1 h3 small{font-weight:500;white-space:nowrap}

.odh .meta{color:var(--muted);font-size:14px;margin-top:4px;display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.osaved{color:var(--ok);margin:0 0 10px}
.ocard .onl{font-size:12.5px;color:var(--muted);margin:2px 0 8px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;white-space:pre-line;overflow-wrap:anywhere}
.odh h2 .oten{border:0;background:none;color:var(--muted);font-size:16px;margin-left:8px;cursor:pointer;opacity:.55;vertical-align:middle;padding:2px 4px}
.odh h2 .oten:hover{opacity:1;color:var(--accent)}
.otitf{display:flex;gap:6px;align-items:center;margin:2px 0 6px;max-width:640px}.otitf[hidden]{display:none}
.otitf input{flex:1;min-width:0;font:inherit;font-size:22px;font-weight:800;padding:4px 10px;border:1px solid var(--accent);border-radius:10px;background:var(--bg);color:var(--fg)}
.odh .meta .ocust{cursor:pointer}.odh .meta .tag.ocust{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);border-radius:999px;padding:1px 10px;font-weight:600;color:var(--fg)}
.odh .meta .tag.ocust:hover{border-color:var(--accent)}.odh .meta .ocgo{text-decoration:none;color:var(--muted);margin-left:4px;font-size:13px}.odh .meta .ocgo:hover{color:var(--accent)}
.oduef{display:inline-flex;position:relative;margin:0}.oduef .odue{cursor:pointer}.oduef .odue:after{content:" ▾";opacity:.7}
.oduef .odue.none{background:transparent;border:1px dashed var(--line);color:var(--muted);font-weight:600}
.ogiftf{display:inline-flex;margin:0}.ogch{font:inherit;font-size:12px;min-height:0;height:auto;line-height:1.4;box-shadow:none;font-weight:700;border-radius:999px;padding:2px 8px;cursor:pointer;white-space:nowrap;background:transparent;border:1px dashed var(--line);color:var(--muted)}.ogch:hover{border-color:#d0507f;color:#d0507f}.ogiftf button.ogch{min-height:0;height:auto}.ogch.on{border:1px solid transparent;background:color-mix(in srgb,#e0739a 18%,var(--card));color:#d0507f}
.oduef input[type=date]{position:absolute;left:0;bottom:0;width:1px;height:1px;opacity:0;pointer-events:none;border:0;padding:0}
.onbox{display:flex;gap:10px;align-items:flex-start;margin:0 0 14px;padding:8px 12px;border:1px dashed var(--line);border-radius:12px;cursor:text;max-width:900px;flex-wrap:wrap}
.onbox:hover,.onbox:focus-visible{border-color:var(--accent);outline:0}.onbox .tx{flex:1;white-space:pre-line;min-width:0;overflow-wrap:anywhere}
.onbox .tx.emp{color:var(--muted)}.onbox.empty{padding:5px 12px;font-size:14px}.onbox .st{font-size:12px;color:var(--ok);font-weight:600;white-space:nowrap}
.onbox.ed{border-style:solid;border-color:var(--accent);cursor:auto}.onbox.ed .tx,.onbox.ed .ic{display:none}
.onbox textarea{flex-basis:100%;width:100%;box-sizing:border-box;min-height:80px;resize:vertical;font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px}
.onbox.ed .st{order:2;margin-left:auto}.onbox textarea[hidden]{display:none}
.opred{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:6px}.opred[hidden],.opref[hidden]{display:none}.opred form{margin:0;display:inline}
.opred .lnk{border:0;background:none;padding:0;font:inherit;font-size:13px;font-weight:600;color:var(--accent);cursor:pointer}
.opref{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:6px}
.opref input[name=v]{width:96px;font:inherit;font-size:16px;font-weight:700;text-align:right;padding:4px 8px;border:1px solid var(--accent);border-radius:8px;background:var(--bg);color:var(--fg)}
.opref small{flex-basis:100%;font-size:12px}.oagfix{margin-top:8px;font-size:13px;color:var(--warn,#e0a030)}.oagfix .b{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}.oagfix form{margin:0}.onote{margin:0 0 12px;color:var(--muted);white-space:pre-line}
.okp{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:14px}
.okp>div{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:9px 13px}.okp small{color:var(--muted);font-size:12.5px;display:block}
.okp b{font-size:20px;display:block;font-variant-numeric:tabular-nums}.okp b.acc{color:var(--accent)}.okp em{font-style:normal;color:var(--muted);font-size:12.5px}
.okp em.rkl{display:block;font-size:12px;opacity:.85}
.obox{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px 16px;margin-bottom:14px}
.obox>h3{margin:0 0 8px;font-size:16px;display:flex;gap:10px;align-items:center}
.oprow{display:grid;grid-template-columns:52px minmax(0,1.5fr) minmax(0,1.3fr) 76px auto auto;gap:12px;align-items:center;padding:9px 0;border-top:1px solid var(--line)}
.oprow:first-of-type{border-top:0}
.oprow .big{width:52px;height:52px;border-radius:10px;object-fit:cover;background:var(--bg);font-size:22px}
.oprow .nm b{display:block;font-size:15.5px}.oprow .nm a{color:var(--fg);text-decoration:none}.oprow small{display:block;color:var(--muted);font-size:12.5px;margin-top:3px}
.oprow .obar{height:8px}.oprow .c{font-variant-numeric:tabular-nums;text-align:right;font-size:15px}
.oqty,.odel{display:flex;gap:4px;margin:0}.oqty .btn,.odel .btn{min-height:32px;padding:0 10px}
.oaddf{display:grid;grid-template-columns:minmax(0,1fr) 70px minmax(0,.8fr) auto auto;gap:8px;margin-top:10px;align-items:center}
.oaddf>input,.oaddf>.btn{height:var(--ctl-h);min-height:var(--ctl-h);margin:0;box-sizing:border-box}.oaddf>.btn{white-space:nowrap}
.odep{grid-template-columns:110px 160px minmax(0,1fr) auto}.oaddf .num{text-align:center}
.ojls{margin:-4px 0 6px 64px;padding:2px 10px;border-left:2px solid var(--line)}.ojls .ojl{font-size:13px;padding:5px 0}
.oprow+.ojls{border-top:0}.oxrow .oph{display:grid;place-items:center;color:var(--muted)}
.odpick{display:grid;gap:6px;border-top:1px solid var(--line);padding-top:8px}.odt{font-size:13px}
.odbar{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:6px;align-items:center}.odq{min-width:0;width:100%}
.odslot{max-height:280px;overflow:auto;display:grid;gap:6px;padding-right:2px}
.odg[hidden]{display:none}.odg{border:1px solid var(--line);border-radius:10px;padding:7px 8px;display:flex;flex-wrap:wrap;gap:5px}.odg.same{border-color:var(--accent)}
.odh{flex-basis:100%;display:flex;justify-content:space-between;gap:8px;align-items:baseline}.odh b{font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.odh small{color:var(--muted);font-size:11.5px;white-space:nowrap}
.odi{border:1px solid var(--line);background:var(--bg);color:var(--fg);border-radius:999px;padding:3px 9px;font-size:12px;cursor:pointer;text-align:left}
.odi.same::before{content:"🧩 "}.odi.on{background:color-mix(in srgb,var(--accent) 22%,transparent);border-color:var(--accent)}
.odmore,.odnone{font-size:12px;margin:2px 0}
@media(max-width:900px){.ostk .ostkf{position:fixed;left:10px;right:10px;bottom:10px;top:auto;width:auto;max-height:85dvh;overflow:auto}.odslot{max-height:none}}
.ojl .n{white-space:nowrap}.ostk{display:inline-block;position:relative;margin-left:6px}.ostk>summary{list-style:none;cursor:pointer;border:1px solid var(--line);border-radius:999px;padding:1px 7px;font-size:12px}
.ostk>summary::-webkit-details-marker{display:none}.ostk>summary.on{background:color-mix(in srgb,var(--accent) 18%,transparent);border-color:var(--accent)}
.ostkf{white-space:normal;position:absolute;right:0;top:calc(100% + 6px);z-index:30;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;width:250px;display:grid;gap:8px;text-align:left;box-shadow:0 8px 24px rgba(0,0,0,.25)}
.ostkr{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px;align-items:center;font-size:13px}.ostkr span:first-child{overflow:hidden;text-overflow:ellipsis}
.ostkx{grid-template-columns:minmax(0,1fr) auto}.ostkx select{min-width:0;width:100%}.ostkf{width:380px;max-width:calc(100vw - 24px)}
.ostkf .ostkn{display:flex;gap:6px;align-items:center}.ostkf .ostkn input{width:64px;text-align:center}.ostkf .ostkn button{min-width:34px;min-height:34px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--fg)}
.ostkf small{color:var(--muted);font-size:12px}.ostk1{color:var(--accent)}
.ojl{display:grid;grid-template-columns:92px minmax(0,1fr) 110px 110px 80px 34px;gap:10px;padding:7px 0;border-top:1px solid var(--line);font-size:14px;align-items:center}
.ojl:first-of-type{border-top:0}.ojl .n{text-align:right;font-variant-numeric:tabular-nums}.ojl .d{color:var(--muted)}.ojl form{margin:0}
.ojl .ost{justify-self:end}.btn.lnk{border:0;background:none;color:var(--muted);min-height:0;padding:4px 6px}
.pm td.pjs{background:none;padding:0 6px 2px 34px}.pm td.pjs .ojl{font-size:13px;padding:4px 0}.pm tr.pjr{transition:opacity .15s}
.ocands{margin-top:10px;border-top:1px dashed var(--line);padding-top:10px}.ocands h4{margin:0 0 6px;font-size:14px}
.ocand{display:grid;grid-template-columns:38px minmax(0,1fr) minmax(0,200px) auto;gap:10px;align-items:center;padding:5px 0;margin:0}
.ocand img,.ocand .oph{width:38px;height:38px;border-radius:8px;object-fit:cover}.ocand small{display:block;color:var(--muted);font-size:12.5px}
.ofin{display:flex;gap:12px;align-items:center;flex-wrap:wrap;border:1px dashed var(--line);border-radius:14px;padding:12px 16px;font-size:14px;margin-bottom:14px}
.ofin.ok{border-color:color-mix(in srgb,var(--ok) 55%,var(--line))}.ofilw{margin-bottom:12px}.ofin .obdg{display:flex;flex-wrap:wrap;gap:8px}.ofin .ic{font-size:22px}.ofin>div{flex:1 1 320px}.ofin form{margin:0}
.odanger{justify-content:flex-end}
.oform{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px 16px;margin:8px 0 14px;padding:14px 16px}
.oform[hidden]{display:none}.oform label{display:flex;flex-direction:column;gap:5px;font-size:13px;color:var(--muted);font-weight:600}.oform .w{grid-column:1/-1}
.oform input,.oform textarea{font:inherit;color:var(--fg)}.oform textarea.onotes{min-height:130px;resize:vertical}
.kqsrc{display:flex;align-items:center;gap:8px 12px;flex-wrap:wrap;margin:8px 0 4px}.kqsrc small{flex:1 1 220px}.kq.kdrop{outline:2px dashed var(--accent);outline-offset:4px;border-radius:8px}.kqmsg{font-size:13px;margin:4px 0}.kqmsg:empty{display:none}.kqmsg.bad{color:var(--bad)}.kqmsg.warn{color:var(--warn)}.kqmsg.ok{color:var(--ok)}.omore summary{cursor:pointer;font-size:13px;color:var(--muted);font-weight:600}.omg{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px 14px;margin:8px 0 4px}
.oitem{margin:4px 0 10px 64px}.oied{padding:0 4px;font-size:12px;opacity:.6}.oied:hover{opacity:1}.orow2{display:grid;grid-template-columns:minmax(0,1fr) 80px;gap:8px}.orow2 .num{text-align:center}
.orow2 input,.oaddf input{min-width:0;width:100%;box-sizing:border-box}
.obtns{display:flex;gap:8px;justify-content:flex-end}
.coh{display:flex;align-items:center;gap:8px}.coh .btn{min-height:32px;font-size:13px;padding:0 10px}
.corow{display:grid;grid-template-columns:minmax(0,1fr) 120px auto auto;gap:10px;align-items:center;padding:8px 0;border-top:1px solid var(--line);color:var(--fg);text-decoration:none;font-size:14px}
.corow:first-of-type{border-top:0}.corow small{display:block;color:var(--muted);font-size:12.5px}.corow .obar{margin:0}
.cfv{display:grid;grid-template-columns:38px minmax(0,1fr) auto auto;gap:10px;align-items:center;padding:6px 0;border-top:1px solid var(--line)}
.cfv:first-of-type{border-top:0}.cfv img,.cfv .oph{width:38px;height:38px;border-radius:8px;object-fit:cover}.cfv b a{color:var(--fg);text-decoration:none}
.cfv small{display:block;color:var(--muted);font-size:12.5px}.cfv .n{text-align:right;color:var(--muted);font-variant-numeric:tabular-nums}
.cfv .btn{min-height:32px;padding:0 10px;font-size:13px;white-space:nowrap}.ostar{font-style:normal;color:#e3b505}
.odlg{border:1px solid var(--line);border-radius:18px;background:var(--card);color:var(--fg);padding:16px 18px;width:min(520px,94vw);box-shadow:0 24px 70px rgba(0,0,0,.45)}
.odlg::backdrop{background:rgba(0,0,0,.55)}.odlg form{display:flex;flex-direction:column;gap:12px;margin:0}
.odlg .hd{display:flex;gap:12px;align-items:center}.odlg .hd img{width:46px;height:46px;border-radius:10px;object-fit:cover}.odlg .hd b{display:block;font-size:17px}
.odlg .hd small{color:var(--muted);font-size:13px}
.odlg label{display:flex;flex-direction:column;gap:5px;font-size:12.5px;color:var(--muted);font-weight:700}.odlg label[hidden]{display:none}
.ostep{display:flex;align-items:center;gap:0;border:1px solid var(--line);border-radius:10px;overflow:hidden;width:max-content;background:var(--bg)}
.ostep button{width:42px;height:40px;border:0;background:none;color:var(--fg);font-size:20px;cursor:pointer}.ostep input{width:64px;border:0;text-align:center;font-weight:700;font-size:17px;background:none;color:var(--fg)}
.oest{font-weight:500;color:var(--muted);font-size:13px}
@media (max-width:1000px){.okp{grid-template-columns:repeat(2,minmax(0,1fr))}.oprow{grid-template-columns:48px minmax(0,1fr) auto auto;row-gap:8px}
 .oprow .big{grid-row:1/3}.oprow .nm{grid-column:2;grid-row:1}.oprow .c{grid-column:3;grid-row:1}.oprow .odel{grid-column:4;grid-row:1}
 .oprow .pg{grid-column:2;grid-row:2}.oprow .oqty{grid-column:3/5;grid-row:2;justify-content:flex-end}
 .ojl{grid-template-columns:62px minmax(0,1fr) auto 30px;gap:8px}.ojls{margin-left:0}.ojl>span:nth-child(3),.ojl .ost{display:none}
 .ojl>span{min-width:0}.ojl>span:nth-child(2){overflow-wrap:anywhere}.ojl .d,.ojl .n,.ojl small.muted,.ojl .pjm>summary{white-space:nowrap}.ojl .d{font-size:12px}
 .oprow .nm,.oprow .nm small,.oprow .nm b{min-width:0;overflow-wrap:anywhere}}
@media (max-width:700px){.oseg{display:flex;margin:0 0 10px;border:1px solid var(--line);border-radius:12px;overflow:hidden}
 .oseg button{flex:1;border:0;background:none;color:var(--muted);font:inherit;font-weight:600;padding:9px 4px;font-size:14px}
 .oseg button.on{background:color-mix(in srgb,var(--accent) 22%,var(--card));color:var(--fg)}
 .oboard{grid-template-columns:1fr}.ocol{display:none;padding:6px}.ocol.on{display:block}.ocol>h3{display:none}
 .okp{grid-template-columns:repeat(2,minmax(0,1fr))}.oform{grid-template-columns:1fr}.oaddf{grid-template-columns:minmax(0,1fr) minmax(0,1fr) 70px}.oaddf>input[name=item]{grid-column:1/3}.oaddf .ourl{grid-column:1/-1}.oaddf button.primary{grid-column:2/-1}.odep{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.odep input[name=note],.odep button{grid-column:1/-1}.oitem{margin-left:0}.omg{grid-template-columns:repeat(2,minmax(0,1fr))}.ocand{grid-template-columns:38px minmax(0,1fr) auto}.ocand select{grid-column:2}
 .corow{grid-template-columns:minmax(0,1fr) auto}.corow .obar,.corow>span:nth-child(3){display:none}}

.ocd{border:1px solid var(--line);border-radius:12px;background:var(--card);margin:-4px 0 14px}
.ocd>summary{display:flex;align-items:baseline;flex-wrap:wrap;gap:2px 10px;padding:8px 13px;cursor:pointer;list-style:none;font-size:13.5px;color:var(--muted)}
.ocd>summary::-webkit-details-marker{display:none}.ocd>summary b{color:var(--fg);font-weight:600;white-space:nowrap}.ocd>summary small{font-size:12.5px}
.ocd[open]>summary{border-bottom:1px solid var(--line)}.ocd .sp{flex:1}
.cdg{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px 28px;padding:10px 13px 12px}
.cdg h4{margin:0 0 4px;font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em;display:flex;gap:8px;align-items:baseline}
.cdg h4 small{text-transform:none;letter-spacing:0;font-weight:400}
.cdr{display:grid;grid-template-columns:10px minmax(0,1fr) auto;gap:8px;align-items:baseline;padding:4px 0;font-size:13.5px;border-top:1px solid color-mix(in srgb,var(--line) 60%,transparent)}
.cdr:first-of-type{border-top:0}.cdr>i{width:10px;height:10px;border-radius:3px;align-self:center}.cdr b{font-variant-numeric:tabular-nums;white-space:nowrap}
.cdr small{display:block;color:var(--muted);font-size:12px}.cdr small.pct{display:inline}.cdr.sum{font-weight:600;border-top:1px solid var(--line)}.cdr.sum small{font-weight:400}
.cdr.sub,.cdr.rkr{font-size:12.5px;color:var(--muted)}.cdr.rkr b{font-weight:500}.cdr.rks{color:var(--fg)}
.cdr b.acc{color:var(--accent)}.cdr b.ok{color:var(--ok)}.cdr b.bad{color:var(--bad)}.cdr.gain b{font-size:15px}
.cdr .c-str,.cdr i.c-str{background:var(--s4)}.cdr i.c-fil{background:var(--s3)}.cdr i.c-dru{background:var(--s7)}.cdr i.c-zub{background:var(--s5)}.cdr i.c-arb{background:var(--s2)}
@media (max-width:700px){.cdg{grid-template-columns:1fr;gap:12px}}

.pbox{margin:-4px 0 12px 62px;border:1px solid var(--line);border-radius:12px;padding:10px 12px;background:color-mix(in srgb,var(--fg) 2%,var(--card))}
.ptot{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:13px;margin-bottom:6px}
.pscroll{overflow-x:auto}.pscroll:has(details.pcm[open]){padding-bottom:120px}.pm{width:100%;border-collapse:separate;border-spacing:0 5px;font-size:13.5px}
.pm th{font-size:11.5px;color:var(--muted);font-weight:600;text-align:left;padding:0 6px;text-transform:uppercase;letter-spacing:.03em;white-space:nowrap}
.pm th.c,.pm td.c{text-align:center}.pm td{padding:6px;background:color-mix(in srgb,var(--fg) 4%,transparent)}
.pm td:first-child{border-radius:9px 0 0 9px;min-width:180px}.pm td:last-child{border-radius:0 9px 9px 0}
.pm td.pr{display:table-cell;vertical-align:middle;padding:6px;border-bottom:0;white-space:nowrap;font-variant-numeric:tabular-nums;font-size:13px}.pm td.pr .bad{color:var(--bad)}
.pxs{display:inline-flex;gap:3px;margin-left:8px;vertical-align:middle}.pm .pxb{width:22px;height:22px;min-height:0;padding:0;border-radius:6px;border:1px solid var(--line);background:transparent;color:var(--muted);font-size:13px;line-height:1;cursor:pointer}.pm .pxb:hover{color:var(--accent);border-color:var(--accent)}
.pl{display:flex;gap:9px;align-items:center}.pl small{display:block;color:var(--muted);font-size:12px}
.pimg{width:30px;height:30px;border-radius:7px;border:1px solid var(--line);object-fit:cover;background:#22252a;flex:none}.pparts{display:block}
.pnr{display:inline-grid;place-items:center;min-width:26px;height:26px;border-radius:7px;background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent);font-weight:700;font-size:12.5px}
.ptag{font-size:11.5px;border:1px solid var(--line);border-radius:999px;padding:1px 7px;margin-left:4px;white-space:nowrap}
.osw{display:inline-block;width:10px;height:10px;border-radius:50%;border:1px solid var(--line);vertical-align:-1px;margin-left:2px}
.osw.want{box-shadow:0 0 0 2px var(--card),0 0 0 3.5px var(--accent)}
.pcol{display:flex;gap:4px;align-items:center;flex:.8;min-width:0}.pcol input[type=color]{flex:0 0 34px;width:34px;height:34px;padding:2px;border-radius:8px;border:1px solid var(--line);background:none;cursor:pointer}
.ppr{display:inline-flex;align-items:center;gap:5px;font-size:11.5px;font-weight:700;padding:1px 8px 1px 6px;margin-left:6px;border-radius:999px;white-space:nowrap;vertical-align:1px;
background:color-mix(in srgb,var(--pc) 18%,transparent);color:color-mix(in srgb,var(--pc) 70%,var(--fg));border:1px solid color-mix(in srgb,var(--pc) 45%,transparent)}
.ppr i,.pfc i{width:8px;height:8px;border-radius:50%;background:var(--pc);flex:none}
.pm tr.hpr td:first-child{box-shadow:inset 3px 0 0 var(--pc)}.pm tr.pdim{opacity:.28}.pm tr{transition:opacity .15s}
.pfil{display:flex;gap:6px;align-items:center;flex-wrap:wrap;font-size:12.5px;margin:2px 0 2px}
.pfc{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;min-height:0;border-radius:999px;border:1px solid var(--line);background:none;color:var(--fg);font:inherit;font-size:12.5px;font-weight:600;cursor:pointer}
.pfc small{color:var(--muted);font-weight:500}.pfc.on{border-color:var(--pc,var(--accent));background:color-mix(in srgb,var(--pc,var(--accent)) 16%,transparent)}
.pgrp td{background:none!important;padding:8px 6px 0;font-size:12px;color:var(--muted);font-weight:600}
.pc{display:inline-flex;gap:4px;align-items:center;padding:4px 10px;border-radius:999px;font-size:12.5px;font-weight:600;border:1px solid transparent;
white-space:nowrap;background:none;color:var(--fg);cursor:pointer;font-family:inherit;text-decoration:none}
.cv.r{display:none}.plraw .cv.t{display:none}.plraw .cv.r{display:inline}.cvsw{display:inline-flex;border:1px solid var(--line);border-radius:999px;overflow:hidden;margin-right:8px}.cvsw button{background:none;border:0;color:var(--muted);font:inherit;font-size:12px;padding:3px 10px;cursor:pointer}html:not(.plraw) .cvsw [data-cv=t],.plraw .cvsw [data-cv=r]{background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent);font-weight:600}
.pv{display:inline-block;padding:0 6px;border-radius:999px;font-size:11px;font-weight:600;line-height:16px}.pv.real{background:color-mix(in srgb,var(--ok) 18%,transparent);color:var(--ok)}.pv.est{border:1px dashed var(--line);color:var(--muted);font-weight:500;margin-left:4px}
.pc small{font-weight:500;opacity:.8}.pc.done{background:color-mix(in srgb,var(--ok) 18%,transparent);color:var(--ok)}
.pc.running{background:color-mix(in srgb,var(--run) 18%,transparent);color:var(--run)}.pc.open{border-color:var(--line)}.pc.open.miss{background:color-mix(in srgb,var(--bad) 16%,transparent);color:var(--bad);border-color:color-mix(in srgb,var(--bad) 55%,var(--line))}.pc.open.miss.split{padding:0;gap:0;overflow:hidden;background:none;color:var(--fg);border-color:var(--line)}.pc.split>span{padding:4px 9px}.pc.split>span+span{border-left:1px solid var(--line)}.pc.split .sg{background:color-mix(in srgb,var(--ok) 18%,transparent);color:var(--ok)}.pc.split .sb{background:color-mix(in srgb,var(--bad) 16%,transparent);color:var(--bad)}.pc.split>i{padding:4px 8px 4px 4px;color:var(--bad)}
@media(max-width:640px){.pc.open.miss.split{flex-direction:column;align-items:stretch;border-radius:12px;white-space:normal}.pc.split>span+span{border-left:0;border-top:1px solid var(--line)}.pc.split>i{display:none}}
s.tfx{color:var(--bad);text-decoration-color:var(--bad)}a.ost{text-decoration:none}
.pc.stock{background:color-mix(in srgb,#b07cf0 20%,transparent);color:#b07cf0}
.pcm{display:inline-block;position:relative}.pcm>summary{list-style:none}.pcm>summary::-webkit-details-marker{display:none}.pc i{font-style:normal;font-size:10px;opacity:.6}
.pmenu{position:absolute;z-index:30;top:calc(100% + 4px);left:50%;transform:translateX(-50%);box-shadow:0 6px 20px rgba(0,0,0,.18);display:flex;flex-direction:column;gap:2px;padding:4px;border:1px solid var(--line);border-radius:10px;background:var(--card);text-align:left}
.pmenu button{border:0;background:none;color:var(--fg);font:inherit;font-size:12.5px;padding:6px 9px;border-radius:7px;cursor:pointer;text-align:left;white-space:nowrap}
.pmenu button:hover{background:color-mix(in srgb,var(--accent) 14%,transparent)}.pmenu .pmlink{font-size:12.5px;padding:6px 9px;border-radius:7px;white-space:nowrap;border-top:1px solid var(--line);margin-top:2px;color:var(--accent);text-decoration:none}
.pmenu .pmlink0{font-size:12.5px;padding:6px 9px;border-radius:7px;white-space:nowrap;color:var(--accent);text-decoration:none}.pmenu .pmh{font-size:11px;color:var(--muted);padding:6px 9px 2px;border-top:1px solid var(--line);margin-top:2px}
.pmenu .pmjob{font-size:12.5px;text-align:left;white-space:nowrap;max-width:320px;overflow:hidden;text-overflow:ellipsis}
.pmenu .pmjob small{color:var(--muted);font-size:11px;margin-left:4px}
.pmenu .pmlink:hover{background:color-mix(in srgb,var(--accent) 14%,transparent)}
.osearch{display:flex;gap:8px;margin:6px 0 8px}.osearch input{flex:1;min-width:0}.ohint{font-size:12.5px;margin:0 0 8px}.pmenu button.on{opacity:.45;cursor:default}.pc.skip{color:var(--muted);opacity:.6}
button.pc:hover{border-color:var(--accent)}
.opon{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:-4px 0 12px 62px;font-size:13px}.opon .num{width:70px}
.pedit{margin-top:8px;display:grid;gap:6px}.pedit[hidden],.poff[hidden]{display:none}.perow{display:flex;gap:8px;align-items:center}.perow input{flex:1}
.perow input{min-width:0;width:100%}.pedit .pn{display:flex;gap:8px;align-items:center;font-size:13px}.pedit .pn .num{width:70px}.poff{margin-top:4px}
.psug{display:flex;gap:8px;align-items:center;flex-wrap:wrap;border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:4px 0 6px;font-size:13px}
@media (max-width:700px){.pbox,.opon{margin-left:0}.pm td:first-child{min-width:130px}.perow{grid-template-columns:26px minmax(0,1fr)}.perow input{grid-column:2}}
"""


# ---- Auftrag in „Offen“ und Anzahlung ----------------------------------------------------
#
# Drucke eines Auftrags, der noch nicht abgerechnet ist, stehen in „Offen“ nicht einzeln mit Kosten + Marge (siehe
# Store.INORDER_SQL), sondern als eine Zeile pro Auftrag mit vereinbartem bzw. geschätztem Preis. Geld vorher ist eine
# Anzahlung (payments.job_id = 0, order_id gesetzt); „Zur Abrechnung“ bucht sie auf das Projekt.

def deposits(store: Store, oid: int) -> list[dict[str, Any]]:
    return [dict(r) for r in store._conn.execute(
        "SELECT * FROM payments WHERE order_id = ? AND job_id = 0 ORDER BY ts, id", (oid,))]


def add_deposit(store: Store, oid: int, amount: float, ts: float | None = None, note: str | None = None) -> None:
    with store._lock, store._conn:
        store._conn.execute("INSERT INTO payments (job_id, order_id, amount, ts, note) VALUES (0, ?, ?, ?, ?)",
                            (oid, round(amount, 2), ts or time.time(), note))


def delete_deposit(store: Store, oid: int, pay_id: int) -> None:
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM payments WHERE id = ? AND order_id = ? AND job_id = 0", (pay_id, oid))


def price_of(o: dict[str, Any]) -> tuple[float | None, str]:
    """(Preis, Herkunft): vereinbart, sonst geschätzt mit Kundenmarge; Geschenk ohne Preis."""
    if o.get("gift"):
        return None, t("🎁 Geschenk")
    if o.get("customer_nobill"):
        return None, t("Eigenbedarf")
    if o.get("agreed_price") is not None:
        return o["agreed_price"], t("vereinbart")
    p = estimate(o)["price"]
    return p, (t("geschätzt") if p is not None else "")


def todo_orders(store: Store, customer_id: int | None = None) -> list[dict[str, Any]]:
    """Laufende Aufträge mit Kunde (der abgerechnet wird) und mindestens einem Druck oder einer Anzahlung."""
    out = []
    for o in all_orders(store, customer_id):
        if o["state"] not in ("open", "running", "done") or not o.get("customer_id") or o.get("customer_nobill") or o.get("gift"):
            continue
        o["deposits"] = deposits(store, o["id"])
        if any(i["jobs"] for i in o["items"]) or o["deposits"]:
            out.append(o)
    return out


def todo_row(store: Store, o: dict[str, Any]) -> str:
    """Eine Zeile „Auftrag in Arbeit“ in der Ansicht „Offen“."""
    est = estimate(o)
    price, src = price_of(o)
    paid = sum(d["amount"] for d in o.get("deposits") or [])
    from .pages import mosaic

    pic = mosaic([{"image": i.get("image")} for i in o["items"]], count=False, photo=_gallery.order_photo(store, o))
    unit = t("Sätze") if o["items"] and all(i.get("pl") for i in o["items"]) else t("Stück")
    st = t(STATE_SHORT[o["state"]])
    sub = f'📋 {e(st)} · {e(t("{d} von {n} {u} gedruckt", d=est["done"], n=est["qty"], u=unit))}'
    pct = min(100, 100 * paid / price) if price else 0
    if price is not None:
        left = t("<b>{v}</b> offen", v=fmt_num(max(price - paid, 0), 2, "€"))
        right = e(t("von {v}", v=fmt_num(price, 2, "€")))
        sub += f' · {e(t("Preis {s}", s=src))}'
    else:
        left, right = e(t("noch kein Preis")), ""
    tip = e(t("{v} angezahlt", v=fmt_num(paid, 2, "€"))) if paid else ""
    pay_html = (f'<div class="prog pay calc" title="{tip}"><div class="l"><span>💶 {left}</span><span>{right}</span></div>'
                f'<div class="bar2"><i style="width:{pct:.0f}%"></i></div></div>')
    pr = est["done"] / est["qty"] * 100 if est["qty"] else 0
    ho_html = (f'<div class="prog ho"><div class="l"><span>🖨 {e(t("{p} % gedruckt", p=f"{pr:.0f}"))}</span></div>'
               f'<div class="bar2"><i style="width:{pr:.0f}%"></i></div></div>')
    acts = f'<a class="btn pay act" href="order?id={o["id"]}#dep">{e(t("💶 Anzahlung"))}</a>'
    if o["state"] == "done":
        acts += f'<a class="btn primary act" href="order?id={o["id"]}#fin">{e(t("🧾 Abrechnen"))}</a>'
    return (f'<div class="or oord">{pic}<div class="oname"><b><a href="order?id={o["id"]}">{e(o.get("title") or t("Auftrag"))}</a></b>'
            f'<span>{sub}</span></div>{pay_html}{ho_html}<div class="oact">{acts}</div></div>')


def deposit_box(store: Store, o: dict[str, Any], act: str) -> str:
    """Box „Anzahlung“ auf der Auftragsseite (nur vor „Zur Abrechnung“)."""
    from .extras import tip as _tip

    if o["state"] not in ("open", "running", "done") or not o.get("customer_id") or o.get("customer_nobill"):
        return ""
    deps = deposits(store, o["id"])
    rows = "".join(
        f'<div class="ojl"><span class="d">{fmt_date(d["ts"], "date_s")}</span><span><b class="calc">{fmt_num(d["amount"], 2, "€")}</b>'
        f'{" · " + e(d["note"]) if d.get("note") else ""}</span>'
        f'<form method="post" action="{act}"><input type="hidden" name="do" value="del_dep"><input type="hidden" name="pay" value="{d["id"]}">'
        f'<button class="btn lnk" title="{e(t("Anzahlung löschen"))}">✕</button></form></div>' for d in deps)
    today = datetime.now().strftime("%Y-%m-%d")
    total = sum(d["amount"] for d in deps)
    head = f' <small class="muted calc">{e(t("{v} angezahlt", v=fmt_num(total, 2, "€")))}</small>' if deps else ""
    form = (f'<form method="post" action="{act}" class="oaddf odep"><input type="hidden" name="do" value="dep">'
            f'<input name="amount" inputmode="decimal" class="num" placeholder="€" aria-label="{e(t("Betrag"))}" required>'
            f'<input type="date" name="date" value="{today}" aria-label="{e(t("Datum"))}">'
            f'<input name="note" maxlength="120" placeholder="{e(t("Notiz (optional)"))}">'
            f'<button class="btn">💶 {e(t("Anzahlung eintragen"))}</button></form>')
    hint = ""
    # eingeklappt, solange nichts angezahlt ist: ein Klick auf „💶 Anzahlung“ öffnet das Formular
    return (f'<details class="obox odepd" id="dep"{" open" if deps else ""}><summary><h3>💶 {e(t("Anzahlung"))}{_tip(t("Geld, das der Kunde schon vor der Abrechnung bezahlt hat. Zählt bei „Zur Abrechnung“ als erste Zahlung."))}{head}'
            f'<span class="sp"></span><span class="btn sm">{e(t("Anzahlung eintragen"))}</span></h3></summary>{rows}{form}{hint}</details>')


def order_note(store: Store, job: dict[str, Any]) -> str:
    """Tab „Abrechnung“ eines Drucks, der über einen laufenden Auftrag abgerechnet wird."""
    oid = job.get("in_order")
    o = order(store, int(oid)) if oid else None
    if not o:
        return ""
    price, src = price_of(o)
    p = f' {e(t("Preis: {v} ({s}).", v=fmt_num(price, 2, "€"), s=src))}' if price is not None else ""
    return (f'<div class="box"><h3>{t("Zahlung &amp; Übergabe")}</h3><p style="margin:0">📋 '
            f'{e(t("Dieser Druck gehört zum Auftrag „{o}“ und wird mit ihm abgerechnet.", o=o.get("title") or t("Auftrag")))}{p} '
            f'<span class="muted">{e(t("Anzahlung und „Zur Abrechnung“ findest du am Auftrag."))}</span></p>'
            f'<p style="margin:10px 0 0"><a class="btn" href="order?id={o["id"]}">{e(t("Zum Auftrag →"))}</a></p></div>')
