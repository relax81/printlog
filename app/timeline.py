"""Verlauf: Drucke und Zahlungen in einer Zeitleiste, neueste oben.

Wiederverwendbar: render() bekommt fertige Einträge (Drucke und Zahlungen) und baut daraus zwei Darstellungen,
zwischen denen nur CSS umschaltet:
- breit (ab 1100 px): zwei Spuren mit Datumsachse in der Mitte, links Drucke, rechts Zahlungen
- schmal: eine kompakte Liste, Zahlungszeilen farbig abgesetzt
Ein Filter „Alles / Drucke / Zahlungen“ blendet per data-f am Container aus. Gewinn steht nur an Drucken; eine Zahlung
zeigt nur den Geldfluss und für welche Drucke sie war (gedruckt am …, nach n Tagen).

Eintrag Druck (kind="print"): ts, title, href, ref, price (float|None), profit (float|None), badge (HTML), link (Text unter dem Namen)
Eintrag Zahlung (kind="pay"): ts, label, amount, items [{title, href, ref, printed_ts}], note, action (HTML, z. B. Bon)
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from .i18n import t, tn
from .stats import MONTHS
from .ui import e, fmt_date, fmt_num

I_PRINT = ('<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
           'stroke-linejoin="round" aria-hidden="true"><path d="M6 9V3h12v6"/><rect x="3" y="9" width="18" height="8" rx="2"/>'
           '<path d="M6 14h12v7H6z"/></svg>')


def days_after(printed_ts: float | None, paid_ts: float) -> str:
    """„nach 4 Tagen“ nach Kalendertagen zwischen Druck und Zahlung."""
    if not printed_ts:
        return ""
    n = max(0, (date.fromtimestamp(paid_ts) - date.fromtimestamp(printed_ts)).days)
    return t("am selben Tag") if n == 0 else tn(n, "nach {n} Tag", "nach {n} Tagen")


def _eur(v: float | None) -> str:
    return fmt_num(v, 2, "€") if v is not None else "–"


def _month_key(ts: float) -> tuple[int, int]:
    d = datetime.fromtimestamp(ts)
    return d.year, d.month


def _month_head(key: tuple[int, int], sums: dict[tuple[int, int], list[float]], cls: str) -> str:
    pr, pay, n_pr, n_pay = sums.get(key, [0.0, 0.0, 0, 0])
    cls += (" has-pr" if n_pr else "") + (" has-pay" if n_pay else "")
    parts = []
    if pr >= 0.005:
        parts.append(t("gedruckt {v}", v=_eur(pr)))
    if pay >= 0.005:
        parts.append(t("bezahlt {v}", v=_eur(pay)))
    return (f'<div class="{cls}"><b>{t(MONTHS[key[1] - 1])} {key[0]}</b>'
            f'<span class="calc">{" · ".join(parts)}</span></div>')


def _pay_items(ev: dict[str, Any], arrow: str) -> str:
    out = ""
    for it in ev["items"]:
        when = ""
        if it.get("printed_ts"):
            when = t("gedruckt {d}", d=fmt_date(it["printed_ts"], "dm")) + ", " + days_after(it["printed_ts"], ev["ts"])
        ref = f' <span class="pid">{e(it["ref"])}</span>' if it.get("ref") else ""
        out += (f'<div class="tlc"><span>{arrow}<a href="{e(it["href"])}">{e(it["title"])}</a>{ref}</span>'
                f'<span class="tlw">{e(when)}</span></div>')
    return out


def _list(events: list[dict[str, Any]], sums: dict, profit: bool) -> str:
    """Schmale Darstellung: eine Liste."""
    rows = []
    month = None
    for ev in events:
        key = _month_key(ev["ts"])
        if key != month:
            month = key
            rows.append(_month_head(key, sums, "tlm"))
        if ev["kind"] == "print":
            ref = f' <span class="pid">{e(ev["ref"])}</span>' if ev.get("ref") else ""
            gain = ""
            sub = "".join(f"<small>{e(x)}</small>" for x in ev.get("extra") or [])
            if profit and ev.get("profit") is not None:
                gain = f'<span class="tlg calc {"pos" if ev["profit"] >= 0 else "neg"}"><b>{_eur(ev["profit"])}</b>{sub}</span>'
            elif profit:
                gain = f'<span class="tlg calc"><b>–</b>{sub}</span>'
            link = f'<small>→ {e(ev["link"])}</small>' if ev.get("link") else ""
            gain_m = f'<small class="tlgm">{t("Gewinn")} {gain}</small>' if gain and ev.get("profit") is not None else ""
            rows.append(
                f'<div class="tlr pr"><span class="tld"><b>{fmt_date(ev["ts"], "dm")}</b><small>{t("Druck")}</small></span>'
                f'<span class="tli">{I_PRINT}</span>'
                f'<span class="tlx"><a href="{e(ev["href"])}"><b>{e(ev["title"])}</b></a>{ref}'
                f'{link}{gain_m}</span>'
                f'<span class="tla calc">{_eur(ev.get("price"))}</span>{gain}<span class="tls">{ev.get("badge") or ""}</span></div>')
        else:
            note = f' <span class="muted">{e(ev["note"])}</span>' if ev.get("note") else ""
            rows.append(
                f'<div class="tlr pay"><span class="tld"><b>{fmt_date(ev["ts"], "dm")}</b><small>{datetime.fromtimestamp(ev["ts"]).strftime("%H:%M")}</small></span>'
                f'<span class="tli">💶</span>'
                f'<span class="tlx"><b>{e(ev["label"])}</b>{note}{_pay_items(ev, t("für") + " ")}</span>'
                f'<span class="tla calc"><b>{_eur(ev["amount"])}</b></span>{"<span class=tlg></span>" if profit else ""}'
                f'<span class="tls">{ev.get("action") or ""}</span></div>')
    return "".join(rows)


def _lanes(events: list[dict[str, Any]], sums: dict, profit: bool) -> str:
    """Breite Darstellung: zwei Spuren pro Tag, Datumsachse in der Mitte."""
    days: list[dict[str, Any]] = []
    for ev in events:
        d = date.fromtimestamp(ev["ts"])
        if not days or days[-1]["d"] != d:
            days.append({"d": d, "ts": ev["ts"], "pr": [], "pay": []})
        days[-1]["pr" if ev["kind"] == "print" else "pay"].append(ev)
    out = []
    month = None
    for day in days:
        key = (day["d"].year, day["d"].month)
        if key != month:
            month = key
            out.append(_month_head(key, sums, "tbm"))
        left = ""
        for ev in day["pr"]:
            ref = f'<span class="pid">{e(ev["ref"])}</span>' if ev.get("ref") else ""
            gain = ""
            if profit and ev.get("profit") is not None:
                gain = (f'<span class="calc {"pos" if ev["profit"] >= 0 else "neg"}">'
                        f'{t("Gewinn {v}", v=_eur(ev["profit"]))}</span>')
            meta = " · ".join(x for x in (ref, gain) if x)
            link = f'<div class="tbs"><span class="tbl">→ {e(ev["link"])}</span></div>' if ev.get("link") else ""
            if profit and ev.get("extra"):
                link += f'<div class="tbs tbe calc">{e(" · ".join(ev["extra"]))}</div>'
            left += (f'<div class="tbc"><div class="tbt"><a href="{e(ev["href"])}"><b>{e(ev["title"])}</b></a>'
                     f'<span class="calc">{_eur(ev.get("price"))}</span></div>'
                     f'<div class="tbs"><span>{meta}</span>{ev.get("badge") or ""}</div>{link}</div>')
        right = ""
        for ev in day["pay"]:
            note = f'<span class="muted">{e(ev["note"])}</span>' if ev.get("note") else "<span></span>"
            right += (f'<div class="tbc"><div class="tbt"><b>{e(ev["label"])} '
                      f'<small class="muted">{datetime.fromtimestamp(ev["ts"]).strftime("%H:%M")}</small></b>'
                      f'<b class="calc">{_eur(ev["amount"])}</b></div>{_pay_items(ev, "← ")}'
                      f'<div class="tbs">{note}{ev.get("action") or ""}</div></div>')
        cls = ("has-pr " if day["pr"] else "") + ("has-pay" if day["pay"] else "")
        out.append(f'<div class="tbd {cls}"><div class="tbl-l">{left}</div>'
                   f'<div class="tbx"><span>{fmt_date(day["ts"], "dm")}</span></div><div class="tbl-r">{right}</div></div>')
    return "".join(out)


def render(events: list[dict[str, Any]], title: str, *, profit: bool = True, pays: bool = True, more: str = "",
           all_events: list[dict[str, Any]] | None = None, anchor: str = "verlauf") -> str:
    """Karte „Verlauf“. events: neueste zuerst (schon gekürzt), all_events: für die Monatssummen."""
    if not events:
        return ""
    sums: dict[tuple[int, int], list[float]] = {}
    for ev in all_events or events:
        s = sums.setdefault(_month_key(ev["ts"]), [0.0, 0.0, 0, 0])
        if ev["kind"] == "print":
            s[0] += ev.get("price") or 0
        else:
            s[1] += ev.get("amount") or 0
    for ev in events:  # Filter: Monatsköpfe ohne passende Einträge ausblenden
        sums[_month_key(ev["ts"])][2 if ev["kind"] == "print" else 3] += 1
    seg = ""
    if pays:
        seg = (f'<span class="seg tlf" role="group">'
               f'<button type="button" data-f="" class="on">{t("Alles")}</button>'
               f'<button type="button" data-f="pr">{t("Drucke")}</button>'
               f'<button type="button" data-f="pay">{t("Zahlungen")}</button></span>')
    head = (f'<div class="tlh"><h3>{e(title)}</h3>{seg}<span class="sp"></span>{more}</div>')
    lanes = "" if not pays else (f'<div class="tlb"><div class="tbh"><span>{t("Drucke")}</span><span></span>'
                                 f'<span>{t("Zahlungen")}</span></div>{_lanes(events, sums, profit)}</div>')
    return (f'<div class="card tl{" np" if not profit else ""}{" solo" if not pays else ""}" id="{anchor}" data-f="">{head}'
            f'{lanes}<div class="tll">{_list(events, sums, profit)}</div></div>')


JS = """
document.addEventListener('click',ev=>{const b=ev.target.closest('.tlf button');if(!b)return;
 const c=b.closest('.tl');c.dataset.f=b.dataset.f;c.querySelectorAll('.tlf button').forEach(x=>x.classList.toggle('on',x===b));
 try{localStorage.setItem('tl-f',b.dataset.f)}catch(_){}});
(()=>{let f='';try{f=localStorage.getItem('tl-f')||''}catch(_){}
 if(f)document.querySelectorAll('.tl').forEach(c=>{const b=c.querySelector(`.tlf button[data-f="${f}"]`);if(b)b.click()})})();
"""

CSS = """
.tl{margin-top:12px}.tlh{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap;margin-bottom:10px}.tlh h3{margin:0}.tlh .sp{flex:1}
.tlh>a{font-size:14px}
.tlf{display:inline-flex;border:1px solid var(--line);border-radius:9px;overflow:hidden}
.tlf button{border:0;border-radius:0;background:none;color:var(--muted);padding:4px 12px;min-height:0;font-size:13px}
.tlf button.on{background:var(--accent);color:var(--bg);font-weight:600}
.tl .pid{font:600 10px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;letter-spacing:.05em;color:var(--muted);
 border:1px solid var(--line);border-radius:5px;padding:2px 5px;white-space:nowrap;vertical-align:1px}
.tl a{color:var(--fg);text-decoration:none}.tl a:hover{color:var(--accent)}
.tl .pos{color:var(--ok)}.tl .neg{color:var(--bad)}
.tl .btn.pb{min-height:30px;padding:0 10px;font-size:13px;white-space:nowrap}
/* Filter */
.tl[data-f=pr] .tlr.pay,.tl[data-f=pay] .tlr.pr{display:none}
.tl[data-f=pr] :is(.tbd,.tbm,.tlm):not(.has-pr),.tl[data-f=pay] :is(.tbd,.tbm,.tlm):not(.has-pay){display:none}
.tl[data-f=pr] .tbl-r .tbc,.tl[data-f=pay] .tbl-l .tbc{display:none}
/* schmal: Liste */
.tlm{display:flex;justify-content:space-between;gap:4px 10px;flex-wrap:wrap;padding:8px 12px;margin:8px 0 0;font-size:13px;color:var(--muted);
 background:color-mix(in srgb,var(--bg) 45%,var(--card));border-radius:8px}.tlm b{color:var(--fg)}
.tlr{display:grid;grid-template-columns:58px 28px minmax(0,1fr) 96px 96px 128px;gap:10px;align-items:center;padding:9px 12px;
 border-bottom:1px solid var(--line)}
.tl.np .tlr{grid-template-columns:58px 28px minmax(0,1fr) 96px 128px}
.tlr.pay{background:color-mix(in srgb,var(--accent) 5%,transparent);box-shadow:inset 3px 0 var(--accent)}
.tld{display:grid;line-height:1.25}.tld small{font-size:11px;color:var(--muted)}
.tli{width:28px;height:28px;border-radius:8px;display:grid;place-items:center;font-size:14px;color:var(--muted);
 background:color-mix(in srgb,var(--fg) 6%,transparent)}.tlr.pay .tli{background:color-mix(in srgb,var(--accent) 16%,transparent)}
.tlx{min-width:0;line-height:1.35}.tlx b{overflow-wrap:anywhere}.tlx>small{display:block;font-size:12px;color:var(--muted)}
.tlc{display:flex;flex-wrap:wrap;gap:0 8px;font-size:12px;color:var(--muted)}.tlc a{color:var(--accent)}
.tla,.tlg{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.tls{display:flex;justify-content:flex-end}
.tlgm{display:none!important}.tlg b{font-weight:600}.tlg small{display:block;font-size:11px;color:var(--muted);font-weight:400}
.tlgm .tlg{display:inline;text-align:left}.tlgm .tlg small{display:inline;margin-left:6px}
.tbe{font-size:12px}
/* breit: zwei Spuren */
.tlb{display:none}
.tbh{display:grid;grid-template-columns:1fr 76px 1fr;font-size:12px;font-weight:600;color:var(--muted);text-transform:uppercase;
 letter-spacing:.04em;padding-bottom:6px;border-bottom:1px solid var(--line)}.tbh span:first-child{text-align:right}
.tbm{text-align:center;margin:12px 0 2px;font-size:13px;color:var(--muted)}
.tbm b{display:inline-block;color:var(--fg);border:1px solid var(--line);border-radius:999px;padding:3px 12px;background:var(--bg)}
.tbm span{margin-left:8px}
.tbd{display:grid;grid-template-columns:1fr 76px 1fr;align-items:start}
.tbx{position:relative;align-self:stretch;display:flex;justify-content:center;align-items:flex-start}
.tbx:before{content:"";position:absolute;top:0;bottom:0;left:50%;width:2px;margin-left:-1px;background:var(--line)}
.tbx span{position:relative;z-index:1;margin-top:16px;background:var(--bg);border:1px solid var(--line);border-radius:7px;padding:3px 7px;
 font-size:12px;font-weight:700;white-space:nowrap}
.tbl-l,.tbl-r{display:grid;gap:8px;padding:8px 0;min-width:0}
.tbc{border:1px solid var(--line);border-radius:10px;padding:9px 12px;background:color-mix(in srgb,var(--fg) 3%,var(--card));position:relative}
.tbl-l .tbc:after,.tbl-r .tbc:before{content:"";position:absolute;top:24px;width:38px;height:2px;background:var(--line)}
.tbl-l .tbc:after{right:-39px}
.tbl-r .tbc{border-color:color-mix(in srgb,var(--accent) 45%,var(--line));background:color-mix(in srgb,var(--accent) 6%,var(--card))}
.tbl-r .tbc:before{left:-39px;background:color-mix(in srgb,var(--accent) 60%,var(--line))}
.tbt{display:flex;justify-content:space-between;gap:10px;align-items:baseline}.tbt .calc{white-space:nowrap;font-variant-numeric:tabular-nums}
.tbs{display:flex;justify-content:space-between;gap:4px 10px;align-items:center;flex-wrap:wrap;margin-top:4px;font-size:13px;color:var(--muted)}
.tbl{color:var(--accent)}.tbc .tlc{justify-content:space-between;font-size:13px;margin-top:3px}.tbc .tlc a{color:var(--muted)}
@media(min-width:1100px){.tl:not(.solo) .tlb{display:block}.tl:not(.solo) .tll{display:none}}
@media(max-width:700px){
 .tlr,.tl.np .tlr{grid-template-columns:28px minmax(0,1fr) auto;grid-template-areas:"i x a" "i d s";gap:2px 10px;padding:9px 4px}
 .tli{grid-area:i;align-self:start}.tlx{grid-area:x}.tla{grid-area:a;align-self:start}.tls{grid-area:s}
 .tld{grid-area:d;display:flex;gap:6px;font-size:12px;color:var(--muted)}.tld b{color:var(--fg);font-weight:600}
 .tlr>.tlg{display:none}.tlgm{display:block!important}.tlm{flex-direction:column}
 .tlr:has(.tlpills){grid-template-areas:"i x a" "i d d" "i s s"}.tlr:has(.tlpills) .tls{justify-content:flex-start;margin-top:4px}
 .tlpills{justify-content:flex-start!important}
}
"""
