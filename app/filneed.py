"""Aufträge → 🧵 Filament: grobe Schätzung, wie viel Filament in welcher Farbe demnächst gebraucht wird.

* Aufträge: offene Platten so, wie der Drucker-Zeitstrahl sie einplant (``printplan.build``). Was im gewählten
  Zeitraum beginnt, zählt zu „nächste Tage“, der Rest (später, ohne Zeitschätzung, ⏸️ ohne Datum) zu „danach“.
* Filament pro Platte: Slicer-/MakerWorld-Kalkulation der Position, sonst der letzte Druck dieser Platte,
  sonst Gramm der Platte mit Wunschfarbe bzw. Farbe früherer Drucke. Wunschfarben einer Platte gehen vor.
* Ideen: offene Ideen mit ihrem Druckprofil (ein Satz), getrennt ausgewiesen, weil noch nicht beauftragt.
* Spulen: eine Spule kann nicht auf zwei Druckern gleichzeitig hängen. Laufen laut Zeitstrahl mehrere Drucker
  zur gleichen Zeit mit derselben Farbe, braucht es so viele Spulen (abschaltbar). Dazu je angefangenes kg eine.
* Bestand: noch keine Quelle. ``STOCK_SOURCES`` ist die Stelle für später (z. B. Filametrics), siehe ``stock``.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Callable

from . import calc as _calc
from . import search as _search
from .db import Store
from .i18n import N_, t, tn
from .ui import e, fmt_num

SPOOL_G = 1000.0  # eine Spule
HORIZONS = (3, 7, 14, 30)
DEFAULT_DAYS = 7

Key = tuple[str, str]  # (Material, #RRGGBB oder "")



def _filametrics(store: Store) -> dict[Key, float] | None:
    from . import filametrics as _fm

    return _fm.stock_source(store) if _fm.connected(store) else None


# Bestand je (Material, Farbe) in Gramm. Jede Quelle ist eine Funktion store → {Key: Gramm} oder None (= nicht
# angebunden). Liefert keine Quelle etwas, zeigt die Seite keine Spalte „Bestand“.
STOCK_SOURCES: list[Callable[[Store], dict[Key, float] | None]] = [_filametrics]

# Grobe Farbnamen, wenn kein Filamentname bekannt ist (nach Helligkeit/Sättigung/Farbton)
COLOR_WORDS = (N_("Weiß"), N_("Hellgrau"), N_("Grau"), N_("Dunkelgrau"), N_("Schwarz"), N_("Rot"), N_("Dunkelrot"),
               N_("Rosa"), N_("Orange"), N_("Braun"), N_("Beige"), N_("Gelb"), N_("Grün"), N_("Dunkelgrün"), N_("Türkis"), N_("Petrol"),
               N_("Blau"), N_("Dunkelblau"), N_("Lila"))


def _hex(c: Any) -> str:
    s = str(c or "").strip().lstrip("#").upper()[:6]
    return f"#{s}" if re.fullmatch(r"[0-9A-F]{6}", s) else ""


def _mat(v: Any) -> str:
    return str(v or "").strip().upper()[:20]


def _g(v: Any) -> float:
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def color_word(col: str) -> str:
    """Deutsches Farbwort (Schlüssel aus COLOR_WORDS) für #RRGGBB."""
    import colorsys

    r, g, b = (int(col[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, sat, v = colorsys.rgb_to_hsv(r, g, b)
    h *= 360
    if v < 0.16:
        return "Schwarz"
    if sat < 0.15 or (sat < 0.3 and v < 0.6):
        return "Weiß" if v > 0.9 else "Hellgrau" if v > 0.7 else "Grau" if v > 0.4 else "Dunkelgrau"
    if h < 15 or h >= 340:
        return "Rosa" if sat < 0.5 and v > 0.75 else "Dunkelrot" if v < 0.55 else "Rot"
    if h < 45:
        return "Beige" if sat < 0.4 and v > 0.7 else "Braun" if v < 0.65 else "Orange"
    if h < 70:
        return "Beige" if sat < 0.4 and v > 0.7 else "Braun" if v < 0.5 else "Gelb"
    if h < 165:
        return "Dunkelgrün" if v < 0.45 else "Grün"
    if h < 200:
        return "Petrol" if v < 0.55 else "Türkis"
    if h < 255:
        return "Dunkelblau" if v < 0.45 else "Blau"
    if h < 290:
        return "Lila"
    return "Lila" if v < 0.55 else "Rosa"


def color_name(col: str) -> str:
    return t(color_word(col)) if col else t("Farbe offen")


def _fil_list(raw: Any) -> list[dict[str, Any]]:
    out = []
    for f in raw if isinstance(raw, list) else []:
        if not isinstance(f, dict):
            continue
        g = _g(f.get("grams"))
        if g > 0:
            out.append({"type": _mat(f.get("type") or f.get("key")), "color": _hex(f.get("color")), "grams": g})
    return out


def _recolor(fil: list[dict[str, Any]], want: list[str]) -> list[dict[str, Any]]:
    """Wunschfarben der Platte gehen vor: gleiche Anzahl → der Reihe nach, sonst nur bei einer Farbe."""
    want = [w for w in (_hex(x) for x in want or []) if w]
    if not want or not fil:
        return fil
    if len(want) == len(fil):
        return [{**f, "color": w} for f, w in zip(fil, want)]
    if len(want) == 1:
        return [{**f, "color": want[0]} for f in fil]
    return fil


def _last_job_fil(store: Store, model_id: int | None, plate: int | None) -> list[dict[str, Any]]:
    if not model_id:
        return []
    sql = "SELECT materials, gcode_plate FROM jobs WHERE model_id = ? AND materials IS NOT NULL AND kind IS NULL"
    args: list[Any] = [model_id]
    if plate:
        sql += " AND (gcode_plate = ? OR gcode_plate = ?)"
        args += [plate, str(plate)]
    r = store._conn.execute(sql + " ORDER BY start_ts DESC LIMIT 1", args).fetchone()
    if not r:
        return []
    try:
        return _fil_list(json.loads(r["materials"]))
    except (ValueError, TypeError):
        return []


def _split(g: float, colors: list[str], mtype: str = "") -> list[dict[str, Any]]:
    cols = [c for c in (_hex(x) for x in colors) if c] or [""]
    return [{"type": mtype, "color": c, "grams": g / len(cols)} for c in cols] if g > 0 else []


def plate_fil(store: Store, item: dict[str, Any], plate: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Filament für einen Druck dieser Position (eine Platte bzw. bei Positionen ohne Platten ein Druck)."""
    d = _calc.stored(item)
    plates = _calc.on_plates(d) if d else []
    fil: list[dict[str, Any]] = []
    if plate:
        nr = plate.get("plate")
        if plates and isinstance(nr, int) and 0 < nr <= len(plates):
            fil = _fil_list(plates[nr - 1].get("fil"))
        if not fil:
            fil = _last_job_fil(store, item.get("model_id"), nr)
            if fil and plate.get("g"):  # Gramm der Platte (Schnitt guter Drucke), Aufteilung wie beim letzten Druck
                tot = sum(f["grams"] for f in fil)
                fil = [{**f, "grams": f["grams"] / tot * plate["g"]} for f in fil]
        if not fil:
            fil = _split(_g(plate.get("g")), plate.get("want") or plate.get("colors") or [])
        return _recolor(fil, plate.get("want") or [])
    if plates:  # ein Druck = eine Platte der Kalkulation (Schnitt)
        acc: dict[Key, float] = {}
        for p in plates:
            for f in _fil_list(p.get("fil")):
                acc[(f["type"], f["color"])] = acc.get((f["type"], f["color"]), 0.0) + f["grams"] / len(plates)
        fil = [{"type": k[0], "color": k[1], "grams": g} for k, g in acc.items()]
    if not fil:
        fil = _last_job_fil(store, item.get("model_id"), None)
    if not fil:
        s = item.get("stats") or {}
        fil = _split(_g(s.get("g") or item.get("est_g")), [])
    return fil


def stock(store: Store) -> dict[Key, float] | None:
    """Bestand aus allen angeschlossenen Quellen (None = keine Quelle angeschlossen)."""
    out: dict[Key, float] | None = None
    for src in STOCK_SOURCES:
        got = src(store)
        if got is None:
            continue
        out = out or {}
        for k, g in got.items():
            out[k] = out.get(k, 0.0) + g
    return out


def family(mtype: str) -> str:
    """Materialfamilie für den Bestand: PLA+, „PLA Matte“ → PLA; PETG-CF bleibt eigenes Material."""
    return re.split(r"[ +]", (mtype or "").strip().upper())[0]


def stock_groups(have: dict[Key, float] | None) -> dict[Key, float]:
    """Bestand grob wie „Ähnliche Töne zusammen“: (Materialfamilie, Farbwort) → Gramm. Drucker melden selten
    exakt denselben Farbcode wie die Rolle in der Filament-Datenbank."""
    out: dict[Key, float] = {}
    for (mt, col), g in (have or {}).items():
        k = (family(mt), color_word(col) if col else "")
        out[k] = out.get(k, 0.0) + g
    return out


def stock_for(groups: dict[Key, float], mtype: str, col: str) -> float | None:
    if not col:
        return None
    w = color_word(col)
    if not family(mtype):  # Material unbekannt: alle Rollen dieser Farbe
        return sum(g for (_f, cw), g in groups.items() if cw == w)
    return groups.get((family(mtype), w), 0.0)


def _peak(iv: list[tuple[float, float, str]]) -> int:
    """Höchstzahl verschiedener Drucker gleichzeitig (Intervalle start, ende, drucker)."""
    ev = sorted([(s, 1, p) for s, _e, p in iv] + [(en, -1, p) for _s, en, p in iv], key=lambda x: (x[0], x[1]))
    cur: dict[str, int] = {}
    best = 0
    for _ts, dlt, p in ev:
        cur[p] = cur.get(p, 0) + dlt
        best = max(best, sum(1 for v in cur.values() if v > 0))
    return best


def _job_fil(job_materials: Any) -> list[dict[str, Any]]:
    try:
        return _fil_list(json.loads(job_materials) if isinstance(job_materials, str) else job_materials)
    except (ValueError, TypeError):
        return []


def _merge_similar(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ähnliche Töne (gleiches Material + gleiches Farbwort, z. B. zwei Weiß) zu einer Zeile. Spulen = Summe je Ton,
    weil zwei verschiedene Töne trotzdem zwei Spulen sind; Farbe der Zeile = der meistgebrauchte Ton."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for x in rows:
        groups.setdefault((x["type"], color_word(x["color"]) if x["color"] else ""), []).append(x)
    out = []
    for g in groups.values():
        if len(g) == 1:
            out.append({**g[0], "shades": [(g[0]["color"], g[0]["total"])], "parts": [g[0]]})
            continue
        g = sorted(g, key=lambda y: -y["total"])
        m = {**g[0], "src": [s for y in g for s in y["src"]], "shades": [(y["color"], y["total"]) for y in g], "parts": g,
             "parallel": max(y["parallel"] for y in g), "spools": sum(y["spools"] for y in g if y["soon"] > 0)}
        for k in ("soon", "later", "ideas", "total", "n_ideas"):
            m[k] = sum(y[k] for y in g)
        out.append(m)
    return out


def estimate(store: Store, days: int = DEFAULT_DAYS, parallel: bool = True, with_ideas: bool = True,
             now: float | None = None, similar: bool = True) -> dict[str, Any]:
    from . import ideas as _ideas
    from . import printplan as _pp

    now = now or time.time()
    t1 = now + days * 86400
    d = _pp.build(store, now, t1, now, {}, with_fil=True)
    rows: dict[Key, dict[str, Any]] = {}

    def row(k: Key) -> dict[str, Any]:
        return rows.setdefault(k, {"type": k[0], "color": k[1], "soon": 0.0, "later": 0.0, "ideas": 0.0,
                                   "iv": [], "src": [], "n_ideas": 0})

    names = {r["key"]: r["name"] for r in d["rows"]}
    for r in d["rows"]:
        for b in r["bars"]:
            if b["kind"] == "run" and b.get("job"):
                jr = store._conn.execute("SELECT materials FROM jobs WHERE id = ?", (b["job"],)).fetchone()
                for f in _job_fil(jr["materials"] if jr else None):  # hängt schon im Drucker: nur für „gleichzeitig“
                    row((f["type"], f["color"]))["iv"].append((now, b["e"], r["key"]))
            if b["kind"] != "plan":
                continue
            soon = b["s"] < t1
            for f in b.get("fil") or []:
                x = row((f["type"], f["color"]))
                x["soon" if soon else "later"] += f["grams"]
                if soon:
                    x["iv"].append((b["s"], b["e"], r["key"]))
                x["src"].append({"order": b["order"], "oid": b["oid"], "name": b["name"], "g": f["grams"],
                                 "printer": names.get(r["key"], r["key"]), "s": b["s"], "soon": soon})
    no_fil = sum(1 for r in d["rows"] for b in r["bars"] if b["kind"] == "plan" and not b.get("fil"))
    for p in d.get("unplanned") or []:
        no_fil += 0 if p.get("fil") else 1
        for f in p.get("fil") or []:
            x = row((f["type"], f["color"]))
            x["later"] += f["grams"]
            x["src"].append({"order": p["order"], "oid": p["oid"], "name": p["name"], "g": f["grams"], "printer": None,
                             "s": None, "soon": False})
    if with_ideas:
        for it in _ideas.all_ideas(store):
            dd = it.get("data")
            if not dd:
                continue
            for f in _ideas.filaments(dd):
                x = row((_mat(f["type"]), _hex(f["color"])))
                x["ideas"] += _g(f["grams"])
                x["n_ideas"] += 1
                x["src"].append({"idea": it["id"], "name": it.get("title") or it.get("url") or t("Idee"), "g": _g(f["grams"])})
    have = stock(store)
    out = []
    for k, x in rows.items():
        need = x["soon"] + x["later"] + x["ideas"]
        if need <= 0:
            continue
        par = _peak(x.pop("iv")) if parallel else 0
        x["parallel"] = par
        x["spools"] = max(par, math.ceil((x["soon"] or need) / SPOOL_G))
        x["total"] = need
        out.append(x)
    out = _merge_similar(out) if similar else [{**x, "shades": [(x["color"], x["total"])], "parts": [x]} for x in out]
    grp = stock_groups(have)
    for x in out:  # Bestand je Farbwort: bei getrennten Tönen steht er an jedem Ton derselben Farbe
        x["stock"] = stock_for(grp, x["type"], x["color"]) if have is not None else None
    out.sort(key=lambda x: (-x["soon"], -x["later"], -x["ideas"]))
    return {"rows": out, "days": days, "parallel": parallel, "ideas": with_ideas, "stock": have is not None,
            "missing": d.get("missing", 0), "paused": d.get("paused", 0), "no_fil": no_fil,
            "sum": {k: sum(x[k] for x in out) for k in ("soon", "later", "ideas")}}


HOLD_KEY = "fm_hold"  # {"PLA|Blau": {"mode": "later"|"demand", "stock": g, "planned": g, "until": ts|0, "at": ts}}


def holds(store: Store) -> dict[str, dict[str, Any]]:
    try:
        d = json.loads(store.settings().get(HOLD_KEY) or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def set_hold(store: Store, key: str, mode: str, stock: float = 0.0, planned: float = 0.0, days: int = 0,
             now: float | None = None) -> None:
    """„Später“ (kommt von selbst wieder) oder „nur bei Bedarf“ (nur feste Aufträge warnen); mode „clear“ nimmt zurück."""
    now = now or time.time()
    d = holds(store)
    if mode in ("later", "demand") and "|" in key:
        d[key] = {"mode": mode, "stock": round(stock, 1), "planned": round(planned, 1),
                  "until": now + days * 86400 if mode == "later" and days > 0 else 0, "at": now}
    else:
        d.pop(key, None)
    store.set_setting(HOLD_KEY, json.dumps(d, ensure_ascii=False))


def held(h: dict[str, Any] | None, w: dict[str, Any], now: float) -> bool:
    """Ist eine reine Verbrauchs-Warnung (state „reorder“) zurückgestellt? Aufträge schlagen immer durch:
    mehr fester Bedarf als beim Zurückstellen, oder der Bestand sinkt weiter, oder die Zeit ist um."""
    if not h or w["state"] != "reorder":
        return False
    if h.get("mode") == "demand":
        return True
    if w["planned"] > float(h.get("planned") or 0) + 1:
        return False
    if w["stock"] < float(h.get("stock") or 0) - 5:
        return False
    until = float(h.get("until") or 0)
    return not (until and now >= until)


def reorder(store: Store, est: dict[str, Any]) -> list[dict[str, Any]]:
    """Nachbestell-Warnungen je (Materialfamilie, Farbwort) aus Filametrics-Bestand, Verbrauch der letzten Wochen
    und dem, was offene Aufträge verplanen. Ideen zählen nicht (noch nicht beschlossen).

    * ``missing``: Bestand reicht nicht einmal für die nächsten Tage laut Zeitplan.
    * ``short``: reicht nicht für alle offenen Aufträge.
    * ``reorder``: nach den Aufträgen bleibt weniger als die Vorwarnzeit (Verbrauch pro Tag) oder der Mindestbestand.
    * ``rolls``: laut Zeitstrahl drucken mehrere Drucker gleichzeitig diese Farbe, es gibt aber weniger Rollen
      (mit mindestens 100 g Rest).
    Farben, die nie gebraucht werden (kein Verbrauch, nichts verplant), warnen nie."""
    from . import filametrics as _fm

    if not _fm.connected(store):
        return []
    grp = _fm.groups(store)
    need: dict[Key, dict[str, Any]] = {}
    for x in est.get("rows") or []:
        if not x["color"] or not family(x["type"]) or x["soon"] + x["later"] + x["ideas"] <= 0:
            continue
        k = (family(x["type"]), color_word(x["color"]))
        n = need.setdefault(k, {"soon": 0.0, "all": 0.0, "parallel": 0, "src": [], "ideas": 0.0})
        n["src"] += x.get("src") or []
        n["ideas"] += x["ideas"]
        if x["soon"] + x["later"] <= 0:
            continue
        n["soon"] += x["soon"]
        n["all"] += x["soon"] + x["later"]
        n["parallel"] = max(n["parallel"], x.get("parallel") or 0)
    lead, low = _fm.lead_days(store), _fm.min_g(store)
    out = []
    for k in set(grp) | set(need):
        if not k[0] or not k[1]:
            continue
        g = grp.get(k) or {}
        have, per_month = g.get("g", 0.0), g.get("per_month", 0.0)
        n = need.get(k) or {"soon": 0.0, "all": 0.0, "parallel": 0, "src": [], "ideas": 0.0}
        if per_month <= 0 and n["all"] <= 0:
            continue
        rolls_ok = _fm.usable(g) if g else 0
        rest = have - n["all"]
        daily = per_month / 30
        reach = max(0.0, rest) / daily if daily > 0 else None
        if have < n["soon"]:
            state = "missing"
        elif rest < 0:
            state = "short"
        elif n["parallel"] > 1 and rolls_ok < n["parallel"]:
            state = "rolls"
        elif (reach is not None and reach < lead) or rest < low:
            state = "reorder"
        else:
            continue
        brands = sorted(g.get("brands", {}).items(), key=lambda b: -b[1])
        buy_g = max(0.0, n["all"] + max(lead * daily, float(low)) - have)  # Aufträge + Vorwarnzeit (oder Mindestbestand) abdecken
        buy = max(1, math.ceil(buy_g / SPOOL_G - 0.15), (n["parallel"] - rolls_ok) if state == "rolls" else 0)
        out.append({"type": k[0], "word": k[1], "color": g.get("color") or _word_color(est, k), "stock": have, "buy_rolls": buy,
                    "n": g.get("n", 0), "per_month": per_month, "soon": n["soon"], "planned": n["all"], "rest": rest,
                    "reach": reach, "state": state, "brands": [b for b, _ in brands], "parallel": n["parallel"],
                    "rolls_ok": rolls_ok, "src": n["src"], "ideas": n["ideas"]})
    hd, now = holds(store), time.time()
    out = [w for w in out if not held(hd.get(f'{w["type"]}|{w["word"]}'), w, now)]
    rank = {"missing": 0, "short": 1, "rolls": 2, "reorder": 3}
    out.sort(key=lambda x: (rank[x["state"]], x["reach"] if x["reach"] is not None else 9e9, x["rest"]))
    return out


def _word_color(est: dict[str, Any], k: Key) -> str:
    for x in est.get("rows") or []:
        if x["color"] and (family(x["type"]), color_word(x["color"])) == k:
            return x["color"]
    return ""


ST_COL = {"missing": "var(--bad,#d0453a)", "short": "var(--bad,#d0453a)", "rolls": "var(--warn,#c8851a)",
          "reorder": "var(--warn,#c8851a)"}


def st_text(w: dict[str, Any], days: int) -> str:
    if w["state"] == "missing":
        return t("fehlt {g} in {n} Tagen", g=fmt_num(w["soon"] - w["stock"], 0, "g"), n=days)
    if w["state"] == "short":
        return t("fehlt {g} für alle Aufträge", g=fmt_num(-w["rest"], 0, "g"))
    if w["state"] == "rolls":
        return t("{n} Rollen gleichzeitig, {have} da", n=w["parallel"], have=w["rolls_ok"])
    return t("nachbestellen")


def _per_month(g: float) -> str:
    return t("Ø {g} pro Monat", g=fmt_num(g / 1000, 1, "kg") if g >= 1000 else fmt_num(g, 0, "g"))


def src_lines(src: list[dict[str, Any]], limit: int = 12) -> list[str]:
    """Woher der Bedarf kommt: eine Zeile je Platte/Idee (Gramm, Auftrag, Drucker + Zeitpunkt)."""
    src = sorted(src, key=lambda y: (0 if y.get("soon") else 1 if "oid" in y else 2, y.get("s") or 0))
    lines = []
    for y in src[:limit]:
        if "idea" in y:
            lines.append(f'<span class="g">{_gfmt(y["g"])}</span><span>💡 <a href="ideas">{e(y["name"])}</a></span>')
        else:
            when = f'{e(y["printer"])} · {e(_when(y["s"]))}' if y.get("printer") else e(t("ohne Zeitplan"))
            lines.append(f'<span class="g">{_gfmt(y["g"])}</span><span>📋 <a href="order?id={y["oid"]}">{e(y["order"])}</a> · {e(y["name"])}</span>'
                         f'<span class="w">{when}</span>')
    if len(src) > limit:
        lines.append(f'<span class="w">{e(t("… und {n} weitere", n=len(src) - limit))}</span>')
    return lines


def hold_buttons(w: dict[str, Any], back: str) -> str:
    """Zurückstellen-Knöpfe einer Nachbestell-Karte (nur reine Verbrauchs-Warnungen; Aufträge schlagen immer durch)."""
    if w["state"] != "reorder":
        return ""

    def hf(label: str, mode: str, days_: int = 0, title: str = "") -> str:
        return (f'<form method="post" action="filament/hold" style="display:inline"><input type="hidden" name="back" value="{e(back)}">'
                f'<input type="hidden" name="key" value="{e(w["type"])}|{e(w["word"])}"><input type="hidden" name="mode" value="{mode}">'
                f'<input type="hidden" name="days" value="{days_}"><input type="hidden" name="stock" value="{w["stock"]:.0f}">'
                f'<input type="hidden" name="planned" value="{w["planned"]:.0f}">'
                f'<button type="submit" class="btn sm" title="{e(title)}">{e(label)}</button></form>')
    return (f'<div class="fnhold">{hf("💤 " + t("Später"), "later", 0, t("Kommt wieder, sobald ein Auftrag es braucht oder der Bestand weiter sinkt"))}'
            f'{hf("💤 " + t("30 Tage"), "later", 30)}{hf("💤 " + t("90 Tage"), "later", 90)}'
            f'{hf(t("Nur bei Bedarf"), "demand", 0, t("Warnt nur noch, wenn ein fester Auftrag es braucht"))}</div>')


def warn_card(w: dict[str, Any], days: int, back: str = "filament?tab=stock", listed: set[str] | None = None, extra: str = "") -> str:
    col = w["color"]
    sw = f'<span class="fnsw{"" if col else " fnnc"}" style="{"background:" + e(col) if col else ""}"></span>'
    sub = " · ".join(v for v in (w["type"], ", ".join(w["brands"][:3])) if v)
    kv = [f'📦 <b>{_gfmt(w["stock"])}</b> ({e(tn(w["n"], "{n} Rolle", "{n} Rollen"))})']
    if w["planned"] > 0:
        kv.append(f'📋 {_gfmt(w["planned"])} {e(t("verplant"))}')
    if w.get("ideas", 0) > 0:
        kv.append(f'💡 +{_gfmt(w["ideas"])} {e(t("aus Ideen (nicht fix)"))}')
    if w["per_month"] > 0:
        kv.append(e(_per_month(w["per_month"])))
    if w["reach"] is not None and w["state"] == "reorder":
        kv.append(f'<b>{e(t("reicht ~{n} Tage", n=int(w["reach"])))}</b>')
    if extra:
        kv.append(extra)
    why = ""
    fixed = [y for y in w.get("src") or [] if "idea" not in y]
    idea = [y for y in w.get("src") or [] if "idea" in y]
    if fixed or idea:
        body = "".join(f"<div>{ln}</div>" for ln in src_lines(fixed))
        if idea:
            body += (f'<div class="w">💡 {e(t("Ideen, noch nicht fix – zählen nicht für die Warnung:"))}</div>'
                     + "".join(f"<div>{ln}</div>" for ln in src_lines(idea)))
        body += f'<div class="w">{e(t("Zählt alle offenen Aufträge, nicht nur die nächsten {n} Tage.", n=days))}</div>'
        why = (f'<details class="fnwhy"><summary>{e(t("Wofür? ({n} Posten)", n=len(fixed) + len(idea)))}</summary>'
               f'<div class="fnsrc">{body}</div></details>')
    why += hold_buttons(w, back)
    if listed is not None:
        why += (f'<div class="fnhold"><a class="btn sm" href="filament?tab=shop">🛒 {e(t("Auf der Einkaufsliste"))}</a></div>'
                if f'{w["type"]}|{w["word"]}' in listed else
                f'<div class="fnhold"><form method="post" action="filament/shop" style="display:inline"><input type="hidden" name="do" value="auto">'
                f'<input type="hidden" name="back" value="{e(back)}"><input type="hidden" name="key" value="{e(w["type"])}|{e(w["word"])}">'
                f'<button type="submit" class="btn sm">🛒 {e(t("Vormerken"))} ({e(tn(w["buy_rolls"], "{n} Rolle", "{n} Rollen"))})</button></form></div>')
    return (f'<div class="fnrc" style="--st:{ST_COL[w["state"]]}">{sw}<span class="hd"><b>{e(t(w["word"]))}</b>'
            f'<small>{e(sub)}</small><span class="fnst">{e(st_text(w, days))}</span></span>'
            f'<span class="kv">{" · ".join(kv)}</span>{why}</div>')


def hold_panel(store: Store, back: str) -> str:
    """Zurückgestellte Warnungen verwalten: Liste mit Rücknahme, dazu „nur bei Bedarf“ für ein beliebiges Filament."""
    from . import filametrics as _fm
    from .ui import fmt_ts

    hd = holds(store)
    rows = []

    def form(act: str, key: str, label: str, mode: str = "") -> str:
        return (f'<form method="post" action="filament/hold" style="display:inline"><input type="hidden" name="back" value="{e(back)}">'
                f'<input type="hidden" name="key" value="{e(key)}"><input type="hidden" name="mode" value="{mode or act}">'
                f'<button type="submit" class="btn sm">{e(label)}</button></form>')

    for key, h in sorted(hd.items()):
        typ, _, word = key.partition("|")
        if h.get("mode") == "demand":
            what = t("nur bei Bedarf (warnt nur durch feste Aufträge)")
        else:
            until = float(h.get("until") or 0)
            what = (t("später, bis {when}", when=fmt_ts(until)) if until else t("später, bis der Bestand weiter sinkt")) \
                + " " + t("oder ein Auftrag mehr braucht")
        rows.append(f'<div class="fhr"><b>{e(t(word))}</b> <small>{e(typ)}</small><span class="w">{e(what)}</span>'
                    f'{form("clear", key, "↩ " + t("Zurücknehmen"))}</div>')
    opts = []
    for g in sorted(_fm.groups(store).values(), key=lambda x: (x["type"], x["word"])):
        k = f'{g["type"]}|{g["word"]}'
        if g["word"] and g["g"] > 0 and k not in hd:
            opts.append(f'<option value="{e(k)}">{e(t(g["word"]))} · {e(g["type"])}</option>')
    add = ""
    if opts:
        add = (f'<form method="post" action="filament/hold" class="fhadd"><input type="hidden" name="back" value="{e(back)}">'
               f'<input type="hidden" name="mode" value="demand"><select name="key">{"".join(opts)}</select>'
               f'<button type="submit" class="btn sm">{e(t("Nur bei Bedarf nachbestellen"))}</button></form>')
    if not rows and not add:
        return ""
    return (f'<details class="fnhp"{" open" if rows else ""}><summary>💤 {e(t("Zurückgestellt und „nur bei Bedarf“"))} ({len(rows)})</summary>'
            f'<div class="fhl">{"".join(rows) or "<p class=muted>" + e(t("Nichts zurückgestellt.")) + "</p>"}{add}</div>'
            f'<p class="fnnote">{e(t("Eine Warnung kommt immer zurück, wenn ein fester Auftrag mehr braucht als vorhanden oder der Bestand seit dem Zurückstellen weiter sinkt."))}</p></details>')


def reorder_hint(store: Store, warn: list[dict[str, Any]]) -> str:
    """Kurzer Hinweis mit Link zu Filament → Einkauf (dort stehen die Nachbestell-Karten, nur an einer Stelle)."""
    from . import shoplist as _sl

    n = len(warn) + len(_sl.load(store))
    if not n:
        return ""
    txt = tn(len(warn), "{n} Farbe nachbestellen", "{n} Farben nachbestellen") if warn else t("Einkaufsliste ansehen")
    return f'<p class="fnok"><a href="filament?tab=shop">🛒 {e(txt)} →</a></p>'


def fm_bar(store: Store, back: str, fm_msg: str | None, fm_check: bool) -> str:
    """Zeile mit Stand der Filametrics-Daten (Punkt: wird geprüft / aktuell / alt / Fehler) und Knopf „Jetzt abgleichen“."""
    from . import filametrics as _fm
    from .ui import DEMO, fmt_ts

    err = _fm.last_error(store)
    if fm_check:
        cls, state = "chk", e(t("Wird geprüft …"))
    elif err:
        cls, state = "err", e(_fm.error_text(str(err.get("code") or err.get("status") or "")))
    elif time.time() - _fm.last_check(store) < 15 * 60 or fm_msg == "ok":
        cls, state = "ok", e(t("Aktuell · geprüft {when}", when=fmt_ts(_fm.last_check(store))))
    else:
        cls, state = "old", e(t("Stand von {when}", when=fmt_ts(_fm.last_check(store))))
    state = f'<span class="fnlive {cls}" title="{e(t("Bestand aus Filametrics"))}"><i></i><span>{state}</span></span>'
    btn = ("" if DEMO.get() else
           f'<form method="post" action="filametrics/sync" style="display:inline"><input type="hidden" name="back" value="{e(back)}">'
           f'<button type="submit" class="btn sm">↻ {e(t("Jetzt abgleichen"))}</button></form>')
    return (f'<div class="fnfm"{" data-check=1" if fm_check else ""}>📦 {state}{btn}'
            f'<a href="settings#filametrics" class="muted">{e(t("Einstellungen"))}</a></div>')


def head(store: Store, on: str) -> str:
    from . import filametrics as _fm
    from .ui import page_head

    n = len([r for r in _fm.rolls(store) if (r.get("g") or 0) > 0]) if _fm.connected(store) else 0
    from . import fmbook as _fb

    show_book = _fb.mode(store) != "off" or bool(_fb.entries(store, limit=1))
    asks = _fb.count(store)
    from . import shoplist as _sl

    shop_n = _sl.open_count(store)
    seg = (f'<span class="iseg"><a href="filament?tab=stock" class="{"on" if on == "stock" else ""}">📦 {e(t("Bestand"))}'
           + (f"<i>{n}</i>" if n else "") + '</a>'
           f'<a href="filament?tab=need" class="{"on" if on == "need" else ""}">📋 {e(t("Bedarf"))}</a>'
           f'<a href="filament?tab=shop" class="{"on" if on == "shop" else ""}">🛒 {e(t("Einkauf"))}'
           + (f"<i>{shop_n}</i>" if shop_n else "") + '</a>'
           + (f'<a href="filament?tab=book" class="{"on" if on == "book" else ""}">⚖ {e(t("Abbuchen"))}'
              + (f"<i>{asks}</i>" if asks else "") + '</a>' if show_book else "")
           + f'<a href="filament?tab=labels" class="{"on" if on == "labels" else ""}">🏷 {e(t("Etiketten"))}</a>' + '</span>')
    return page_head(t("Filament"), "", mid=seg).replace("<h1>", '<h1 class="hx">', 1)


# ---- Seite ------------------------------------------------------------------

CSS = """
.fnbar{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;margin:12px 0 16px}
.fnbar .chips{display:flex;gap:6px;flex-wrap:wrap}
.fnbar .chips a{display:inline-flex;align-items:center;height:32px;padding:0 12px;border:1px solid var(--line);border-radius:999px;
 background:var(--card);color:var(--fg);font-size:14px;font-weight:600;text-decoration:none;white-space:nowrap}
.fnbar .chips a.on{background:var(--accent);border-color:var(--accent);color:var(--bg)}
.fntg{display:inline-flex;align-items:center;gap:6px;font-size:14px;color:var(--muted);text-decoration:none;white-space:nowrap}
.fntg i{width:30px;height:18px;border-radius:9px;background:var(--line);position:relative;transition:.15s;flex:0 0 auto}
.fntg i::after{content:"";position:absolute;left:2px;top:2px;width:14px;height:14px;border-radius:50%;background:var(--card);transition:.15s}
.fntg.on i{background:var(--accent)}.fntg.on i::after{left:14px}.fntg.on{color:var(--fg)}
.fnhero{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px 18px;margin-bottom:18px}
.fnhero .top{display:flex;flex-wrap:wrap;gap:6px 28px;align-items:baseline}
.fnhero .big{font-size:30px;font-weight:800;letter-spacing:-.5px}
.fnhero .big small{font-size:14px;font-weight:600;color:var(--muted);margin-left:8px;letter-spacing:0}
.fnhero .kv{color:var(--muted);font-size:14px}.fnhero .kv b{color:var(--fg);font-size:16px;margin-left:4px}
.fnband{display:flex;height:22px;border-radius:999px;overflow:hidden;margin-top:14px;background:var(--line);gap:2px}
.fnband span{display:block;min-width:4px;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 14%,transparent)}
.fnband span:first-child{border-radius:999px 0 0 999px}.fnband span:last-child{border-radius:0 999px 999px 0}
.fnband span.fnnc,.fnsw.fnnc,.fnseg.fnnc{background:repeating-linear-gradient(45deg,var(--line) 0 4px,var(--card) 4px 8px)!important}
.fnsec{font-size:13px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;margin:18px 2px 8px}
.fnt{display:flex;flex-direction:column;gap:8px}
.fnt details{background:var(--card);border:1px solid var(--line);border-radius:14px;transition:border-color .15s}
.fnt details[open]{border-color:color-mix(in srgb,var(--fc,var(--accent)) 55%,var(--line))}
.fnt summary{display:grid;grid-template-columns:40px minmax(130px,210px) 1fr 124px;gap:6px 16px;align-items:center;padding:12px 16px;list-style:none;cursor:pointer}
.fnt summary::-webkit-details-marker{display:none}
.fnsw{width:36px;height:36px;border-radius:50%;position:relative;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 22%,transparent),0 1px 3px rgba(0,0,0,.18)}
.fnsw:before{content:"";position:absolute;inset:4px;border-radius:50%;background:repeating-radial-gradient(circle,transparent 0 2px,rgba(0,0,0,.07) 2px 3px)}
.fnsw:after{content:"";position:absolute;inset:12px;border-radius:50%;background:var(--card);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 20%,transparent)}
.fnn{min-width:0;display:flex;flex-direction:column;line-height:1.25}
.fnn b{font-size:16px}.fnn small{color:var(--muted);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fnm{min-width:0}
.fntones{display:flex!important;flex-direction:column;align-items:stretch!important;gap:6px;padding-bottom:8px;margin-bottom:4px;border-bottom:1px dashed var(--line)}
.fntone{display:grid!important;grid-template-columns:22px minmax(120px,260px) 1fr auto;gap:10px;align-items:center}
.fntone small{color:var(--muted)}.fntone .fnsp{justify-self:end;grid-row:1;grid-column:4}.fntn{white-space:nowrap}.fntone .v{color:var(--muted)}.fntone .v b{color:var(--fg)}
.fnsw.sm{width:20px;height:20px}.fnsw.sm:before{inset:2px}.fnsw.sm:after{inset:7px}
.fndot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:2px;vertical-align:-1px;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 25%,transparent)}
.fntrack{display:flex;height:12px;border-radius:999px;background:color-mix(in srgb,var(--line) 60%,transparent);overflow:hidden}
.fnseg{display:block;height:100%;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 14%,transparent)}
.fnseg.l{opacity:.45}
.fnseg.i{background-image:repeating-linear-gradient(135deg,transparent 0 4px,color-mix(in srgb,var(--card) 70%,transparent) 4px 7px)!important;opacity:.7}
.fnlbl{display:flex;flex-wrap:wrap;gap:2px 14px;margin-top:5px;font-size:13px;color:var(--muted)}
.fnlbl b{color:var(--fg)}.fnlbl .lg{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;vertical-align:0}
.fnsp{display:flex;align-items:center;gap:3px;justify-content:flex-end;min-width:72px}
.fnsp .sp{width:16px;height:16px;border-radius:50%;position:relative;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 28%,transparent)}
.fnsp .sp:after{content:"";position:absolute;inset:5px;border-radius:50%;background:var(--card)}
.fnsp em{font-style:normal;font-weight:700;font-size:13px;margin-left:3px}
.fnsp .par{white-space:nowrap;margin-left:6px;font-size:12px;font-weight:700;padding:2px 7px;border-radius:999px;color:var(--warn,#b86e00);
 background:color-mix(in srgb,var(--warn,#e8a23a) 16%,transparent)}
.fnst{font-size:13px;color:var(--muted);text-align:right}
.fnsrc{margin:0 16px 12px;padding-top:10px;border-top:1px dashed var(--line);font-size:13px;display:flex;flex-direction:column;gap:5px}
.fnsrc div{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.fnsrc a{color:var(--fg);font-weight:600}.fnsrc .g{font-weight:700;min-width:52px;text-align:right}
.fnsrc .w{color:var(--muted)}
.fnidea summary{padding:9px 16px}.fnidea .fnsw{width:28px;height:28px}.fnidea .fnsw:after{inset:9px}
.fnnote{color:var(--muted);font-size:13px;margin-top:16px;line-height:1.5}
.fnnote a{color:var(--fg)}
.fnfm{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin:-4px 2px 12px;font-size:13.5px;color:var(--muted)}
.fnfm a{font-size:13px}
.fnlive{display:inline-flex;align-items:center;gap:6px;font-weight:600}
.fnlive i{width:9px;height:9px;border-radius:50%;background:var(--muted);flex:0 0 auto}
.fnlive.ok i{background:var(--ok,#2e9e5b)}.fnlive.old i{background:var(--warn,#c8851a)}.fnlive.err i{background:var(--bad,#d0453a)}
.fnlive.chk i{border:2px solid var(--accent);border-right-color:transparent;background:none;width:8px;height:8px;animation:fnspin .8s linear infinite}
@keyframes fnspin{to{transform:rotate(360deg)}}
.fnro{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr));gap:8px;margin-bottom:6px}
.fnrc{display:grid;grid-template-columns:30px 1fr;gap:2px 12px;align-items:center;background:var(--card);border:1px solid var(--line);
 border-left:4px solid var(--st);border-radius:12px;padding:10px 12px}
.fnrc .fnsw{width:30px;height:30px;grid-row:1/3}.fnrc .fnsw:after{inset:10px}
.fnrc .hd{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap;min-width:0}.fnrc .hd b{font-size:15px}
.fnrc .hd small{color:var(--muted);font-size:12px}
.fnrc .fnwhy{grid-column:1/-1;margin-top:6px}.fnwhy summary{cursor:pointer;font-size:12px;color:var(--muted)}
.fnwhy .fnsrc{margin:6px 0 0;padding-top:8px}
.fnrc .kv{font-size:13px;color:var(--muted);line-height:1.45}.fnrc .kv b{color:var(--fg)}
.fnst{display:inline-block;font-size:12px;font-weight:700;padding:1px 8px;border-radius:999px;color:var(--st);
 background:color-mix(in srgb,var(--st) 14%,transparent);white-space:nowrap}
.fnok{color:var(--muted);font-size:14px;margin:0 2px 6px}
.fnlbl .fnst{margin-left:2px}
@media (max-width:700px){
 .fnt summary{grid-template-columns:36px 1fr auto;padding:10px 12px;gap:8px 12px}
 .fnm{grid-column:1/-1}.fnt summary>.fnsp{grid-row:1;grid-column:3;min-width:0}.fnsw{width:32px;height:32px}.fnsw:after{inset:11px}
 .fnsrc div{display:grid;grid-template-columns:48px 1fr;gap:0 8px}
 .fntone{grid-template-columns:22px 1fr auto!important}.fntone .v{grid-column:2/-1}.fntone .fnsp{grid-column:3}.fnsrc .w{grid-column:2}.fnsrc .g{min-width:0}
 .fnhero .big{font-size:26px}.fnsrc{margin:0 12px 10px}}
"""


def _gfmt(g: float) -> str:
    if g <= 0:
        return '<span class="fnz">–</span>'
    return e(fmt_num(g / 1000, 2, "kg")) if g >= 1000 else e(fmt_num(g, 0, "g"))


def _when(ts: float | None) -> str:
    from .ui import fmt_date

    return fmt_date(ts, "ts") if ts else t("ohne Zeitplan")


def _spool_icons(col: str, n: int) -> str:
    st = f' style="background:{e(col)}"' if col else ' class="sp fnnc"'
    one = f'<i class="sp"{st}></i>' if col else f'<i{st}></i>'
    return one * min(n, 4) + (f"<em>×{n}</em>" if n > 4 else "")


def page(store: Store, days: int = DEFAULT_DAYS, parallel: bool = True, with_ideas: bool = True, similar: bool = True,
         fm_msg: str | None = None, fm_check: bool = False) -> str:
    from . import ideas as _ideas
    from .plates import known_colors
    from .ui import layout, page_head

    days = days if days in HORIZONS else DEFAULT_DAYS
    r = estimate(store, days, parallel, with_ideas, similar=similar)
    fname = dict(known_colors(store))

    def q(**kw: Any) -> str:
        v = {"d": days, "par": int(parallel), "ideas": int(with_ideas), "sim": int(similar), **kw}
        return "filament?tab=need&" + "&".join(f"{k}={x}" for k, x in v.items())

    def toggle(on: bool, key: str, label: str, tip: str = "") -> str:  # wie „Vorjahr“ in der Statistik
        return (f'<a class="fntg{" on" if on else ""}" href="{q(**{key: 0 if on else 1})}" role="switch" title="{e(tip)}" '
                f'aria-checked="{"true" if on else "false"}"><i></i>{e(label)}</a>')

    chips = "".join(f'<a href="{q(d=n)}" class="{"on" if n == days else ""}">{e(t("{n} Tage", n=n))}</a>' for n in HORIZONS)
    bar = (f'<div class="fnbar"><span class="chips">{chips}</span>'
           + toggle(parallel, "par", t("Spulen pro Drucker"), t("Gleichzeitig auf mehreren Druckern = mehrere Spulen"))
           + toggle(similar, "sim", t("Ähnliche Töne zusammen"), t("z. B. zwei leicht verschiedene Weiß in einer Zeile"))
           + toggle(with_ideas, "ideas", t("Ideen zeigen")) + '</div>')

    def info(x: dict[str, Any]) -> tuple[str, str]:
        col = x["color"]
        nm = (fname.get(col) or "") if col else ""  # Filamentname früherer Drucke, z. B. „PLA Bambu PLA Basic“
        sub = nm.split(" ", 1)[1] if x["type"] and nm.upper().startswith(x["type"] + " ") else nm
        return color_name(col), " · ".join(v for v in (x["type"], sub) if v)

    s = r["sum"]
    planned = [x for x in r["rows"] if x["soon"] + x["later"] > 0]
    only_ideas = [x for x in r["rows"] if x["soon"] + x["later"] <= 0]
    band_key = "soon" if s["soon"] > 0 else "later"
    band = "".join(f'<span class="{"" if x["color"] else "fnnc"}" style="flex:{x[band_key]:.1f};'
                   f'{"background:" + x["color"] if x["color"] else ""}" title="{e(info(x)[0])} · {e(fmt_num(x[band_key], 0, "g"))}"></span>'
                   for x in sorted(planned, key=lambda y: -y[band_key]) if x[band_key] > 0)
    n_sp = sum(x["spools"] for x in planned if x["soon"] > 0)
    hero = (f'<div class="fnhero"><div class="top"><span class="big">{_gfmt(s["soon"])}<small>{e(t("in den nächsten {n} Tagen", n=days))}</small></span>'
            f'<span class="kv">{e(t("Farben"))}<b>{sum(1 for x in planned if x["soon"] > 0)}</b></span>'
            f'<span class="kv">{e(t("Spulen"))}<b>{n_sp}</b></span>'
            f'<span class="kv">{e(t("Danach"))}<b>{_gfmt(s["later"])}</b></span>'
            + (f'<span class="kv">💡 {e(t("Ideen"))}<b>{_gfmt(s["ideas"])}</b></span>' if with_ideas else "")
            + f'</div>{f"<div class=fnband>{band}</div>" if band else ""}</div>')

    mx = max([x["soon"] + x["later"] + (x["ideas"] if with_ideas else 0) for x in r["rows"]] or [1.0]) or 1.0
    from . import filametrics as _fm

    fm_on = _fm.connected(store)
    if fm_on:
        all_g = sum((ro.get("g") or 0) for ro in _fm.rolls(store))
        hero = hero.replace('</div><div class=fnband>', f'<span class="kv">📦 {e(t("Bestand"))}<b>{_gfmt(all_g)}</b></span></div><div class=fnband>', 1) \
            if "<div class=fnband>" in hero else hero.replace('</div></div>', f'<span class="kv">📦 {e(t("Bestand"))}<b>{_gfmt(all_g)}</b></span></div></div>', 1)
    warn = reorder(store, r) if fm_on else []
    warn_html = reorder_hint(store, warn) if fm_on else ""
    short = {(w["type"], w["word"]): w for w in warn if w["state"] in ("missing", "short", "rolls")}

    def row(x: dict[str, Any], idea_row: bool = False) -> str:
        col = x["color"]
        label, sub = info(x)
        bg = f"background:{e(col)}" if col else ""
        sw = f'<span class="fnsw{"" if col else " fnnc"}" style="{bg}"></span>'
        parts = x.get("parts") or [x]
        segs = "".join(f'<span class="fnseg {k}{"" if y["color"] else " fnnc"}" style="width:{y[f] / mx * 100:.2f}%;'
                       f'{"background:" + e(y["color"]) if y["color"] else ""}" title="{e(y["color"] or "")} · {e(fmt_num(y[f], 0, "g"))}"></span>'
                       for f, k in (("soon", "s"), ("later", "l"), ("ideas", "i")) for y in parts if y[f] > 0)
        lbl = []
        if x["soon"] > 0:
            lbl.append(f'<span><i class="lg" style="{bg}"></i><b>{_gfmt(x["soon"])}</b> {e(t("in {n} Tagen", n=days))}</span>')
        if x["later"] > 0:
            lbl.append(f'<span><i class="lg" style="{bg};opacity:.45"></i>{_gfmt(x["later"])} {e(t("danach"))}</span>')
        if x["ideas"] > 0:
            lbl.append(f'<span>💡 {_gfmt(x["ideas"])} {e(t("in Ideen"))}</span>')
        if r["stock"] and x["stock"] is not None:
            w = short.get((family(x["type"]), color_word(col))) if col else None
            chip = f' <span class="fnst" style="--st:{ST_COL[w["state"]]}">{e(st_text(w, days))}</span>' if w else ""
            lbl.append(f'<span>📦 {e(t("Bestand"))} <b>{_gfmt(x["stock"] or 0)}</b>{chip}</span>')
        if x["soon"] > 0:
            tip = t("{n} Drucker gleichzeitig laut Zeitstrahl", n=x["parallel"]) if x["parallel"] > 1 else t("Je angefangenes kg eine Spule")
            par = f'<span class="par">⇉ {x["parallel"]}</span>' if x["parallel"] > 1 else ""
            icons = "".join(_spool_icons(y["color"], y["spools"]) for y in parts if y["soon"] > 0) if len(parts) > 1 else _spool_icons(col, x["spools"])
            spools = f'<span class="fnsp" title="{e(tip)}">{icons}{par}</span>'
        else:
            spools = '<span class="fnsp"></span>'
        src = x["src"]
        lines = src_lines(src)
        if len(parts) > 1:
            tone = []
            for y in parts:
                nm = fname.get(y["color"]) or ""
                vals = " · ".join(v for v in (
                    f'<b>{_gfmt(y["soon"])}</b> {e(t("in {n} Tagen", n=days))}' if y["soon"] > 0 else "",
                    f'{_gfmt(y["later"])} {e(t("danach"))}' if y["later"] > 0 else "",
                    f'💡 {_gfmt(y["ideas"])}' if y["ideas"] > 0 else "") if v)
                spl = _spool_icons(y["color"], y["spools"]) if y["soon"] > 0 else ""
                tone.append(f'<div class="fntone"><span class="fnsw sm" style="background:{e(y["color"])}"></span>'
                            f'<span><b>{e(nm or color_name(y["color"]))}</b> <small>{e(y["color"])}</small></span>'
                            f'<span class="v">{vals}</span><span class="fnsp">{spl}</span></div>')
            lines = [f'<div class="fntones">{"".join(tone)}</div>'] + lines
        fc = f' style="--fc:{e(col)}"' if col else ""
        sh = x.get("shades") or []
        if len(sh) > 1:
            dots = "".join(f'<i class="fndot" style="background:{e(c)}" title="{e(c)} · {e(fmt_num(g, 0, "g"))}"></i>' if c else ""
                           for c, g in sh[:6])
            subh = (f"<small>{e(sub)}</small>" if sub else "") + f'<small class="fntn">{dots} {e(t("{n} Töne", n=len(sh)))}</small>'
        else:
            subh = f"<small>{e(sub)}</small>" if sub else ""
        return (f'<details class="{"fnidea" if idea_row else ""}"{fc}><summary>{sw}<span class="fnn"><b>{e(label)}</b>'
                f'{subh}</span>'
                f'<span class="fnm"><span class="fntrack">{segs}</span><span class="fnlbl">{"".join(lbl)}</span></span>{spools}</summary>'
                f'<div class="fnsrc">{"".join(ln if ln.startswith("<div class=") else f"<div>{ln}</div>" for ln in lines)}</div></details>')

    parts = []
    if planned:
        parts.append(f'<div class="fnsec">📋 {e(t("Aus Aufträgen"))}</div><div class="fnt">{"".join(row(x) for x in planned)}</div>')
    if only_ideas:
        parts.append(f'<div class="fnsec">💡 {e(t("Nur in Ideen"))}</div><div class="fnt">{"".join(row(x, True) for x in only_ideas)}</div>')
    body_rows = "".join(parts) or f'<p class="muted">{e(t("Keine offenen Aufträge oder Ideen mit Filament-Angaben."))}</p>'
    notes = []
    if r["no_fil"]:
        notes.append(t("{n} offene Platten ohne Filament-Angabe fehlen (keine Slicer-Datei, kein früherer Druck).", n=r["no_fil"]))
    if r["missing"]:
        notes.append(t("{n} offene Platten ohne Zeitschätzung zählen zu „Danach“.", n=r["missing"]))
    if r["paused"]:
        notes.append(t("⏸️ Wartende Aufträge ohne Datum zählen zu „Danach“."))
    notes.append(t("Grobe Schätzung aus Slicer-Daten, MakerWorld-Profilen und früheren Drucken. Reihenfolge und Drucker wie im Kalender → Drucker."))
    notes_html = [e(n) for n in notes]
    if fm_on:
        notes_html.append(e(t("Bestand aus Filametrics. Gleiche Farbe = gleiches Farbwort und Material (PLA+ zählt zu PLA).")))
    fm_html = fm_bar(store, q(), fm_msg, fm_check) if fm_on or fm_check else ""
    if not fm_on and not fm_check and not r["stock"]:
        notes_html.append(e(t("Bestand: noch nicht angebunden.")) + f' <a href="settings#filametrics">{e(t("Filametrics verbinden"))}</a>')
    body = f'{head(store, "need")}{bar}{fm_html}{hero}{warn_html}{body_rows}<p class="fnnote">{"<br>".join(notes_html)}</p>'
    return layout(t("Filament"), "filament", f"<style>{_ideas.CSS}{CSS}</style>{body}", FM_JS if fm_check else "")


# Filament-Seite: gespeicherten Stand sofort zeigen, im Hintergrund bei Filametrics nachfragen, bei Änderung neu laden
STOCK_JS = """
(function(){const q=document.getElementById('fsq');if(!q)return;const rows=[...document.querySelectorAll('.fsr')],secs=[...document.querySelectorAll('.fss')],none=document.getElementById('fsnone');
function go(){let n=0;rows.forEach(r=>{const ok=plMatch(r.dataset.q||'',q.value);r.hidden=!ok;if(ok)n++;});
 secs.forEach(s=>{s.hidden=![...s.querySelectorAll('.fsr')].some(r=>!r.hidden);});if(none)none.hidden=n>0||!q.value.trim();}
q.addEventListener('input',go);})();
"""
STOCK_CSS_SEARCH = ".fsfind{margin:14px 0 4px}.fsfind input{width:100%;max-width:380px;height:36px;border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--fg);padding:0 12px;font:inherit}.fsr[hidden],.fss[hidden]{display:none}"

FM_JS = """
(function(){const b=document.querySelector('.fnfm[data-check]');if(!b)return;const s=b.querySelector('.fnlive');
fetch('filametrics/check',{method:'POST'}).then(r=>r.json()).then(d=>{if(d.changed){location.reload();return}
s.className='fnlive '+(d.ok?'ok':'err');s.querySelector('span').textContent=d.text}).catch(()=>{s.className='fnlive err'})})();
"""


# ---- Tab Bestand ----------------------------------------------------------------

STOCK_CSS = """
.fsrl{position:relative;display:inline-block}.fsrl summary{cursor:pointer;list-style:none;text-decoration:underline dotted}
.fsrl summary::-webkit-details-marker{display:none}
.fsrl ul{position:absolute;right:0;top:calc(100% + 4px);z-index:20;margin:0;padding:6px 0;list-style:none;min-width:280px;max-width:90vw;
 background:var(--card);border:1px solid var(--line);border-radius:12px;box-shadow:0 8px 24px rgba(0,0,0,.18);text-align:left}
.fsrl li{display:flex;align-items:center;gap:8px;padding:5px 12px;font-size:13px;color:var(--fg)}.fsrl li span{flex:1}
.fsrl li .fnsw{width:12px;height:12px;flex:0 0 auto}.fmlink{text-decoration:none;font-weight:600}
.fsk{display:flex;flex-direction:column;gap:6px}
.fsr{display:grid;grid-template-columns:34px minmax(130px,230px) 1fr 150px;gap:4px 16px;align-items:center;background:var(--card);
 border:1px solid var(--line);border-radius:12px;padding:10px 14px}
.fsr .fnsw{width:32px;height:32px}.fsr .fnsw:after{inset:11px}
.fsr .v{font-size:13px;color:var(--muted);text-align:right;line-height:1.45}.fsr .v b{color:var(--fg);font-size:15px}
.fsr.idle{opacity:.75}
.fnhold{grid-column:1/-1;display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.fnhp{margin:14px 0;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px}
.fnhp summary{cursor:pointer;font-weight:600}.fhl{display:flex;flex-direction:column;gap:6px;margin-top:10px}
.fhr{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.fhr .w{color:var(--muted);font-size:13px;flex:1}
.fhadd{display:flex;gap:8px;flex-wrap:wrap;margin-top:6px}
.fsr .pr{font-size:12px;color:var(--muted)}
.fsbar{display:flex;height:10px;border-radius:999px;background:color-mix(in srgb,var(--line) 60%,transparent);overflow:hidden;gap:2px}
.fsbar span{display:block;height:100%;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 14%,transparent)}
.fsm{min-width:0}.fsm .fnlbl{margin-top:4px}
@media (max-width:700px){.fsr{grid-template-columns:32px 1fr auto;padding:9px 12px}.fsm{grid-column:1/-1}}
"""


def _roll_list(g: dict[str, Any]) -> str:
    """„n Rollen“ zum Aufklappen: jede Rolle mit Restgewicht und Link in die Filametrics-App."""
    from .filametrics import roll_link

    label = e(tn(g["n"], "{n} Rolle", "{n} Rollen"))
    items = sorted(g.get("items") or [], key=lambda x: -x["g"])
    if not items:
        return label
    lis = "".join(f'<li><i class="fnsw" style="background:{e(x["color"] or "transparent")}"></i><span>{e(x["label"] or "–")}</span>'
                  f'<b>{_gfmt(x["g"])}</b>{roll_link(x["id"])}</li>' for x in items)
    return f'<details class="fsrl"><summary>{label}</summary><ul>{lis}</ul></details>'


def stock_page(store: Store, fm_msg: str | None = None, fm_check: bool = False) -> str:
    """Filament → Bestand: alles, was da ist, pro Material und Farbe, mit Verbrauch und Reichweite."""
    from . import filametrics as _fm
    from . import ideas as _ideas
    from .ui import layout

    if not _fm.connected(store) and not fm_check:
        body = (head(store, "stock") + f'<div class="fnhero"><p style="margin:0">{e(t("Hier steht dein Filament-Bestand, sobald Filametrics verbunden ist: was da ist, wie schnell es weggeht und was du nachbestellen solltest."))}</p>'
                f'<p style="margin:10px 0 0"><a class="btn" href="settings#filametrics">{e(t("Filametrics verbinden"))}</a> '
                f'<a class="btn" href="filament?tab=need">📋 {e(t("Bedarf aus Aufträgen"))}</a></p></div>')
        return layout(t("Filament"), "filament", f"<style>{_ideas.CSS}{CSS}{STOCK_CSS}</style>{body}")
    grp = _fm.groups(store)
    est = estimate(store, DEFAULT_DAYS, True, False)
    warn = reorder(store, est)
    have = [g for g in grp.values() if g["g"] > 0]
    tot = sum(g["g"] for g in have)
    month = sum(g["per_month"] for g in grp.values())
    inp = sum(g["in_printer"] for g in have)
    band = "".join(f'<span style="flex:{g["g"]:.0f};background:{e(g["color"])}" title="{e(t(g["word"]) if g["word"] else "")} {e(g["type"])} · {e(fmt_num(g["g"], 0, "g"))}"></span>'
                   for g in sorted(have, key=lambda x: -x["g"]) if g["color"])
    hero = (f'<div class="fnhero"><div class="top"><span class="big">{_gfmt(tot)}<small>{e(t("auf Lager"))}</small></span>'
            f'<span class="kv">{e(t("Rollen"))}<b>{sum(g["n"] for g in have)}</b></span>'
            f'<span class="kv">{e(t("Farben"))}<b>{len({g["word"] for g in have if g["word"]})}</b></span>'
            f'<span class="kv">{e(t("Verbrauch"))}<b>{e(_per_month(month).replace("Ø ", ""))}</b></span>'
            + (f'<span class="kv">🖨 {e(t("In Druckern"))}<b>{_gfmt(inp)}</b></span>' if inp else "")
            + f'</div>{f"<div class=fnband>{band}</div>" if band else ""}</div>')
    mx = max([g["g"] for g in have] or [1.0])
    wmap = {(w["type"], w["word"]): w for w in warn}
    by_type: dict[str, list[dict[str, Any]]] = {}
    for g in sorted(have, key=lambda x: (-x["per_month"], -x["g"])):
        by_type.setdefault(g["type"] or t("Sonstiges"), []).append(g)
    secs = []
    for mt, rows in sorted(by_type.items(), key=lambda kv: -sum(g["g"] for g in kv[1])):
        lines = []
        for g in rows:
            col = g["color"]
            sw = f'<span class="fnsw{"" if col else " fnnc"}" style="{"background:" + e(col) if col else ""}"></span>'
            names = sorted(g["names"].items(), key=lambda x: -x[1])
            brands = sorted(g["brands"].items(), key=lambda x: -x[1])
            sub = " · ".join(v for v in (", ".join(b for b, _ in brands[:3]), names[0][0] if len(names) == 1 else
                                         t("{n} Sorten", n=len(names)) if names else "") if v)
            segs = "".join(f'<span style="width:{c / mx * 100:.2f}%;background:{e(cc)}"></span>'
                           for cc, c in sorted(g["colors"].items(), key=lambda x: -x[1]))
            lbl = []
            if g["per_month"] > 0:
                lbl.append(e(_per_month(g["per_month"])))
                reach = g["g"] / (g["per_month"] / 30)
                lbl.append(e(t("reicht ~{n} Tage", n=int(reach))) if reach < 365 else e(t("reicht über ein Jahr")))
            else:
                lbl.append(e(t("in 90 Tagen nicht benutzt")))
            if g["printers"]:
                lbl.append("🖨 " + e(", ".join(sorted(g["printers"]))))
            w = wmap.get((g["type"], g["word"]))
            if w:
                lbl.append(f'<span class="fnst" style="--st:{ST_COL[w["state"]]}">{e(st_text(w, DEFAULT_DAYS))}</span>')
            hay = _search.haystack(g["type"], g["word"], t(g["word"]) if g["word"] else "", *sorted(g.get("q") or ()))
            lines.append(f'<div class="fsr{"" if g["per_month"] > 0 else " idle"}" data-q="{e(hay)}">{sw}<span class="fnn"><b>{e(t(g["word"]) if g["word"] else t("Farbe offen"))}</b>'
                         f'<small>{e(sub)}</small></span><span class="fsm"><span class="fsbar">{segs}</span>'
                         f'<span class="fnlbl">{" · ".join(f"<span>{x}</span>" for x in lbl)}</span></span>'
                         f'<span class="v"><b>{_gfmt(g["g"])}</b><br>{_roll_list(g)}</span></div>')
        secs.append(f'<div class="fss"><div class="fnsec">{e(mt)} · {_gfmt(sum(g["g"] for g in rows))}</div><div class="fsk">{"".join(lines)}</div></div>')
    note = e(t("Gleiche Farbe = gleiches Farbwort und Material (PLA+ zählt zu PLA). Verbrauch = Abnahmen im Gewichtsverlauf der letzten 90 Tage."))
    find = (f'<div class="fsfind"><input type="search" id="fsq" placeholder="{e(t("Suchen: Hersteller, Sorte, Farbe, z. B. silk silber"))}" '
            f'autocomplete="off"></div>')
    body = (f'{head(store, "stock")}{fm_bar(store, "filament?tab=stock", fm_msg, fm_check)}{hero}{reorder_hint(store, warn)}'
            f'{find}{"".join(secs)}<p class="fnnote" id="fsnone" hidden>{e(t("Nichts gefunden."))}</p><p class="fnnote">{note}</p>')
    return layout(t("Filament"), "filament", f"<style>{_ideas.CSS}{CSS}{STOCK_CSS}{STOCK_CSS_SEARCH}</style>{body}", (FM_JS if fm_check else "") + _search.JS + STOCK_JS)


def order_warning(store: Store, oid: int) -> str:
    """Hinweis am Auftrag: reicht der Bestand für seine offenen Platten (und zusammen mit den anderen Aufträgen)?
    Leer, wenn Filametrics nicht verbunden ist oder alles reicht."""
    from . import filametrics as _fm

    if not _fm.connected(store):
        return ""
    est = estimate(store, 30, True, False, similar=True)
    grp = _fm.groups(store)
    lines = []
    for x in est["rows"]:
        mine = sum(s.get("g") or 0 for s in x["src"] if s.get("oid") == oid)
        if mine <= 0 or not x["color"] or not family(x["type"]):
            continue
        g = grp.get((family(x["type"]), color_word(x["color"]))) or {}
        have = g.get("g", 0.0)
        name = f'{t(color_word(x["color"]))} ({x["type"]})'
        sw = (f'<i style="display:inline-block;width:10px;height:10px;border-radius:50%;vertical-align:-1px;background:{e(x["color"])};'
              f'box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 25%,transparent)"></i>')
        if have < mine:
            lines.append((0, f'{sw} <strong>{e(name)}</strong>: {e(t("braucht {g}, da sind nur {have}", g=fmt_num(mine, 0, "g"), have=fmt_num(have, 0, "g")))}'))
        elif have < x["soon"] + x["later"]:
            lines.append((1, f'{sw} <strong>{e(name)}</strong>: {e(t("reicht für diesen Auftrag, aber nicht für alle offenen ({g} verplant, {have} da)", g=fmt_num(x["soon"] + x["later"], 0, "g"), have=fmt_num(have, 0, "g")))}'))
        elif x.get("parallel", 0) > 1 and _fm.usable(g) < x["parallel"] and any(s.get("oid") == oid and s.get("soon") for s in x["src"]):
            lines.append((2, f'{sw} <strong>{e(name)}</strong>: {e(t("{n} Drucker gleichzeitig laut Zeitstrahl, passende Rollen da: {have}", n=x["parallel"], have=_fm.usable(g)))}'))
    if not lines:
        return ""
    lines.sort(key=lambda z: z[0])
    short = any(k == 0 for k, _ in lines)
    body = f'<div style="margin-top:4px;display:flex;flex-direction:column;gap:2px">{"".join(f"<span>{h}</span>" for _, h in lines)}</div>'
    cta = f'<a class="big" href="filament?tab=shop">🛒 {e(t("Nachbestellen"))}</a>' if short else f'<a class="lnk" href="filament">{e(t("Bestand ansehen"))}</a>'
    return (f'<div class="dstep{" todo" if short else ""} ofilw"><span class="mi">🧵</span>'
            f'<div class="mt"><b>{e(t("Filament knapp"))}</b>{body}</div>{cta}</div>')


def book_page(store: Store) -> str:
    """Filament → ⚖ Abbuchen: Probelauf/Abbuchen, Fragen, Vergleich mit der Waage, Protokoll (app/fmbook.py)."""
    from . import fmbook as _fb
    from . import ideas as _ideas
    from .models import CSS as MCSS
    from .ui import layout

    body = head(store, "book") + _fb.page_tab(store)
    return layout(t("Filament"), "filament", f"<style>{_ideas.CSS}{CSS}{MCSS}</style>{body}")
