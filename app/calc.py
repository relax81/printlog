"""Kosten vorab kalkulieren: Druckzeit und Filament aus einem MakerWorld-Link (oder von Hand) → Kosten je Drucker.

* **Quelle**: Die MakerWorld-Modellseite trägt ihre Daten als JSON in sich (``__NEXT_DATA__``). Pro Druckprofil
  stehen dort Titel, Drucker des Profils, kompatible Drucker und pro Platte Druckzeit, Gramm und Filamente
  (Typ, Farbe, Gramm). Ein Login ist nicht nötig. MakerWorld kann den Abruf zeitweise blocken (Cloudflare),
  dann bleibt die Eingabe von Hand.
* **Rechnen** (``quote``) wie bei echten Drucken, nur vorab:
  Filament = Gramm × €/kg (eigenes Filament, sonst Typpreis), Drucker = Zeit × (Abschreibung + Wartung),
  Strom = Zeit × Ø-Leistung des Druckers aus den bisherigen Drucken (sonst feste Leistung aus den
  Drucker-Einstellungen) × Strompreis (Einstellungen → Strom, sonst Ø der bisherigen Drucke). Für andere Drucker gilt dieselbe Zeit (Näherung).
* **Preis** mit einer allgemeinen Marge oder der Marge eines Kunden, Arbeit zum Stundensatz wie sonst auch.
* Übernehmen geht in einen neuen oder bestehenden Auftrag (Freitext-Position mit Platten, Druckzeit und
  Kosten pro Platte) oder im Auftragsformular direkt in die Felder der Position.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from . import energy as _energy
from . import extras as _extras
from . import printers as _pcfg
from .costing import KNOWN_TYPES, guess_type, hourly_rate
from .db import Store
from .i18n import t, tn
from .ui import e, fmt_hours, fmt_num, layout, page_head, printer_names

log = logging.getLogger("printlog.calc")

MAX_HTML = 12_000_000          # MakerWorld-Seiten sind 2–3 MB groß
MAX_PLATES = 60
MAX_FIL = 32
_NEXT_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_PROFILE_RE = re.compile(r"profileId[-=_](\d+)", re.I)
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/126.0 Safari/537.36")
# Bambu-Druckernamen, die anders geschrieben werden als der übliche Kurzname
_ALIASES = {"x1carbon": "x1c"}


# ---- Zahlen ---------------------------------------------------------------------

def _num(v: Any) -> float | None:
    try:
        n = float(str(v).replace(",", ".").replace("€", "").strip()) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return n if n is not None and n == n and n >= 0 else None


def _color(v: Any) -> str | None:
    s = str(v or "").strip()
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?", s)
    return f"#{m.group(1).upper()}" if m else None


# ---- MakerWorld -----------------------------------------------------------------

def is_makerworld(url: str | None) -> bool:
    return bool(re.match(r"https?://([a-z0-9-]+\.)*makerworld\.com(\.cn)?/", str(url or ""), re.I))


def _fil(f: Any) -> dict[str, Any] | None:
    if not isinstance(f, dict):
        return None
    name = str(f.get("type") or f.get("name") or "").strip()[:40]
    grams = _num(f.get("usedG") if f.get("usedG") is not None else f.get("grams"))
    if not name and not grams:
        return None
    return {"type": guess_type(name) or (name.split()[0].upper() if name else None), "name": name or None,
            "color": _color(f.get("color")), "grams": round(grams or 0.0, 2)}


def parse_makerworld(html: str, url: str = "") -> dict[str, Any] | None:
    """Druckprofile aus dem HTML einer MakerWorld-Modellseite, None wenn keine Daten drinstehen."""
    m = _NEXT_RE.search(html or "")
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
        design = data["props"]["pageProps"]["design"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(design, dict):
        return None
    profiles = []
    for inst in design.get("instances") or []:
        if not isinstance(inst, dict):
            continue
        mi = (inst.get("extention") or {}).get("modelInfo") or {}
        comp = mi.get("compatibility") or {}
        printer = str(comp.get("devProductName") or "").strip() or None
        compat = [printer] if printer else []
        for c in mi.get("otherCompatibility") or []:
            n = str((c or {}).get("devProductName") or "").strip() if isinstance(c, dict) else ""
            if n and n not in compat:
                compat.append(n)
        plates = []
        for p in (mi.get("plates") or [])[:MAX_PLATES]:
            if not isinstance(p, dict):
                continue
            sec = _num(p.get("prediction"))
            fil = [x for x in (_fil(f) for f in (p.get("filaments") or [])[:MAX_FIL]) if x]
            plates.append({"name": str(p.get("name") or "").strip()[:80], "minutes": round(sec / 60, 1) if sec else None,
                           "thumb": ((p.get("thumbnail") or {}).get("url") if isinstance(p.get("thumbnail"), dict) else None),
                           "fil": fil})
        if not plates:  # Profil ohne Plattendaten: Gesamtwerte als eine Platte
            sec = _num(inst.get("prediction"))
            fil = [x for x in (_fil(f) for f in (inst.get("instanceFilaments") or [])[:MAX_FIL]) if x]
            if not fil and _num(inst.get("weight")):
                fil = [{"type": None, "name": None, "color": None, "grams": _num(inst.get("weight"))}]
            plates = [{"name": "", "minutes": round(sec / 60, 1) if sec else None, "thumb": None, "fil": fil}]
        profiles.append({"id": inst.get("id"), "title": str(inst.get("title") or "").strip()[:160],
                         "printer": printer, "compatible": compat, "plates": plates, "default": bool(inst.get("isDefault"))})
    if not profiles:
        return None
    want = _PROFILE_RE.search(url or "")
    idx = next((i for i, p in enumerate(profiles) if want and str(p["id"]) == want.group(1)), None)
    if idx is None:
        idx = next((i for i, p in enumerate(profiles) if p["default"]), 0)
    return {"source": "makerworld", "title": str(design.get("title") or "").strip()[:200], "url": url,
            "profiles": profiles, "profile": idx}


async def fetch_makerworld(session: Any, url: str) -> tuple[dict[str, Any] | None, str | None]:
    """(Daten, Fehlertext) für einen MakerWorld-Link."""
    if not is_makerworld(url):
        return None, t("Das ist kein MakerWorld-Link. Trag die Werte von Hand ein.")
    if session is None:
        return None, t("MakerWorld ist gerade nicht erreichbar. Trag die Werte von Hand ein.")
    try:
        async with session.get(url, timeout=_timeout(), headers={"User-Agent": _UA, "Accept-Language": "de,en;q=0.8",
                                                                  "Accept": "text/html,application/xhtml+xml"}) as resp:
            text = (await resp.content.read(MAX_HTML)).decode("utf-8", "replace")
            status = resp.status
    except Exception as err:  # noqa: BLE001
        log.info("MakerWorld nicht erreichbar: %s", err)
        return None, t("MakerWorld ist gerade nicht erreichbar. Trag die Werte von Hand ein.")
    data = parse_makerworld(text, url) if status == 200 else None
    if data:
        return data, None
    if status in (403, 429, 503) or "just a moment" in text[:5000].lower() or "cf-chl" in text[:20000]:
        return None, t("MakerWorld hat den Abruf blockiert. Versuch es später noch mal oder trag die Werte von Hand ein.")
    return None, t("Auf der Seite stehen keine Druckprofile. Trag die Werte von Hand ein.")


def _timeout() -> Any:
    import aiohttp

    return aiohttp.ClientTimeout(total=20)


def demo_sample(url: str) -> dict[str, Any]:
    """Erfundenes Beispiel für den Demo-Modus (zwei Druckprofile, eins mit drei Platten)."""
    def fil(tp: str, color: str, g: float) -> dict[str, Any]:
        return {"type": tp, "name": tp, "color": color, "grams": g}
    return {"source": "makerworld", "title": t("Weihnachtsglocken mit Zweigen"), "url": url, "profile": 0,
            "note": t("Demo: Beispieldaten."),
            "profiles": [
                {"id": 1, "title": "0.2mm, 3 walls, 15% infill", "printer": "H2S", "compatible": ["H2S", "P1S", "X1C"], "default": True,
                 "plates": [{"name": t("Glocken"), "minutes": 220, "thumb": None,
                             "fil": [fil("PLA", "#F2D21B", 6.4), fil("PLA", "#D8322B", 7.5), fil("PLA", "#E8E8E8", 7.5), fil("PLA", "#2F9A3C", 112.0)]}]},
                {"id": 2, "title": "Set, 0.16mm", "printer": "P1S", "compatible": ["P1S", "H2S"], "default": False,
                 "plates": [{"name": t("Glocken"), "minutes": 260, "thumb": None, "fil": [fil("PLA", "#F2D21B", 6.6), fil("PLA", "#2F9A3C", 118.0)]},
                            {"name": t("Zweige"), "minutes": 95, "thumb": None, "fil": [fil("PLA", "#2F9A3C", 41.0)]},
                            {"name": t("Schleifen"), "minutes": 48, "thumb": None, "fil": [fil("PETG", "#D8322B", 15.0)]}]},
            ]}


# ---- Drucker erkennen -------------------------------------------------------------

def _norm(s: Any) -> str:
    n = re.sub(r"bambu\s*lab", "", str(s or "").lower())
    n = re.sub(r"[^a-z0-9]", "", n)
    return _ALIASES.get(n, n)


def match_printer(names: dict[str, str], product: str | None) -> str | None:
    """Kurzname des eigenen Druckers zu einem Bambu-Modellnamen (z. B. „Bambu Lab H3C“ → h3c)."""
    want = _norm(product)
    if not want:
        return None
    for key, name in names.items():
        if want in (_norm(name), _norm(key)):
            return key
    # Kurzname wie „a1m“ für „A1 mini“
    for key, name in names.items():
        if len(want) > 3 and _norm(key) and want.startswith(_norm(key)) and _norm(name).startswith(want[:2]):
            return key
    return None


# ---- Kennwerte aus den Einstellungen und bisherigen Drucken -------------------------

def params(store: Store) -> dict[str, Any]:
    """Alles, was die Rechnung braucht: Drucker (Ø-Leistung, Stundensatz), Strompreis, Filamentpreise, Margen."""
    from .pages import margins

    names = printer_names(store)
    cfgs = _pcfg.by_key(store)
    rates = store.printer_rates()
    c = store._conn
    hist = {r["printer"]: (r["kwh"], r["h"]) for r in c.execute(
        "SELECT printer, SUM(kwh) kwh, SUM(end_ts - start_ts) / 3600.0 h FROM jobs WHERE state = 'done' AND kind IS NULL "
        "AND kwh > 0 AND end_ts > start_ts + 600 GROUP BY printer")}
    tot_kwh = sum(v[0] for v in hist.values())
    tot_h = sum(v[1] for v in hist.values())
    avg_kw = tot_kwh / tot_h if tot_h > 0 else None
    r = c.execute("SELECT SUM(cost) cost, SUM(kwh) kwh FROM (SELECT cost, kwh FROM jobs WHERE state = 'done' AND kind IS NULL "
                  "AND kwh > 0.01 AND cost > 0 ORDER BY start_ts DESC LIMIT 200)").fetchone()
    kwh_price = (r["cost"] / r["kwh"]) if r and r["kwh"] else None
    own = _energy.own_price(store) if store else None
    if own is not None:
        kwh_price = own  # eigener Strompreis aus den Einstellungen geht vor
    printers = []
    for key, name in names.items():
        if key not in cfgs and key not in rates and key not in hist:
            continue
        kw, src = None, None
        kwh, h = hist.get(key, (0, 0))
        if h and h >= 1:
            kw, src = kwh / h, "hist"
        elif (cfgs.get(key) or {}).get("fixed_w"):
            kw, src = cfgs[key]["fixed_w"] / 1000, "fixed"
        elif avg_kw:
            kw, src = avg_kw, "avg"
        printers.append({"key": key, "name": name, "kw": round(kw, 4) if kw else None, "kw_src": src,
                         "rate": hourly_rate(rates.get(key))})
    prices = store.material_prices()
    types = sorted({*KNOWN_TYPES, *(k for k, v in prices.items() if v.get("kind") == "type")})
    fil = [{"key": tp, "label": tp, "type": tp, "price": (prices.get(tp) or {}).get("eur_per_kg")} for tp in types]
    for f in store.custom_filaments():
        tp = f.get("mtype") or guess_type(f["key"])
        own = f.get("eur_per_kg")
        fil.append({"key": f["key"], "label": f["key"], "type": tp, "custom": True,
                    "price": own if own is not None else (prices.get(tp or "") or {}).get("eur_per_kg")})
    ms = [{"key": f"m{i}", "label": f"{m[0]} +{m[1]:g} %", "pct": m[1], "work": m.work} for i, m in enumerate(margins(store), 1)]
    wd = store.settings().get("work_margin_default") != "0"
    for row in c.execute("SELECT id, name, margin_pct, work_margin FROM customers WHERE margin_pct IS NOT NULL ORDER BY name COLLATE NOCASE"):
        ms.append({"key": f"c{row['id']}", "label": f"{row['name']} +{row['margin_pct']:g} %", "pct": row["margin_pct"],
                   "work": bool(row["work_margin"]) if row["work_margin"] is not None else wd, "customer": row["name"]})
    wr, _dr = _extras.rates(store.settings())
    return {"printers": printers, "kwh_price": round(kwh_price, 4) if kwh_price else None, "filaments": fil,
            "margins": ms, "work_rate": wr}


def _fil_price(prm: dict[str, Any], key: Any, mtype: Any) -> float | None:
    by_key = {f["key"]: f for f in prm["filaments"]}
    for k in (key, mtype, guess_type(str(key or ""))):
        if k and k in by_key and by_key[k].get("price") is not None:
            return by_key[k]["price"]
    return None


def quote(store: Store, d: dict[str, Any], prm: dict[str, Any] | None = None) -> dict[str, Any]:
    """Kosten je Drucker und Preis für die Eingaben ``d`` (Platten, Sätze, Stück, Arbeit, Zubehör, Marge)."""
    prm = prm or params(store)
    plates = [p for p in (d.get("plates") or [])[:MAX_PLATES] if isinstance(p, dict) and p.get("on", True)]
    minutes = sum(_num(p.get("minutes")) or 0 for p in plates)
    grams, fil_cost, no_price = 0.0, 0.0, []
    plate_fil: list[float] = []
    for p in plates:
        before = fil_cost
        for f in (p.get("fil") or [])[:MAX_FIL]:
            if not isinstance(f, dict):
                continue
            g = _num(f.get("grams")) or 0
            grams += g
            price = _fil_price(prm, f.get("key"), f.get("type"))
            if price is None:
                if g:
                    no_price.append(str(f.get("key") or f.get("type") or "?"))
            else:
                fil_cost += g / 1000 * price
        plate_fil.append(fil_cost - before)
    kp = prm.get("kwh_price")
    compat = {_norm(x) for x in d.get("compatible") or [] if x}
    by_key = {pr["key"]: pr for pr in prm["printers"]}
    # Drucker pro Platte („Deine Aufteilung“): Platten mit eigenem Drucker rechnen mit ihm, die übrigen mit dem gewählten
    own = [by_key.get(str(p.get("printer") or "")) for p in plates]

    def run(pr: dict[str, Any], hours: float) -> tuple[float | None, float | None]:
        return (pr["kw"] * hours * kp if pr.get("kw") and kp else None, pr["rate"] * hours if pr.get("rate") else None)

    rows = []
    for pr in prm["printers"]:
        energy = pcost = None
        for p in plates:
            en, pc = run(pr, (_num(p.get("minutes")) or 0) / 60)
            if en is not None:
                energy = (energy or 0) + en
            if pc is not None:
                pcost = (pcost or 0) + pc
        total = fil_cost + (energy or 0) + (pcost or 0)
        rows.append({"key": pr["key"], "name": pr["name"], "minutes": minutes, "energy": energy, "printer": pcost,
                     "filament": fil_cost, "total": total, "kw_src": pr.get("kw_src"),
                     "compat": (_norm(pr["name"]) in compat or _norm(pr["key"]) in compat) if compat else None})
    detected = match_printer({r["key"]: r["name"] for r in rows}, d.get("hint"))
    want = d.get("printer") or detected
    sel = next((r for r in rows if r["key"] == want), rows[0] if rows else None)
    plate_costs = []  # Kosten je Platte mit ihrem Drucker (eigener oder der gewählte)
    base = sel["key"] if sel else None
    mix = None
    m_en = m_pc = None
    for p, o, fc in zip(plates, own, plate_fil):
        pr = o or (by_key.get(sel["key"]) if sel else None)
        en, pc = run(pr, (_num(p.get("minutes")) or 0) / 60) if pr else (None, None)
        if en is not None:
            m_en = (m_en or 0) + en
        if pc is not None:
            m_pc = (m_pc or 0) + pc
        plate_costs.append({"printer": pr["key"] if pr else None, "total": fc + (en or 0) + (pc or 0), "raw": fc + (en or 0)})
    if sel and any(o is not None and o["key"] != sel["key"] for o in own):
        names = []
        for x in plate_costs:
            n = by_key[x["printer"]]["name"] if x["printer"] in by_key else "?"
            if n not in names:
                names.append(n)
        mix = {"key": "_mix", "name": " + ".join(names), "minutes": minutes, "energy": m_en, "printer": m_pc,
               "filament": fil_cost, "total": fil_cost + (m_en or 0) + (m_pc or 0), "compat": None}
        sel = mix
    sets = max(1, min(int(_num(d.get("sets")) or 1), 9999))
    pieces = max(1, min(int(_num(d.get("pieces")) or 1), 9999))
    per_set = sel["total"] if sel else fil_cost
    extras = (_num(d.get("extras")) or 0) * sets
    # „× pro Platte“: wie oft jede Platte gedruckt wird (Standard = Sätze); mehr/weniger für einzelne Teile
    counts = [plate_count(p, sets) for p in plates]
    # „davon für den Vorrat“: Anteil der gedruckten Sätze dieser Teile, der nicht dem Kunden berechnet wird
    keep = [plate_stock(p, n) for p, n in zip(plates, counts)]
    stock_cost = sum(c["total"] * n * k for c, n, k in zip(plate_costs, counts, keep))
    cost = (sum(c["total"] * n for c, n in zip(plate_costs, counts)) - stock_cost + extras) if plate_costs else per_set * sets + extras
    # Rohkosten (nur Filament + Strom) im gleichen Umfang wie „Kosten“: ohne Drucker, Zubehör und Vorrat
    raw = (sum(c["raw"] * n * (1 - k) for c, n, k in zip(plate_costs, counts, keep)) if plate_costs
           else ((sel["filament"] or 0) + (sel["energy"] or 0) if sel else fil_cost) * sets)
    work = (_num(d.get("work_min")) or 0) / 60 * (prm.get("work_rate") or 0) * sets
    m = next((x for x in prm["margins"] if x["key"] == d.get("margin")), None)
    price = _extras.sell_price(cost, work, m["pct"] if m else 0, bool(m and m["work"]))
    cheap = min((r for r in rows if r["compat"] is not False), key=lambda r: r["total"], default=None)
    return {"rows": rows, "sel": base, "detected": detected, "cheapest": cheap["key"] if cheap and len(rows) > 1 else None,
            "minutes": minutes, "grams": round(grams, 2), "filament": fil_cost, "no_price": sorted(set(no_price)),
            "plate_costs": plate_costs, "mix": mix,
            "n_plates": len(plates), "sets": sets, "pieces": pieces, "counts": counts, "prints": sum(counts), "stock_cost": stock_cost,
            "stock_sets": sum(min(max(0, int(_num(p.get("stock")) or 0)), n * plate_yield(p)) for p, n in zip(plates, counts)),
            "extra_prints": sum(counts) - sets * len(plates),
            "minutes_total": sum((_num(p.get("minutes")) or 0) * n for p, n in zip(plates, counts)), "per_set": per_set, "extras": extras, "cost": cost, "raw": raw,
            "work": work, "price": price, "margin": m["label"] if m else None,
            "per_piece": (price if price is not None else cost) / (sets * pieces),
            "kwh_price": kp, "work_rate": prm.get("work_rate")}


def plate_count(p: dict[str, Any], sets: int) -> int:
    """Wie oft eine Platte gedruckt wird: eigene Anzahl der Platte, sonst so oft wie Sätze."""
    n = _num(p.get("n"))
    return max(0, min(int(n), 9999)) if n is not None else sets


def plate_yield(p: dict[str, Any]) -> int:
    """Sätze dieser Teile pro Druck der Platte (z. B. 3 Köpfe auf einer Platte = 3)."""
    return max(1, min(int(_num(p.get("spp")) or 1), 999))


def plate_stock(p: dict[str, Any], n: int) -> float:
    """Anteil der Platte, der in den Vorrat geht (0–1): Vorrat-Sätze ÷ gedruckte Sätze dieser Teile."""
    total = n * plate_yield(p)
    st = max(0, int(_num(p.get("stock")) or 0))
    return min(st, total) / total if total else 0.0


def plate_cost(store: Store, minutes: float, grams: float, printer: str | None = None) -> float:
    """Kosten einer Platte aus Druckzeit, Gramm (PLA-Preis) und Drucker, z. B. für die Schnellkalkulation einer Position."""
    q = quote(store, {"plates": [{"minutes": minutes, "fil": [{"type": "PLA", "grams": grams}]}], "printer": printer})
    return round(q["per_set"], 4)


def item_fields(d: dict[str, Any], q: dict[str, Any]) -> dict[str, Any]:
    """Felder einer Freitext-Position aus einer Kalkulation: Platten, Stück, Druckzeit und Kosten pro Platte."""
    n = max(1, q["n_plates"])
    one = n == 1
    return {"name": str(d.get("title") or "").strip()[:120] or t("Position"),
            "url": str(d.get("url") or "").strip()[:500] or None,
            "qty": q["sets"] * (q["pieces"] if one else 1),
            "n_plates": n, "per_plate": q["pieces"] if one else None,
            "est_min": round(q["minutes"] / n, 1) if q["minutes"] else None,
            "est_g": round(q["grams"] / n, 1) if q["grams"] else None,
            "est_cost": round((q["per_set"] + q["extras"] / q["sets"]) / n, 4)}


def plate_names(d: dict[str, Any]) -> list[dict[str, Any]]:
    """Namen der mitgerechneten Platten als Zeilen für plates.save_plates (Nummer = Reihenfolge)."""
    on = [p for p in (d.get("plates") or [])[:MAX_PLATES] if isinstance(p, dict) and p.get("on", True)]
    if len(on) < 2:
        return []
    return [{"plate": n, "name": str(p.get("name") or "").strip()[:80]} for n, p in enumerate(on, 1) if str(p.get("name") or "").strip()]


# ---- Übernommene Kalkulation an der Position ------------------------------------------

def on_plates(d: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in (d.get("plates") or [])[:MAX_PLATES] if isinstance(p, dict) and p.get("on", True)]


def plate_rows(store: Store, d: dict[str, Any], q: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Platten der Kalkulation als Zeilen für plates.save_estimates (Nummer = Reihenfolge, Kosten mit ihrem Drucker)."""
    q = q or quote(store, d)
    rows = []
    for n, (p, c) in enumerate(zip(on_plates(d), q.get("plate_costs") or []), 1):
        fil = [f for f in (p.get("fil") or []) if isinstance(f, dict)]
        g = sum(_num(f.get("grams")) or 0 for f in fil)
        parts = p.get("objects") if isinstance(p.get("objects"), list) else []
        rows.append({"plate": n, "name": str(p.get("name") or "").strip()[:80] or ", ".join(map(str, parts))[:80],
                     "est_min": _num(p.get("minutes")), "est_g": round(g, 2) if g else None, "est_cost": round(c["total"], 4),
                     "est_printer": c.get("printer"), "parts": ", ".join(str(x) for x in parts)[:300] or None,
                     "colors": ", ".join(str(f.get("color") or "") for f in fil if (_num(f.get("grams")) or 0) > 0),
                     "thumb": p.get("thumb"), "extra": plate_count(p, q["sets"]) - q["sets"], "spp": plate_yield(p),
                     "stock": min(max(0, int(_num(p.get("stock")) or 0)), plate_count(p, q["sets"]) * plate_yield(p))})
    return rows


def stored(item: dict[str, Any]) -> dict[str, Any] | None:
    try:
        d = json.loads(item.get("calc") or "null")
    except ValueError:
        return None
    return d if isinstance(d, dict) and d.get("plates") else None


def how_many(q: dict[str, Any]) -> str:
    """„2 Sätze + 1 Platte extra · 9 Platten drucken“ für die Summen."""
    bits = [tn(q["sets"], "{n} Satz", "{n} Sätze")]
    x = q.get("extra_prints") or 0
    if x > 0:
        bits[0] += " + " + tn(x, "{n} Platte extra", "{n} Platten extra")
    elif x < 0:
        bits[0] += " − " + tn(-x, "{n} Platte weniger", "{n} Platten weniger")
    bits.append(tn(q.get("prints") or 0, "{n} Platte drucken", "{n} Platten drucken"))
    return " · ".join(bits)


def table_html(store: Store, d: dict[str, Any], q: dict[str, Any] | None = None) -> str:
    """Übernommene Kalkulation als Tabelle: jede Platte mit Teilen, Drucker, Zeit, Gramm, Kosten, darunter die Summe pro Satz."""
    q = q or quote(store, d)
    names = {r["key"]: r["name"] for r in q["rows"]}
    plates = on_plates(d)
    rows = ""
    for n, (p, c) in enumerate(zip(plates, q.get("plate_costs") or []), 1):
        fil = [f for f in (p.get("fil") or []) if isinstance(f, dict)]
        g = sum(_num(f.get("grams")) or 0 for f in fil)
        sw = "".join(f'<i class="ktsw" style="background:{e(f.get("color") or "#888")}"></i>' for f in fil[:4] if f.get("color"))
        parts = p.get("objects") if isinstance(p.get("objects"), list) else []
        img = (f'<img src="{e(p["thumb"])}" alt="" loading="lazy">' if str(p.get("thumb") or "").startswith(("data:image/png;base64,", "images/")) else "")
        nm = str(p.get("name") or "").strip() or ", ".join(map(str, parts)) or t("Platte {n}", n=n)
        cnt = plate_count(p, q["sets"])
        xn = (f' <span class="ktag{" kthi" if cnt != q["sets"] else ""}" title="{e(t("So oft wird diese Platte gedruckt"))}">×{cnt}</span>'
              if cnt != q["sets"] or q["sets"] > 1 else "")
        rows += (f'<tr><td class="ktn">{n}</td><td class="ktp">{img}<div><b>{sw}{e(nm)}{xn}</b>'
                 f'{"<small>" + e(", ".join(map(str, parts))) + "</small>" if parts and ", ".join(map(str, parts)) != nm else ""}'
                 f'<small class="ktm">{e(names.get(c.get("printer"), c.get("printer") or ""))}</small></div></td>'
                 f'<td class="ktd">{e(names.get(c.get("printer"), c.get("printer") or "–"))}</td>'
                 f'<td class="r">{e(fmt_hours((_num(p.get("minutes")) or 0) / 60)) if p.get("minutes") else "–"}</td>'
                 f'<td class="r">{fmt_num(g, 1, "g") if g else "–"}</td><td class="r"><b>{fmt_num(c["total"], 2, "€")}</b></td></tr>')
    mix = q.get("mix")
    who = mix["name"] if mix else names.get(q.get("sel"), "")
    sets = q["sets"]
    head = " · ".join(x for x in [("📄 " + str((d.get("slicer") or {}).get("file") or "")) if (d.get("slicer") or {}).get("file") else "",
                                    t("{n} Platten = 1 Satz", n=len(plates)) if len(plates) > 1 else t("1 Platte")] if x)
    foot = (f'<tr class="kts"><td></td><td>{e(t("Summe pro Satz"))}{" <span class=ktag>" + e(who) + "</span>" if who else ""}</td><td class="ktd"></td>'
            f'<td class="r">{e(fmt_hours(q["minutes"] / 60)) if q["minutes"] else "–"}</td><td class="r">{fmt_num(q["grams"], 1, "g")}</td>'
            f'<td class="r">{fmt_num(q["per_set"], 2, "€")}</td></tr>')
    extra = []
    if q.get("extras"):
        extra.append((t("Zubehör"), q["extras"] / sets))
    if q.get("work"):
        extra.append((t("Arbeit"), q["work"] / sets))
    for lab, v in extra:
        foot += f'<tr class="ktx"><td></td><td colspan="4">{e(lab)} {e(t("pro Satz"))}</td><td class="r">{fmt_num(v, 2, "€")}</td></tr>'
    if sets > 1 or q.get("extra_prints"):
        foot += (f'<tr class="ktx"><td></td><td colspan="4">{e(t("Kosten gesamt"))} <span class="muted">({e(how_many(q))})</span></td>'
                 f'<td class="r">{fmt_num(q["cost"], 2, "€")}</td></tr>')
    if q.get("price") is not None:
        if sets > 1 or q.get("extra_prints"):
            lab = t("Preis mit Marge ({m}) gesamt", m=q["margin"]) if q.get("margin") else t("Preis ohne Marge gesamt")
            foot += (f'<tr class="ktx"><td></td><td colspan="4">{e(lab)}</td><td class="r acc"><b>{fmt_num(q["price"], 2, "€")}</b></td></tr>'
                     f'<tr class="ktx"><td></td><td colspan="4">{e(t("das sind pro Satz"))}</td><td class="r">{fmt_num(q["price"] / sets, 2, "€")}</td></tr>')
        else:
            lab = t("Preis mit Marge ({m}) pro Satz", m=q["margin"]) if q.get("margin") else t("Preis ohne Marge pro Satz")
            foot += f'<tr class="ktx"><td></td><td colspan="4">{e(lab)}</td><td class="r acc"><b>{fmt_num(q["price"] / sets, 2, "€")}</b></td></tr>'
    return (f'<div class="ktab"><div class="kth"><span>{e(head)}</span>'
            f'<button type="button" class="btn sm kedit">🧮 {e(t("Ändern"))}</button>'
            f'<button type="button" class="btn sm lnk kunset">✕ {e(t("Entfernen"))}</button></div>'
            f'<div class="ktw"><table><thead><tr><th></th><th>{e(t("Platte und Teile"))}</th><th class="ktd">{e(t("Drucker"))}</th>'
            f'<th class="r">{e(t("Zeit"))}</th><th class="r">{e(t("Gramm"))}</th><th class="r">{e(t("Kosten"))}</th></tr></thead>'
            f'<tbody>{rows}</tbody><tfoot>{foot}</tfoot></table></div>'
            f'<small class="muted">{e(t("Schätzung aus der Kalkulation. Sobald Drucke da sind, zählen deren echte Werte."))}</small></div>')


# ---- Seite -------------------------------------------------------------------------

def page_calc(store: Store, order_id: int | None = None) -> str:
    from . import orders as od

    prm = params(store)
    opens = [o for o in od.all_orders(store) if o["state"] in ("open", "running")]
    opts = "".join(f'<option value="{o["id"]}"{" selected" if o["id"] == order_id else ""}>'
                   f'{e(o.get("title") or t("Auftrag"))}{" · " + e(o["customer_name"]) if o.get("customer_name") else ""}</option>'
                   for o in opens)
    into = (f'<span class="kinto"><select name="order" aria-label="{e(t("Auftrag"))}"><option value="">{e(t("In bestehenden Auftrag …"))}</option>{opts}</select>'
            f'<button class="btn" name="do" value="into" data-need="order">{e(t("Hinzufügen"))}</button></span>') if opens else ""
    acts = (f'<form method="post" action="calc/order" class="kacts" data-kc-form>'
            f'<input type="hidden" name="data">{into}'
            f'<button class="btn primary" name="do" value="new">＋ {e(t("Als neuen Auftrag anlegen"))}</button></form>')
    body = (f'<a class="back" href="orders">← {e(t("Aufträge"))}</a>'
            f'{page_head(t("Kosten vorab kalkulieren"))}'
            f'<p class="muted kintro">{e(t("MakerWorld-Link, Screenshot oder Slicer-Datei einfügen, oder Werte von Hand eintragen. printlog rechnet mit deinen Einstellungen und vergleicht die Drucker."))}</p>'
            f'{widget(prm)}{acts}')
    return layout(t("Kalkulieren"), "orders", f'<style>{CSS}</style>{body}', CALC_JS)


def dialog(store: Store) -> str:
    """Dialog „Kalkulieren“ für das Auftragsformular und die Auftragsseite."""
    return (f'<dialog class="kdlg" id="kdlg"><div class="kdh"><b>🧮 {e(t("Kosten vorab kalkulieren"))}</b>'
            f'<button type="button" class="btn sm kclose">{e(t("Schließen"))}</button></div>'
            f'<div class="kdb">{widget(params(store), True)}</div>'
            f'<div class="kdf"><button type="button" class="btn kclose">{e(t("Abbrechen"))}</button>'
            f'<button type="button" class="btn primary ktake" disabled>{e(t("Übernehmen"))}</button></div></dialog>')


def widget(prm: dict[str, Any], dialog: bool = False) -> str:
    """Rechner-Baustein (Seite und Dialog im Auftragsformular). Die Kennwerte stehen als JSON im Attribut."""
    return (f'<div class="kc{" kdlgw" if dialog else ""}" data-kc=\'{e(json.dumps(_public(prm), ensure_ascii=False))}\'>'
            f'<div class="card ksrc"><div class="kurl"><input type="url" class="kurlin" placeholder="https://makerworld.com/…" '
            f'aria-label="{e(t("MakerWorld-Link"))}"><button type="button" class="btn primary kfetch">{e(t("Auslesen"))}</button>'
            f'<label class="btn kshot" title="{e(t("Screenshot aus Bambu Studio (Slicing-Ergebnis) oder von MakerWorld: einfügen mit Strg+V, hierher ziehen oder auswählen"))}">'
            f'<input type="file" accept="image/*" class="kshotin" hidden>📋 {e(t("Screenshot"))}</label>'
            f'<label class="btn kslc" title="{e(t("Geslicte Datei aus Bambu Studio oder OrcaSlicer (.gcode.3mf) oder G-Code: Platten, Zeit, Filament und Teile werden ausgelesen"))}">'
            f'<input type="file" accept=".3mf,.gcode,.gco,.g" class="kslcin" hidden>📄 {e(t("Slicer-Datei"))}</label>'
            f'<button type="button" class="btn khand">✏️ {e(t("Von Hand"))}</button></div>'
            f'<small class="muted kshint">{e(t("Oder einen Screenshot einfügen (Strg+V): Slicing-Ergebnis aus Bambu Studio oder MakerWorld-Profil."))} '
            f'{e(t("Slicer-Datei (.gcode.3mf oder .gcode) auswählen oder hierher ziehen. Sie wird nach dem Einlesen gelöscht."))}</small>'
            f'<label class="kkeep"><input type="checkbox" class="kkeepin"> {e(t("Datei behalten"))} '
            f'<span class="muted">{e(t("(hängt dann an der Position und ist dort herunterladbar)"))}</span></label>'
            f'<div class="kmsg muted"></div></div>'
            f'<div class="kbody" hidden></div></div>')


def _public(prm: dict[str, Any]) -> dict[str, Any]:
    return {"printers": [{"key": p["key"], "name": p["name"]} for p in prm["printers"]],
            "filaments": [{"key": f["key"], "label": f["label"], "type": f["type"], "price": f["price"]} for f in prm["filaments"]],
            "margins": [{"key": m["key"], "label": m["label"], "customer": m.get("customer")} for m in prm["margins"]]}


CSS = """
.kintro{margin:-4px 0 14px}
.ksrc{padding:14px 16px;margin-bottom:14px}.kurl{display:flex;gap:8px;flex-wrap:wrap}.kurl .kurlin{flex:1 1 260px;min-width:0}
.kmsg{margin-top:8px;font-size:14px}.kmsg.bad{color:var(--bad)}.kmsg.ok{color:var(--ok)}.kmsg.warn{color:var(--warn)}.kmsg:empty{display:none}
.kshint{display:block;margin-top:8px;font-size:13px}.kc.kdrop .ksrc{outline:2px dashed var(--accent);outline-offset:2px}.kshot{cursor:pointer}
.kgrid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.25fr);gap:14px;align-items:start}
.kc .card{padding:14px 16px}.kc h4{margin:0 0 10px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.khead{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}.khead .ktitle{flex:1 1 240px;font-weight:600}
.khead select{max-width:100%}
.kplate{border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin-bottom:10px}
.kx3{display:inline-flex;align-items:center;border:1px solid var(--line);border-radius:999px;overflow:hidden;flex:none}
.kx3 button,.kbig button{display:inline-flex;align-items:center;justify-content:center;padding:0;line-height:1;font-family:inherit}.kx3 button{background:none;border:0;color:var(--fg);width:30px;height:30px;font-size:16px;cursor:pointer}.kx3 b{color:var(--fg)}.kx3 b,.kbig input{line-height:1;display:inline-flex;align-items:center;justify-content:center;height:30px}.kx3 button,.kbig button{padding-bottom:3px}.kx3 b{min-width:30px;text-align:center;font-variant-numeric:tabular-nums}
.kx3.hi{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 12%,transparent)}.kxnote{color:var(--accent);font-size:12px}.kcrow .kvo{margin-left:auto;font-size:12.5px}
.kvrow{border-left:2px solid color-mix(in srgb,var(--accent) 40%,transparent);padding-left:10px;margin:2px 0 8px;display:grid;gap:4px}
.kqty{border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:12px 0;display:grid;gap:12px}
.kqty h5{margin:0;font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
.kqrow{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px}.kqrow b{font-size:14px}.kqrow small,.kqty label small{flex-basis:100%;color:var(--muted);font-size:12.5px;line-height:1.4;font-weight:400}
.kbig{display:inline-flex;align-items:center;border:1px solid var(--accent);border-radius:12px;overflow:hidden}
.kbig button{background:none;border:0;color:var(--fg);width:38px;height:38px;font-size:19px;cursor:pointer}
.kbig input{width:56px;text-align:center;font-size:19px;font-weight:700;border:0;background:none;padding:4px 0}
.kqty .kopts{margin:0;grid-template-columns:repeat(2,minmax(0,1fr))}.kqty .kopts input{padding:9px 10px;font-size:15px}.kqty label{display:flex;flex-direction:column;gap:4px}.kpcsl input{max-width:120px}
.kplate.off{opacity:.55}.kph{display:flex;gap:10px;align-items:center;margin-bottom:8px}
.kph img{width:44px;height:44px;border-radius:8px;border:1px solid var(--line);object-fit:cover;background:#22252a}
.kph .kpn{flex:1;min-width:0;font-weight:600}.kph .kpn input{width:100%}.kph .kmin{width:96px;text-align:right}
.kfil{display:grid;grid-template-columns:30px minmax(0,1fr) 84px 28px;gap:6px;align-items:center;margin-top:6px}
.kfil input[type=color]{width:30px;height:30px;padding:0;border:1px solid var(--line);border-radius:7px;background:none}
.kfil .kg{text-align:right}.kfil select{min-width:0}
.kx{border:0;background:none;color:var(--muted);font-size:16px;cursor:pointer;min-height:0;padding:2px}
.kadd{border:0;background:none;color:var(--accent);font-weight:600;cursor:pointer;padding:6px 0;min-height:0}
.ksum{display:flex;justify-content:space-between;font-size:14px;color:var(--muted);margin-top:4px}
table.kcmp{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
table.kcmp th{font-weight:600;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em;text-align:right;padding:6px;border-bottom:1px solid var(--line)}
table.kcmp td{padding:8px 6px;text-align:right;border-bottom:1px solid color-mix(in srgb,var(--line) 60%,transparent);cursor:pointer}
table.kcmp th:first-child,table.kcmp td:first-child{text-align:left}table.kcmp td:not(:first-child){white-space:nowrap}
table.kcmp tr.on td{background:color-mix(in srgb,var(--accent) 13%,transparent)}table.kcmp tr.on td:first-child{box-shadow:inset 3px 0 var(--accent)}
table.kcmp tr.nc td{color:var(--muted)}
.kpill{font-size:11px;padding:1px 7px;border-radius:999px;border:1px solid var(--line);color:var(--muted);margin-left:5px;font-weight:500;white-space:nowrap}
.kpill.ok{color:var(--ok);border-color:color-mix(in srgb,var(--ok) 45%,var(--line))}
.kopts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:14px}
.kopts label{display:flex;flex-direction:column;gap:4px;font-size:13px;color:var(--muted)}.kopts input,.kopts select{min-width:0}
.ktot{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:14px}
.ktot>div{border:1px solid var(--line);border-radius:10px;padding:10px 12px}.ktot span{display:block;font-size:13px;color:var(--muted)}
.ktot b{font-size:21px;font-variant-numeric:tabular-nums}.ktot small{display:block;font-size:12px;color:var(--muted)}.ktot small.rk{opacity:.85;margin-top:2px}.ktot small.rks{margin-top:0;font-weight:600}.ktot .acc b{color:var(--accent)}
.khint{font-size:13px;color:var(--muted);margin-top:10px;line-height:1.4}.khint.warn{color:var(--warn)}
.kacts{display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap;margin-top:14px}.kinto{display:flex;gap:8px;flex-wrap:wrap}
.kacts[hidden]{display:none}
dialog.kdlg{width:min(1100px,96vw);max-height:92vh;padding:0;border:1px solid var(--line);border-radius:16px;background:var(--bg);color:var(--fg)}
dialog.kdlg::backdrop{background:#0008}.kdlg .kdh{display:flex;align-items:center;gap:10px;padding:14px 16px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:2}
.kdlg .kdh b{flex:1;font-size:17px}.kdlg .kdb{padding:14px 16px}
.kdlg .kdf{display:flex;justify-content:flex-end;gap:10px;padding:12px 16px;border-top:1px solid var(--line);position:sticky;bottom:0;background:var(--bg)}
.kcalc{margin:8px 0 2px}.kslc{cursor:pointer}
.ktab{border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin:8px 0}.ktab>small{display:block;margin-top:6px;font-size:12px}
.kth{display:flex;gap:8px;align-items:center;margin-bottom:4px;font-size:14px;font-weight:600}.kth span{flex:1;min-width:0;overflow-wrap:anywhere}
.ktw{overflow-x:auto}.ktab table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
.ktab th{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);text-align:left;padding:4px 6px;border-bottom:1px solid var(--line);font-weight:600}
.ktab td{padding:7px 6px;border-bottom:1px solid color-mix(in srgb,var(--line) 60%,transparent);vertical-align:top}
.ktab .r{text-align:right;white-space:nowrap}.ktab .ktn{color:var(--muted);width:16px}.ktab td small{display:block;color:var(--muted);font-size:12px}
.ktab .ktp{display:flex;gap:8px;align-items:flex-start}.ktab .ktp img{width:34px;height:34px;border-radius:7px;border:1px solid var(--line);object-fit:cover;background:#22252a;flex:none}
.ktsw{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:3px;vertical-align:1px;border:1px solid #0003}.ktsw:last-of-type{margin-right:7px}
.ktab .kthi{color:var(--accent);border-color:var(--accent)}
.ktab tfoot td{border:0;font-weight:600;padding-top:8px}.ktab tfoot .ktx td{font-weight:500;padding-top:2px}.ktab .acc{color:var(--accent)}
.ktag{font-size:11px;border:1px solid var(--line);border-radius:999px;padding:1px 8px;color:var(--muted);font-weight:500;margin-left:4px;white-space:nowrap}
@media (min-width:621px){.ktab .ktm{display:none!important}}@media (max-width:620px){.ktab .ktd{display:none}.ktab .ktp img{display:none}.ktab{padding:8px}.ktab table{font-size:13px}.ktab td,.ktab th{padding:6px 3px}.ktab .kts .ktag{display:none}}
.kprow{display:flex;gap:8px;align-items:center;margin:2px 0 4px;font-size:13px;color:var(--muted)}.kprow select{flex:0 1 auto;min-width:0;font-size:14px;padding-top:4px;padding-bottom:4px;min-height:0}
.kprow select.own{border-color:var(--accent);color:var(--fg)}.kprow .kpc{margin-left:auto;font-variant-numeric:tabular-nums;white-space:nowrap}
table.kcmp tr.kmix td{cursor:default}table.kcmp .kmixn{display:block;font-size:12px;color:var(--muted);font-weight:400}
table.kcmp tr.ksep td{cursor:default;text-align:left;font-size:12px;color:var(--muted);padding-top:10px;border-bottom:0}
.kkeep{display:flex;gap:6px;align-items:center;margin-top:6px;font-size:13px;cursor:pointer}.kkeep input{width:auto;min-height:0;margin:0}
.kobj{display:block;font-size:12px;color:var(--muted);margin:-4px 0 4px;line-height:1.35}
.kph img{cursor:zoom-in}.kph img.big{position:fixed;inset:0;margin:auto;width:min(420px,90vw);height:auto;z-index:50;box-shadow:0 10px 40px #000a;cursor:zoom-out;background:#22252a}
@media (max-width:860px){.kgrid{grid-template-columns:minmax(0,1fr)}.kopts{grid-template-columns:repeat(2,minmax(0,1fr))}.ktot{grid-template-columns:repeat(2,minmax(0,1fr))}
 table.kcmp .hm{display:none}}
"""

# Rechner im Browser: Eingaben bearbeiten, Server rechnet (api/calc/quote), Ergebnis anzeigen.
CALC_JS = r"""
window.PLCalc=(()=>{const lang=document.documentElement.lang||'de';
const eur=v=>v==null?'–':v.toLocaleString(lang,{style:'currency',currency:'EUR'});
const num=(v,d)=>v==null?'–':v.toLocaleString(lang,{minimumFractionDigits:d,maximumFractionDigits:d});
const hm=m=>{if(!m)return '';m=Math.round(m);return Math.floor(m/60)+':'+String(m%60).padStart(2,'0')};
const pmin=v=>{v=String(v||'').trim().toLowerCase().replace(',','.');if(!v)return null;let m=v.match(/^(\d+):(\d{1,2})\s*h?$/);if(m)return +m[1]*60+ +m[2];
 m=v.match(/^(?:(\d+)\s*h)?\s*(?:(\d+)\s*m(?:in)?)?\s*(?:(\d+)\s*s)?$/);if(m&&(m[1]||m[2]))return (+m[1]||0)*60+(+m[2]||0)+(+m[3]||0)/60;
 m=v.match(/^(\d+(?:\.\d+)?)\s*(h|std)?$/);return m?parseFloat(m[1])*60:null};
const pnum=v=>{v=String(v||'').trim().replace(/[€\sg]/g,'');if(!v)return null;if(lang!=='en')v=v.replace(',','.');const n=parseFloat(v);return isNaN(n)||n<0?null:n};
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function init(root,opt){opt=opt||{};const P=JSON.parse(root.dataset.kc),body=root.querySelector('.kbody'),msg=root.querySelector('.kmsg'),urlIn=root.querySelector('.kurlin');
 let S=null,Q=null,timer=null,seq=0;
 const say=(t,cls)=>{msg.textContent=t||'';msg.className='kmsg '+(cls||'muted')};
 const filKey=f=>{if(f.key)return f.key;const ts=P.filaments.map(x=>x.key);const t=(f.type||'').toUpperCase();return ts.includes(t)?t:(ts.includes('PLA')?'PLA':ts[0])};
 const blank=()=>({name:'',minutes:null,thumb:null,on:true,fil:[{type:'PLA',key:'PLA',color:'#888888',grams:null}]});
 function start(d){const prof=d.profiles?d.profiles[d.profile||0]:null;
  S={title:d.title||'',url:d.url||'',profiles:d.profiles||null,profile:d.profile||0,printer:null,sets:S?S.sets:1,pieces:S?S.pieces:1,
   work_min:S?S.work_min:'',extras:S?S.extras:'',margin:S?S.margin:(opt.margin||(P.margins[0]||{}).key||''),
   hint:d.printer||null,compatible:d.compatible||null,plates:[],source:d.source||'hand',ocr:d.ocr||null,
   slicer:d.source==='slicer'?{file:d.file,keep:d.keep||null}:(S&&S.slicer&&d.source==='hand'?S.slicer:null)};
  if(d.pieces)S.pieces=d.pieces;
  if(prof)useProfile(S.profile);else{S.plates=(d.plates||[blank()]).map(p=>({...p,on:true,fil:(p.fil||[]).map(f=>({...f,key:filKey(f)}))}))}
  if(opt.customer){const m=P.margins.find(x=>x.customer&&x.customer.toLowerCase()===opt.customer.toLowerCase());if(m)S.margin=m.key}
  body.hidden=false;render();calc()}
 function useProfile(i){const p=S.profiles[i];S.profile=i;S.hint=p.printer;S.compatible=p.compatible;S.printer=null;
  S.plates=p.plates.map(x=>({...x,on:true,fil:x.fil.map(f=>({...f,key:filKey(f)}))}))}
 function filOpts(sel){return P.filaments.map(f=>`<option value="${esc(f.key)}"${f.key===sel?' selected':''}>${esc(f.label)}${f.price==null?' · '+esc(_t("kein Preis")):''}</option>`).join('')}
 const cnt=p=>p.n==null?S.sets:p.n;
 function render(){const prof=S.profiles;
  const pls=S.plates.map((p,i)=>`<div class="kplate${p.on?'':' off'}" data-i="${i}"><div class="kph">
   ${S.plates.length>1?`<input type="checkbox" class="kon"${p.on?' checked':''} aria-label="${esc(_t("Platte mitrechnen"))}">`:''}
   ${p.thumb?`<img src="${esc(p.thumb)}" alt="" loading="lazy" referrerpolicy="no-referrer">`:''}
   <span class="kpn"><input class="kpname" value="${esc(p.name)}" placeholder="${esc(_t("Platte")+' '+(i+1))}"></span>
   <input class="kmin" value="${esc(hm(p.minutes))}" placeholder="${esc(_t("h:mm"))}" aria-label="${esc(_t("Druckzeit"))}">
   ${S.plates.length>1?`<button type="button" class="kx kdelp" title="${esc(_t("Platte entfernen"))}">✕</button>`:''}</div>
   ${p.objects&&p.objects.length?`<small class="kobj">${esc(_t("Teile:"))} ${esc(p.objects.join(', '))}</small>`:''}
   ${P.printers.length>1?`<div class="kprow"><span>${esc(_t("Drucker"))}</span><select class="kpr" aria-label="${esc(_t("Drucker für diese Platte"))}">${P.printers.map(x=>`<option value="${esc(x.key)}"${x.key===(p.printer||S.printer)?' selected':''}>${esc(x.name)}</option>`).join('')}</select><span class="kpc"></span></div>`:''}
   ${(()=>{const c=cnt(p),d=c-S.sets;return `<div class="kprow kcrow" title="${esc(_t("Wie oft diese Platte gedruckt wird. Normal so oft wie Sätze; mehr, wenn du von diesen Teilen extra brauchst, weniger, wenn sie nicht in jeden Satz gehören."))}">
    <span>${esc(_t("Wie oft"))}</span><span class="kx3${d?' hi':''}"><button type="button" class="kxm" aria-label="${esc(_t("Einmal weniger"))}">−</button><b>×${c}</b><button type="button" class="kxp" aria-label="${esc(_t("Einmal mehr"))}">+</button></span>
    <small class="kxnote">${d>0?esc(_t("{n}× mehr als Sätze").replace('{n}',d)):d<0?esc(_t("{n}× weniger als Sätze").replace('{n}',-d)):''}</small>
    ${p.vopen||p.stock||(p.spp||1)>1?'':`<button type="button" class="kadd kvo" title="${esc(_t("Mehr drucken als der Auftrag braucht und den Rest in den Vorrat legen"))}">＋ ${esc(_t("Vorrat"))}</button>`}</div>
   ${p.vopen||p.stock||(p.spp||1)>1?(()=>{const y=c*(p.spp||1),v=Math.min(p.stock||0,y);return `<div class="kvrow">
    <div class="kprow" title="${esc(_t("Liegen mehrere Sätze dieser Teile auf einer Platte (z. B. 3 Köpfe), trag hier ein, wie viele."))}"><span>${esc(_t("Sätze je Druck"))}</span><span class="kx3"><button type="button" class="kym">−</button><b>${p.spp||1}</b><button type="button" class="kyp">+</button></span>
     <small class="muted">${esc(_t("{n} Sätze dieser Teile").replace('{n}',y))}</small></div>
    <div class="kprow" title="${esc(_t("Diese Sätze gehen in den Vorrat und werden dem Kunden nicht berechnet."))}"><span>${esc(_t("davon Vorrat"))}</span><span class="kx3${v?' hi':''}"><button type="button" class="kvm">−</button><b>${v}</b><button type="button" class="kvp">+</button></span>
     <small class="kxnote">${v?esc(_t("nicht berechnet, {n} für den Auftrag").replace('{n}',y-v)):esc(_t("alles für den Auftrag"))}</small></div></div>`})():''}`})()}
   ${p.fil.map((f,j)=>`<div class="kfil" data-j="${j}"><input type="color" class="kcol" value="${esc(f.color||'#888888')}" aria-label="${esc(_t("Farbe"))}">
    <select class="kfk">${filOpts(f.key)}</select><input class="kg" inputmode="decimal" value="${f.grams==null?'':esc(num(f.grams,f.grams%1?1:0).replace(/\s/g,''))}" placeholder="g" aria-label="${esc(_t("Gramm"))}">
    <button type="button" class="kx kdelf" title="${esc(_t("Filament entfernen"))}">✕</button></div>`).join('')}
   <button type="button" class="kadd kaddf">＋ ${esc(_t("Filament"))}</button></div>`).join('');
  body.innerHTML=`<div class="khead"><input class="ktitle" value="${esc(S.title)}" placeholder="${esc(_t("Titel"))}" aria-label="${esc(_t("Titel"))}">
   ${prof&&prof.length>1?`<select class="kprof" aria-label="${esc(_t("Druckprofil"))}">${prof.map((p,i)=>`<option value="${i}"${i===S.profile?' selected':''}>${esc(p.title||(_t("Profil")+' '+(i+1)))}${p.printer?' · '+esc(p.printer):''}</option>`).join('')}</select>`:''}</div>
   <div class="kgrid"><div class="card"><h4>${esc(_t("Platten und Filament"))}</h4>${pls}<button type="button" class="kadd kaddp">＋ ${esc(_t("Platte"))}</button>
    <div class="ksum"><span class="kst"></span></div></div>
   <div class="card"><h4>${esc(_t("Drucker vergleichen"))}</h4><table class="kcmp"><thead><tr><th>${esc(_t("Drucker"))}</th><th>${esc(_t("Zeit"))}</th>
    <th class="hm">${esc(_t("Strom"))}</th><th class="hm">${esc(_t("Drucker"))}</th><th class="hm">${esc(_t("Filament"))}</th><th>${esc(_t("Summe"))}</th></tr></thead><tbody></tbody></table>
    <div class="khint kexpl"></div>
    ${(()=>{const one=S.plates.filter(p=>p.on).length<2;return `<div class="kqty"><h5>${esc(_t("Menge"))}</h5>
     <div class="kqrow"><b>${esc(one?_t("Wie oft drucken?"):_t("Wie viele komplette Sätze?"))}</b>
      <span class="kbig"><button type="button" class="ksm" aria-label="${esc(_t("Weniger"))}">−</button><input class="ksets" inputmode="numeric" value="${S.sets}" aria-label="${esc(_t("Sätze"))}"><button type="button" class="ksp" aria-label="${esc(_t("Mehr"))}">+</button></span>
      <small>${esc(one?_t("So oft wird die Platte gedruckt."):_t("Ein Satz = jede Platte links einmal gedruckt, also z. B. eine fertige Figur. Ändern setzt alle Platten auf diese Anzahl. Brauchst du von einzelnen Teilen mehr oder weniger, stell das links an der Platte bei „Wie oft“ ein."))}</small></div>
     ${one?`<label class="kpcsl">${esc(_t("Stück auf der Platte"))}<input class="kpcs" inputmode="numeric" value="${S.pieces}"><small>${esc(_t("Wie viele gleiche Teile eine Platte ergibt (z. B. 8 Untersetzer). Nur für die Stückzahl und den Preis pro Stück."))}</small></label>`:''}
     <div class="kopts"><label title="${esc(_t("Deine Zeit für einen Satz: Slicen, Platte vorbereiten, Nacharbeit, Zusammenbau. Wird mit dem Stundensatz aus den Einstellungen berechnet."))}">${esc(_t("Arbeit pro Satz (min)"))}<input class="kwork" inputmode="decimal" value="${esc(S.work_min)}" placeholder="0"><small>${esc(_t("Vorbereiten, Nacharbeit, Zusammenbau"))}</small></label>
     <label title="${esc(_t("Was zusätzlich in einen Satz kommt und Geld kostet."))}">${esc(_t("Zubehör pro Satz (€)"))}<input class="kext" inputmode="decimal" value="${esc(S.extras)}" placeholder="0"><small>${esc(_t("Magnete, Schrauben, Verpackung …"))}</small></label></div></div>`})()}
    <div class="kopts" style="grid-template-columns:1fr"><label>${esc(_t("Marge"))}<select class="kmar"><option value="">${esc(_t("ohne Marge"))}</option>
     ${P.margins.map(m=>`<option value="${esc(m.key)}"${m.key===S.margin?' selected':''}>${esc(m.label)}</option>`).join('')}</select></label></div>
    <div class="ktot"></div><div class="khint kwarn warn"></div></div></div>`;
  bind()}
 function bind(){const q=s=>body.querySelector(s);
  q('.ktitle').oninput=ev=>{S.title=ev.target.value};
  const pr=q('.kprof');if(pr)pr.onchange=ev=>{useProfile(+ev.target.value);render();calc()};
  body.querySelectorAll('.kph img').forEach(im=>im.onclick=()=>im.classList.toggle('big'));
  body.querySelectorAll('.kplate').forEach(el=>{const p=S.plates[+el.dataset.i];
   const on=el.querySelector('.kon');if(on)on.onchange=()=>{p.on=on.checked;el.classList.toggle('off',!p.on);calc()};
   el.querySelector('.kpname').oninput=ev=>{p.name=ev.target.value};
   const kp=el.querySelector('.kpr');if(kp)kp.onchange=ev=>{p.printer=ev.target.value===S.printer?null:ev.target.value;calc()};
   el.querySelector('.kmin').onchange=ev=>{p.minutes=pmin(ev.target.value);ev.target.value=hm(p.minutes);calc()};
   const dp=el.querySelector('.kdelp');if(dp)dp.onclick=()=>{S.plates.splice(+el.dataset.i,1);render();calc()};
   el.querySelector('.kaddf').onclick=()=>{p.fil.push({type:'PLA',key:'PLA',color:'#888888',grams:null});render()};
   el.querySelectorAll('.kfil').forEach(r=>{const f=p.fil[+r.dataset.j];
    r.querySelector('.kcol').oninput=ev=>{f.color=ev.target.value};
    r.querySelector('.kfk').onchange=ev=>{f.key=ev.target.value;const x=P.filaments.find(y=>y.key===f.key);f.type=x?x.type:null;calc()};
    r.querySelector('.kg').onchange=ev=>{f.grams=pnum(ev.target.value);calc()};
    r.querySelector('.kdelf').onclick=()=>{p.fil.splice(+r.dataset.j,1);render();calc()}})});
  q('.kaddp').onclick=()=>{S.plates.push(blank());render();calc()};
  const nb=(sel,k,int)=>{q(sel).onchange=ev=>{let v=int?Math.max(1,parseInt(ev.target.value)||1):ev.target.value;if(int)ev.target.value=v;S[k]=v;calc()}};
  const setSets=v=>{S.sets=Math.max(1,Math.min(9999,v||1));S.plates.forEach(p=>{p.n=null});render();calc()};
  q('.ksets').onchange=ev=>setSets(parseInt(ev.target.value));q('.ksm').onclick=()=>setSets(S.sets-1);q('.ksp').onclick=()=>setSets(S.sets+1);
  body.querySelectorAll('.kplate').forEach(el=>{const p=S.plates[+el.dataset.i],st=d=>{const v=Math.max(0,cnt(p)+d);p.n=v===S.sets?null:v;render();calc()};
   el.querySelector('.kxm').onclick=()=>st(-1);el.querySelector('.kxp').onclick=()=>st(1);
   const w=(s,f)=>{const b=el.querySelector(s);if(b)b.onclick=()=>{f();render();calc()}};
   w('.kvo',()=>{p.vopen=true});w('.kym',()=>{p.spp=Math.max(1,(p.spp||1)-1)});w('.kyp',()=>{p.spp=(p.spp||1)+1});
   w('.kvm',()=>{p.stock=Math.max(0,(p.stock||0)-1)});w('.kvp',()=>{p.stock=Math.min(cnt(p)*(p.spp||1),(p.stock||0)+1)})});
  if(q('.kpcs'))nb('.kpcs','pieces',1);nb('.kwork','work_min');nb('.kext','extras');
  q('.kmar').onchange=ev=>{S.margin=ev.target.value;calc()}}
 function payload(full){return {title:S.title,url:S.url,printer:S.printer,compatible:S.compatible,sets:S.sets,pieces:S.pieces,
  work_min:pnum(S.work_min),extras:pnum(S.extras),margin:S.margin,plates:S.plates.map(p=>({name:p.name,minutes:p.minutes,on:p.on,n:p.n==null?null:p.n,spp:p.spp||null,stock:p.stock||null,printer:p.printer||null,objects:p.objects||null,thumb:full?p.thumb||null:null,
  fil:p.fil.map(f=>({key:f.key,type:f.type,color:f.color,grams:f.grams}))})),slicer:slicerInfo()}}
 function slicerInfo(){if(!S.slicer)return null;const on=S.plates.filter(p=>p.on),t=on.find(p=>p.thumb&&p.thumb.startsWith('data:'));
  return {...S.slicer,image:t?t.thumb:null,names:on.map(p=>p.name||(p.objects||[]).join(', ').slice(0,80))}}
 function calc(){clearTimeout(timer);timer=setTimeout(async()=>{const my=++seq;
  try{const r=await fetch(opt.base+'api/calc/quote',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...payload(),hint:S.hint})});
   const d=await r.json();if(my!==seq)return;Q=d;if(!S.printer&&d.sel)S.printer=d.sel;show()}catch(_){}} ,180)}
 function show(){const tb=body.querySelector('.kcmp tbody');if(!tb||!Q)return;
  const mx=Q.mix?`<tr class="on kmix"><td><b>${esc(_t("Deine Aufteilung"))}</b><small class="kmixn">${esc(Q.mix.name)}</small></td>
   <td>~${esc(hm(Q.mix.minutes)+' h')}</td><td class="hm">${eur(Q.mix.energy)}</td><td class="hm">${eur(Q.mix.printer)}</td><td class="hm">${eur(Q.mix.filament)}</td><td><b>${eur(Q.mix.total)}</b></td></tr>
   <tr class="ksep"><td colspan="6">${esc(_t("Alles auf einem Drucker (Tippen setzt alle Platten auf ihn):"))}</td></tr>`:'';
  let pi=0;body.querySelectorAll('.kplate').forEach(el=>{const p=S.plates[+el.dataset.i],c=el.querySelector('.kpc'),k=el.querySelector('.kpr');if(!p.on){if(c)c.textContent='';return}
   const pc=(Q.plate_costs||[])[pi++];if(!pc)return;if(c)c.textContent='≈ '+eur(pc.total);if(k&&!p.printer&&pc.printer)k.value=pc.printer;if(k)k.classList.toggle('own',!!p.printer)});
  tb.innerHTML=mx+(Q.rows.length?Q.rows.map(r=>`<tr data-k="${esc(r.key)}" class="${r.key===S.printer&&!Q.mix?'on':''}${r.compat===false?' nc':''}">
   <td><b>${esc(r.name)}</b>${r.key===Q.detected?` <span class="kpill ok">${esc(_t("erkannt"))}</span>`:''}${r.key===Q.cheapest?` <span class="kpill">${esc(_t("günstigster"))}</span>`:''}${r.compat===false?` <span class="kpill">${esc(_t("laut MakerWorld nicht kompatibel"))}</span>`:''}</td>
   <td>${r.minutes?(r.key===Q.detected||!Q.detected?'':'~')+esc(hm(r.minutes)+' h'):'–'}</td><td class="hm">${eur(r.energy)}</td><td class="hm">${eur(r.printer)}</td><td class="hm">${eur(r.filament)}</td><td><b>${eur(r.total)}</b></td></tr>`).join('')
   :`<tr><td colspan="6" class="muted">${esc(_t("Keine Drucker eingerichtet. Es zählt nur das Filament."))}</td></tr>`);
  tb.querySelectorAll('tr[data-k]').forEach(tr=>tr.onclick=()=>{S.printer=tr.dataset.k;S.plates.forEach(p=>{p.printer=null});
   body.querySelectorAll('.kpr').forEach(k=>{k.value=S.printer;k.classList.remove('own')});calc()});
  body.querySelector('.kst').textContent=`${Q.n_plates} ${Q.n_plates===1?_t("Platte"):_t("Platten")} · ${hm(Q.minutes)||'–'} h · ${num(Q.grams,1)} g · ${eur(Q.filament)} ${_t("Filament")}`;
  body.querySelector('.kexpl').textContent=_t("Strom = Ø-Verbrauch des Druckers aus deinen bisherigen Drucken × Zeit × Strompreis (Einstellungen → Strom, sonst Ø bisheriger Drucke). Drucker = Abschreibung + Wartung aus den Einstellungen. Andere Drucker: gleiche Zeit angenommen (~). Tippe auf einen Drucker, um mit ihm zu rechnen.");
  const per=Q.sets*Q.pieces,many=Q.sets>1||Q.extra_prints;
  const hw=(Q.sets===1?_t("1 Satz"):_t("{n} Sätze").replace('{n}',Q.sets))+(Q.extra_prints>0?' + '+(Q.extra_prints===1?_t("1 Platte extra"):_t("{n} Platten extra").replace('{n}',Q.extra_prints)):Q.extra_prints<0?' − '+(Q.extra_prints===-1?_t("1 Platte weniger"):_t("{n} Platten weniger").replace('{n}',-Q.extra_prints)):'')
   +' · '+(Q.prints===1?_t("1 Platte drucken"):_t("{n} Platten drucken").replace('{n}',Q.prints));
  const vr=Q.stock_cost>0.004?' · 📦 '+_t("Vorrat {v}, nicht berechnet").replace('{v}',eur(Q.stock_cost)):'';
  const rsum=(Q.raw||0)+(Q.extras||0),rper=Q.pieces>1&&per>1?' · '+_t("{v}/Stk.").replace('{v}',eur(rsum/per)):Q.sets>1?' · '+eur(rsum/Q.sets)+' / '+_t("Satz"):'';
  const rk=Q.raw==null?'':Q.extras>0.004?`<small class="rk" title="${esc(_t("Rohkosten: nur Filament + Strom"))}">${esc(_t("Rohkosten {v} + Zubehör {x}").replace('{v}',eur(Q.raw)).replace('{x}',eur(Q.extras)))}</small><small class="rk rks">= ${esc(eur(rsum)+rper)}</small>`
   :`<small class="rk" title="${esc(_t("Rohkosten: nur Filament + Strom"))}">${esc(_t("Rohkosten {v}").replace('{v}',eur(Q.raw))+rper)}</small>`;
  body.querySelector('.ktot').innerHTML=`<div><span>${esc(many?_t("Kosten gesamt"):_t("Kosten"))}</span><b>${eur(Q.cost)}</b><small>${S.plates.filter(p=>p.on).length>1||many?esc(hw+vr):(vr?esc(vr.slice(3)):Q.extras?esc(_t("inkl. Zubehör")):'&nbsp;')}</small>${rk}</div>
   <div><span>${esc(_t("Arbeit"))}</span><b>${eur(Q.work)}</b><small>${Q.work_rate?esc(eur(Q.work_rate)+' / h'):esc(_t("kein Stundensatz"))}</small></div>
   <div class="acc"><span>${esc(Q.margin?_t("Preis mit Marge"):_t("Preis ohne Marge"))}</span><b>${eur(Q.price)}</b><small>${Q.sets>1&&Q.price!=null?esc(eur(Q.price/Q.sets)+' / '+_t("Satz")):per>1?esc(eur(Q.per_piece)+' / '+_t("Stk.")):'&nbsp;'}</small></div>`;
  const w=[];if(Q.no_price.length)w.push(_t("Kein Preis für:")+' '+Q.no_price.join(', '));if(!Q.kwh_price)w.push(_t("Noch kein Strompreis aus bisherigen Drucken, Strom fehlt."));
  body.querySelector('.kwarn').textContent=w.join(' ');
  if(opt.onQuote)opt.onQuote(Q,S)}
 async function fetchLink(u){u=(u||'').trim();if(!u){urlIn.focus();return}say(_t("Lese MakerWorld …"));
  try{const r=await fetch(opt.base+'api/calc/link',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:u})});const d=await r.json();
   if(d.error){say(d.error,'bad');if(!S)start({url:u,source:'hand'});else S.url=u;return}
   say((d.note?d.note+' ':'')+'✓ '+(d.title||'')+(d.profiles.length>1?' · '+d.profiles.length+' '+_t("Druckprofile"):''),'ok');start(d)}
  catch(_){say(_t("MakerWorld ist gerade nicht erreichbar. Trag die Werte von Hand ein."),'bad')}}
 async function ocrFile(file){if(!file)return;if(!/^image\//.test(file.type||'image/')){say(_t("Das ist kein lesbares Bild."),'bad');return}
  say(_t("Lese Screenshot …"));
  try{const r=await fetch(opt.base+'api/calc/ocr',{method:'POST',headers:{'Content-Type':file.type||'application/octet-stream'},body:file});const d=await r.json();
   if(d.error){say(d.error,'bad');return}
   d.url=urlIn.value.trim();d.title=S?S.title:'';say(d.note,'warn');start(d)}
  catch(_){say(_t("Das ist kein lesbares Bild."),'bad')}}
 const isSlc=f=>/\.(3mf|gcode|gco|g)$/i.test(f.name||'');
 async function slicerFile(file){if(!file)return;if(!isSlc(file)){say(_t("Bitte eine Slicer-Datei wählen (.gcode.3mf oder .gcode)."),'bad');return}
  const keep=root.querySelector('.kkeepin').checked;
  say(_t("Lese Slicer-Datei …")+' '+file.name+(file.size>5e6?' ('+num(file.size/1048576,0)+' MB)':''));
  try{const r=await fetch(opt.base+'api/calc/slicer?keep='+(keep?1:0)+'&name='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
   const d=await r.json();if(d.error){say(d.error,'bad');return}
   d.url=urlIn.value.trim();if(S&&S.title&&S.source!=='slicer')d.title=S.title;
   const n=d.plates.length;
   say('✓ '+d.file+' · '+n+' '+(n===1?_t("Platte"):_t("Platten"))+' · '+(d.keep?_t("Datei wird behalten"):_t("Datei gelöscht")),'ok');start(d)}
  catch(_){say(_t("Die Datei konnte nicht gelesen werden."),'bad')}}
 const slcIn=root.querySelector('.kslcin');slcIn.onchange=()=>{slicerFile(slcIn.files[0]);slcIn.value=''};
 const shotIn=root.querySelector('.kshotin');shotIn.onchange=()=>{ocrFile(shotIn.files[0]);shotIn.value=''};
 document.addEventListener('paste',ev=>{if(!root.offsetParent)return;const it=[...(ev.clipboardData||{}).items||[]].find(i=>i.type&&i.type.startsWith('image/'));
  if(it){ev.preventDefault();ocrFile(it.getAsFile())}});
 root.addEventListener('dragover',ev=>{ev.preventDefault();root.classList.add('kdrop')});
 root.addEventListener('dragleave',ev=>{if(!root.contains(ev.relatedTarget))root.classList.remove('kdrop')});
 root.addEventListener('drop',ev=>{ev.preventDefault();root.classList.remove('kdrop');const fs=[...ev.dataTransfer.files];
  const s=fs.find(isSlc);if(s){slicerFile(s);return}const f=fs.find(x=>x.type.startsWith('image/'));if(f)ocrFile(f)});
 root.querySelector('.kfetch').onclick=()=>fetchLink(urlIn.value);
 urlIn.onkeydown=ev=>{if(ev.key==='Enter'){ev.preventDefault();fetchLink(urlIn.value)}};
 root.querySelector('.khand').onclick=()=>{say('');start({url:urlIn.value.trim(),source:'hand'})};
 function restore(d){start({title:d.title,url:d.url,source:d.slicer?'slicer':'hand',file:d.slicer&&d.slicer.file,keep:d.slicer&&d.slicer.keep,
   plates:d.plates,printer:d.hint,compatible:d.compatible});
  Object.assign(S,{printer:d.printer||null,sets:d.sets||1,pieces:d.pieces||1,work_min:d.work_min??'',extras:d.extras??'',margin:d.margin??S.margin,
   slicer:d.slicer&&d.slicer.file?{file:d.slicer.file,keep:d.slicer.keep||null}:null});render();calc()}
 return {fetchLink,start,restore,slicerFile,ocrFile,pickSlicer:()=>slcIn.click(),state:()=>S,quote:()=>Q,payload,setCustomer:c=>{opt.customer=c},el:root}}
const dec=(v,d)=>{let x=(+v).toFixed(d).replace(/\.?0+$/,'');return lang==='en'?x:x.replace('.',',')};
return {init,hm,pmin,pnum,dec,eur}})();
(()=>{const root=document.querySelector('.kc:not(.kdlgw)');if(!root)return;const base=document.baseURI.replace(/[^/]*$/,'');
 const f=document.querySelector('form[data-kc-form]');f.hidden=true;
 const C=PLCalc.init(root,{base,onQuote:()=>{f.hidden=false}});
 f.onsubmit=ev=>{const b=ev.submitter;if(b&&b.dataset.need==='order'&&!f.order.value){ev.preventDefault();f.order.focus();return}
  f.data.value=JSON.stringify({...C.payload(1),hint:C.state().hint})};
 const u=new URLSearchParams(location.search).get('url');if(u){root.querySelector('.kurlin').value=u;C.fetchLink(u)}})();
"""

# Schnellkalkulation direkt in der Position (Bearbeiten und Neuer Auftrag): Screenshot einfügen oder Zeit/Gramm/Drucker
# eintragen, Kosten je Platte rechnen sich mit (außer man trägt sie selbst ein).
QUICK_JS = r"""
(()=>{const base=document.baseURI.replace(/[^/]*$/,'');const qs=[...document.querySelectorAll('details.kq')];if(!qs.length)return;
 let last=null;
 function setup(q){const f=q.closest('form'),msg=q.querySelector('.kqmsg'),cost=f.querySelector('[name=est_cost]');let seq=0,timer=null;
  const fld=k=>f.querySelector(`[name="${k}"]`);
  const say=(t,c)=>{msg.textContent=t||'';msg.className='kqmsg '+(c||'muted')};
  async function quote(d){const r=await fetch(base+'api/calc/quote',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});return r.json()}
  async function recalc(){if(!cost||cost.dataset.manual)return;const m=PLCalc.pmin(fld('est').value),g=PLCalc.pnum(fld('est_g').value);
   if(!m||!g)return;const my=++seq;const pr=fld('est_printer');
   try{const Q=await quote({plates:[{minutes:m,fil:[{type:'PLA',grams:g}]}],printer:pr?pr.value:null});if(my!==seq)return;
    cost.value=PLCalc.dec(Q.per_set,2)}catch(e){}}
  const later=()=>{clearTimeout(timer);timer=setTimeout(recalc,350)};
  ['est','est_g','est_printer'].forEach(k=>{const i=fld(k);if(i){i.addEventListener('input',later);i.addEventListener('change',later)}});
  if(cost)cost.addEventListener('input',()=>{cost.dataset.manual=cost.value.trim()?'1':''});
  async function ocr(file){if(!file)return;q.open=true;say(_t("Screenshot wird gelesen …"));
   try{const r=await fetch(base+'api/calc/ocr',{method:'POST',headers:{'Content-Type':file.type||'application/octet-stream'},body:file});const d=await r.json();
    if(d.error){say(d.error,'bad');return}
    const pl=d.plates||[],n=Math.max(1,pl.length),pr=fld('est_printer');
    const Q=await quote({plates:pl,hint:d.printer,compatible:d.compatible,printer:d.printer?null:(pr?pr.value:null)});
    const set=(k,v)=>{const i=fld(k);if(i&&v!=null)i.value=v};
    set('n_plates',n);set('est',PLCalc.hm(Q.minutes/n));set('est_g',Q.grams?PLCalc.dec(Q.grams/n,1):'');set('est_printer',Q.sel);
    if(cost){cost.value=PLCalc.dec(Q.per_set/n,2);cost.dataset.manual=''}
    const fil=pl.flatMap(p=>p.fil||[]).map(x=>PLCalc.dec(x.grams,1)+' g '+(x.type||'')).join(' + ');
    say(_t("Gelesen:")+' '+PLCalc.hm(Q.minutes/n)+' h · '+(fil||PLCalc.dec(Q.grams/n,1)+' g')+(n>1?' · '+n+' '+_t("Platten"):'')
     +' → '+PLCalc.eur(Q.per_set/n)+' '+_t("je Platte")+'. '+(d.note||''),'ok')}catch(e){say(_t("Das ist kein lesbares Bild."),'bad')}}
  q.querySelector('.kqfile input').addEventListener('change',ev=>{ocr(ev.target.files[0]);ev.target.value=''});
  q.addEventListener('dragover',ev=>{ev.preventDefault();q.classList.add('kdrop')});
  q.addEventListener('dragleave',ev=>{if(!q.contains(ev.relatedTarget))q.classList.remove('kdrop')});
  q.addEventListener('drop',ev=>{ev.preventDefault();q.classList.remove('kdrop');const x=[...ev.dataTransfer.files].find(x=>x.type.startsWith('image/'));if(x)ocr(x)});
  f.addEventListener('focusin',()=>{last=q});f.addEventListener('pointerdown',()=>{last=q});
  q.ocr=ocr}
 qs.forEach(setup);
 document.addEventListener('paste',ev=>{const dlg=document.getElementById('kdlg');if(dlg&&dlg.open)return;
  const it=[...(ev.clipboardData||{}).items||[]].find(i=>i.type&&i.type.startsWith('image/'));if(!it)return;
  const vis=qs.filter(q=>q.offsetParent);const q=last&&last.offsetParent?last:(vis.length===1?vis[0]:null);if(!q)return;
  ev.preventDefault();q.ocr(it.getAsFile())})})();
"""

# Dialog im Auftragsformular: „fill“ trägt die Werte in die Felder der Position ein, „add“ legt auf der
# Auftragsseite gleich eine Position an.
DIALOG_JS = r"""
(()=>{const dlg=document.getElementById('kdlg');if(!dlg)return;const base=document.baseURI.replace(/[^/]*$/,'');
 const take=dlg.querySelector('.ktake'),lang=document.documentElement.lang||'de';let C=null,btn=null;
 const close=()=>dlg.close();dlg.querySelectorAll('.kclose').forEach(b=>b.onclick=close);bgClose(dlg,close);
 const custIn=()=>document.querySelector('input[name=customer]');
 function open(b){btn=b;const f=b.closest('form'),ci=custIn();
  if(!C)C=PLCalc.init(dlg.querySelector('.kc'),{base,customer:ci?ci.value:'',onQuote:()=>{take.disabled=false}});
  else C.setCustomer(ci?ci.value:'');
  const u=f&&f.url?f.url.value.trim():'',ui=dlg.querySelector('.kurlin');
  if(u&&ui.value!==u){ui.value=u;if(/makerworld\.com/i.test(u))C.fetchLink(u)}
  dlg.showModal()}
 document.querySelectorAll('.kcalc').forEach(b=>b.onclick=()=>open(b));
 // Übernommene Kalkulation in der Position: Ändern öffnet sie wieder, Entfernen zeigt die Felder „je Platte“
 document.addEventListener('click',ev=>{const b=ev.target.closest('.kqcalc .kedit,.kqcalc .kunset');if(!b)return;
  const f=b.closest('form'),kq=f.querySelector('details.kq'),h=f.querySelector('input[name=calc]');
  if(b.classList.contains("kunset")){b.closest('.kqcalc').remove();kq.querySelectorAll('.omg,.kqnote').forEach(el=>el.style.display='');if(h)h.value='';
   f.dispatchEvent(new CustomEvent('kcalc',{detail:null}));return}
  const ui=dlg.querySelector('.kurlin');if(f.url)ui.value=f.url.value.trim();open(f.querySelector('.kcalc'));if(h&&h.value){try{C.restore(JSON.parse(h.value))}catch(_){}}});
 // Slicer-Datei aus der Schnellkalkulation: Dialog öffnen und dort die Datei wählen (mit „Datei behalten“) bzw. die gezogene Datei lesen
 document.querySelectorAll('.kqslc').forEach(b=>{const k=b.closest('details').querySelector('.kcalc');b.onclick=()=>{open(k);C.pickSlicer()};
  b.closest('details').addEventListener('drop',ev=>{const f=[...ev.dataTransfer.files].find(x=>/\.(3mf|gcode|gco|g)$/i.test(x.name));
   if(f){ev.preventDefault();ev.stopImmediatePropagation();open(k);C.slicerFile(f)}},true)});
 take.onclick=()=>{const Q=C.quote(),S=C.state();if(!Q||!btn)return;
  if(btn.dataset.order){const f=document.createElement('form');f.method='post';f.action='calc/order';f.hidden=true;
   f.innerHTML='<input name="do" value="into"><input name="order"><input name="data">';f.order.value=btn.dataset.order;
   f.data.value=JSON.stringify({...C.payload(1),hint:S.hint});document.body.appendChild(f);f.submit();return}
  const f=btn.closest('form'),n=Q.n_plates||1,one=n===1;
  const set=(k,v,empty)=>{const i=f.querySelector(`[name="${k}"]`);if(i&&v!=null&&(!empty||!i.value.trim()))i.value=v};
  set('item',S.title,1);set('name',S.title,1);set('url',S.url,1);
  set('qty',Q.sets*(one?Q.pieces:1));set('n_plates',n);set('per_plate',one?Q.pieces:'');
  set('est',PLCalc.hm(Q.minutes/n));set('est_g',Q.grams?PLCalc.dec(Q.grams/n,1):'');set('est_printer',Q.sel);
  set('est_cost',PLCalc.dec((Q.per_set+Q.extras/Q.sets)/n,2));{const c=f.querySelector('[name=est_cost]');if(c)c.dataset.manual=''}
  if(Q.price!=null){let v=Q.price.toFixed(2);if(lang!=='en')v=v.replace('.',',');set('agreed',v,1)}
  const kq=f.querySelector('details.kq');
  if(kq){const pay={...C.payload(1),hint:S.hint};let h=f.querySelector('input[name=calc]');
   if(!h){h=document.createElement('input');h.type='hidden';h.name='calc';f.appendChild(h)}h.value=JSON.stringify(pay);
   fetch(base+'api/calc/table',{method:'POST',headers:{'Content-Type':'application/json'},body:h.value}).then(r=>r.json()).then(x=>{
    let box=f.querySelector('.kqcalc');if(!box){box=document.createElement('div');box.className='kqcalc';const sl=f.querySelector('.kqslot');if(sl)sl.append(box);else kq.querySelector('.omg').before(box)}
    box.innerHTML=x.html;kq.querySelectorAll('.omg,.kqnote').forEach(el=>el.style.display='none')}).catch(()=>{})}
  f.dispatchEvent(new CustomEvent('kcalc',{detail:Q}));
  const d=f.querySelector('details.omore');if(d&&!f.querySelector('.kqslot'))d.open=true;close()};
 dlg.openFor=open;dlg.calc=()=>C})();
"""
