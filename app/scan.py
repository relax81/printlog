"""Lagerort per QR-Code: „Was nimmst du raus?“ – entnehmen, abgeben, abholen lassen.

Der QR-Code am Lagerort führt auf ``go?q=L-XXXX&s=1`` und damit auf die Lagerort-Seite im Entnahme-Modus
(``loc?c=XXXX&scan=1``). Dort stehen drei Abschnitte:

* **Liegt für Kunden bereit** – Posten an diesem Ort mit Kunde, noch nicht (ganz) übergeben. „Abholung …“
  trägt die Übergabe ein und bucht auf Wunsch die Zahlung (wie „Zahlung für alle“).
* **Vorrat** – freie Stück/Sätze; mit −/+ auswählen, dann im Blatt Kunde, Bezahlt/Offen/Geschenk und Preis.
  Gebucht wird über :meth:`Store.give` (dieselbe Logik wie „Abgeben …“ im Lager).
* **Zubehör** – wird nur aus dem Bestand gebucht (Verbrauch), nicht verkauft.

Jede Buchung gibt die Daten zum Rückgängigmachen zurück (Anteile, Übergaben, Zahlungen, Guthaben, Zubehör).
"""

from __future__ import annotations

import io
import json
import time
from typing import Any

from . import bulkpay as bp
from .db import Store, code_label
from .i18n import t, tn
from .ui import e, fmt_input, fmt_num, parse_num

# ---- Daten ------------------------------------------------------------------------------

def _stock_rows(store: Store, lid: int) -> list[dict[str, Any]]:
    """Drucke an diesem Ort mit freien ganzen Stück/Sätzen (für −/+)."""
    from . import storage as lg
    from .split import first_unit_price, unit_cost, unit_work

    out = []
    for j in lg.stored_prints(store):
        if j.get("location_id") != lid or j["_status"] != "free":
            continue
        if not j.get("split"):
            if not store.can_give_unsplit(j):
                continue
            kids = store.children([j["id"]]).get(j["id"], []) if j.get("kind") == "project" else []
            j = {**j, "_kids": kids, "_shares": [], "_stock": store.stock(j, [], kids if j.get("kind") == "project" else None)}
        units = max(int((j.get("_stock") or {}).get("units") or 0), 0)
        loose = sum(n for n in ((j.get("_stock") or {}).get("loose") or {}).values() if n > 0)
        if units < 1 and not loose:
            continue
        j["_units"], j["_loose"] = units, loose
        j["_cfg"] = {"id": j["id"], "max": units, "unit": unit_cost(j), "uwork": unit_work(j),
                     "first": first_unit_price(j, None), "sets": j.get("kind") == "project"}
        out.append(j)
    return out


def _accs(store: Store, lid: int) -> list[dict[str, Any]]:
    from .extras import accessories
    return [a for a in accessories(store) if a.get("location_id") == lid]


def pickup_groups(store: Store, lid: int) -> list[dict[str, Any]]:
    """Posten an diesem Ort, die für einen Kunden bereitliegen (noch nicht ganz übergeben), je Kunde gebündelt."""
    from . import storage as lg

    opens: dict[int, dict[int, int]] = {}
    groups: dict[int, dict[str, Any]] = {}

    def money(cid: int) -> dict[int, int]:
        if cid not in opens:
            opens[cid] = {j["id"]: bp._item(j, {}, None)["open"] for j in bp.open_items(store, cid)}
        return opens[cid]

    def add(cid: int, cname: str, posten: dict[str, Any], parent: dict[str, Any], left: int) -> None:
        g = groups.setdefault(cid, {"cid": cid, "name": cname, "items": [], "open": 0})
        cents = money(cid).get(posten["id"], 0)
        g["items"].append({"id": posten["id"], "name": parent.get("task_name") or t("Druck"), "code": code_label(parent.get("code")),
                           "qty": left, "open": cents, "image": parent.get("image") or "", "paid": round((posten.get("paid") or 0) * 100),
                           "gift": bool(posten.get("gift")), "job": parent["id"]})
        g["open"] += cents

    for j in lg.stored_prints(store):
        if j.get("location_id") != lid or j.get("is_scrap"):
            continue
        if j.get("split"):
            for s in j.get("_shares") or []:
                if not s.get("customer_id") or s.get("customer_nobill") or s.get("share_kind") == "out":
                    continue
                left = int(max((s.get("quantity") or 0) - (s.get("delivered") or 0), 0))
                if left > 0:
                    add(s["customer_id"], s.get("customer_name") or "?", s, j, left)
        elif j.get("customer_id") and not j.get("customer_nobill"):
            left = int(max((j.get("quantity") or 1) - (j.get("delivered") or 0), 0))
            if left > 0:
                paid = store._conn.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE job_id = ?", (j["id"],)).fetchone()[0]
                add(j["customer_id"], j.get("customer_name") or "?", {**j, "paid": paid}, j, left)
    return sorted(groups.values(), key=lambda g: g["name"].casefold())


def _elsewhere(store: Store, cid: int, lid: int) -> list[dict[str, Any]]:
    """Was für den Kunden an anderen Lagerorten bereitliegt (Hinweis im Abholungs-Blatt)."""
    out = []
    for loc in store._conn.execute("SELECT DISTINCT location_id FROM jobs WHERE location_id IS NOT NULL AND location_id != ?", (lid,)):
        for g in pickup_groups(store, loc[0]):
            if g["cid"] == cid:
                name = store._conn.execute("SELECT name FROM locations WHERE id = ?", (loc[0],)).fetchone()
                out.append({"loc": name[0] if name else "?", "n": sum(i["qty"] for i in g["items"]),
                            "what": ", ".join(i["name"] for i in g["items"][:3])})
    return out


# ---- Buchen -----------------------------------------------------------------------------

def _customer(store: Store, data: dict[str, Any]) -> int | None:
    name = str(data.get("new_name") or "").strip()
    if name:
        return store.customer_by_name(name)
    cid = data.get("customer_id")
    return int(cid) if str(cid or "").isdigit() and store.customer(int(cid)) else None


def _qty(v: Any) -> int:
    try:
        return max(int(v), 0)
    except (TypeError, ValueError):
        return 0


def take(store: Store, lid: int, data: dict[str, Any]) -> dict[str, Any]:
    """Ausgewählte Stück aus dem Vorrat abgeben (oder ohne Kunde ausbuchen) und Zubehör aus dem Bestand buchen.

    ``data``: customer_id/new_name, how (paid/open/gift), handed, amount (leer = genau der Preis), items
    [{id, qty, price}], acc [{id, qty}]."""
    from .extras import accessory, save_accessory

    items = [(int(x["id"]), _qty(x.get("qty")), x.get("price")) for x in data.get("items") or [] if str(x.get("id", "")).isdigit()]
    items = [x for x in items if x[1] > 0]
    accs = [(int(x["id"]), _qty(x.get("qty"))) for x in data.get("acc") or [] if str(x.get("id", "")).isdigit()]
    accs = [x for x in accs if x[1] > 0]
    if not items and not accs:
        return {"ok": False, "error": t("Nichts ausgewählt.")}
    here = {j["id"]: j for j in _stock_rows(store, lid)}
    for jid, q, _ in items:
        if jid not in here:
            return {"ok": False, "error": t("Dieser Druck liegt nicht (mehr) an diesem Ort.")}
        if q > here[jid]["_units"]:
            return {"ok": False, "error": t("Nicht genug im Vorrat")}
    acc_here = {a["id"] for a in _accs(store, lid)}
    if any(aid not in acc_here for aid, _ in accs):
        return {"ok": False, "error": t("Dieses Zubehör liegt nicht (mehr) an diesem Ort.")}
    cid = _customer(store, data) if items else None
    how = str(data.get("how") or "open")
    how = how if how in ("paid", "open", "gift") else "open"
    gift = how == "gift" and bool(cid)
    handed = bool(data.get("handed")) and bool(cid)
    undo: dict[str, Any] = {"shares": [], "payments": [], "credits": [], "acc": [], "handovers": [], "gifts": []}
    for jid, q, price in items:
        fp = None if gift or not cid else parse_num(price) if str(price or "").strip() else None
        res = store.give(jid, cid, q, final_price=fp, handed=handed, gift=gift,
                         note=None if cid else t("Am Lagerort entnommen"))
        if isinstance(res, str):
            undo_all(store, undo)
            return {"ok": False, "error": t(res)}
        undo["shares"].append(res)
    for aid, q in accs:
        a = accessory(store, aid)
        if a:
            save_accessory(store, aid, stock=(a.get("stock") or 0) - q)
            undo["acc"].append([aid, q])
    paid = 0.0
    if cid and how == "paid" and undo["shares"]:
        opens = {j["id"]: max(0, bp._cents(bp.amount_due(j)) - bp._cents(j.get("paid"))) for j in bp.open_items(store, cid)}
        want = [s for s in undo["shares"] if opens.get(s)]
        raw = str(data.get("amount") or "").strip()
        amount = parse_num(raw) if raw else sum(opens[s] for s in want) / 100
        if want and amount and amount > 0:
            r = bp.book(store, cid, want, amount, "oldest", "tip", False, None, None)
            if r.get("ok"):
                undo["payments"], undo["credits"] = r["payments"], r["credits"]
                paid = amount
    n = sum(q for _, q, _ in items)
    parts = []
    if items:
        who = store.customer(cid)["name"] if cid else None
        parts.append(tn(n, "{n} Stück", "{n} Stück"))
        if gift:
            parts.append(t("🎁 verschenkt"))
        elif paid:
            parts.append(t("{v} bezahlt", v=fmt_num(paid, 2, "€")))
        elif cid:
            parts.append(t("offen"))
        if handed:
            parts.append(t("übergeben"))
        head = t("Gebucht für {name}", name=who) if who else t("Ausgebucht")
    else:
        head = t("Zubehör ausgebucht")
    if accs:
        parts.append(t("Zubehör: {n} Stk. ausgebucht", n=fmt_input(sum(q for _, q in accs))))
    return {"ok": True, "undo": undo, "head": head, "text": " · ".join(parts)}


def pickup(store: Store, lid: int, data: dict[str, Any]) -> dict[str, Any]:
    """Abholung: Übergabe für die gewählten Posten eintragen, dazu Zahlung (paid), offen lassen oder verschenken (gift)."""
    cid = int(data["customer_id"]) if str(data.get("customer_id") or "").isdigit() else None
    group = next((g for g in pickup_groups(store, lid) if g["cid"] == cid), None)
    if not group:
        return {"ok": False, "error": t("Hier liegt nichts für diesen Kunden.")}
    have = {i["id"]: i for i in group["items"]}
    pick = [(int(x["id"]), _qty(x.get("qty"))) for x in data.get("items") or [] if str(x.get("id", "")).isdigit()]
    pick = [(i, q) for i, q in pick if q > 0]
    if not pick:
        return {"ok": False, "error": t("Nichts ausgewählt.")}
    if any(i not in have or q > have[i]["qty"] for i, q in pick):
        return {"ok": False, "error": t("Mehr ausgewählt, als hier liegt.")}
    how = str(data.get("how") or "open")
    undo: dict[str, Any] = {"shares": [], "payments": [], "credits": [], "acc": [], "handovers": [], "gifts": []}
    ts = time.time()
    for i, q in pick:
        undo["handovers"].append(store.add_handover(i, q, ts))
    paid = 0.0
    if how == "gift":
        for i, _ in pick:
            if not have[i]["paid"] and not have[i]["gift"]:
                store.update(i, gift=1)
                undo["gifts"].append(i)
    elif how == "paid":
        want = [i for i, _ in pick if have[i]["open"] > 0]
        raw = str(data.get("amount") or "").strip()
        amount = parse_num(raw) if raw else sum(have[i]["open"] for i in want) / 100
        if want and amount and amount > 0:
            r = bp.book(store, cid, want, amount, "oldest", "tip", False, ts, None)
            if r.get("ok"):
                undo["payments"], undo["credits"] = r["payments"], r["credits"]
                paid = amount
    n = sum(q for _, q in pick)
    parts = [tn(n, "{n} Stück", "{n} Stück"), t("übergeben")]
    if paid:
        parts.append(t("{v} bezahlt", v=fmt_num(paid, 2, "€")))
    elif undo["gifts"]:
        parts.append(t("🎁 verschenkt"))
    return {"ok": True, "undo": undo, "head": t("Abgeholt: {name}", name=group["name"]), "text": " · ".join(parts)}


def undo_all(store: Store, u: dict[str, Any]) -> None:
    """Macht eine Buchung aus :func:`take` oder :func:`pickup` rückgängig."""
    from .extras import accessory, save_accessory

    ints = lambda k: [int(x) for x in u.get(k) or [] if str(x).lstrip("-").isdigit()]
    bp.undo(store, ints("payments"), ints("credits"))
    for hid in ints("handovers"):
        store.delete_handover(hid)
    for jid in ints("gifts"):
        store.update(jid, gift=None)
    parents = set()
    for sid in ints("shares"):
        s = store.get(sid)
        if not s or s.get("kind") != "share":
            continue
        with store._lock, store._conn:
            store._conn.execute("DELETE FROM handovers WHERE job_id = ?", (sid,))
        if store.remove_share(sid):
            parents.add(s["share_of"])
    for pid in parents:
        store.refresh_shares(pid)
    for row in u.get("acc") or []:
        try:
            aid, q = int(row[0]), float(row[1])
        except (TypeError, ValueError, IndexError):
            continue
        a = accessory(store, aid)
        if a:
            save_accessory(store, aid, stock=(a.get("stock") or 0) + q)


# ---- Seite ------------------------------------------------------------------------------

SCAN_CSS = """
.scsh [hidden],.scbar[hidden],.sci[hidden],.scc[hidden]{display:none!important}
.scpill{display:inline-flex;gap:6px;align-items:center;font-size:12.5px;font-weight:700;border-radius:999px;padding:3px 10px;background:color-mix(in srgb,var(--accent) 20%,var(--card));color:var(--accent);margin:4px 0 8px}
.scsub{color:var(--muted);margin:2px 0 12px}
.scsec{margin:18px 0 8px;font-size:12.5px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);font-weight:700;display:flex;gap:8px;align-items:center}
.scsec i{font-style:normal;background:var(--line);color:var(--fg);border-radius:999px;padding:0 7px;font-size:11.5px;letter-spacing:0}
.sci{display:grid;grid-template-columns:52px 1fr auto;gap:12px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:10px 12px;margin-bottom:8px}
.sci.sel{box-shadow:0 0 0 2px var(--accent);border-color:transparent}
.sci .pic img,.sci .pic .ph,.sci .pic .t,.sci .pic .ic{width:52px;height:52px;border-radius:10px;object-fit:cover}
.sci .pic{width:52px;height:52px;display:grid;place-items:center;font-size:26px;overflow:hidden;border-radius:10px;background:var(--bg)}
.sci b{display:block;font-size:15.5px;line-height:1.25}.sci small{display:block;color:var(--muted);font-size:12.5px;margin-top:2px}
.sci small .ok{color:var(--ok);font-weight:700}.sci small .neg{color:#f87171;font-weight:700}
.scst{display:flex;align-items:center;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--bg);user-select:none}
.scst button{width:40px;height:42px;border:0;background:none;color:var(--fg);font-size:22px;font-weight:700;cursor:pointer;touch-action:manipulation}
.scst button:disabled{opacity:.3;cursor:default}
.scst em{font-style:normal;min-width:28px;text-align:center;font-weight:800;font-size:17px}
.sci.sel .scst em{color:var(--accent)}
.scc{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:10px 12px;margin-bottom:8px}
.scc .h{display:flex;align-items:center;gap:8px}.scc .h b{font-size:15.5px;flex:1}
.scc .mini{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}.scc .mini img,.scc .mini span{width:38px;height:38px;border-radius:8px;object-fit:cover;background:var(--bg);display:grid;place-items:center}
.scc .r2{display:flex;gap:8px;margin-top:8px;align-items:center}.scc .r2 small{color:var(--muted);flex:1;font-size:12.5px}
.scpl{font-size:12px;font-weight:700;border-radius:999px;padding:2px 9px;white-space:nowrap}
.scpl.open{background:color-mix(in srgb,var(--warn) 22%,var(--card));color:var(--warn)}
.scpl.paid{background:color-mix(in srgb,var(--ok) 22%,var(--card));color:var(--ok)}
.scbar{position:fixed;left:0;right:0;bottom:0;padding:12px 16px calc(12px + env(safe-area-inset-bottom));background:color-mix(in srgb,var(--bg) 90%,transparent);backdrop-filter:blur(8px);border-top:1px solid var(--line);display:flex;align-items:center;gap:12px;z-index:50}
.scbar div{flex:1;font-size:13.5px;color:var(--muted);max-width:640px}.scbar div b{color:var(--fg);font-size:16px;display:block}
.scbar .btn{padding:12px 18px;font-size:16px}
.scpad{height:96px}
.scdim{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:60}
.scsh{position:fixed;left:0;right:0;bottom:0;z-index:70;background:var(--card);border-radius:22px 22px 0 0;border-top:1px solid var(--line);padding:10px 16px calc(16px + env(safe-area-inset-bottom));max-height:90vh;overflow:auto;box-shadow:0 -10px 40px rgba(0,0,0,.45);max-width:640px;margin:0 auto}
.scsh .grab{width:44px;height:5px;border-radius:9px;background:var(--line);margin:0 auto 10px}
.scsh h2{margin:2px 0 6px;font-size:20px}
.scsh h3{margin:16px 0 8px;font-size:12.5px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.scch{display:flex;gap:8px;flex-wrap:wrap}.scch button{border:1px solid var(--line);border-radius:999px;padding:8px 13px;font-size:14.5px;font-weight:600;color:var(--fg);background:var(--bg);cursor:pointer}
.scch button.on{background:color-mix(in srgb,var(--accent) 22%,var(--card));border-color:var(--accent)}
.scch button.mut{color:var(--muted)}
.scseg{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.scseg button{border:1px solid var(--line);border-radius:14px;padding:10px 4px;text-align:center;font-weight:700;font-size:14px;background:var(--bg);color:var(--fg);line-height:1.3;cursor:pointer}
.scseg button small{display:block;font-weight:500;color:var(--muted);font-size:11.5px}
.scseg button.on{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 18%,var(--card))}
.scln{display:grid;grid-template-columns:1fr auto;gap:8px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line);font-size:14.5px}
.scln small{display:block;color:var(--muted);font-size:12px}
.scln input{width:88px;text-align:right;font-weight:700}
.scln .calc{color:var(--muted);font-size:13px;border:1px dashed var(--line);border-radius:10px;padding:6px 10px}
.scsum{display:flex;justify-content:space-between;align-items:center;gap:10px;font-weight:800;font-size:17px;margin:12px 0 2px}
.scsum input{width:100px;text-align:right;font-weight:800}
.schint{font-size:12.5px;color:var(--muted);margin-top:6px}
.scck{display:flex;gap:10px;align-items:center;margin-top:14px;font-size:14.5px}.scck input{width:20px;height:20px}
.scsh .go{width:100%;margin-top:16px;padding:14px;font-size:16px}
.scsh .err{color:#f87171;font-weight:600;margin:8px 0 0}
.scsh .x{float:right;border:0;background:none;color:var(--muted);font-size:22px;cursor:pointer;margin-top:-4px}
.sctoast{position:fixed;left:12px;right:12px;bottom:18px;z-index:80;background:#e8fff9;color:#04221d;border-radius:16px;padding:12px 14px;box-shadow:0 10px 30px rgba(0,0,0,.45);font-size:14.5px;display:flex;gap:10px;align-items:center;max-width:620px;margin:0 auto}
.sctoast b{display:block}.sctoast button{font-weight:800;white-space:nowrap;border:0;background:none;color:#04221d;text-decoration:underline;font-size:14.5px;cursor:pointer}
.sctoast .ok{font-size:22px}
.scempty{color:var(--muted);text-align:center;margin:28px 0}
"""


def _pic(j: dict[str, Any]) -> str:
    from .pages import _thumb, mosaic
    if j.get("kind") == "project":
        return mosaic(j.get("_kids") or [])
    return _thumb(j)


def scan_page(store: Store, loc: dict[str, Any]) -> str:
    """Lagerort im Entnahme-Modus (nach dem Scannen des QR-Codes)."""
    from .extras import SETTINGS_CSS
    from .pages import KPICK_CSS, KPICK_JS, MOS_CSS, customer_picker
    from .split import _margins, _work_on
    from .storage import LOC_CSS, LOC_PREFIX, STORAGE_CSS, acc_pic
    from .ui import layout

    lid = loc["id"]
    groups = pickup_groups(store, lid)
    stock = _stock_rows(store, lid)
    accs = _accs(store, lid)

    def stepper(mx: int | None) -> str:
        return (f'<div class="scst"><button type="button" class="dn" disabled aria-label="−">−</button><em>0</em>'
                f'<button type="button" class="up"{" disabled" if mx is not None and mx < 1 else ""} aria-label="+">＋</button></div>')

    cust = ""
    for g in groups:
        mini = "".join(f'<img src="images/{e(i["image"])}" alt="" loading="lazy">' if i["image"] else '<span>🧩</span>' for i in g["items"][:6])
        what = " · ".join(f'{i["name"]} ×{i["qty"]}' for i in g["items"][:3]) + (" …" if len(g["items"]) > 3 else "")
        pill = (f'<span class="scpl open">💶 {t("{v} offen", v=fmt_num(g["open"] / 100, 2, "€"))}</span>' if g["open"]
                else f'<span class="scpl paid">💶 {t("bezahlt")}</span>')
        cust += (f'<div class="scc" data-g="{e(json.dumps(g, ensure_ascii=False))}"><div class="h"><b>{e(g["name"])}</b>{pill}</div>'
                 f'<div class="mini">{mini}</div><div class="r2"><small>{e(what)} · {t("nicht übergeben")}</small>'
                 f'<button type="button" class="btn sm scpick">✓ {t("Abholung …")}</button></div></div>')
    rows = ""
    for j in stock:
        unit = j["_cfg"]["unit"]
        word = t("Sätze") if j.get("kind") == "project" else t("Stück")
        sub = f'<span class="ok">{t("{n} verfügbar", n=f"{j['_units']} {word}")}</span>'
        if j["_loose"]:
            sub += " · " + t("+ {n} Einzelteile (über „Abgeben …“)", n=fmt_input(round(j["_loose"], 2)))
        if unit is not None:
            sub += " · " + t("{v}/Stk. Kosten", v=fmt_num(unit, 2, "€"))
        cfg = {**j["_cfg"], "name": j.get("task_name") or t("Druck")}
        rows += (f'<div class="sci" data-kind="job" data-n="{e((j.get("task_name") or "").casefold() + " " + code_label(j.get("code")).casefold())}" '
                 f'data-cfg="{e(json.dumps(cfg, ensure_ascii=False))}"><a class="pic" href="job?id={j["id"]}">{_pic(j)}</a>'
                 f'<div><b>{"📦 " if j.get("kind") == "project" else ""}{e(j.get("task_name") or "–")}</b><small>{sub}</small></div>{stepper(j["_units"])}</div>')
    arows = ""
    for a in accs:
        st, res = a.get("stock") or 0, a.get("reserved") or 0
        cls = "neg" if st <= 0 else "ok"
        sub = f'<span class="{cls}">{t("{n} auf Lager", n=fmt_input(round(st, 2)))}</span>'
        if res:
            sub += " · " + t("{n} reserviert", n=fmt_input(round(res, 2)))
        cfg = {"id": a["id"], "name": a.get("name") or "", "max": None}
        arows += (f'<div class="sci" data-kind="acc" data-n="{e((a.get("name") or "").casefold())}" data-cfg="{e(json.dumps(cfg, ensure_ascii=False))}">'
                  f'<a class="pic" href="item?c={e(a["code"])}">{acc_pic(a)}</a><div><b>{e(a["name"])}</b><small>{sub}</small></div>{stepper(None)}</div>')
    n_all = len(groups) + len(stock) + len(accs)
    body = ""
    if groups:
        body += f'<div class="scsec">👤 {t("Liegt für Kunden bereit")} <i>{len(groups)}</i></div>{cust}'
    if stock:
        body += f'<div class="scsec">🧩 {t("Vorrat")} <i>{len(stock)}</i></div>{rows}'
    if accs:
        body += f'<div class="scsec">🧰 {t("Zubehör")} <i>{len(accs)}</i></div>{arows}'
    if not n_all:
        body = f'<p class="scempty">{t("Hier liegt gerade nichts zum Entnehmen.")}</p>'
    search = (f'<div class="lgbar"><input type="search" class="scq" placeholder="{e(t("Hier suchen …"))}" autocomplete="off"></div>'
              if n_all > 5 else "")
    conf = {"lid": lid, "mode": store.settings().get("stock_price") or "cost", "margins": _margins(store), "wm": _work_on(store)}
    raw = json.dumps(conf, ensure_ascii=False).replace("</", "<\\/")
    page = f"""<style>{SETTINGS_CSS}{KPICK_CSS}{MOS_CSS}{LOC_CSS}{STORAGE_CSS}{SCAN_CSS}</style>
<div class="scpill">▣ {t("Entnehmen")} · <a href="loc?c={e(loc["code"])}">{t("normale Ansicht")}</a></div>
<div class="lghead"><h1>📦 {e(loc["name"])}</h1></div>
<p class="scsub">{LOC_PREFIX}{e(loc["code"])}{" · " + e(loc["note"]) if loc.get("note") else ""} · {t("Was nimmst du raus?")}</p>
{search}{body}<p class="muted lgnone" hidden>{t("Nichts gefunden.")}</p>
{'<div class="scpad"></div><div class="scbar" hidden><div><b class="scn"></b><span class="scs"></span></div><button type="button" class="btn primary scgo">' + t("Weiter →") + '</button></div>' if stock or accs else ""}
<script type="application/json" id="scconf">{raw}</script>{customer_picker(store.customers())}"""
    return layout(loc["name"], "storage", page, KPICK_JS + SCAN_JS)


SCAN_JS = r"""
(()=>{
const C=JSON.parse(document.getElementById('scconf').textContent);
const eur=v=>v==null?'–':v.toFixed(2).replace('.',',')+' €';
const num=s=>{s=String(s||'').trim().replace(/\s/g,'');if(!s)return null;if(s.includes(','))s=s.replace(/\./g,'').replace(',','.');const v=parseFloat(s);return isNaN(v)?null:v};
const el=(tag,cls,txt)=>{const x=document.createElement(tag);if(cls)x.className=cls;if(txt!=null)x.textContent=txt;return x};
function withMargin(unit,uw,m,won){uw=uw||0;const f=1+m/100;return won?unit*f:(unit-uw)*f+uw}
const rows=[...document.querySelectorAll('.sci')].map(r=>({r,kind:r.dataset.kind,cfg:JSON.parse(r.dataset.cfg),n:0}));
const bar=document.querySelector('.scbar');
function upd(){const sel=rows.filter(x=>x.n>0);if(!bar)return;bar.hidden=false;
  const pcs=sel.reduce((a,x)=>a+x.n,0);
  bar.querySelector('.scn').textContent=sel.length?_t("{a} Artikel · {n} Teile").replace('{a}',sel.length).replace('{n}',pcs):_t("Nichts ausgewählt");
  const cost=sel.filter(x=>x.kind==='job'&&x.cfg.unit!=null).reduce((a,x)=>a+x.cfg.unit*x.n,0);
  bar.querySelector('.scs').textContent=sel.length?(cost?_t("Kosten {v}").replace('{v}',eur(cost)):''):_t("Plus tippen zum Entnehmen");
  bar.querySelector('.scgo').disabled=!sel.length}
rows.forEach(x=>{const dn=x.r.querySelector('.dn'),up=x.r.querySelector('.up'),em=x.r.querySelector('em');
  const set=v=>{x.n=Math.max(0,x.cfg.max!=null?Math.min(v,x.cfg.max):v);em.textContent=x.n;dn.disabled=!x.n;up.disabled=x.cfg.max!=null&&x.n>=x.cfg.max;x.r.classList.toggle('sel',x.n>0);upd()};
  x.set=set;dn.onclick=()=>set(x.n-1);up.onclick=()=>set(x.n+1)});
upd();
// Suche
const q=document.querySelector('.scq');if(q)q.oninput=()=>{const s=q.value.trim().toLowerCase();let hit=0;
  document.querySelectorAll('.sci,.scc').forEach(r=>{const h=(r.dataset.n||r.textContent).toLowerCase();const ok=!s||h.includes(s);r.hidden=!ok;if(ok)hit++});
  document.querySelector('.lgnone').hidden=!!hit};
// Blatt
let dim=null,sh=null;
function close(){if(sh){sh.remove();dim.remove();sh=dim=null}}
function sheet(title){close();dim=el('div','scdim');sh=el('div','scsh');const x=el('button','x','✕');x.type='button';x.onclick=close;dim.onclick=close;
  sh.append(el('div','grab'),x,el('h2',null,title));document.body.append(dim,sh);return sh}
function seg(opts,cur,on){const d=el('div','scseg');opts.forEach(([k,a,b])=>{const btn=el('button',k===cur?'on':null,a);btn.type='button';btn.append(el('small',null,b));
  btn.onclick=()=>{d.querySelectorAll('button').forEach(z=>z.classList.remove('on'));btn.classList.add('on');on(k)};d.append(btn)});return d}
async function post(url,data,btn){btn.disabled=true;const err=sh.querySelector('.err');err.textContent='';
  try{const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const d=await r.json();
    if(!d.ok){err.textContent=d.error||_t("Das hat nicht geklappt.");btn.disabled=false;return}
    sessionStorage.setItem('scanDone',JSON.stringify(d));location.reload()}catch(_){err.textContent=_t("Das hat nicht geklappt.");btn.disabled=false}}
function take(){const sel=rows.filter(x=>x.n>0);if(!sel.length)return;const jobs=sel.filter(x=>x.kind==='job'),accs=sel.filter(x=>x.kind==='acc');
  const pcs=sel.reduce((a,x)=>a+x.n,0);const s=sheet(_t("{n} Teile entnehmen").replace('{n}',pcs));
  let who=null,how='open',none=false;const prices=new Map();
  const custs=(typeof KP!=='undefined'&&KP&&KP.custs)||[];
  const hc=el('h3',null,_t("An wen?")),ch=el('div','scch');
  const hw=el('h3',null,_t("Wie?"));const sg=seg([['paid','💶 '+_t("Bezahlt"),_t("jetzt erhalten")],['open','🕓 '+_t("Offen"),_t("zahlt später")],['gift','🎁 '+_t("Geschenk"),_t("kein Preis")]],how,k=>{how=k;calc()});
  const hl=el('h3',null,_t("Was")),lst=el('div');
  const sum=el('div','scsum'),sl=el('span'),amt=el('input');amt.inputMode='decimal';sum.append(sl,amt);
  const hint=el('p','schint');
  const ck=el('label','scck'),cb=el('input');cb.type='checkbox';cb.checked=true;ck.append(cb,document.createTextNode(_t("Gleich übergeben")));
  const err=el('p','err'),go=el('button','btn primary go');go.type='button';
  function chips(){ch.textContent='';let rec=custs.filter(x=>x.last).sort((a,b)=>b.last-a.last).slice(0,3);if(rec.length<3)rec=rec.concat(custs.filter(x=>!rec.includes(x)).slice(0,3-rec.length));
    const list=who&&!rec.some(x=>x.id===who.id)?[who,...rec]:rec;
    list.forEach(c=>{const b=el('button',who&&who.id===c.id&&!none?'on':null,'👤 '+c.name);b.type='button';b.onclick=()=>{who=c;none=false;chips();calc()};ch.append(b)});
    const o=el('button','mut','🔍 '+_t("Andere …"));o.type='button';
    o.onclick=()=>KP.open(o,{ids:[],title:_t("Entnehmen"),prefix:_t("Abgeben an")+' ',onpick:fd=>{const id=fd.get('customer_id'),nn=fd.get('new_name');
      if(nn)who={id:null,name:nn,newName:nn};else if(id){const c=custs.find(x=>String(x.id)===String(id));who={id:+id,name:c?c.name:'?'}}none=false;chips();calc()}});
    const n=el('button',none?'on':'mut',_t("Niemand · nur ausbuchen"));n.type='button';n.onclick=()=>{none=true;who=null;chips();calc()};
    ch.append(o,n)}
  function suggest(x){const c=x.cfg;if(c.unit==null)return null;const m=who&&who.id!=null?(C.margins[String(who.id)]||0):0;
    if(C.mode==='first'&&c.first!=null)return c.first*x.n;return withMargin(c.unit,c.uwork,m,!(who&&who.id!=null&&C.wm[String(who.id)]===false))*x.n}
  function calc(){const cust=!!who&&!none;hw.hidden=sg.hidden=!cust;ck.hidden=!cust;lst.textContent='';let tot=0,cost=0,unknown=false;
    jobs.forEach(x=>{const ln=el('div','scln'),d=el('div',null,x.n+' × '+x.cfg.name);const sug=suggest(x);cost+=(x.cfg.unit||0)*x.n;
      if(!cust){d.append(el('small',null,_t("wird ohne Kunde ausgebucht")));ln.append(d,el('span','calc',_t("Ausbuchen")))}
      else if(how==='gift'){d.append(el('small',null,_t("verschenkt · Kosten {v}").replace('{v}',eur(x.cfg.unit!=null?x.cfg.unit*x.n:null))));ln.append(d,el('span','calc','🎁'))}
      else{const inp=el('input');inp.inputMode='decimal';const own=prices.get(x.cfg.id);
        if(own!=null)inp.value=own;else if(C.mode!=='cost'&&sug!=null)inp.value=sug.toFixed(2).replace('.',',');
        inp.placeholder=sug!=null?sug.toFixed(2).replace('.',','):'';inp.oninput=()=>{prices.set(x.cfg.id,inp.value);tot2()};
        d.append(el('small',null,C.mode==='cost'?_t("leer = Kosten + Kundenmarge"):_t("Vorschlag, änderbar")));ln.append(d,inp);x.inp=inp}
      lst.append(ln)});
    accs.forEach(x=>{const ln=el('div','scln'),d=el('div',null,x.n+' × '+x.cfg.name);d.append(el('small',null,_t("Zubehör · wird aus dem Bestand gebucht")));ln.append(d,el('span','calc',_t("Verbrauch")));lst.append(ln)});
    tot2();
    if(!jobs.length){hc.hidden=ch.hidden=true;go.textContent=_t("Zubehör ausbuchen");go.disabled=false;return}
    hc.hidden=ch.hidden=false;
    go.disabled=!cust&&!none;
    go.textContent=!cust?(none?_t("Ausbuchen"):_t("Erst wählen, an wen")):how==='gift'?'🎁 '+_t("Verschenken"):how==='paid'?'💶 '+_t("Buchen · bezahlt"):_t("Buchen · offen")}
  function tot2(){const cust=!!who&&!none;if(!cust||!jobs.length){sum.hidden=hint.hidden=true;return}sum.hidden=false;hint.hidden=false;
    let tot=0,miss=false,cost=0;jobs.forEach(x=>{cost+=(x.cfg.unit||0)*x.n;const v=x.inp?num(x.inp.value):null;const s=suggest(x);if(v!=null)tot+=v;else if(s!=null)tot+=s;else miss=true});
    if(how==='gift'){sl.textContent=_t("Wert (Kosten)")+' '+eur(cost);amt.hidden=true;hint.textContent=_t("Zählt wie „Verschenkt“: Kosten in der Statistik, keine Einnahme.");return}
    if(how==='paid'){sl.textContent=_t("Erhalten €");amt.hidden=false;amt.placeholder=tot.toFixed(2).replace('.',',');
      hint.textContent=_t("Summe {v} · leer = genau die Summe · mehr = Trinkgeld, weniger = Rest bleibt offen").replace('{v}',eur(tot))+(miss?' · '+_t("ohne Preis: Kosten unbekannt"):'');return}
    sl.textContent=_t("Summe")+' ≈ '+eur(tot);amt.hidden=true;hint.textContent=_t("Bleibt offen und steht unter „Offen“.")}
  s.append(hc,ch,hw,sg,hl,lst,sum,hint,ck,err,go);chips();calc();
  go.onclick=()=>{const cust=!!who&&!none;const data={how,handed:cust&&cb.checked,amount:how==='paid'?amt.value:'',
      items:jobs.map(x=>({id:x.cfg.id,qty:x.n,price:x.inp&&how!=='gift'?x.inp.value:''})),acc:accs.map(x=>({id:x.cfg.id,qty:x.n}))};
    if(cust){if(who.id!=null)data.customer_id=who.id;else data.new_name=who.newName}
    post('api/locations/'+C.lid+'/take',data,go)}}
function pick(card){const g=JSON.parse(card.dataset.g);const s=sheet(_t("{name} holt ab").replace('{name}',g.name));
  s.append(el('p','schint',_t("Alles, was hier für diesen Kunden liegt")));let how=g.open?'paid':'open';
  const its=g.items.map(i=>({i,n:i.qty}));const box=el('div');
  its.forEach(x=>{const r=el('div','sci sel');const p=el('span','pic');if(x.i.image){const im=el('img');im.src='images/'+x.i.image;p.append(im)}else p.textContent='🧩';
    const d=el('div');d.append(el('b',null,x.i.name),el('small',null,x.i.qty+' '+_t("Stück")+(x.i.open?' · '+_t("{v} offen").replace('{v}',eur(x.i.open/100)):'')));
    const st=el('div','scst'),dn=el('button',null,'−'),em=el('em',null,x.n),up=el('button',null,'＋');dn.type=up.type='button';st.append(dn,em,up);
    const set=v=>{x.n=Math.max(0,Math.min(v,x.i.qty));em.textContent=x.n;dn.disabled=!x.n;up.disabled=x.n>=x.i.qty;r.classList.toggle('sel',x.n>0);calc()};
    dn.onclick=()=>set(x.n-1);up.onclick=()=>set(x.n+1);r.append(p,d,st);box.append(r);x.set=set});
  s.append(box);
  const other=el('p','schint');s.append(other);
  fetch('api/locations/'+C.lid+'/elsewhere?customer_id='+g.cid).then(r=>r.json()).then(d=>{if(d.items&&d.items.length)other.textContent='📦 '+d.items.map(o=>_t("Für diesen Kunden liegt noch {n} Stück in „{loc}“ ({what})").replace('{n}',o.n).replace('{loc}',o.loc).replace('{what}',o.what)).join(' · ')}).catch(()=>{});
  const hz=el('h3',null,_t("Zahlung"));const sg=seg([['paid','💶 '+_t("Bezahlt"),_t("jetzt erhalten")],['open','🕓 '+_t("Offen"),_t("zahlt später")],['gift','🎁 '+_t("Geschenk"),_t("nachträglich")]],how,k=>{how=k;calc()});
  const sum=el('div','scsum'),sl=el('span',null,_t("Erhalten €")),amt=el('input');amt.inputMode='decimal';sum.append(sl,amt);const hint=el('p','schint');
  const err=el('p','err'),go=el('button','btn primary go');go.type='button';
  s.append(hz,sg,sum,hint,err,go);
  function calc(){const sel=its.filter(x=>x.n>0);const open=sel.reduce((a,x)=>a+(x.n>=x.i.qty?x.i.open:0),0)/100;
    const anyOpen=sel.some(x=>x.i.open>0);hz.hidden=sg.hidden=!anyOpen&&how!=='gift'&&!g.open;
    sum.hidden=how!=='paid'||!anyOpen;amt.placeholder=open.toFixed(2).replace('.',',');
    hint.textContent=how==='paid'&&anyOpen?_t("Offen {v} · leer = genau der offene Betrag · mehr = Trinkgeld").replace('{v}',eur(open)):how==='gift'?_t("Noch nicht bezahlte Posten werden als verschenkt eingetragen."):'';
    go.disabled=!sel.length;
    go.textContent='✓ '+_t("Übergeben")+(how==='paid'&&anyOpen?' + '+_t("bezahlt"):how==='gift'?' + 🎁':'')}
  calc();
  go.onclick=()=>post('api/locations/'+C.lid+'/pickup',{customer_id:g.cid,how,amount:how==='paid'?amt.value:'',items:its.filter(x=>x.n>0).map(x=>({id:x.i.id,qty:x.n}))},go)}
document.querySelector('.scgo')?.addEventListener('click',take);
document.querySelectorAll('.scpick').forEach(b=>b.onclick=()=>pick(b.closest('.scc')));
document.addEventListener('keydown',ev=>{if(ev.key==='Escape')close()});
// Ergebnis der letzten Buchung mit Rückgängig
const done=sessionStorage.getItem('scanDone');
if(done){sessionStorage.removeItem('scanDone');const d=JSON.parse(done);const tt=el('div','sctoast');const ok=el('span','ok','✓'),tx=el('div');tx.style.flex='1';
  tx.append(el('b',null,d.head),document.createTextNode(d.text||''));const u=el('button',null,_t("Rückgängig"));u.type='button';
  u.onclick=async()=>{u.disabled=true;await fetch('api/locations/undo',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d.undo)});location.reload()};
  tt.append(ok,tx,u);document.body.append(tt);setTimeout(()=>tt.remove(),15000)}
})();
"""


# ---- Etiketten --------------------------------------------------------------------------

def scan_link(base: str, code: str) -> str:
    """Link im QR-Code eines Lagerorts: öffnet direkt den Entnahme-Modus."""
    from . import qr
    from .storage import LOC_PREFIX
    return qr.link(base, f"{LOC_PREFIX}{code}") + "&s=1"


def loc_label_png(loc: dict[str, Any], url: str, size: str = "l", dpi: int = 300) -> bytes:
    """Etikett für einen Lagerort: QR-Code, Name, Kennung (groß zusätzlich die Notiz). ``size`` "t": 40 × 30 mm."""
    if size == "t":
        from .storage import LOC_PREFIX as _P
        from .tag import tag_png
        return tag_png("loc", loc.get("name") or "", f"{_P}{loc['code']}", loc.get("note"), url, dpi)
    from .export import label_png
    from .storage import LOC_PREFIX
    small = size == "s"
    return label_png({"id": loc["id"], "task_name": loc.get("name") or "", "code": None}, url,
                     code=f"{LOC_PREFIX}{loc['code']}", sub=None if small else loc.get("note"), height=180 if small else 300)


def item_scan_link(base: str, code: str) -> str:
    """Link im QR-Code eines Zubehör-Artikels: öffnet die Seite mit der Entnehmen-Karte."""
    from . import qr
    from .storage import ACC_PREFIX
    return qr.link(base, f"{ACC_PREFIX}{code}") + "&s=1"


def item_label_png(a: dict[str, Any], url: str, size: str = "l", dpi: int = 300) -> bytes:
    """Etikett für Zubehör: QR-Code, Name, Kennung A-XXXX (groß zusätzlich die Notiz). ``size`` "t": 40 × 30 mm."""
    if size == "t":
        from .storage import ACC_PREFIX as _P
        from .tag import tag_png
        return tag_png("acc", a.get("name") or "", f"{_P}{a['code']}", a.get("note"), url, dpi)
    from .export import label_png
    from .storage import ACC_PREFIX
    small = size == "s"
    return label_png({"id": a["id"], "task_name": a.get("name") or "", "code": None}, url,
                     code=f"{ACC_PREFIX}{a['code']}", sub=None if small else a.get("note"), height=180 if small else 300)


def item_labels_pdf(items: list[dict[str, Any]], base: str) -> bytes:
    return labels_pdf(items, base, item=True)


def labels_pdf(locs: list[dict[str, Any]], base: str, item: bool = False) -> bytes:
    """Alle Lagerort- bzw. Zubehör-Etiketten auf A4 (zwei Spalten, mit Schnittlinien)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(t("Lagerort-Etiketten"))
    W, H = A4
    margin, gap, cols, cell_h = 12 * mm, 6 * mm, 2, 34 * mm
    cell_w = (W - 2 * margin - gap) / cols
    x_i, y = 0, H - margin
    for loc in locs:
        png = item_label_png(loc, item_scan_link(base, loc["code"])) if item else loc_label_png(loc, scan_link(base, loc["code"]))
        img = ImageReader(io.BytesIO(png))
        iw, ih = img.getSize()
        scale = min((cell_w - 6 * mm) / iw, (cell_h - 6 * mm) / ih)
        if y - cell_h < margin:
            c.showPage()
            y, x_i = H - margin, 0
        x = margin + x_i * (cell_w + gap)
        c.setStrokeColorRGB(0.75, 0.75, 0.75)
        c.setDash(2, 2)
        c.rect(x, y - cell_h, cell_w, cell_h)
        c.drawImage(img, x + 3 * mm, y - cell_h + (cell_h - ih * scale) / 2, iw * scale, ih * scale)
        x_i += 1
        if x_i == cols:
            x_i, y = 0, y - cell_h - gap
    if not locs:
        c.drawString(margin, H - margin - 20, t("Noch kein Zubehör.") if item else t("Noch keine Lagerorte."))
    c.save()
    return buf.getvalue()
