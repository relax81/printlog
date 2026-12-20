"""Versand als Paket: eine Übergabe per Post, mit Sendungsnummer und Zustellstatus.

Ein Paket (Tabelle ``shipments``) gehört zu einem Kunden und kann mehrere Posten enthalten (Drucke, Projekte,
abgerechnete Aufträge, Anteile). Jeder Posten im Paket ist eine ganz normale Übergabe (``handovers``) mit
``shipment_id``: Stückzahl, „übergeben“-Filter, Statistik und Kundenverlauf funktionieren also unverändert, die
Pillen zeigen nur „versendet“ bzw. „zugestellt“ statt „übergeben“.

Für eine spätere Sendungsverfolgung sind Status (``status``), letzte Meldung (``track_detail``/``track_ts``) und
eine kleine Schnittstelle vorbereitet: ``GET api/shipments`` (JSON) und ``POST api/shipments/{id}/status``. So kann
z. B. Home Assistant mit einer Paket-Integration den Zustellstatus nachtragen, ohne dass printlog selbst Dienste abfragt.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import quote

from .db import Store, code_label
from .i18n import N_, t, tn
from .ui import e, fmt_date, fmt_input, fmt_num, layout, parse_num

# Versender: Schlüssel → (Name, Link zur Sendungsverfolgung mit {n} für die Nummer, leer = kein Link)
CARRIERS: dict[str, tuple[str, str]] = {
    "dhl": ("DHL", "https://www.dhl.de/de/privatkunden/dhl-sendungsverfolgung.html?piececode={n}"),
    "post": (N_("Deutsche Post"), "https://www.dhl.de/de/privatkunden/dhl-sendungsverfolgung.html?piececode={n}"),
    "hermes": ("Hermes", "https://www.myhermes.de/empfangen/sendungsverfolgung/sendungsinformation#{n}"),
    "dpd": ("DPD", "https://tracking.dpd.de/status/de_DE/parcel/{n}"),
    "gls": ("GLS", "https://gls-group.com/DE/de/paketverfolgung?match={n}"),
    "ups": ("UPS", "https://www.ups.com/track?tracknum={n}"),
    "other": (N_("Anderer"), ""),
}

# Zustellstatus: Schlüssel → (Text, Ton der Pille). sent = gerade verschickt; transit/out kommen meist aus der Verfolgung.
STATES: dict[str, tuple[str, str]] = {
    "sent": (N_("versendet"), "run"),
    "transit": (N_("unterwegs"), "run"),
    "out": (N_("in Zustellung"), "run"),
    "delivered": (N_("zugestellt"), "ok"),
    "problem": (N_("Problem"), "bad"),
}
OPEN_STATES = ("sent", "transit", "out", "problem")


def carrier_name(key: str | None) -> str:
    c = CARRIERS.get(key or "")
    if not c:
        return key or ""
    return t(c[0]) if key in ("post", "other") else c[0]


def tracking_url(carrier: str | None, tracking: str | None) -> str:
    tpl = CARRIERS.get(carrier or "", ("", ""))[1]
    return tpl.replace("{n}", quote(tracking.strip())) if tpl and tracking and tracking.strip() else ""


def detect_carrier(nr: str) -> str | None:
    """Versender aus der Sendungsnummer raten (nur eindeutige Muster; im Formular nur ein Vorschlag)."""
    n = re.sub(r"\s", "", nr or "").upper()
    if re.fullmatch(r"1Z[0-9A-Z]{16}", n):
        return "ups"
    if re.fullmatch(r"[A-Z]{2}\d{9}DE", n):
        return "post"
    if re.fullmatch(r"(JJD|JVGL)[0-9A-Z]{8,}", n) or re.fullmatch(r"00340\d{15}|\d{12}|\d{20}", n):
        return "dhl"
    if re.fullmatch(r"H\d{19}", n):
        return "hermes"
    return None


def state_label(status: str | None) -> tuple[str, str]:
    lab, tone = STATES.get(status or "sent", STATES["sent"])
    return t(lab), tone


def parse(j: dict[str, Any]) -> dict[str, Any] | None:
    """Paket der letzten Übergabe eines Drucks aus der Listenspalte ``ship`` (Store.SHIP_SQL)."""
    raw = j.get("ship")
    if not raw:
        return None
    parts = (str(raw).split("|") + [""] * 5)[:5]
    try:
        sid = int(parts[0])
    except ValueError:
        return None
    try:
        dts = float(parts[4]) if parts[4] else None
    except ValueError:
        dts = None
    return {"id": sid, "status": parts[1] or "sent", "carrier": parts[2], "tracking": parts[3], "delivered_ts": dts}


# ---- Daten ---------------------------------------------------------------

def get(store: Store, sid: int) -> dict[str, Any] | None:
    r = store._conn.execute("SELECT s.*, c.name AS customer_name FROM shipments s LEFT JOIN customers c ON c.id = s.customer_id "
                            "WHERE s.id = ?", (sid,)).fetchone()
    return dict(r) if r else None


def items(store: Store, sid: int) -> list[dict[str, Any]]:
    """Inhalt eines Pakets: je Übergabe der Posten (Druck/Projekt/Anteil) mit Stückzahl."""
    rows = store._conn.execute(
        "SELECT h.id AS hid, h.qty, h.job_id, j.task_name, j.code, j.image, j.kind, j.share_of, COALESCE(j.quantity, 1) AS quantity "
        "FROM handovers h JOIN jobs j ON j.id = h.job_id WHERE h.shipment_id = ? ORDER BY h.id", (sid,)).fetchall()
    out = [dict(r) for r in rows]
    for i in out:
        u = unit_grams(store, i["job_id"])
        i["grams"] = None if u is None else u * i["qty"]
    return out


def total_grams(its: list[dict[str, Any]]) -> tuple[float, bool]:
    """Summe Druckgewicht und ob bei einem Posten das Gewicht fehlt."""
    return sum(i["grams"] or 0 for i in its), any(i["grams"] is None for i in its)


def unit_grams(store: Store, job_id: int) -> float | None:
    """Druckgewicht pro Stück (Filament laut Drucker, sonst Slicer) – Anhaltswert fürs Paket, ohne Verpackung.
    Projekte summieren ihre Drucke (Store.get), Anteile tragen ihr eigenes Gewicht."""
    j = store.get(job_id) or {}
    g = j.get("filament_g") if j.get("filament_g") is not None else j.get("weight_g")
    if not g:
        return None
    return float(g) / max(1, int(j.get("quantity") or 1))


def fmt_weight(g: float) -> str:
    return fmt_num(g / 1000, 2, "kg") if g >= 1000 else fmt_num(g, 0, "g")


def _wsmall(g: float | None) -> str:
    return f'<small class="wg">≈ {fmt_weight(g)}</small>' if g else ""


def listing(store: Store, show: str | None = None, customer_id: int | None = None, limit: int = 300) -> list[dict[str, Any]]:
    """Pakete, neueste zuerst. show: offen (nicht zugestellt), zugestellt, sonst alle."""
    prune(store)
    where, args = [], []
    if show == "offen":
        where.append(f"COALESCE(s.status, 'sent') IN ({', '.join('?' for _ in OPEN_STATES)})")
        args += list(OPEN_STATES)
    elif show == "zugestellt":
        where.append("s.status = 'delivered'")
    if customer_id:
        where.append("s.customer_id = ?")
        args.append(customer_id)
    sql = ("SELECT s.*, c.name AS customer_name, (SELECT COUNT(*) FROM handovers h WHERE h.shipment_id = s.id) AS n_items, "
           "(SELECT COALESCE(SUM(h.qty), 0) FROM handovers h WHERE h.shipment_id = s.id) AS n_pieces "
           "FROM shipments s LEFT JOIN customers c ON c.id = s.customer_id "
           + (("WHERE " + " AND ".join(where)) if where else "") + " ORDER BY s.ts DESC, s.id DESC LIMIT ?")
    return [dict(r) for r in store._conn.execute(sql, [*args, limit]).fetchall()]


def counts(store: Store) -> dict[str, int]:
    r = store._conn.execute(
        f"SELECT COUNT(*) AS n, SUM(COALESCE(status, 'sent') IN ({', '.join('?' for _ in OPEN_STATES)})) AS open "
        "FROM shipments s WHERE EXISTS (SELECT 1 FROM handovers h WHERE h.shipment_id = s.id)", OPEN_STATES).fetchone()
    return {"all": int(r["n"] or 0), "open": int(r["open"] or 0)}


def open_packages(store: Store, customer_id: int) -> list[dict[str, Any]]:
    """Noch nicht zugestellte Pakete eines Kunden (zum Dazulegen)."""
    return [s for s in listing(store, "offen", customer_id, 10) if s["n_items"]]


def candidates(store: Store, customer_id: int) -> list[dict[str, Any]]:
    """Posten des Kunden mit Stück, die noch nicht übergeben/versendet sind (wie „📦 nicht übergeben“ in Offen)."""
    from .pages import _open_state
    jobs = store.list_jobs(pending="1", customer=str(customer_id))
    out = [j for j in jobs if _open_state(j)[1]]
    out.sort(key=lambda j: (j.get("end_ts") or j.get("start_ts") or 0, j["id"]))
    return out


def open_orders(store: Store, customer_id: int) -> list[dict[str, Any]]:
    """Aufträge des Kunden, die noch nicht abgerechnet sind. Ihre Drucke haben noch keine Übergabe-Pille (Geld und
    Übergabe laufen erst nach „Zur Abrechnung“); beim Versenden werden fertige Aufträge automatisch abgerechnet."""
    from . import orders as _orders
    c = store.customer(customer_id)
    if not c or c.get("no_billing"):
        return []
    return [o for o in _orders.open_orders(store) if o.get("customer_id") == customer_id]


def bill_orders(store: Store, customer_id: int, order_ids: list[int]) -> tuple[list[tuple[int, int]], list[str]]:
    """Fertige Aufträge abrechnen (wie „Zur Abrechnung“, Überschuss in den Vorrat) und ihre Posten fürs Paket liefern."""
    from . import orders as _orders
    allowed = {o["id"]: o for o in open_orders(store, customer_id) if o["state"] == "done"}
    picks: list[tuple[int, int]] = []
    errors: list[str] = []
    for oid in order_ids:
        o = allowed.get(oid)
        if not o:
            continue
        target, err = _orders.bill(store, oid, stock=True)
        if err or not target:
            errors.append(f'{o.get("title") or t("Auftrag")}: {err or t("Abrechnen hat nicht geklappt.")}')
            continue
        for j in candidates(store, customer_id):
            if j["id"] == target or (j.get("kind") == "share" and j.get("share_of") == target):
                picks.append((j["id"], 10 ** 6))
    return picks, errors


def prune(store: Store) -> None:
    """Pakete ohne Inhalt (alle Übergaben gelöscht, z. B. „Zurücksetzen“ an einem Druck) verschwinden."""
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM shipments WHERE NOT EXISTS (SELECT 1 FROM handovers h WHERE h.shipment_id = shipments.id) "
                            "AND created_at < ?", (time.time() - 5,))


def _addr(v: str | None) -> str | None:
    return "\n".join(x.strip() for x in (v or "").replace("\r\n", "\n").split("\n") if x.strip())[:400] or None


def create(store: Store, customer_id: int, carrier: str | None, tracking: str | None, cost: float | None,
           ts: float | None, note: str | None, address: str | None = None, remember: bool = False) -> int:
    """Neues Paket. ``address``: Lieferadresse; ``remember``: auch als Adresse des Kunden speichern."""
    carrier = carrier if carrier in CARRIERS else (detect_carrier(tracking or "") or None)
    address = _addr(address)
    with store._lock, store._conn:
        cur = store._conn.execute(
            "INSERT INTO shipments (customer_id, carrier, tracking, cost, ts, status, note, address, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'sent', ?, ?, ?)",
            (customer_id, carrier, (tracking or "").strip() or None, cost, ts or time.time(), note, address, time.time()))
        if remember and address:
            store._conn.execute("UPDATE customers SET address = ? WHERE id = ?", (address, customer_id))
    if carrier:
        store.set_setting("ship_carrier", carrier)  # nächstes Mal vorausgewählt
    return int(cur.lastrowid or 0)


def add_items(store: Store, sid: int, picks: list[tuple[int, int]]) -> list[int]:
    """Posten (Druck-ID, Stück) ins Paket legen: je eine Übergabe zum Versandzeitpunkt. Begrenzt auf die offenen Stück."""
    s = get(store, sid)
    if not s:
        return []
    allowed = {j["id"]: j for j in candidates(store, s["customer_id"])} if s.get("customer_id") else {}
    ids = []
    for jid, qty in picks:
        j = allowed.get(jid)
        if not j:
            continue
        rest = max(0, (j.get("quantity") or 1) - (j.get("delivered") or 0))
        q = min(max(1, qty), rest)
        if q > 0:
            ids.append(store.add_handover(jid, q, s["ts"], None, sid))
    return ids


def update(store: Store, sid: int, carrier: str | None, tracking: str | None, cost: float | None,
           ts: float | None, note: str | None, address: str | None = None) -> None:
    with store._lock, store._conn:
        store._conn.execute("UPDATE shipments SET carrier = ?, tracking = ?, cost = ?, note = ?, address = ? WHERE id = ?",
                            (carrier if carrier in CARRIERS else None, (tracking or "").strip() or None, cost, note, _addr(address), sid))
        if ts:
            store._conn.execute("UPDATE shipments SET ts = ? WHERE id = ?", (ts, sid))
            store._conn.execute("UPDATE handovers SET ts = ? WHERE shipment_id = ?", (ts, sid))


def set_status(store: Store, sid: int, status: str, detail: str | None = None, ts: float | None = None) -> bool:
    """Zustellstatus setzen (von Hand oder von außen, z. B. HA). ``delivered`` merkt den Zeitpunkt."""
    if status not in STATES or not get(store, sid):
        return False
    now = ts or time.time()
    with store._lock, store._conn:
        store._conn.execute("UPDATE shipments SET status = ?, delivered_ts = ? WHERE id = ?",
                            (status, now if status == "delivered" else None, sid))
        if detail is not None:
            store._conn.execute("UPDATE shipments SET track_detail = ?, track_ts = ? WHERE id = ?", (detail.strip()[:300] or None, now, sid))
    return True


def remove_item(store: Store, hid: int) -> int | None:
    """Einen Posten aus dem Paket nehmen (seine Übergabe löschen); gibt die Paket-ID zurück."""
    r = store._conn.execute("SELECT shipment_id FROM handovers WHERE id = ? AND shipment_id IS NOT NULL", (hid,)).fetchone()
    if not r:
        return None
    store.delete_handover(hid)
    return int(r["shipment_id"])


def dissolve(store: Store, sid: int) -> None:
    """Paket auflösen: Inhalt gilt wieder als nicht übergeben."""
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM handovers WHERE shipment_id = ?", (sid,))
        store._conn.execute("DELETE FROM shipments WHERE id = ?", (sid,))


def as_json(s: dict[str, Any]) -> dict[str, Any]:
    return {"id": s["id"], "customer": s.get("customer_name"), "carrier": s.get("carrier"), "tracking": s.get("tracking"),
            "tracking_url": tracking_url(s.get("carrier"), s.get("tracking")) or None, "status": s.get("status") or "sent",
            "shipped": s.get("ts"), "delivered": s.get("delivered_ts"), "detail": s.get("track_detail"),
            "items": s.get("n_items"), "pieces": s.get("n_pieces"), "address": s.get("address")}


# ---- Anzeige -------------------------------------------------------------

def _pcs(n: int) -> str:
    return tn(n, "{n} Stück", "{n} Stück")


def track_html(s: dict[str, Any], short: bool = False) -> str:
    """Versender + Sendungsnummer (Link zur Verfolgung, wenn bekannt)."""
    name = carrier_name(s.get("carrier"))
    nr = (s.get("tracking") or "").strip()
    if not nr:
        return e(name) if name else f'<span class="muted">{t("ohne Sendungsnummer")}</span>'
    url = tracking_url(s.get("carrier"), nr)
    shown = nr if not short or len(nr) <= 14 else "…" + nr[-10:]
    num = (f'<a href="{e(url)}" target="_blank" rel="noopener" title="{e(t("Sendung verfolgen"))}">{e(shown)} ↗</a>' if url
           else f'<span>{e(shown)}</span>')
    return f'{e(name)} <span class="trk">{num}</span>' if name else f'<span class="trk">{num}</span>'


def pill(s: dict[str, Any]) -> str:
    lab, tone = state_label(s.get("status"))
    when = s.get("delivered_ts") if s.get("status") == "delivered" else s.get("ts")
    return f'<span class="bdg st-{tone}">📮 {e(lab)} {fmt_date(when, "dm") if when else ""}</span>'


def badge_info(j: dict[str, Any]) -> tuple[str, str, str] | None:
    """Für die Übergabe-Pille eines Drucks: (Text, Ton, Titel-Zusatz), wenn die letzte Übergabe ein Paket war."""
    p = parse(j)
    if not p:
        return None
    lab, tone = state_label(p["status"])
    when = p["delivered_ts"] if p["status"] == "delivered" and p["delivered_ts"] else j.get("handed_ts")
    label = f'{lab} {fmt_date(when, "dm")}' if when else lab
    extra = " · ".join(x for x in (carrier_name(p["carrier"]), p["tracking"]) if x)
    return label, tone, extra


CSS = """
.shp{max-width:960px}
.shp h1{margin:0 0 6px}.shp .sub{color:var(--muted);margin:0 0 14px}
.shview{display:inline-flex;border:1px solid var(--line);border-radius:10px;overflow:hidden;margin-right:8px}
.shview button{background:none;border:0;color:var(--muted);padding:0 12px;height:var(--ctl-sm,32px);font:inherit;font-size:13px;font-weight:600;cursor:pointer}
.shview button.on{background:var(--accent);color:#0b1a17}
.shgal{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px;margin:8px 0 14px}
.shgal figure{margin:0;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--card);display:flex;flex-direction:column}
.shgal .im{position:relative;flex:none;width:100%;aspect-ratio:1/1;background:var(--bg);overflow:hidden}
.shgal img,.shgal .none{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block;cursor:zoom-in}
.shgal img.pl{object-fit:contain;padding:14px;box-sizing:border-box}
.shgal .none{display:flex;align-items:center;justify-content:center;font-size:32px;opacity:.4;cursor:default}
.shgal figcaption{flex:1;padding:8px 10px;display:flex;flex-direction:column;gap:2px;font-size:13.5px}
.shgal figcaption a{color:var(--fg);text-decoration:none}.shgal figcaption small{color:var(--muted);font-size:12px}
.shgh{font-size:13px;margin:-4px 0 14px}
@media(max-width:600px){.shgal{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.shgal figcaption{padding:6px 8px;font-size:12.5px}}
.gzoom{position:fixed;inset:0;background:rgba(0,0,0,.85);display:flex;align-items:center;justify-content:center;z-index:99;cursor:zoom-out}
.gzoom img{max-width:94vw;max-height:94vh;border-radius:10px}
.shl{border:1px solid var(--line);border-radius:12px;overflow:hidden;margin-bottom:14px;background:var(--card)}
.shl label,.shl .r{display:grid;grid-template-columns:22px 44px minmax(0,1fr) auto;gap:4px 12px;align-items:center;padding:8px 12px;border-bottom:1px solid var(--line);cursor:pointer}
.shl .r{grid-template-columns:44px minmax(0,1fr) auto auto;cursor:default}
.shl label:last-child,.shl .r:last-child{border-bottom:0}
.shl input[type=checkbox]{width:18px;height:18px;margin:0;accent-color:var(--accent)}
.shl img,.shl .ph{width:44px;height:44px;border-radius:8px;object-fit:cover;background:var(--bg);display:block}
.shl .nm{min-width:0}.shl .nm b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.shl .nm a{color:inherit;text-decoration:none}
.shl .nm small{color:var(--muted);font-size:12px}
.shl .pid{font-family:ui-monospace,monospace;font-size:11px;color:var(--muted);margin-left:6px;font-weight:600}
.shl .q{display:flex;align-items:center;gap:6px;color:var(--muted);font-size:13px;white-space:nowrap}.shl .q input{width:64px}
.shl label.off .nm,.shl label.off img{opacity:.55}.shl label.na{cursor:default}
.shf{display:grid;grid-template-columns:minmax(140px,180px) minmax(0,1fr) 120px;gap:12px;margin-bottom:12px}
.shf2{display:grid;grid-template-columns:minmax(0,220px) minmax(0,1fr);gap:12px;margin-bottom:14px}
.shp label.lf{display:flex;flex-direction:column;gap:5px;font-size:13px;font-weight:600;color:var(--muted)}
.shp label.lf input,.shp label.lf select{width:100%;box-sizing:border-box}
.shp .into{display:grid;gap:6px;margin:0 0 14px}
.shp .into label{display:flex;gap:8px;align-items:center;font-size:14px;cursor:pointer}.shp .into input{accent-color:var(--accent)}
.shp h3{margin:18px 0 8px;font-size:15px}
.shp .ft{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.shp .ft .sp{flex:1}
.shh{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:0 0 6px}.shh h1{margin:0}
.shbox{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:12px 0 14px}
.shbox>div{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.shbox span{display:block;font-size:12px;color:var(--muted);font-weight:600}.shbox b{font-size:16px;word-break:break-all}
.shbox small{display:block;color:var(--muted);font-size:12px;margin-top:2px}
.shad{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:12px;align-items:end;margin:0 0 14px}
.shad textarea{width:100%;box-sizing:border-box;font:inherit;resize:vertical}
.shad .adx{display:flex;flex-direction:column;gap:6px;align-items:flex-start;font-size:13px}.shad .rem{display:flex;gap:6px;align-items:center;color:var(--muted);cursor:pointer}
.shad .adx small{color:var(--muted)}
.shbox .adr b{white-space:pre-line;font-size:14px;font-weight:600;word-break:normal}.shbox .adr .btn{margin-top:6px}
@media (max-width:640px){.shad{grid-template-columns:1fr}}
.trk{font-family:ui-monospace,monospace;font-size:.95em}.trk a{text-decoration:none}
.shst{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 14px}.shst form{margin:0}
.shst button{min-height:var(--ctl-sm);padding:0 12px;border-radius:999px;border:1px solid var(--line);background:var(--card);font:inherit;font-size:13px;font-weight:600;cursor:pointer}
.shst button.on{background:var(--accent);border-color:var(--accent);color:var(--bg)}
.shtab{width:100%;border-collapse:collapse}.shtab td,.shtab th{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left;font-size:14px;vertical-align:middle}
.shtab th{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}.shtab td small{display:block;color:var(--muted);font-size:12px}
.shtab tr.clk{cursor:pointer}.shtab tr.clk:hover td{background:color-mix(in srgb,var(--accent) 6%,transparent)}
.shp .seg{display:inline-flex;border:1px solid var(--line);border-radius:99px;overflow:hidden}
.shp .seg a{padding:5px 12px;font-weight:600;font-size:14px;text-decoration:none;color:var(--muted)}.shp .seg a.on{background:var(--accent);color:var(--bg)}
.shp details{margin-top:16px}.shp details summary{cursor:pointer;font-weight:600}
.shp .del{background:none;border:0;color:var(--muted);cursor:pointer;font-size:16px;padding:4px 8px}
@media (max-width:640px){.shf{grid-template-columns:1fr 1fr}.shf .tr{grid-column:1/-1;order:-1}.shf2{grid-template-columns:1fr}
 .shtab thead{display:none}.shtab tr{display:grid;grid-template-columns:1fr auto;border-bottom:1px solid var(--line);padding:6px 0}.shtab td{border:0;padding:2px 8px}}
"""

FORM_JS = r"""
(()=>{const f=document.getElementById('shipform');if(!f)return;
const tr=f.querySelector('[name=tracking]'),ca=f.querySelector('[name=carrier]');let touched=false;
ca&&ca.addEventListener('change',()=>{touched=true});
function guess(v){v=v.replace(/\s/g,'').toUpperCase();
 if(/^1Z[0-9A-Z]{16}$/.test(v))return'ups';if(/^[A-Z]{2}\d{9}DE$/.test(v))return'post';
 if(/^(JJD|JVGL)[0-9A-Z]{8,}$/.test(v)||/^(00340\d{15}|\d{12}|\d{20})$/.test(v))return'dhl';if(/^H\d{19}$/.test(v))return'hermes';return null}
tr&&tr.addEventListener('input',()=>{if(touched)return;const g=guess(tr.value);if(g)ca.value=g});
const rows=[...f.querySelectorAll('.shl label')];
function upd(){let n=0,g=0;rows.forEach(l=>{const c=l.querySelector('input[type=checkbox]');if(c.disabled)return;l.classList.toggle('off',!c.checked);if(c.checked){n++;
 if(l.dataset.g){const q=l.querySelector('.q input');g+=parseFloat(l.dataset.g)*(q?Math.max(1,parseInt(q.value)||1):1)}}});
 const ws=f.querySelector('.wsum');if(ws)ws.textContent=g?_t("Druckgewicht ≈ {g}").replace('{g}',g>=1000?(g/1000).toLocaleString(document.documentElement.lang||undefined,{minimumFractionDigits:2,maximumFractionDigits:2})+' kg':Math.round(g)+' g'):'';
 const go=f.querySelector('.go');if(go){go.disabled=!n;go.textContent=n==1?_t("📮 1 Posten versenden"):_t("📮 {n} Posten versenden").replace('{n}',n)}}
rows.forEach(l=>l.querySelector('input[type=checkbox]').addEventListener('change',upd));
f.querySelectorAll('.shl .q input').forEach(i=>i.addEventListener('input',upd));
f.querySelectorAll('.shl .q input,.shl a.q').forEach(i=>i.addEventListener('click',ev=>ev.stopPropagation()));
const nw=f.querySelector('.newpkg');
function into(){const v=(f.querySelector('input[name=into]:checked')||{}).value||'new';if(nw)nw.hidden=v!=='new'}
f.querySelectorAll('input[name=into]').forEach(r=>r.addEventListener('change',into));into();upd();
const cb=f.querySelector('[data-copyaddr]');cb&&cb.addEventListener('click',()=>{const v=f.querySelector('[name=address]').value;
 navigator.clipboard&&navigator.clipboard.writeText(v);const o=cb.textContent;cb.textContent='✓';setTimeout(()=>cb.textContent=o,1200)})})();
"""


def _thumb(j: dict[str, Any]) -> str:
    return f'<img loading="lazy" src="images/{e(j["image"])}" alt="">' if j.get("image") else '<span class="ph"></span>'


def _link_id(j: dict[str, Any]) -> int:
    return j["share_of"] if j.get("kind") == "share" and j.get("share_of") else j["job_id"] if "job_id" in j else j["id"]


def gallery_tiles(store: Store, its: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Galerie eines Pakets: je Posten seine eigenen Fotos (auch vom Projekt bzw. vom Druck, aus dem ein Anteil stammt),
    ohne Foto das Plattenbild des Druckers. Ein Foto, das an mehreren Posten hängt, kommt nur einmal."""
    from . import gallery as _gal
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i in its:
        ids = _gal._with_projects(store, [i["job_id"], i.get("share_of") or 0])
        files = [p["file"] for p in reversed(_gal.photos(store, ids))]  # älteste zuerst, wie aufgenommen
        own = bool(files)
        if not files and i.get("image"):
            files = [i["image"]]
        for f in files:
            if f in seen:
                continue
            seen.add(f)
            out.append({"file": f, "photo": own, "name": i.get("task_name") or t("Druck"), "code": i.get("code"),
                        "qty": i["qty"], "link": _link_id(i)})
        if not files:
            out.append({"file": None, "photo": False, "name": i.get("task_name") or t("Druck"), "code": i.get("code"),
                        "qty": i["qty"], "link": _link_id(i)})
    return out


def _gallery(store: Store, its: list[dict[str, Any]]) -> str:
    tiles = gallery_tiles(store, its)
    if not tiles:
        return ""
    def tile(g: dict[str, Any]) -> str:
        img = (f'<div class="im"><img src="images/{e(g["file"])}" alt="" loading="lazy" class="{"ph" if g["photo"] else "pl"}"></div>'
               if g["file"] else '<div class="im"><span class="none">📷</span></div>')
        code = f' · {e(code_label(g["code"]))}' if g.get("code") else ""
        return (f'<figure>{img}<figcaption><a href="job?id={g["link"]}"><b>{e(g["name"])}</b></a>'
                f'<small>{_pcs(g["qty"])}{code}</small></figcaption></figure>')
    n_ph = sum(1 for g in tiles if g["photo"])
    hint = (t("Ohne eigenes Foto steht das Plattenbild des Druckers da. Fotos fügst du am Druck oder Auftrag hinzu.")
            if n_ph < len(tiles) else "")
    return (f'<div class="shgal" hidden>{"".join(tile(g) for g in tiles)}</div>'
            + (f'<p class="muted shgh" hidden>{e(hint)}</p>' if hint else ""))


def _carrier_select(cur: str | None) -> str:
    opts = "".join(f'<option value="{k}"{" selected" if k == cur else ""}>{e(carrier_name(k))}</option>' for k in CARRIERS)
    return f'<select name="carrier">{opts}</select>'


def _addr_field(c: dict[str, Any]) -> str:
    """Lieferadresse im Formular: vorbelegt mit der Adresse des Kunden, Kopieren fürs Etikett, Änderung beim Kunden merken."""
    cur = c.get("address") or ""
    rem = (f'<label class="rem"><input type="checkbox" name="remember" value="1" checked> '
           f'{t("Als Adresse von {name} speichern", name=e(c["name"])) if not cur else t("Änderung auch beim Kunden speichern")}</label>')
    contact = " · ".join(e(x) for x in (c.get("phone"), c.get("email")) if x)
    return (f'<div class="shad"><label class="lf">{t("Lieferadresse")}<textarea name="address" rows="3" '
            f'placeholder="{e(t("Name, Straße, PLZ Ort"))}">{e(cur)}</textarea></label>'
            f'<div class="adx"><button type="button" class="btn sm" data-copyaddr>⧉ {t("Kopieren")}</button>{rem}'
            f'{f"<small>{contact}</small>" if contact else ""}</div></div>')


def page_new(store: Store, customer_id: int | None = None, job_id: int | None = None, into: int | None = None,
             error: str | None = None) -> str | None:
    """Formular „Versenden“: Posten des Kunden ankreuzen, Versender + Sendungsnummer, neues Paket oder dazulegen."""
    pre: set[int] = set()
    if job_id:
        j = store.get(job_id)
        if not j or not j.get("customer_id"):
            return None
        customer_id = j["customer_id"]
        pre.add(job_id)
    if into:
        s0 = get(store, into)
        if not s0:
            return None
        customer_id = s0["customer_id"]
    c = store.customer(customer_id) if customer_id else None
    if not c:
        return None
    cands = candidates(store, c["id"])
    if not pre:
        pre = {j["id"] for j in cands}  # vom Kunden aus: alles, was noch rausgeht, ist angehakt
    pkgs = open_packages(store, c["id"])

    def row(j: dict[str, Any]) -> str:
        rest = max(0, (j.get("quantity") or 1) - (j.get("delivered") or 0))
        sub = [fmt_date(j.get("end_ts") or j.get("start_ts"), "dm")] if j.get("start_ts") else []
        if j.get("kind") == "project":
            sub.append(t("Projekt"))
        if j.get("kind") == "share":
            sub.append(t("✂ Anteil"))
        if j.get("gift"):
            sub.append(t("🎁 verschenkt"))
        if (j.get("delivered") or 0):
            sub.append(t("{d} von {n} schon übergeben", d=j["delivered"], n=j.get("quantity") or 1))
        q = (f'<span class="q"><input type="number" name="qty_{j["id"]}" min="1" max="{rest}" value="{rest}" inputmode="numeric"> / {rest}</span>'
             if rest > 1 else f'<span class="q">{_pcs(1)}</span>')
        code = f'<span class="pid">{e(code_label(j["code"]))}</span>' if j.get("code") else ""
        ug = unit_grams(store, j["id"])
        dg = f' data-g="{ug:.1f}"' if ug else ""
        return (f'<label{dg}><input type="checkbox" name="pick" value="{j["id"]}"{" checked" if j["id"] in pre else ""}>{_thumb(j)}'
                f'<span class="nm"><b>{e(j.get("task_name") or t("Druck"))}{code}</b><small>{e(" · ".join(sub))}</small></span>{q}</label>')

    rows = "".join(row(j) for j in cands)
    from_customer = not job_id and not into
    for o in open_orders(store, c["id"]):
        ok = o["state"] == "done"
        n_items = sum(i["qty"] for i in o["items"])
        n_done = sum(min(i["done"], i["qty"]) for i in o["items"])
        jobs = [j for i in o["items"] for j in i["jobs"]]
        img = next((j.get("image") for j in jobs if j.get("image")), None)
        thumb = f'<img loading="lazy" src="images/{e(img)}" alt="">' if img else '<span class="ph"></span>'
        sub = (t("Auftrag · fertig gedruckt, wird beim Versenden abgerechnet") if ok
               else t("Auftrag · erst {d} von {n} Stück gedruckt", d=n_done, n=n_items))
        code = f'<span class="pid">{e(code_label(o["code"]))}</span>' if o.get("code") else ""
        right = (f'<span class="q">{_pcs(n_items)}</span>' if ok
                 else f'<a class="q" href="order?id={o["id"]}">{t("Zum Auftrag →")}</a>')
        rows += (f'<label class="{"" if ok else "off na"}"><input type="checkbox" name="order" value="{o["id"]}"'
                 f'{" checked" if ok and from_customer else ""}{"" if ok else " disabled"}>{thumb}'
                 f'<span class="nm"><b>📋 {e(o.get("title") or t("Auftrag"))}{code}</b><small>{e(sub)}</small></span>{right}</label>')
    if not rows:
        rows = f'<div class="r"><span></span><span class="muted">{t("Bei {name} ist nichts mehr zu übergeben.", name=c["name"])}</span></div>'
    now = datetime.now().strftime("%Y-%m-%dT%H:%M")
    carrier = store.settings().get("ship_carrier") or "dhl"
    choice = ""
    if pkgs:
        opts = "".join(
            f'<label><input type="radio" name="into" value="{s["id"]}"{" checked" if s["id"] == into else ""}> '
            f'{t("In Paket vom {d} legen", d=fmt_date(s["ts"], "dm"))} · {track_html(s, True)} · {_pcs(s["n_pieces"])}</label>' for s in pkgs)
        choice = (f'<div class="into"><label><input type="radio" name="into" value="new"{"" if into else " checked"}> {t("Neues Paket")}</label>'
                  f'{opts}</div>')
    newpkg = (f'<div class="newpkg"><div class="shf">'
              f'<label class="lf">{t("Versender")}{_carrier_select(carrier)}</label>'
              f'<label class="lf tr">{t("Sendungsnummer")}<input name="tracking" autocomplete="off" autocapitalize="characters" '
              f'placeholder="{e(t("optional, auch später"))}"></label>'
              f'<label class="lf">{t("Porto €")}<input name="cost" inputmode="decimal" placeholder="{e(t("optional"))}"></label></div>'
              f'<div class="shf2"><label class="lf">{t("Versendet am")}<input name="when" type="datetime-local" value="{now}"></label>'
              f'<label class="lf">{t("Notiz")}<input name="note" placeholder="{e(t("z. B. Päckchen, mit Ersatzteilen"))}"></label></div>'
              f'{_addr_field(c)}</div>')
    err = f'<div class="banner bad">{e(error)}</div>' if error else ""
    back = f"job?id={job_id}#ab" if job_id else f"customer?id={c['id']}"
    body = (f'<style>{CSS}</style><div class="shp">{err}<a class="back" href="{e(back)}">← {t("zurück")}</a>'
            f'<h1>📮 {t("Versenden an {name}", name=e(c["name"]))}</h1>'
            f'<p class="sub">{t("Alles, was in ein Paket kommt, ankreuzen. Jeder Posten gilt danach als übergeben (versendet).")}</p>'
            f'<form id="shipform" method="post" action="api/shipments" autocomplete="off"><input type="hidden" name="customer" value="{c["id"]}">'
            f'<input type="hidden" name="back" value="{e(back)}">'
            f'<div class="shl">{rows}</div>{choice}{newpkg}'
            f'<div class="ft"><span class="muted wsum" title="{e(t("nur die Drucke, ohne Verpackung"))}"></span><span class="sp"></span><a class="btn" href="{e(back)}">{t("Abbrechen")}</a>'
            f'<button class="btn primary go">{t("📮 Versenden")}</button></div></form></div>')
    return layout(t("Versenden"), "customers", body, FORM_JS)


def page_one(store: Store, sid: int, saved: str | None = None) -> str | None:
    s = get(store, sid)
    if not s:
        return None
    its = items(store, sid)
    lab, tone = state_label(s.get("status"))
    url = tracking_url(s.get("carrier"), s.get("tracking"))
    nr = (s.get("tracking") or "").strip()
    copy = (f' <button type="button" class="btn sm" data-copy="{e(nr)}" title="{e(t("Sendungsnummer kopieren"))}">⧉</button>' if nr else "")
    follow = f' <a class="btn sm" href="{e(url)}" target="_blank" rel="noopener">{t("Verfolgen ↗")}</a>' if url else ""
    dsm = f'<small>{fmt_date(s["delivered_ts"], "ts")}</small>' if s.get("delivered_ts") else ""
    tsm = f'<small>{e(s["track_detail"])}</small>' if s.get("track_detail") else ""
    boxes = (f'<div><span>{t("Versender")}</span><b>{e(carrier_name(s.get("carrier")) or "–")}</b></div>'
             f'<div><span>{t("Sendungsnummer")}</span><b class="trk">{e(nr) or "–"}</b>{copy}{follow}</div>'
             f'<div><span>{t("Versendet am")}</span><b>{fmt_date(s["ts"], "date_s")}</b><small>{datetime.fromtimestamp(s["ts"]).strftime("%H:%M")}</small></div>'
             f'<div><span>{t("Status")}</span><b class="bdg st-{tone}">{e(lab)}</b>'
             f'{dsm}{tsm}</div>'
             + (f'<div><span>{t("Porto")}</span><b class="calc">{fmt_num(s["cost"], 2, "€")}</b></div>' if s.get("cost") is not None else ""))
    tot, gap = total_grams(its)
    if tot:
        hint = t("nur die Drucke, ohne Verpackung") + (" · " + t("bei einem Posten fehlt das Gewicht") if gap else "")
        boxes += f'<div><span>{t("Druckgewicht")}</span><b class="calc">≈ {fmt_weight(tot)}</b><small>{e(hint)}</small></div>'
    st = "".join(
        f'<form method="post" action="api/shipments/{sid}/status?redirect=1"><input type="hidden" name="status" value="{k}">'
        f'<button class="{"on" if (s.get("status") or "sent") == k else ""}">{e(t(v[0]))}</button></form>' for k, v in STATES.items())
    def pid(i: dict[str, Any]) -> str:
        return f'<span class="pid">{e(code_label(i["code"]))}</span>' if i.get("code") else ""

    rows = "".join(
        f'<div class="r">{_thumb(i)}<span class="nm"><a href="job?id={_link_id(i)}"><b>{e(i.get("task_name") or t("Druck"))}'
        f'{pid(i)}</b></a>'
        f'<small>{t("{q} von {n}", q=i["qty"], n=i["quantity"]) if i["quantity"] > 1 else ""}</small></span>'
        f'<span class="q">{_pcs(i["qty"])}{_wsmall(i["grams"])}</span>'
        f'<form method="post" action="api/shipments/item/{i["hid"]}/delete" style="margin:0" '
        f'onsubmit="return confirm({e(json.dumps(t("Aus dem Paket nehmen? Der Posten gilt dann wieder als nicht übergeben.")))})">'
        f'<button class="del" title="{e(t("Aus dem Paket nehmen"))}">✕</button></form></div>' for i in its) \
        or f'<div class="r"><span></span><span class="muted">{t("Das Paket ist leer.")}</span></div>'
    edit = (f'<details><summary>{t("✎ Paket bearbeiten")}</summary><form method="post" action="api/shipments/{sid}/edit" style="margin-top:10px">'
            f'<div class="shf"><label class="lf">{t("Versender")}{_carrier_select(s.get("carrier"))}</label>'
            f'<label class="lf tr">{t("Sendungsnummer")}<input name="tracking" value="{e(nr)}" autocomplete="off"></label>'
            f'<label class="lf">{t("Porto €")}<input name="cost" inputmode="decimal" value="{fmt_input(s.get("cost"))}"></label></div>'
            f'<div class="shf2"><label class="lf">{t("Versendet am")}<input name="when" type="datetime-local" '
            f'value="{datetime.fromtimestamp(s["ts"]).strftime("%Y-%m-%dT%H:%M")}"></label>'
            f'<label class="lf">{t("Notiz")}<input name="note" value="{e(s.get("note") or "")}"></label></div>'
            f'<div class="shad"><label class="lf">{t("Lieferadresse")}<textarea name="address" rows="3">{e(s.get("address") or "")}</textarea></label></div>'
            f'<div class="ft"><span class="sp"></span><button class="btn primary">{t("Speichern")}</button></div></form>'
            f'<form method="post" action="api/shipments/{sid}/delete" style="margin-top:14px" '
            f'onsubmit="return confirm({e(json.dumps(t("Paket auflösen? Alles darin gilt wieder als nicht übergeben.")))})">'
            f'<button class="btn danger">{t("Paket auflösen")}</button></form></details>')
    more = (f'<a class="btn sm" href="ship?into={sid}">＋ {t("Dazulegen")}</a>' if s.get("customer_id") and candidates(store, s["customer_id"]) else "")
    banner = f'<div class="banner">{t("Gespeichert.")}</div>' if saved else ""
    gal = _gallery(store, its) if its else ""
    view = (f'<span class="shview" role="group"><button type="button" data-v="list" class="on">☰ {t("Liste")}</button>'
            f'<button type="button" data-v="gal">▦ {t("Galerie")}</button></span>' if gal else "")
    note = f'<p class="sub">{e(s["note"])}</p>' if s.get("note") else ""
    cu = store.customer(s["customer_id"]) if s.get("customer_id") else None
    contact = " · ".join(e(x) for x in ((cu or {}).get("phone"), (cu or {}).get("email")) if x)
    if s.get("address"):
        boxes += (f'<div class="adr"><span>{t("Lieferadresse")}</span><b>{e(s["address"])}</b>'
                  f'<button type="button" class="btn sm" data-copy="{e(s["address"])}" title="{e(t("Adresse kopieren"))}">⧉</button>'
                  f'{f"<small>{contact}</small>" if contact else ""}</div>')
    cust = (f'<a href="customer?id={s["customer_id"]}">{e(s.get("customer_name") or "?")}</a>' if s.get("customer_id") else "–")
    body = (f'<style>{CSS}</style><div class="shp">{banner}<a class="back" href="shipments">← {t("alle Pakete")}</a>'
            f'<div class="shh"><h1>📮 {t("Paket an {name}", name=cust)}</h1></div>{note}'
            f'<div class="shbox">{boxes}</div><div class="shst">{st}</div>'
            f'<div class="shh"><h3 style="margin:0">{t("Inhalt")} · {tn(len(its), "{n} Posten", "{n} Posten")}{f" · ≈ {fmt_weight(tot)}" if tot else ""}</h3><span class="sp" style="flex:1"></span>{view}{more}</div>'
            f'<div class="shl shlist" style="margin-top:8px">{rows}</div>{gal}{edit}</div>')
    js = ("(()=>{const bs=[...document.querySelectorAll('.shview button')];if(!bs.length)return;"
          "function set(v){bs.forEach(b=>b.classList.toggle('on',b.dataset.v===v));"
          "document.querySelector('.shlist').hidden=v==='gal';document.querySelectorAll('.shgal,.shgh').forEach(x=>x.hidden=v!=='gal');"
          "try{localStorage.setItem('plshv',v)}catch(_){}}"
          "bs.forEach(b=>b.addEventListener('click',()=>set(b.dataset.v)));"
          "let v=location.hash==='#galerie'?'gal':null;try{v=v||localStorage.getItem('plshv')}catch(_){}if(v==='gal')set('gal');"
          "document.querySelectorAll('.shgal img').forEach(i=>i.addEventListener('click',()=>{const d=document.createElement('div');d.className='gzoom';"
          "const im=document.createElement('img');im.src=i.src;d.appendChild(im);d.addEventListener('click',()=>d.remove());document.body.appendChild(d)}))})();"
          "document.querySelectorAll('[data-copy]').forEach(b=>b.addEventListener('click',()=>{navigator.clipboard&&navigator.clipboard.writeText(b.dataset.copy);"
          "b.textContent='✓';setTimeout(()=>b.textContent='⧉',1200)}));")
    return layout(t("Paket"), "customers", body, js)


def _note(s: dict[str, Any]) -> str:
    return f'<small>{e(s["note"])}</small>' if s.get("note") else ""


def table(store: Store, ships: list[dict[str, Any]], customer_col: bool = True) -> str:
    rows = "".join(
        f'<tr class="clk" data-href="shipment?id={s["id"]}"><td>{fmt_date(s["ts"], "date_s")}<small>{datetime.fromtimestamp(s["ts"]).strftime("%H:%M")}</small></td>'
        + (f'<td><a href="shipment?id={s["id"]}">{e(s.get("customer_name") or "–")}</a></td>' if customer_col else "")
        + f'<td>{track_html(s, True)}{_note(s)}</td>'
        f'<td>{tn(s["n_items"], "{n} Posten", "{n} Posten")}<small>{_pcs(s["n_pieces"])}</small></td><td>{pill(s)}</td></tr>'
        for s in ships if s["n_items"])
    if not rows:
        return ""
    head = (f'<thead><tr><th>{t("Versendet")}</th>' + (f'<th>{t("Kunde")}</th>' if customer_col else "")
            + f'<th>{t("Sendung")}</th><th>{t("Inhalt")}</th><th>{t("Status")}</th></tr></thead>')
    return f'<table class="shtab">{head}<tbody>{rows}</tbody></table>'


ROW_JS = ("document.querySelectorAll('tr.clk[data-href]').forEach(r=>r.addEventListener('click',ev=>{"
          "if(ev.target.closest('a,button'))return;location.href=r.dataset.href}));")


def page_list(store: Store, show: str | None = None) -> str:
    show = show if show in ("offen", "zugestellt") else None
    ships = listing(store, show)
    c = counts(store)
    seg = (f'<span class="seg"><a href="shipments?show=offen" class="{"on" if show == "offen" else ""}">{t("Unterwegs")} ({c["open"]})</a>'
           f'<a href="shipments?show=zugestellt" class="{"on" if show == "zugestellt" else ""}">{t("Zugestellt")}</a>'
           f'<a href="shipments" class="{"" if show else "on"}">{t("Alle")} ({c["all"]})</a></span>')
    tab = table(store, ships) or f'<p class="muted">{t("Noch keine Pakete. Versenden geht über die 🤝-Pille eines Postens oder auf der Kundenseite.")}</p>'
    body = (f'<style>{CSS}</style><div class="shp"><div class="phead"><h1>📮 {t("Pakete")}</h1><span class="sp"></span>{seg}</div>'
            f'<div class="card" style="padding:0;overflow:auto">{tab}</div>'
            f'<p class="muted" style="font-size:13px">{t("Ein Paket kann Posten aus mehreren Aufträgen enthalten. Den Zustellstatus setzt du auf der Paketseite; eine Sendungsverfolgung (z. B. aus Home Assistant) kann ihn über die Schnittstelle api/shipments nachtragen.")}</p></div>')
    return layout(t("Pakete"), "customers", body, ROW_JS)


def customer_card(store: Store, customer_id: int) -> str:
    """Karte „📮 Pakete“ auf der Kundenseite (nur wenn es welche gibt oder etwas zu versenden ist)."""
    ships = listing(store, None, customer_id, 8)
    n_cand = len(candidates(store, customer_id))
    if not ships and not n_cand:
        return ""
    btn = (f'<a class="btn sm" href="ship?customer={customer_id}">📮 {t("Versenden")}</a>' if n_cand else "")
    tab = table(store, ships, False) or f'<p class="muted" style="margin:0;font-size:13px">{t("Noch nichts verschickt.")}</p>'
    return (f'<div class="card shp" style="max-width:none"><div class="shh"><h3 style="margin:0">📮 {t("Pakete")}</h3>'
            f'<span style="flex:1"></span>{btn}</div>{tab}</div>')


def ship_button(customer_id: int, cls: str = "btn bpay") -> str:
    return f'<a class="{cls}" href="ship?customer={customer_id}" title="{e(t("Mehrere Posten in ein Paket packen"))}">📮 {t("Versenden")}</a>'


def parse_picks(form: Any) -> list[tuple[int, int]]:
    out = []
    for v in form.getall("pick", []):
        v = str(v)
        if v.isdigit():
            q = str(form.get(f"qty_{v}") or "").strip()
            out.append((int(v), int(q) if q.isdigit() else 10 ** 6))
    return out


def parse_cost(v: Any) -> float | None:
    n = parse_num(v)
    return round(n, 2) if n is not None else None
