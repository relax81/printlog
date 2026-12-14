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
from .db import Store
from .i18n import N_, t
from .ui import e, fmt_num

SPOOL_G = 1000.0  # eine Spule
HORIZONS = (3, 7, 14, 30)
DEFAULT_DAYS = 7

Key = tuple[str, str]  # (Material, #RRGGBB oder "")

# Bestand je (Material, Farbe) in Gramm. Jede Quelle ist eine Funktion store → {Key: Gramm}; leer = keine Angabe.
# Später z. B. Filametrics (API oder Export). Solange die Liste leer ist, zeigt die Seite keine Spalte „Bestand“.
STOCK_SOURCES: list[Callable[[Store], dict[Key, float]]] = []

# Grobe Farbnamen, wenn kein Filamentname bekannt ist (nach Helligkeit/Sättigung/Farbton)
COLOR_WORDS = (N_("Weiß"), N_("Hellgrau"), N_("Grau"), N_("Dunkelgrau"), N_("Schwarz"), N_("Rot"), N_("Dunkelrot"),
               N_("Rosa"), N_("Orange"), N_("Braun"), N_("Beige"), N_("Gelb"), N_("Grün"), N_("Dunkelgrün"), N_("Türkis"),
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
        return "Türkis"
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
    if not STOCK_SOURCES:
        return None
    out: dict[Key, float] = {}
    for src in STOCK_SOURCES:
        for k, g in (src(store) or {}).items():
            out[k] = out.get(k, 0.0) + g
    return out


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


def estimate(store: Store, days: int = DEFAULT_DAYS, parallel: bool = True, with_ideas: bool = True,
             now: float | None = None) -> dict[str, Any]:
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
        x["stock"] = have.get(k) if have is not None else None
        out.append(x)
    out.sort(key=lambda x: (-x["soon"], -x["later"], -x["ideas"]))
    return {"rows": out, "days": days, "parallel": parallel, "ideas": with_ideas, "stock": have is not None,
            "missing": d.get("missing", 0), "paused": d.get("paused", 0), "no_fil": no_fil,
            "sum": {k: sum(x[k] for x in out) for k in ("soon", "later", "ideas")}}


# ---- Seite ------------------------------------------------------------------

CSS = """
.fnbar{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;margin:10px 0 14px}
.fnbar .chips{display:inline-flex;gap:6px;flex-wrap:wrap}
.fnbar .chips a{padding:5px 12px;border:1px solid var(--line);border-radius:999px;text-decoration:none;color:var(--muted);font-weight:600;font-size:14px}
.fnbar .chips a.on{background:color-mix(in srgb,var(--accent) 20%,var(--card));color:var(--fg);border-color:transparent}
.fnbar label{display:inline-flex;gap:6px;align-items:center;font-size:14px;color:var(--muted);cursor:pointer}
.fnsum{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.fnsum div{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px 14px;min-width:120px}
.fnsum b{display:block;font-size:20px}.fnsum small{color:var(--muted)}
.fnt{display:flex;flex-direction:column;gap:6px}
.fnt details{background:var(--card);border:1px solid var(--line);border-radius:12px}
.fnt summary,.fnh{display:grid;grid-template-columns:minmax(150px,2fr) repeat(var(--fncols),minmax(64px,1fr));gap:8px;align-items:center;padding:9px 14px;list-style:none;cursor:pointer}
.fnt summary::-webkit-details-marker{display:none}
.fnh{cursor:default;font-size:12px;color:var(--muted);font-weight:600;padding-bottom:0}
.fnh>span:not(:first-child),.fnt summary>span:not(:first-child){text-align:right}
.fnc{display:flex;gap:9px;align-items:center;min-width:0}
.fnc i{width:20px;height:20px;border-radius:50%;flex:0 0 auto;border:1px solid color-mix(in srgb,var(--fg) 25%,transparent)}
.fnc i.nc{background:repeating-linear-gradient(45deg,var(--line) 0 4px,transparent 4px 8px)}
.fnc>span{min-width:0;display:flex;flex-direction:column;line-height:1.2}.fnc small{color:var(--muted);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fnsp{font-weight:700}.fnsp.warn{color:var(--warn,#e8a23a)}
.fnz{color:var(--muted)}
.fnsrc{padding:0 14px 10px;font-size:13px;color:var(--muted);display:flex;flex-direction:column;gap:2px}
.fnsrc a{color:inherit}
.fnnote{color:var(--muted);font-size:13px;margin-top:14px}
@media (max-width:700px){.fnt summary,.fnh{grid-template-columns:minmax(110px,2fr) repeat(var(--fncols),minmax(48px,1fr));padding:8px 10px;font-size:14px}
 .fnh{font-size:11px}}
"""


def _gfmt(g: float) -> str:
    if g <= 0:
        return '<span class="fnz">–</span>'
    return e(fmt_num(g / 1000, 2, "kg")) if g >= 1000 else e(fmt_num(g, 0, "g"))


def _when(ts: float | None) -> str:
    from .ui import fmt_date

    return fmt_date(ts, "ts") if ts else t("ohne Zeitplan")


def page(store: Store, days: int = DEFAULT_DAYS, parallel: bool = True, with_ideas: bool = True) -> str:
    from . import ideas as _ideas
    from .plates import known_colors
    from .ui import layout, page_head

    days = days if days in HORIZONS else DEFAULT_DAYS
    r = estimate(store, days, parallel, with_ideas)
    fname = dict(known_colors(store))

    def q(**kw: Any) -> str:
        v = {"d": days, "par": int(parallel), "ideas": int(with_ideas), **kw}
        return "filament?" + "&".join(f"{k}={x}" for k, x in v.items())

    chips = "".join(f'<a href="{q(d=n)}" class="{"on" if n == days else ""}">{e(t("{n} Tage", n=n))}</a>' for n in HORIZONS)
    bar = (f'<div class="fnbar"><span class="chips">{chips}</span>'
           f'<label><input type="checkbox" {"checked" if parallel else ""} onchange="location.href=this.checked?\'{q(par=1)}\':\'{q(par=0)}\'">'
           f'{e(t("Gleichzeitig auf mehreren Druckern = mehrere Spulen"))}</label>'
           f'<label><input type="checkbox" {"checked" if with_ideas else ""} onchange="location.href=this.checked?\'{q(ideas=1)}\':\'{q(ideas=0)}\'">'
           f'{e(t("Ideen zeigen"))}</label></div>')
    s = r["sum"]
    tiles = (f'<div class="fnsum"><div><small>{e(t("Nächste {n} Tage", n=days))}</small><b>{_gfmt(s["soon"])}</b></div>'
             f'<div><small>{e(t("Danach"))}</small><b>{_gfmt(s["later"])}</b></div>'
             + (f'<div><small>{e(t("Ideen"))}</small><b>{_gfmt(s["ideas"])}</b></div>' if with_ideas else "") + '</div>')
    cols = [t("Nächste {n} Tage", n=days), t("Danach")] + ([t("Ideen")] if with_ideas else []) + \
           ([t("Bestand")] if r["stock"] else []) + [t("Spulen")]
    head = '<div class="fnh"><span>' + e(t("Farbe")) + "</span>" + "".join(f"<span>{e(c)}</span>" for c in cols) + "</div>"
    items = []
    for x in r["rows"]:
        col = x["color"]
        label = color_name(col)
        nm = (fname.get(col) or "") if col else ""  # Filamentname früherer Drucke, z. B. „PLA Bambu PLA Basic“
        sub = nm.split(" ", 1)[1] if x["type"] and nm.upper().startswith(x["type"] + " ") else nm
        sub = " · ".join(v for v in (x["type"], sub) if v)
        sw = f'<i style="background:{e(col)}"></i>' if col else '<i class="nc"></i>'
        cells = [_gfmt(x["soon"]), _gfmt(x["later"])] + ([_gfmt(x["ideas"])] if with_ideas else [])
        if r["stock"]:
            cells.append(_gfmt(x["stock"] or 0))
        tip = t("{n} Drucker gleichzeitig laut Zeitstrahl", n=x["parallel"]) if x["parallel"] > 1 else t("Je angefangenes kg eine Spule")
        cells.append(f'<span class="fnsp{" warn" if x["parallel"] > 1 else ""}" title="{e(tip)}">{x["spools"]}'
                     f'{" ⇉" if x["parallel"] > 1 else ""}</span>' if x["soon"] > 0 else '<span class="fnz">–</span>')
        src = sorted(x["src"], key=lambda y: (0 if y.get("soon") else 1 if "oid" in y else 2, y.get("s") or 0))
        lines = []
        for y in src[:12]:
            if "idea" in y:
                lines.append(f'💡 <a href="ideas">{e(y["name"])}</a> · {_gfmt(y["g"])}')
            else:
                lines.append(f'📋 <a href="order?id={y["oid"]}">{e(y["order"])}</a> · {e(y["name"])} · {_gfmt(y["g"])}'
                             + (f' · {e(y["printer"])}, {e(_when(y["s"]))}' if y.get("printer") else f' · {e(t("ohne Zeitplan"))}'))
        if len(src) > 12:
            lines.append(e(t("… und {n} weitere", n=len(src) - 12)))
        typ = f'<small>{e(sub)}</small>' if sub else ""
        items.append(f'<details><summary><span class="fnc">{sw}<span>{e(label)}{typ}</span></span>'
                     + "".join(f"<span>{c}</span>" for c in cells) + f'</summary><div class="fnsrc">{"".join(f"<div>{ln}</div>" for ln in lines)}</div></details>')
    body_rows = head + "".join(items) if items else f'<p class="muted">{e(t("Keine offenen Aufträge oder Ideen mit Filament-Angaben."))}</p>'
    notes = []
    if r["no_fil"]:
        notes.append(t("{n} offene Platten ohne Filament-Angabe fehlen (keine Slicer-Datei, kein früherer Druck).", n=r["no_fil"]))
    if r["missing"]:
        notes.append(t("{n} offene Platten ohne Zeitschätzung zählen zu „Danach“.", n=r["missing"]))
    if r["paused"]:
        notes.append(t("⏸️ Wartende Aufträge ohne Datum zählen zu „Danach“."))
    notes.append(t("Grobe Schätzung aus Slicer-Daten, MakerWorld-Profilen und früheren Drucken. Reihenfolge und Drucker wie im Kalender → Drucker."))
    if not r["stock"]:
        notes.append(t("Bestand: noch nicht angebunden (später z. B. Filametrics)."))
    n_orders = None
    head_html = page_head(t("Aufträge"), "", mid=_ideas.seg(store, "filament", n_orders)).replace("<h1>", '<h1 class="hx">', 1)
    body = (f'{head_html}{bar}{tiles}<div class="fnt" style="--fncols:{len(cols)}">{body_rows}</div>'
            f'<p class="fnnote">{"<br>".join(e(n) for n in notes)}</p>')
    return layout(t("Filament"), "orders", f"<style>{_ideas.CSS}{CSS}</style>{body}")
