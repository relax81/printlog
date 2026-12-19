"""Statistik: „Wo das Geld bleibt“ (Treppe), „Wofür gedruckt“, „Drucker abbezahlt“ und die Kunden-Rangliste."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .db import Store
from .i18n import t, tn
from .ui import e, fmt_date, fmt_hours, fmt_num

C_FIL, C_POW, C_DEP, C_MAINT, C_EXTRA = "var(--s2)", "var(--s1)", "var(--s3)", "var(--s4)", "var(--s5)"
C_SUM, C_REV = "color-mix(in srgb,var(--fg) 30%,transparent)", "var(--accent)"

FLOW_CSS = """
.tr{display:grid;gap:6px}
.tr .r{display:grid;grid-template-columns:minmax(170px,250px) minmax(0,1fr) 110px;gap:12px;align-items:center;min-height:34px}
.tr .l b{display:block;font-size:14.5px}.tr .l small{display:block;font-size:12px;color:var(--muted);line-height:1.3}
.tr .t{position:relative;height:22px;border-radius:6px;background:color-mix(in srgb,var(--fg) 5%,transparent)}
.tr .t .bar{position:absolute;top:0;bottom:0;display:flex;border-radius:6px;overflow:hidden;min-width:2px}
.tr .t .bar i{display:block;height:100%}
.tr .t .lk{position:absolute;top:-6px;bottom:-6px;border-left:1px dashed color-mix(in srgb,var(--fg) 35%,transparent)}
.tr .v{text-align:right;font-variant-numeric:tabular-nums;font-weight:700;font-size:15px}
.tr .r.sum{border-top:1px solid var(--line);padding-top:6px}.tr .r.sum .l b{font-size:15.5px}
.tr .r.res .v{font-size:18px}.tr .r.res.pos .v{color:var(--ok)}.tr .r.res.neg .v{color:var(--bad)}
.tr .r.skip .v{color:var(--muted);text-decoration:line-through;font-weight:500}
.tr i.hatch{background:repeating-linear-gradient(135deg,color-mix(in srgb,var(--fg) 22%,transparent) 0 5px,transparent 5px 10px);
 outline:1px dashed color-mix(in srgb,var(--fg) 35%,transparent);outline-offset:-1px}
.trh{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-bottom:12px}.trh h3{margin:0}
.trh .seg a{cursor:pointer}
.trnote{font-size:13px;color:var(--muted);margin:12px 0 0;line-height:1.45}
.tlg{display:flex;gap:6px 14px;flex-wrap:wrap;font-size:12.5px;color:var(--muted);margin:0 0 10px}.tlg span{display:inline-flex;align-items:center;gap:6px}
.tlg i{display:inline-block;width:11px;height:11px;border-radius:3px}
.trp{display:none}.trp.on{display:block}
.grp{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.grp>a{display:block;border:1px solid var(--line);border-radius:12px;padding:11px 13px;color:var(--fg);text-decoration:none}
.grp>a .h{display:flex;gap:7px;align-items:center;font-size:13px;color:var(--muted);font-weight:600}.grp>a .h i{width:9px;height:9px;border-radius:50%}
.grp>a b{display:block;font-size:22px;font-variant-numeric:tabular-nums;margin-top:4px}.grp>a b.pos{color:var(--ok)}.grp>a b.neg{color:var(--bad)}
.grp>a em{display:block;font-style:normal;font-size:12px;color:var(--muted)}
.grp>a small{display:block;font-size:12.5px;color:var(--muted);margin-top:6px;line-height:1.4}.grp>a small s{text-decoration:none;color:var(--fg)}
.grp>a small u{text-decoration:none;color:var(--accent);font-weight:600}
.grp>a.ghost{border-style:dashed}
.ab{display:grid;gap:14px;grid-template-columns:minmax(0,1fr)}
.ab .p{border:1px solid var(--line);border-radius:12px;padding:12px 14px;min-width:0}
.ab .abh{display:flex;gap:6px 10px;align-items:baseline;flex-wrap:wrap;margin-bottom:10px}.ab .abh b{font-size:16px}.ab .abh>span{color:var(--muted);font-size:13px}
.ab .abh .sp{flex:1}
.abadge{font-size:12px;font-weight:700;border-radius:999px;padding:3px 10px;line-height:1.35;display:inline-block;
 background:color-mix(in srgb,var(--fg) 8%,var(--card));color:var(--muted)}
.abadge.ok{background:color-mix(in srgb,var(--ok) 18%,var(--card));color:var(--ok)}
.ab .row{display:grid;grid-template-columns:170px minmax(0,1fr) 230px;gap:12px;align-items:center;margin:6px 0}
.ab .row>span:first-child{font-size:13.5px;font-weight:600}
.ab .trk{height:14px;border-radius:7px;background:color-mix(in srgb,var(--fg) 7%,transparent);overflow:hidden;position:relative}
.ab .trk i{position:absolute;top:0;bottom:0;left:0}.ab .trk i.over{background:var(--ok)}
.ab .trk em{position:absolute;top:-2px;bottom:-2px;border-left:2px solid var(--fg);opacity:.55}
.ab .row .n{font-size:13.5px;font-variant-numeric:tabular-nums;text-align:right}.ab .row .n b{font-size:14.5px}
.ab .sub{font-size:12.5px;color:var(--muted);margin:2px 0 0 182px;line-height:1.45}
.ab .ft{margin-top:10px;padding-top:9px;border-top:1px dashed var(--line);font-size:13px;color:var(--muted);display:flex;gap:6px 18px;flex-wrap:wrap}
.ab .ft b{color:var(--fg);font-variant-numeric:tabular-nums}.ab .ft a{color:var(--accent);text-decoration:none;font-weight:600}
.rk2 td.bar{min-width:150px}.rk2 .bx{display:flex;gap:8px;align-items:center;justify-content:flex-end}
.rk2 .bx i{display:block;height:8px;border-radius:4px;background:var(--ok)}.rk2 .bx i.neg{background:var(--bad)}
.rk2 .bx span{min-width:64px;text-align:right;font-weight:700;font-variant-numeric:tabular-nums}
.rk2 td.pl{width:28px;color:var(--muted);font-weight:700}
.sortby{display:flex;gap:6px;align-items:center;font-size:13px;color:var(--muted);flex-wrap:wrap}
.sortby button{border:1px solid var(--line);border-radius:999px;padding:3px 10px;font-weight:600;min-height:0;background:none;color:var(--muted);font-size:13px}
.sortby button.on{background:color-mix(in srgb,var(--accent) 22%,var(--card));color:var(--fg);border-color:color-mix(in srgb,var(--accent) 55%,var(--line))}
@media (max-width:700px){
 .tr .r{grid-template-columns:minmax(0,1fr) 96px;row-gap:4px}.tr .t{grid-column:1/-1;grid-row:2;height:14px}
 .grp{grid-template-columns:1fr 1fr}
 .ab .row{grid-template-columns:minmax(0,1fr) auto;gap:4px 10px}.ab .row .trk{grid-column:1/-1;grid-row:2}.ab .row .n{font-size:12.5px}
 .ab .sub{margin-left:0}.ab .p{padding:10px 11px}.rk2 td.bar{min-width:0}
}
"""

FLOW_JS = """
(function(){document.querySelectorAll('#treppe .seg a').forEach(a=>a.onclick=()=>{
  document.querySelectorAll('#treppe .seg a').forEach(b=>b.classList.toggle('on',b===a));
  document.querySelectorAll('#treppe .trp').forEach(p=>p.classList.toggle('on',p.dataset.k===a.dataset.k))});
const tb=document.querySelector('table.rk2 tbody');if(!tb)return;
document.querySelectorAll('.sortby button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('.sortby button').forEach(x=>x.classList.toggle('on',x===b));
  const k=b.dataset.k,rows=[...tb.rows].sort((x,y)=>parseFloat(y.dataset[k])-parseFloat(x.dataset[k]));
  rows.forEach((r,i)=>{r.cells[0].textContent=(i+1)+'.';tb.appendChild(r)})})})();
"""


def _eur(v: float) -> str:
    return fmt_num(v, 2, "€")


def _stairs(rows: list[dict[str, Any]], note: str) -> str:
    vmax = max((r["from"] + sum(v for v, _ in r["parts"]) for r in rows), default=0) or 1
    out = ""
    for r in rows:
        tot = sum(v for v, _ in r["parts"])
        left, w = r["from"] / vmax * 100, tot / vmax * 100
        segs = "".join(
            (f'<i class="hatch" style="width:{v / tot * 100:.2f}%"></i>' if c == "hatch" else
             f'<i style="width:{v / tot * 100:.2f}%;background:{c}"></i>') for v, c in r["parts"] if tot > 0 and v > 0)
        lk = f'<span class="lk" style="left:{left:.2f}%"></span>' if r["from"] > 0 else ""
        sub = f'<small>{r["sub"]}</small>' if r.get("sub") else ""
        out += (f'<div class="r {r.get("cls", "")}"><div class="l"><b>{r["l"]}</b>{sub}</div>'
                f'<div class="t">{lk}<span class="bar" style="left:{left:.2f}%;width:{w:.2f}%">{segs}</span></div>'
                f'<div class="v">{r.get("val") or _eur(tot)}</div></div>')
    return f'<div class="tr">{out}</div><p class="trnote">{note}</p>'


def _pair(a: str, va: float, b: str, vb: float) -> str:
    return f'{e(a)} {_eur(va)} · {e(b)} {_eur(vb)}'


def stairs_card(fl: dict[str, Any], rv: dict[str, Any]) -> str:
    """Treppe Rohkosten → Drucker → Zubehör & Arbeit → Kosten → Einnahmen → Gewinn, umschaltbar Kunden/Eigenbedarf/Alle."""
    tot = rv["tot"]
    panes: list[tuple[str, str, str]] = []

    # Kunden: dieselben Posten wie unter „Geld“, Teile auf deren Selbstkosten skaliert
    b = fl["billed"]
    raw_sum = sum(b[k] for k in ("energy", "filament", "dep", "maint", "extra", "work"))
    if tot["n"] and raw_sum > 0:
        f = tot["cost"] / raw_sum
        en, fi, de, ma = (b[k] * f for k in ("energy", "filament", "dep", "maint"))
        ex = (b["extra"] + b["work"]) * f
        raw, pr = en + fi, de + ma
        ph = tot["profit"] / tot["hours"] if tot.get("hours") else None
        pct = tot["profit"] / tot["cost"] * 100 if tot["cost"] > 0 else None
        gain_sub = " · ".join(x for x in (
            t("{v} pro Druckstunde", v=_eur(ph)) if ph is not None else "",
            t("{v} auf die Selbstkosten", v=fmt_num(pct, 0, "%")) if pct is not None else "") if x)
        rows = [
            {"l": t("Rohkosten"), "sub": _pair(t("Filament"), fi, t("Strom"), en), "from": 0, "parts": [(fi, C_FIL), (en, C_POW)]},
            {"l": "+ " + t("Drucker"), "sub": _pair(t("Abschreibung"), de, t("Wartung"), ma), "from": raw, "parts": [(de, C_DEP), (ma, C_MAINT)]},
            {"l": "+ " + t("Zubehör & Arbeit"), "from": raw + pr, "parts": [(ex, C_EXTRA)]},
            {"l": "= " + t("Selbstkosten"), "from": 0, "parts": [(tot["cost"], C_SUM)], "cls": "sum"},
            {"l": t("Einnahmen"), "sub": tn(int(tot["n"]), "{n} Posten", "{n} Posten") + (
                " · " + t("davon {v} noch offen", v=_eur(tot["open"])) if tot["open"] >= 0.005 else ""),
             "from": 0, "parts": [(tot["revenue"], C_REV)]},
        ]
        if tot["profit"] >= 0:
            rows.append({"l": "= " + t("Gewinn"), "sub": gain_sub, "from": tot["cost"], "parts": [(tot["profit"], "var(--ok)")], "cls": "sum res pos"})
        else:
            rows.append({"l": "= " + t("Verlust"), "sub": gain_sub, "from": tot["revenue"], "parts": [(-tot["profit"], "var(--bad)")],
                         "cls": "sum res neg", "val": _eur(tot["profit"])})
        panes.append(("kunden", t("Kunden"), _stairs(rows, t(
            "Nur Drucke für Kunden, die abgerechnet werden (wie unter „Geld“). Verschenktes, Eigenbedarf und Drucke ohne Kunde stehen in den Kästen darunter."))))
    else:
        panes.append(("kunden", t("Kunden"), f'<p class="muted" style="margin:0">{t("Im Zeitraum keine abgerechneten Drucke.")}</p>'))

    # Eigenbedarf: Druckerkosten und Arbeit nur durchgestrichen
    g = fl["groups"]["eigen"]
    if g["n"]:
        raw = g["energy"] + g["filament"]
        real = raw + g["extra"]
        rows = [{"l": t("Rohkosten"), "sub": _pair(t("Filament"), g["filament"], t("Strom"), g["energy"]), "from": 0,
                 "parts": [(g["filament"], C_FIL), (g["energy"], C_POW)]}]
        if g["extra"] >= 0.005:
            rows.append({"l": "+ " + t("Zubehör"), "from": raw, "parts": [(g["extra"], C_EXTRA)]})
        rows.append({"l": "+ " + t("Drucker"), "sub": t("Abschreibung + Wartung, schon bezahlt"), "from": real,
                     "parts": [(g["dep"] + g["maint"], "hatch")], "cls": "skip"})
        if g["work"] >= 0.005:
            rows.append({"l": "+ " + t("Arbeit"), "sub": t("deine eigene Zeit"), "from": real + g["dep"] + g["maint"],
                         "parts": [(g["work"], "hatch")], "cls": "skip"})
        rows.append({"l": "= " + t("Echt ausgegeben"), "sub": tn(int(g["n"]), "{n} Posten", "{n} Posten") + " · " + fmt_hours(g["hours"]),
                     "from": 0, "parts": [(real, C_SUM)], "cls": "sum res"})
        panes.append(("eigen", t("Eigenbedarf"), _stairs(rows, t(
            "Eigenbedarf = Kunden mit Häkchen „Keine Abrechnung“ (z. B. MakerWorld, du selbst). Die Druckerkosten werden weiter voll mitgerechnet, hier aber nur durchgestrichen gezeigt: den Drucker hast du ja schon bezahlt."))))
    else:
        panes.append(("eigen", t("Eigenbedarf"), f'<p class="muted" style="margin:0">{t("Im Zeitraum nichts für Kunden mit „Keine Abrechnung“ gedruckt.")}</p>'))

    # Alle
    a = {k: sum(fl["groups"][x][k] for x in fl["groups"]) for k in ("energy", "filament", "dep", "maint", "extra", "work", "n")}
    if a["n"]:
        raw, pr, ex = a["energy"] + a["filament"], a["dep"] + a["maint"], a["extra"] + a["work"]
        cost = raw + pr + ex
        res = tot["revenue"] - cost
        rows = [
            {"l": t("Rohkosten"), "sub": _pair(t("Filament"), a["filament"], t("Strom"), a["energy"]), "from": 0, "parts": [(a["filament"], C_FIL), (a["energy"], C_POW)]},
            {"l": "+ " + t("Drucker"), "sub": _pair(t("Abschreibung"), a["dep"], t("Wartung"), a["maint"]), "from": raw, "parts": [(a["dep"], C_DEP), (a["maint"], C_MAINT)]},
            {"l": "+ " + t("Zubehör & Arbeit"), "from": raw + pr, "parts": [(ex, C_EXTRA)]},
            {"l": "= " + t("Gesamtkosten"), "from": 0, "parts": [(cost, C_SUM)], "cls": "sum"},
            {"l": t("Einnahmen"), "sub": t("nur von Kunden"), "from": 0, "parts": [(tot["revenue"], C_REV)]},
            ({"l": "= " + t("Ergebnis"), "from": cost, "parts": [(res, "var(--ok)")], "cls": "sum res pos"} if res >= 0 else
             {"l": "= " + t("Ergebnis"), "sub": t("Eigenbedarf, Verschenktes und Drucke ohne Kunde bringen nichts ein"),
              "from": tot["revenue"], "parts": [(-res, "var(--bad)")], "cls": "sum res neg", "val": _eur(res)}),
        ]
        panes.append(("alle", t("Alle"), _stairs(rows, t(
            "Alles zusammen. Das Ergebnis ist hier oft negativ, weil auch alles mitzählt, was du für dich druckst. Darum startet die Treppe bei „Kunden“."))))
    else:
        panes.append(("alle", t("Alle"), f'<p class="muted" style="margin:0">{t("Im Zeitraum noch keine Drucke.")}</p>'))

    seg = "".join(f'<a data-k="{k}" class="{"on" if i == 0 else ""}">{e(lbl)}</a>' for i, (k, lbl, _) in enumerate(panes))
    body = "".join(f'<div class="trp{" on" if i == 0 else ""}" data-k="{k}">{h}</div>' for i, (k, _, h) in enumerate(panes))
    legend = "".join(f'<span><i style="background:{c}"></i>{e(lbl)}</span>' for lbl, c in (
        (t("Filament"), C_FIL), (t("Strom"), C_POW), (t("Abschreibung"), C_DEP), (t("Wartung"), C_MAINT),
        (t("Zubehör & Arbeit"), C_EXTRA), (t("Einnahmen"), C_REV)))
    return (f'<div class="card" id="treppe" style="margin:0 0 12px"><div class="trh"><h3>{t("Wo das Geld bleibt")}</h3>'
            f'<span class="seg">{seg}</span></div><div class="tlg">{legend}</div>{body}</div>')


def groups_card(fl: dict[str, Any], rv: dict[str, Any]) -> str:
    """Vier Kästen: Kunden (Gewinn), Eigenbedarf (Rohkosten groß), Verschenkt, Ohne Kunde."""
    tot = rv["tot"]
    gs = fl["groups"]

    def cnt(g: dict[str, float]) -> str:
        return tn(int(g["n"]), "{n} Posten", "{n} Posten") + " · " + fmt_hours(g["hours"])

    def full(g: dict[str, float]) -> float:
        return sum(g[k] for k in ("energy", "filament", "dep", "maint", "extra", "work"))

    k = (f'<a href="#geld"><span class="h"><i style="background:var(--accent)"></i>{t("Kunden")}</span>'
         f'<b class="{"pos" if tot["profit"] >= 0 else "neg"}">{_eur(tot["profit"])}</b><em>{t("Gewinn")}</em>'
         f'<small>{t("Einnahmen")} <s>{_eur(tot["revenue"])}</s><br>{t("Selbstkosten")} <s>{_eur(tot["cost"])}</s><br>'
         f'{tn(int(tot["n"]), "{n} Posten", "{n} Posten")} · {fmt_hours(tot.get("hours") or 0)}</small></a>')
    g = gs["eigen"]
    own = (f'<a href="customers"><span class="h"><i style="background:var(--s6)"></i>{t("Eigenbedarf")}</span>'
           f'<b>{_eur(g["energy"] + g["filament"] + g["extra"])}</b><em>{t("Rohkosten (Filament + Strom)") if g["extra"] < 0.005 else t("Rohkosten + Zubehör")}</em>'
           f'<small>{t("+ {v} Drucker, schon bezahlt", v=_eur(g["dep"] + g["maint"]))}<br>{cnt(g)}</small></a>')
    g = gs["gift"]
    gift = (f'<a href="./?todo=verschenkt"><span class="h"><i style="background:var(--s7)"></i>{t("Verschenkt")}</span>'
            f'<b>{_eur(full(g))}</b><em>{t("Kosten")}</em>'
            f'<small>{t("roh {v}", v=_eur(g["energy"] + g["filament"]))}<br>{cnt(g)}</small></a>')
    g = gs["none"]
    none = (f'<a class="ghost" href="./?customer=none"><span class="h"><i style="background:var(--muted)"></i>{t("Ohne Kunde")}</span>'
            f'<b>{_eur(full(g))}</b><em>{t("Kosten")}</em>'
            f'<small>{t("roh {v}", v=_eur(g["energy"] + g["filament"]))}<br>{cnt(g)}'
            + (f' · <u>{t("zuordnen →")}</u>' if g["n"] else "") + "</small></a>")
    return (f'<div class="card" style="margin:0 0 12px"><h3>{t("Wofür gedruckt")}</h3><div class="grp">{k}{own}{gift}{none}</div>'
            f'<p class="trnote">{t("Eigenbedarf zeigt nur, was wirklich Geld gekostet hat; die Druckerkosten stehen klein darunter. Ohne Kunde = noch keinem Kunden zugeordnet oder Vorrat.")}</p></div>')


def _bar(pct: float, color: str) -> str:
    """Balken, der über 100 % weiterläuft: Skala bis max(100 %, Wert), Strich beim Ziel, Überschuss grün."""
    scale = max(100.0, pct)
    base = min(pct, 100) / scale * 100
    over = (pct - 100) / scale * 100 if pct > 100 else 0
    mark = f'<em style="left:{100 / scale * 100:.2f}%"></em>' if pct > 100 else ""
    return (f'<span class="trk"><i style="width:{base:.2f}%;background:{color};border-radius:7px 0 0 7px"></i>'
            + (f'<i class="over" style="left:{base:.2f}%;width:{over:.2f}%"></i>' if over else "") + f'{mark}</span>')


SHARE_NOTE = {
    "equal": "Haben Kunden einen Drucker schon ganz bezahlt, geht alles darüber gleichmäßig an die anderen, bis auch die bezahlt sind (Einstellungen → Drucker).",
    "rest": "Haben Kunden einen Drucker schon ganz bezahlt, geht alles darüber nach Restbetrag an die anderen, so werden alle gleichzeitig fertig (Einstellungen → Drucker).",
    "off": "Überschuss abbezahlter Drucker wird nicht verteilt (Einstellungen → Drucker).",
}


def printers_card(store: Store) -> str:
    """Statistik → Drucker: „Drucker abbezahlt“ (gesamte Laufzeit, unabhängig vom Zeitraum)."""
    from .deprec import month_label, overview, share_mode

    sts = [s for s in overview(store) if not s["hidden"]]
    if not sts:
        return (f'<div class="card" id="abschreibung" style="margin:0 0 12px"><h3>{t("Drucker abbezahlt")}</h3>'
                f'<p class="muted" style="margin:0">{t("Trag unter Einstellungen → Drucker Anschaffung und „Abschreiben über“ ein, dann siehst du hier, wie weit jeder Drucker abgeschrieben ist und was Kunden davon bezahlt haben.")} '
                f'<a href="settings#drucker">{t("Zu den Einstellungen")}</a></p></div>')
    cards = ""
    for s in sts:
        pct, goal, buy = s["pct"], s["goal"], s["buy"]
        if pct >= 100:
            when = (t("schon vor printlog") if s["before_reached"] else
                    fmt_date(datetime.fromtimestamp(s["reached_ts"]), "date") if s["reached_ts"] else "")
            badge = f'<span class="abadge ok">✓ {t("Ziel erreicht")}{" · " + e(when) if when else ""}</span>'
        elif s["paid_off"]:
            badge = f'<span class="abadge ok">✓ {t("Von Kunden bezahlt")}</span>'
        elif s["eta_ts"]:
            badge = f'<span class="abadge">{t("noch {h} · etwa {m}", h=fmt_num(goal - s["hours"], 0, "h"), m=month_label(s["eta_ts"]))}</span>'
        else:
            badge = f'<span class="abadge">{t("noch {h}", h=fmt_num(goal - s["hours"], 0, "h"))}</span>'
        over = (f' · {t("{h} über Ziel", h=fmt_num(s["hours"] - goal, 0, "h"))}' if pct > 100 else
                f' · {fmt_num(s["hours"], 0)} {t("von")} {fmt_num(goal, 0, "h")}')
        sub1 = (t("{a} vor printlog + {b} von printlog erfasst, alle Drucke", a=fmt_num(s["before"], 0, "h"), b=fmt_num(s["logged"], 0, "h"))
                if s["before"] else t("{b} von printlog erfasst, alle Drucke", b=fmt_num(s["logged"], 0, "h")))
        ppct = s["paid_pct"] or 0
        sub2 = (t("{a} vor printlog + {b} aus bezahlten Kundendrucken", a=_eur(s["paid_before"]), b=_eur(s["paid_log"]))
                if s["paid_before"] else t("{b} Abschreibung aus bezahlten Kundendrucken", b=_eur(s["paid_log"])))
        if s["paid_in"] >= 0.005:
            sub2 += " + " + t("{v} von abbezahlten Druckern ({n})", v=_eur(s["paid_in"]), n=e(", ".join(s["paid_from"])))
        ft = []
        if pct >= 100 and s["dep_value"] is not None:
            own = max(s["dep_value"] - s["paid"], 0)
            ft.append(t("Kaufpreis abgeschrieben, davon hast du {v} selbst getragen (Eigenbedarf, Verschenktes, Fehldrucke)", v=f"<b>{_eur(own)}</b>")
                      if own >= 0.005 else t("Kunden haben den Kaufpreis komplett eingespielt"))
        elif s["paid_off"]:
            ft.append(t("Kunden haben den Kaufpreis komplett eingespielt, das Stundenziel ist damit egal"))
        elif s["eta_ts"]:
            ft.append(t("Bei jetzigem Tempo (≈ {h} im Monat) ist das Ziel etwa im {m} erreicht",
                        h=fmt_num(s["pace"], 0, "h"), m=f"<b>{month_label(s['eta_ts'])}</b>"))
        if s["paid_out"] >= 0.005:
            ft.append(t("{v} darüber hinaus gehen in die Abzahlung der anderen Drucker", v=f"<b>{_eur(s['paid_out'])}</b>"))
        if s["before"] and s["paid_before"] is None:
            ft.append(t("Betrag von Kunden vor printlog nicht eingetragen") + f' · <a href="settings#drucker">{t("eintragen")}</a>')
        if s["before"] is None:
            ft.append(t("Startet mit printlog. Hat der Drucker vorher schon gedruckt?") + f' <a href="settings#drucker">{t("Stunden eintragen")}</a>')
        cards += (f'<div class="p"><div class="abh"><b>{e(s["name"])}</b><span>{t("Kaufpreis {v} · Ziel {h}", v=fmt_num(buy, 0, "€"), h=fmt_num(goal, 0, "h"))}</span>'
                  f'<span class="sp"></span>{badge}</div>'
                  f'<div class="row"><span>{t("Abschreibung erreicht")}</span>{_bar(pct, "var(--s1)")}'
                  f'<span class="n"><b>{fmt_num(pct, 0, "%")}</b>{over}</span></div><div class="sub">{sub1}</div>'
                  f'<div class="row"><span>{t("Von Kunden bezahlt")}</span>{_bar(ppct, "var(--ok)")}'
                  f'<span class="n"><b>{fmt_num(ppct, 0, "%")}</b> · {_eur(s["paid"])} {t("von")} {fmt_num(buy, 0, "€")}</span></div><div class="sub">{sub2}</div>'
                  + (f'<div class="ft">{"".join(f"<span>{x}</span>" for x in ft)}</div>' if ft else "") + "</div>")
    return (f'<div class="card" id="abschreibung" style="margin:0 0 12px"><div class="trh"><h3>{t("Drucker abbezahlt")}</h3>'
            f'<span class="muted" style="font-size:13px">{t("gesamte Laufzeit, unabhängig vom Zeitraum")}</span></div><div class="ab">{cards}</div>'
            f'<p class="trnote">{t("Abschreibung erreicht zählt alle Druckstunden, auch deine eigenen, gegen dein Ziel aus Einstellungen → Drucker (keine Lebensdauer, nur bis wann der Kaufpreis drin sein soll). Danach läuft der Balken einfach weiter. Von Kunden bezahlt zählt nur den Abschreibungsanteil von Drucken, die Kunden wirklich bezahlt haben, ohne Wartung. Pro Drucker in den Einstellungen abschaltbar.")} {t(SHARE_NOTE[share_mode(store)])}</p></div>')


def rank_card(rv: dict[str, Any]) -> str:
    """Geld: Kunden-Rangliste mit Gewinn pro Druckstunde (Sortierung umschaltbar)."""
    custs = [c for c in rv["customers"] if c["revenue"] or c["gift"]]
    phs = {c["id"]: (c["profit"] / c["hours"] if c.get("hours") else 0.0) for c in custs}
    custs.sort(key=lambda c: -phs[c["id"]])
    top = max((abs(v) for v in phs.values()), default=0) or 1
    rows = ""
    for i, c in enumerate(custs):
        ph = phs[c["id"]]
        cost = c["revenue"] - c["profit"]
        markup = f'{fmt_num(c["profit"] / cost * 100, 0, "%")}' if cost > 0.005 and c["revenue"] > 0.005 else "–"
        rows += (f'<tr data-ph="{ph:.4f}" data-profit="{c["profit"]:.2f}" data-revenue="{c["revenue"]:.2f}"><td class="pl">{i + 1}.</td>'
                 f'<td><a href="customer?id={c["id"]}">{e(c["name"])}</a></td>'
                 f'<td class="n" data-l="{e(t("Drucke"))}">{c["n"]}</td>'
                 f'<td class="n" data-l="{e(t("Stunden"))}">{fmt_num(c.get("hours") or 0, 0, "h")}</td>'
                 f'<td class="n" data-l="{e(t("Umsatz"))}">{_eur(c["revenue"])}</td>'
                 f'<td class="n" data-l="{e(t("Offen"))}">{_eur(c["open"]) if c["open"] >= 0.005 else "–"}</td>'
                 f'<td class="n {"pos" if c["profit"] >= 0 else "neg"}" data-l="{e(t("Gewinn"))}">{_eur(c["profit"])}</td>'
                 f'<td class="n" data-l="{e(t("Aufschlag"))}">{markup}</td>'
                 f'<td class="n" data-l="{e(t("Verschenkt"))}">{_eur(c["gift"]) if c["gift"] else "–"}</td>'
                 f'<td class="n bar" data-l="{e(t("Gewinn / Druckstunde"))}"><span class="bx"><i class="{"neg" if ph < 0 else ""}" '
                 f'style="width:{max(abs(ph) / top * 90, 3):.0f}px"></i><span>{_eur(ph)}</span></span></td></tr>')
    sort = "".join(f'<button type="button" data-k="{k}" class="{"on" if k == "ph" else ""}">{e(lbl)}</button>'
                   for k, lbl in (("ph", t("Gewinn pro Druckstunde")), ("profit", t("Gewinn")), ("revenue", t("Umsatz"))))
    return (f'<div class="card" style="margin-top:12px"><div class="trh"><h3>{t("Kunden-Rangliste")}</h3>'
            f'<span class="sortby">{t("Sortiert:")} {sort}</span></div>'
            f'<div class="wrap" style="border:0"><table class="stack rvt rk2"><thead><tr><th></th><th>{t("Kunde")}</th><th class="n">{t("Drucke")}</th>'
            f'<th class="n">{t("Stunden")}</th><th class="n">{t("Umsatz")}</th><th class="n">{t("Offen")}</th><th class="n">{t("Gewinn")}</th>'
            f'<th class="n">{t("Aufschlag")}</th><th class="n">{t("Verschenkt")}</th><th class="n">{t("Gewinn / Druckstunde")}</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>'
            f'<p class="trnote">{t("Gewinn pro Druckstunde zeigt, welche Aufträge deine Drucker am besten nutzen: viele Stunden mit wenig Gewinn rutschen nach unten. Aufschlag = Gewinn auf die Selbstkosten.")}</p></div>')
