"""Modellseite: alles zu einem Modell auf einer Seite (Kennzahlen, Fotos, Design, Platten, Drucke, Aufträge, Links).

Erreichbar über einen Klick auf den Modellnamen in der Modelle-Liste. Umbenennen geht über ✏️ neben dem Namen."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import gallery
from . import models as mdl
from . import orders as od
from . import report
from .db import Store, code_label
from .i18n import t, tn
from .pages import BDG_CSS, _status_badges
from .ui import e, fmt_date, fmt_hours, fmt_input, fmt_num, layout, printer_names

JOBS_N = 30  # Drucke in der Tabelle, der Rest über „alle in der Druckliste“


def _links(jobs: list[dict[str, Any]]) -> str:
    urls = list(dict.fromkeys(j["project_url"] for j in reversed(jobs) if j.get("project_url")))
    out = ""
    for u in urls[:6]:
        host = urlparse(u).netloc.removeprefix("www.") or u
        out += f'<a class="btn sm" href="{e(u)}" target="_blank" rel="noopener">🔗 {e(host)}</a>'
    return out


def _design_form(mid: int, m: dict[str, Any]) -> str:
    spread = m.get("design_mode") == "spread"
    dm = fmt_input(m.get("design_min")) if m.get("design_min") else ""
    return (f'<form method="post" action="api/models/{mid}" class="mdf mdd"><div class="mdbox"><label class="mdes"><span class="lb">✏️ {e(t("Design"))}</span>'
            f'<span class="mv"><input class="num" name="design_min" value="{dm}" inputmode="decimal" placeholder="0"> min</span></label>'
            f'<div class="mr2"><div class="mseg" role="radiogroup" aria-label="{e(t("Berechnen"))}">'
            f'<label title="{e(t("beim ersten berechneten Druck"))}"><input type="radio" name="design_mode" value="first"{"" if spread else " checked"}><span>{e(t("Einmalig"))}</span></label>'
            f'<label><input type="radio" name="design_mode" value="spread"{" checked" if spread else ""}><span>{e(t("Verteilt"))}</span></label></div>'
            f'<span class="spn"{"" if spread else " hidden"}>{e(t("auf"))} <input class="num" name="spread_n" value="{m.get("spread_n") or 3}" inputmode="numeric"> {e(t("Drucke"))}</span></div></div>'
            f'<span class="msv" aria-live="polite"></span></form>')


def _plates(d: dict[str, Any]) -> str:
    rows = [r for r in d["rows"] if r["nr"]]
    if not rows:
        return ""
    trs = ""
    for r in rows:
        est = '≈ ' if r.get("est") else ""
        cost = fmt_num(r["cost"], 2, "€") if r.get("cost") is not None else "–"
        trs += (f'<tr><td><b>{e(r["nr"])}</b> {e(r["name"] or "")}<small>{e(", ".join(r["printers"]))}</small></td>'
                f'<td class="n">{est}{fmt_hours(r["min"] / 60) if r.get("min") else "–"}</td>'
                f'<td class="n">{est}{fmt_num(r["g"], 0, "g") if r.get("g") else "–"}</td>'
                f'<td class="n calc">{est}{cost}</td><td class="n">{e(r["state"])}</td></tr>')
    return (f'<div class="obox"><h3>🧩 {e(t("Platten"))}</h3><table class="lt"><thead><tr><th>{e(t("Platte"))}</th>'
            f'<th class="n">{e(t("Zeit"))}</th><th class="n">{e(t("Filament"))}</th><th class="n calc">{e(t("Kosten"))}</th>'
            f'<th class="n">{e(t("gedruckt"))}</th></tr></thead><tbody>{trs}</tbody></table>'
            f'<p class="muted gnote">{e(t("Ø der gelungenen Drucke je Platte; ≈ = Schätzung, noch nicht gedruckt."))}</p></div>')


def _jobs_table(store: Store, mid: int, jobs: list[dict[str, Any]]) -> str:
    if not jobs:
        return ""
    names = printer_names(store)
    custs = {c["id"]: c["name"] for c in store.customers() if c.get("id")}
    trs = ""
    for j in list(reversed(jobs))[:JOBS_N]:
        code = code_label(j.get("code"))
        cust = custs.get(j.get("customer_id"))
        cost = report._full_cost(j)
        trs += (f'<tr><td class="d">{fmt_date(j.get("start_ts"), "date_s")}</td>'
                f'<td><a href="job?id={j["id"]}">{e(j.get("task_name") or "–")}</a>'
                f'<small>{e(" · ".join(x for x in (code, names.get(j["printer"], j.get("printer_name") or j["printer"])) if x))}{f'<span class="mbc"> · {e(cust)}</span>' if cust else ""}</small></td>'
                + (f'<td class="cu"><a href="customer?id={j["customer_id"]}">{e(cust)}</a></td>' if cust else '<td class="cu"></td>') +
                f'<td class="st">{_status_badges(j)}</td>'
                f'<td class="n">{int(j.get("quantity") or 1)} {e(t("Stk."))}</td>'
                f'<td class="n calc">{fmt_num(cost, 2, "€") if cost is not None else "–"}</td></tr>')
    more = (f'<a class="more" href="./?model={mid}">{e(t("Alle {n} Drucke in der Druckliste", n=len(jobs)))} →</a>'
            if len(jobs) > JOBS_N else f'<a class="more" href="./?model={mid}">{e(t("In der Druckliste zeigen"))} →</a>')
    return (f'<div class="obox"><h3>🖨 {e(t("Drucke"))} <small class="muted">{len(jobs)}</small></h3>'
            f'<table class="lt mjt"><tbody>{trs}</tbody></table>{more}</div>')


def page_model(store: Store, mid: int, image_dir: Path) -> str | None:
    m = mdl.model(store, mid)
    if not m:
        return None
    d = report.model_data(store, mid, image_dir, "", prices=False)
    if not d:
        return None
    jobs = [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, {Store.SCRAP_SQL} AS is_scrap FROM jobs WHERE model_id = ? AND kind IS NULL ORDER BY start_ts", (mid,))]
    # Aufträge stehen als Links in der eigenen Zeile darunter
    meta = " · ".join(x for x in d["meta"].split(" · ") if not x.startswith(t("Aufträge:")))
    here = f"model?id={mid}"
    act = f"api/models/{mid}"
    fav = bool(m.get("fav"))
    hid = bool(m.get("hidden"))
    forms = (f'<form id="fav{mid}" method="post" action="{act}" hidden><input type="hidden" name="fav" value="{"0" if fav else "1"}">'
             f'<input type="hidden" name="back" value="{here}"></form>'
             f'<form id="hd{mid}" method="post" action="{act}" hidden><input type="hidden" name="hidden" value="{"0" if hid else "1"}">'
             f'<input type="hidden" name="back" value="{here}"></form>')
    star = (f'<button form="fav{mid}" class="mstar{" on" if fav else ""}" title="{e(t("Favorit entfernen") if fav else t("Als Favorit markieren"))}" '
            f'aria-pressed="{"true" if fav else "false"}">{"★" if fav else "☆"}</button>')
    img = gallery.model_photo(store, mid) or next((j["image"] for j in reversed(jobs) if j.get("image")), None)
    pic = f'<img src="images/{e(img)}" alt="" class="gz">' if img else '<span class="ph"></span>'
    aliases = [r["alias"] for r in store._conn.execute("SELECT alias FROM model_aliases WHERE model_id = ? ORDER BY alias", (mid,))]
    al = ""
    for i, a in enumerate(aliases):
        forms += (f'<form id="al{mid}_{i}" method="post" action="{act}" hidden><input type="hidden" name="unalias" value="{e(a)}">'
                  f'<input type="hidden" name="back" value="{here}"></form>')
        al += f'<span class="al"><span>{e(a)}</span><button form="al{mid}_{i}" title="{e(t("Alias entfernen"))}">×</button></span>'
    if al:
        al = f'<div class="als" title="{e(t("Frühere Namen, an denen printlog neue Drucke weiter erkennt"))}">{al}</div>'
    col = bool(m.get("collected"))
    forms += (f'<form id="co{mid}" method="post" action="{act}" hidden><input type="hidden" name="collected" value="{"0" if col else "1"}">'
              f'<input type="hidden" name="back" value="{here}"></form>')
    coll_btn = (f'<button form="co{mid}" class="btn" title="{e(t("Karte aus der Sammlung nehmen. Drucke und Erkennung bleiben."))}">📚 {e(t("Aus Sammlung nehmen"))}</button>'
                if col else
                f'<button form="co{mid}" class="btn" title="{e(t("Als Karte in die Sammlung, wenn du es wieder drucken willst"))}">📚 {e(t("In Sammlung"))}</button>')
    hid_note = f'<span class="mhid">🙈 {e(t("ausgeblendet"))}</span>' if hid else ""
    hide_btn = (f'<button form="hd{mid}" class="btn" title="{e(t("Wieder in der Liste zeigen"))}">👁 {e(t("Einblenden"))}</button>' if hid else
                f'<button form="hd{mid}" class="btn" title="{e(t("Aus der Liste nehmen. Drucke und Kosten bleiben; druckst du es wieder, taucht es von selbst auf."))}">🙈 {e(t("Ausblenden"))}</button>')
    head = (f'<a class="back" href="models#m{mid}">← {e(t("Modelle"))}</a>'
            f'<div class="mph"><div class="mphi">{pic}</div><div class="mpht">'
            f'<form method="post" action="{act}" class="mdf mdh">{mdl.title_edit(mid, m["name"], star, tag="span")}'
            f'<span class="msv" aria-live="polite"></span></form>'
            f'<small class="muted">{e(meta)}</small>{hid_note}{mdl._order_line(mdl.order_links(store).get(mid))}{al}</div>'
            f'<div class="mphb"><button type="button" class="btn oagain" data-model="{mid}">↻ {e(t("Nochmal drucken"))}</button>'
            f'<a class="btn" href="export/model/{mid}.pdf" target="_blank" rel="noopener" title="{e(t("Bericht zum Archivieren: Fotos, Platten, Drucke, Links und QR-Codes"))}">📄 {e(t("Bericht"))}</a>'
            f'<button type="button" class="btn mmb" data-id="{mid}" data-name="{e(m["name"])}">⇢ {e(t("Zusammenlegen"))}</button>'
            f'{coll_btn}{hide_btn}</div></div>')
    good = [j for j in jobs if j.get("state") == "done" and not j.get("is_scrap")]
    avg = report._avg([x for j in good for x in [report._full_cost(j)] if x is not None])
    tiles = "".join(f'<div><span>{e(k)}</span><b>{e(v)}</b></div>' for k, v in d["tiles"])
    tiles += (f'<div class="calc"><span>{e(t("Ø Kosten pro Druck"))}</span><b>{fmt_num(avg, 2, "€") if avg is not None else "–"}</b></div>')
    links = _links(jobs)
    side = (f'<div class="obox"><h3>✏️ {e(t("Designzeit"))}</h3>{_design_form(mid, m)}'
            f'<p class="muted gnote">{e(t("Wird einmal beim ersten berechneten Druck berechnet oder auf mehrere verteilt."))}</p></div>'
            + (f'<div class="obox"><h3>🔗 {e(t("Links"))}</h3><div class="mpl">{links}</div></div>' if links else "")
            + (f'<div class="obox"><h3>📝 {e(t("Notiz"))}</h3><p style="margin:0;white-space:pre-wrap">{e(m["note"])}</p></div>' if m.get("note") else ""))
    main = gallery.model_box(store, mid) + _plates(report.model_data(store, mid, image_dir, "", prices=True) or d) + _jobs_table(store, mid, jobs)
    body = (f'<style>{mdl.CSS}{od.CSS}{gallery.CSS}{BDG_CSS}{CSS}</style>{head}<div class="rvk mpk">{tiles}</div>'
            f'<div class="mpg"><div>{main}</div><div>{side}</div></div>{forms}'
            f'{mdl.merge_dialog(mdl.merge_data(store))}{od.again_dialog(store)}')
    js = mdl.MODELS_JS.replace("%Q%", json.dumps(t("„{a}“ mit „{b}“ zusammenlegen? Drucke und Namen wandern in „{b}“.")))
    return layout(m["name"], "models", body, js + od.AGAIN_JS + gallery.JS)


CSS = """
.mph{display:grid;grid-template-columns:88px minmax(0,1fr) auto;gap:16px;align-items:center;margin:4px 0 14px}
.mphi img,.mphi .ph{width:88px;height:88px;border-radius:14px;object-fit:cover;display:block;background:color-mix(in srgb,var(--fg) 6%,transparent)}
.mpht{min-width:0;display:flex;flex-direction:column;gap:4px}.mpht small{display:block}
.mdh{display:flex;align-items:center;gap:10px;margin:0}.mdh .mnl{min-width:0;flex:1;display:flex;align-items:center;gap:6px}
.mdh .mttl{font-size:26px;line-height:1.2;padding:2px 0}.mdh .mtin{font-size:20px;font-weight:700}
.mphb{display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end}
.rvk{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:0 0 14px}
.rvk>div{border:1px solid var(--line);border-radius:10px;padding:10px 12px}.rvk span{display:block;font-size:12px;color:var(--muted)}
.rvk b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.mpg{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:14px;align-items:start}
.mdd{display:block;margin:0}.mdd .mdbox{max-width:270px}.mpl{display:flex;gap:6px;flex-wrap:wrap}
table.lt{width:100%;border-collapse:collapse;font-size:14px}.lt td{padding:8px 6px;border-bottom:1px solid var(--line);vertical-align:middle}
.lt tr:last-child td{border-bottom:0}.lt .n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.lt .d{white-space:nowrap;color:var(--muted)}
.lt a{color:var(--fg);text-decoration:none;font-weight:600}.lt a:hover{color:var(--accent)}.lt small{display:block;color:var(--muted);font-size:12px}
.lt th{font-size:12px;font-weight:600;color:var(--muted);text-align:left;padding:0 6px 6px;border-bottom:1px solid var(--line)}.lt th.n{text-align:right}
.mbc{display:none}.more{display:inline-block;margin-top:8px;color:var(--accent);text-decoration:none;font-size:14px}
@media(max-width:1000px){.mph{grid-template-columns:72px minmax(0,1fr)}.mphi img,.mphi .ph{width:72px;height:72px}.mphb{grid-column:1/-1;justify-content:stretch}
 .mphb .btn{flex:1 1 auto;justify-content:center}.mpg{grid-template-columns:minmax(0,1fr)}}
@media(max-width:700px){.mdh .mttl{font-size:21px}.mjt .st,.mjt .cu{display:none}.mbc{display:inline}.lt td{padding:8px 4px}}
"""
