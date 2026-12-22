"""Filament → Einkauf: Einkaufsliste für Filament.

* Vormerken von Hand (Material, Farbe, Hersteller, Rollen, Notiz) oder per Knopf aus einer Nachbestell-Empfehlung
  (``filneed.reorder``: Bestand, Verbrauch der letzten 90 Tage, offene Aufträge).
* Die Liste ist nach Hersteller sortiert und kann als Text kopiert werden (zum Bestellen).
* „Bestellt“ stellt einen Eintrag nach unten; sobald im Filametrics-Bestand merklich mehr da ist als beim Bestellen,
  fragt die Liste „angekommen?“.
* Gespeichert als JSON in den Einstellungen (landet damit im Backup). Rechnet nur auf der Einkauf-Seite.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from .db import Store
from .i18n import N_, t, tn
from .ui import e, fmt_num

KEY = "fm_shop"
MAX_ITEMS = 300
ARRIVED_G = 400.0  # so viel mehr Bestand seit dem Bestellen = „angekommen?“
TYPES = ("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC")
# Farbwort → Farbe für die Kugel, wenn es noch keinen Bestand dieser Farbe gibt
WORD_HEX = {
    N_("Weiß"): "#F2F2F2", N_("Hellgrau"): "#C4C4C4", N_("Grau"): "#8A8A8A", N_("Dunkelgrau"): "#4A4A4A", N_("Schwarz"): "#141414",
    N_("Rot"): "#D8322B", N_("Dunkelrot"): "#8C1D1D", N_("Rosa"): "#F29BB8", N_("Orange"): "#F08A24", N_("Braun"): "#7A4A2A",
    N_("Beige"): "#D9C3A0", N_("Gelb"): "#F2D024", N_("Grün"): "#2F9E6B", N_("Dunkelgrün"): "#1D5A3C", N_("Türkis"): "#27B5B0",
    N_("Petrol"): "#146C75", N_("Blau"): "#2060E0", N_("Dunkelblau"): "#183A82", N_("Lila"): "#7B4BC4",
}


def _clean(v: Any, n: int = 60) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def load(store: Store) -> list[dict[str, Any]]:
    try:
        d = json.loads(store.settings().get(KEY) or "[]")
    except ValueError:
        return []
    return [x for x in d if isinstance(x, dict) and x.get("id")] if isinstance(d, list) else []


def _save(store: Store, items: list[dict[str, Any]]) -> None:
    store.set_setting(KEY, json.dumps(items[-MAX_ITEMS:], ensure_ascii=False))


def listed_keys(store: Store) -> set[str]:
    """„PLA|Blau“ aller Einträge, die noch nicht angekommen sind (offen oder bestellt)."""
    return {f'{x.get("type")}|{x.get("word")}' for x in load(store)}


def open_count(store: Store) -> int:
    return sum(1 for x in load(store) if x.get("state") != "ordered")


def _stock_g(store: Store, typ: str, word: str) -> float:
    from . import filametrics as _fm

    if not _fm.connected(store):
        return 0.0
    g = _fm.groups(store).get((typ, word))
    return float(g["g"]) if g else 0.0


def add(store: Store, typ: str, word: str, brand: str = "", qty: int = 1, note: str = "", color: str = "",
        src: str = "manual", now: float | None = None) -> dict[str, Any] | None:
    """Neuer Eintrag. Gleiches Material + Farbe + Hersteller, noch offen → Rollen zusammenzählen (Empfehlung: größere Zahl)."""
    typ, word, brand = _clean(typ, 20).upper(), _clean(word, 30), _clean(brand, 40)
    if not typ:
        return None
    qty = max(1, min(99, int(qty or 1)))
    items = load(store)
    for x in items:
        if x.get("state") != "ordered" and (x["type"], x["word"], x.get("brand", "")) == (typ, word, brand):
            x["qty"] = max(x["qty"], qty) if src == "auto" else min(99, x["qty"] + qty)
            if note and note not in (x.get("note") or ""):
                x["note"] = _clean(f'{x.get("note") or ""} {note}', 120)
            _save(store, items)
            return x
    nid = max([int(x["id"]) for x in items] or [0]) + 1
    it = {"id": nid, "type": typ, "word": word, "brand": brand, "qty": qty, "note": _clean(note, 120),
          "color": color if re.fullmatch(r"#[0-9A-Fa-f]{6}", color or "") else "", "state": "open", "src": src,
          "at": now or time.time()}
    items.append(it)
    _save(store, items)
    return it


def add_suggestion(store: Store, key: str) -> bool:
    """Aus einer Nachbestell-Empfehlung („PLA|Blau“) vormerken: Rollen und Hersteller wie vorgeschlagen."""
    w = next((x for x in suggestions(store) if f'{x["type"]}|{x["word"]}' == key), None)
    if not w:
        return False
    add(store, w["type"], w["word"], w["brands"][0] if w["brands"] else "", w["buy_rolls"], "", w["color"], "auto")
    return True


def suggestions(store: Store, est: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Nachbestell-Empfehlungen, die noch nicht auf der Liste stehen."""
    from . import filneed as _fn

    est = est or _fn.estimate(store, _fn.DEFAULT_DAYS, True, False)
    have = listed_keys(store)
    return [w for w in _fn.reorder(store, est) if f'{w["type"]}|{w["word"]}' not in have]


def update(store: Store, iid: int, do: str, val: str = "", now: float | None = None) -> None:
    items = load(store)
    for x in items:
        if int(x["id"]) != iid:
            continue
        if do == "inc":
            x["qty"] = max(1, min(99, x["qty"] + 1))
        elif do == "dec":
            x["qty"] = max(1, x["qty"] - 1)
        elif do == "order":
            x["state"], x["stock0"], x["ordered"] = "ordered", round(_stock_g(store, x["type"], x["word"])), now or time.time()
        elif do == "unorder":
            x["state"] = "open"
        elif do == "brand":
            x["brand"] = _clean(val, 40)
        elif do == "note":
            x["note"] = _clean(val, 120)
        elif do == "del":
            items = [y for y in items if int(y["id"]) != iid]
        break
    _save(store, items)


# ---- Preis ----------------------------------------------------------------------

def prices(store: Store) -> dict[tuple[str, ...], float]:
    """Ø €/kg aus den Rollen in Filametrics (cost ÷ Startgewicht), fein (Material+Farbe+Hersteller) bis grob (Material)."""
    from . import filametrics as _fm
    from .filneed import color_word, family

    acc: dict[tuple[str, ...], list[float]] = {}
    for r in _fm.rolls(store):
        c, s = r.get("cost"), r.get("start")
        if not c or not s or c <= 0 or s < 100:
            continue
        eur = c / s * 1000
        typ = family(r.get("type") or "")
        word = color_word(r["color"]) if r.get("color") else ""
        for k in ((typ, word, r.get("brand") or ""), (typ, "", r.get("brand") or ""), (typ,)):
            acc.setdefault(k, []).append(eur)
    return {k: sum(v) / len(v) for k, v in acc.items()}


def roll_price(pr: dict[tuple[str, ...], float], x: dict[str, Any]) -> float | None:
    """Geschätzter Preis einer 1-kg-Rolle für diesen Eintrag, oder None ohne Vergleichswert."""
    b = x.get("brand") or ""
    for k in ((x["type"], x["word"], b), (x["type"], "", b), (x["type"],)):
        if k in pr:
            return pr[k]
    return None


# ---- Seite ----------------------------------------------------------------------

CSS = """
.shsec{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}.shsec .tot{font-weight:600;color:var(--fg);text-transform:none;letter-spacing:0}
.shbrand{margin:16px 2px 6px;font-weight:700;font-size:15px;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.shbrand small{color:var(--muted);font-weight:500}
.shl{display:flex;flex-direction:column;gap:6px}
.shi{display:grid;grid-template-columns:34px minmax(110px,1fr) auto minmax(140px,220px) auto;gap:6px 14px;align-items:center;background:var(--card);
 border:1px solid var(--line);border-radius:12px;padding:9px 14px}
.shi .fnsw{width:32px;height:32px}.shi .fnsw:after{inset:11px}
.shi .nm b{font-size:15px}.shi .nm small{display:block;color:var(--muted);font-size:12px}
.shi.done{opacity:.7}.shi form{display:inline;margin:0}
.shi .qty{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}.shi .qty b{min-width:64px;text-align:center}
.shi .pr{color:var(--muted);font-size:13px;text-align:right;white-space:nowrap}
.shi .acts{display:flex;gap:6px;justify-content:flex-end;flex-wrap:wrap}
.shi input.n{width:100%;min-width:0}
.shnew{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}
.shnew input,.shnew select{min-width:0}
.sharr{color:var(--ok,#2f9e6b);font-size:12px;font-weight:600}
.shtools{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}
@media (max-width:760px){.shi{grid-template-columns:32px 1fr auto}.shi .qty,.shi .nt,.shi .pr,.shi .acts{grid-column:1/-1}.shi .acts,.shi .pr{justify-content:flex-start;text-align:left}}
"""

JS = """
document.querySelectorAll('[data-copy]').forEach(function(b){b.addEventListener('click',function(){
var txt=b.getAttribute('data-copy'),done=function(){var o=b.textContent;b.textContent='✓';setTimeout(function(){b.textContent=o},1500)};
if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(txt).then(done,done)}else{var a=document.createElement('textarea');
a.value=txt;document.body.appendChild(a);a.select();try{document.execCommand('copy')}catch(x){}a.remove();done()}})});
"""


def _fmt_eur(v: float) -> str:
    return fmt_num(v, 2, "€")


def _rolls(n: int) -> str:
    return tn(n, "{n} Rolle", "{n} Rollen")


def _color(store: Store, x: dict[str, Any]) -> str:
    from . import filametrics as _fm

    if x.get("color"):
        return x["color"]
    g = _fm.groups(store).get((x["type"], x["word"])) if _fm.connected(store) else None
    return (g or {}).get("color") or WORD_HEX.get(x["word"], "")


def _text(items: list[dict[str, Any]]) -> str:
    """Liste als Text zum Kopieren, nach Hersteller sortiert."""
    lines: list[str] = []
    for brand, rows in _by_brand(items):
        lines.append(f"{brand or t('Ohne Hersteller')}:")
        for x in rows:
            lines.append(f"- {x['qty']}× {x['type']} {t(x['word']) if x['word'] else ''}".rstrip() + (f" ({x['note']})" if x.get("note") else ""))
    return "\n".join(lines)


def _by_brand(items: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    d: dict[str, list[dict[str, Any]]] = {}
    for x in items:
        d.setdefault(x.get("brand") or "", []).append(x)
    for rows in d.values():
        rows.sort(key=lambda x: (x["type"], x["word"]))
    return sorted(d.items(), key=lambda kv: (kv[0] == "", kv[0].lower()))


def _post(do: str, iid: int, label: str, cls: str = "btn sm", title: str = "") -> str:
    return (f'<form method="post" action="filament/shop"><input type="hidden" name="do" value="{do}"><input type="hidden" name="id" value="{iid}">'
            f'<button type="submit" class="{cls}" title="{e(title)}">{label}</button></form>')


def _row(store: Store, x: dict[str, Any], pr: dict[tuple[str, ...], float]) -> str:
    from . import filametrics as _fm

    iid, ordered = int(x["id"]), x.get("state") == "ordered"
    col = _color(store, x)
    sw = f'<span class="fnsw{"" if col else " fnnc"}" style="{"background:" + e(col) if col else ""}"></span>'
    p = roll_price(pr, x)
    price = f'≈ {_fmt_eur(p * x["qty"])}' if p else ""
    arr = ""
    if ordered and _fm.connected(store) and _stock_g(store, x["type"], x["word"]) >= float(x.get("stock0") or 0) + ARRIVED_G:
        arr = f'<span class="sharr">📦 {e(t("Im Bestand ist mehr da – angekommen?"))}</span>'
    nm = (f'<span class="nm"><b>{e(t(x["word"]) if x["word"] else t("Farbe offen"))}</b> <small>{e(x["type"])}'
          + (f' · {e(t("Empfehlung"))}' if x.get("src") == "auto" and not ordered else "") + f'</small>{arr}</span>')
    qty = (f'<span class="qty">{_post("dec", iid, "−") if not ordered else ""}<b>{e(_rolls(x["qty"]))}</b>'
           f'{_post("inc", iid, "+") if not ordered else ""}</span>')
    note = (f'<form method="post" action="filament/shop" class="nt"><input type="hidden" name="do" value="note"><input type="hidden" name="id" value="{iid}">'
            f'<input class="n" name="val" value="{e(x.get("note") or "")}" maxlength="120" placeholder="{e(t("Notiz"))}" aria-label="{e(t("Notiz"))}" '
            f'onchange="this.form.submit()"></form>')
    acts = (_post("unorder", iid, "↩ " + t("Noch offen")) + _post("del", iid, "✓ " + t("Angekommen"), "btn sm", t("Von der Liste nehmen"))
            if ordered else _post("order", iid, "✓ " + t("Bestellt"), "btn sm", t("Nach unten zu „Bestellt“")) + _post("del", iid, "✕", "btn sm", t("Entfernen")))
    return f'<div class="shi{" done" if ordered else ""}">{sw}{nm}{qty}{note}<span class="acts"><span class="pr">{price}</span>{acts}</span></div>'


def _sug_card(w: dict[str, Any], pr: dict[tuple[str, ...], float]) -> str:
    from . import filneed as _fn

    col = w["color"]
    sw = f'<span class="fnsw{"" if col else " fnnc"}" style="{"background:" + e(col) if col else ""}"></span>'
    brand = w["brands"][0] if w["brands"] else ""
    p = roll_price(pr, {"type": w["type"], "word": w["word"], "brand": brand})
    sub = " · ".join(v for v in (w["type"], brand) if v)
    why = _fn.st_text(w, _fn.DEFAULT_DAYS)
    if w["reach"] is not None and w["state"] == "reorder":
        why += " · " + t("reicht ~{n} Tage", n=int(w["reach"]))
    return (f'<div class="fnrc" style="--st:{_fn.ST_COL[w["state"]]}">{sw}<span class="hd"><b>{e(t(w["word"]))}</b><small>{e(sub)}</small>'
            f'<span class="fnst">{e(why)}</span></span><span class="kv">🛒 <b>{e(_rolls(w["buy_rolls"]))}</b>'
            + (f' · ≈ {e(_fmt_eur(p * w["buy_rolls"]))}' if p else "") + '</span>'
            f'<div class="fnhold"><form method="post" action="filament/shop"><input type="hidden" name="do" value="auto">'
            f'<input type="hidden" name="key" value="{e(w["type"])}|{e(w["word"])}">'
            f'<button type="submit" class="btn sm">＋ {e(t("Vormerken"))}</button></form></div></div>')


def _add_form(store: Store) -> str:
    from . import filametrics as _fm
    from . import filneed as _fn

    types = list(dict.fromkeys(list(TYPES) + sorted({g["type"] for g in _fm.groups(store).values() if g["type"]}) if _fm.connected(store) else TYPES))
    brands = sorted({r.get("brand") for r in _fm.rolls(store) if r.get("brand")}) if _fm.connected(store) else []
    return (f'<form method="post" action="filament/shop" class="shnew"><input type="hidden" name="do" value="new">'
            f'<select name="type" aria-label="{e(t("Material"))}">{"".join(f"<option>{e(x)}</option>" for x in types)}</select>'
            f'<select name="word" aria-label="{e(t("Farbe"))}"><option value="">{e(t("Farbe offen"))}</option>'
            f'{"".join(f"<option value={chr(34)}{e(w)}{chr(34)}>{e(t(w))}</option>" for w in _fn.COLOR_WORDS)}</select>'
            f'<input name="brand" list="shbr" placeholder="{e(t("Hersteller"))}" maxlength="40" aria-label="{e(t("Hersteller"))}">'
            f'<datalist id="shbr">{"".join(f"<option value={chr(34)}{e(b)}{chr(34)}>" for b in brands)}</datalist>'
            f'<input type="number" name="qty" value="1" min="1" max="99" style="width:70px" aria-label="{e(t("Rollen"))}">'
            f'<input name="note" placeholder="{e(t("Notiz"))}" maxlength="120" style="flex:1;min-width:140px" aria-label="{e(t("Notiz"))}">'
            f'<button type="submit" class="btn">＋ {e(t("Vormerken"))}</button></form>')


def page(store: Store) -> str:
    from . import filametrics as _fm
    from . import filneed as _fn
    from . import ideas as _ideas
    from .ui import layout

    items = load(store)
    pr = prices(store)
    todo = [x for x in items if x.get("state") != "ordered"]
    sent = [x for x in items if x.get("state") == "ordered"]
    sug = suggestions(store) if _fm.connected(store) else []

    parts = [_fn.head(store, "shop")]
    if sug:
        allf = (f'<form method="post" action="filament/shop" style="display:inline"><input type="hidden" name="do" value="auto_all">'
                f'<button type="submit" class="btn sm">＋ {e(t("Alle vormerken"))}</button></form>') if len(sug) > 1 else ""
        parts.append(f'<div class="fnsec shsec">💡 {e(t("Empfohlen"))} {allf}</div><div class="fnro">{"".join(_sug_card(w, pr) for w in sug)}</div>'
                     f'<p class="fnnote">{e(t("Aus Bestand, Verbrauch der letzten 90 Tage und offenen Aufträgen. Rollen = Aufträge plus Vorwarnzeit, abzüglich Bestand."))}</p>')
    elif _fm.connected(store):
        parts.append(f'<p class="fnok">✓ {e(t("Keine neuen Empfehlungen: Bestand reicht für alle Farben, die du brauchst."))}</p>')
    else:
        parts.append(f'<p class="fnnote">{e(t("Mit verbundenem Filametrics schlägt die Liste dir hier vor, was du nachkaufen solltest."))} '
                     f'<a href="settings#filametrics">{e(t("Filametrics verbinden"))}</a></p>')

    total = sum((roll_price(pr, x) or 0) * x["qty"] for x in todo)
    tot = f'<span class="tot">{e(_rolls(sum(x["qty"] for x in todo)))}' + (f' · ≈ {e(_fmt_eur(total))}' if total else "") + "</span>" if todo else ""
    parts.append(f'<div class="fnsec shsec">🛒 {e(t("Einkaufsliste"))} {tot}</div>')
    if todo:
        for brand, rows in _by_brand(todo):
            bt = sum((roll_price(pr, x) or 0) * x["qty"] for x in rows)
            parts.append(f'<div class="shbrand">{e(brand or t("Ohne Hersteller"))}<small>{e(_rolls(sum(x["qty"] for x in rows)))}'
                         + (f' · ≈ {e(_fmt_eur(bt))}' if bt else "") + f'</small></div><div class="shl">{"".join(_row(store, x, pr) for x in rows)}</div>')
        parts.append(f'<div class="shtools"><button type="button" class="btn sm" data-copy="{e(_text(todo))}">📋 {e(t("Liste kopieren"))}</button></div>')
    else:
        parts.append(f'<p class="fnnote">{e(t("Noch nichts vorgemerkt. Nimm eine Empfehlung oben oder füge unten ein Filament hinzu."))}</p>')
    parts.append(_add_form(store))
    if sent:
        parts.append(f'<div class="fnsec">📦 {e(t("Bestellt, unterwegs"))} ({len(sent)})</div><div class="shl">'
                     + "".join(_row(store, x, pr) for x in sorted(sent, key=lambda y: y.get("ordered") or 0)) + "</div>")
    parts.append(f'<p class="fnnote">{e(t("Preise sind Schätzungen aus dem, was du bisher für gleiche Filamente bezahlt hast (Filametrics, pro kg)."))}</p>')
    return layout(t("Filament"), "filament", f"<style>{_ideas.CSS}{_fn.CSS}{_fn.STOCK_CSS}{CSS}</style>{''.join(parts)}", JS)
