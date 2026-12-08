"""Teil-Fehldruck: auf einer Platte ist nur ein Teil misslungen, der Rest ist gut.

Beispiel: Auf einer Platte liegen Brustschild und Fahne. Das Brustschild ist gut, die Fahne wird entsorgt.

* ``jobs.fail_parts``: misslungene Teile (Nummern wie in app/parts.py). Der Druck ist dann **kein** Fehldruck
  (``scrap = 0``), zählt aber mit seinen misslungenen Teilen als Fehldruck.
* ``jobs.fail_share``: Anteil der misslungenen Teile an Kosten und Preis (0–1). Vorschlag nach Gewicht, wenn
  printlog für alle Teile des Drucks Gramm kennt (Durchschnitt bzw. Schätzung pro Teil), sonst nach Anzahl der Teile.
  ``jobs.fail_src`` merkt sich, woher der Anteil stammt (weight | count | manual).
* Was der Kunde für die misslungenen Teile zahlt, regeln ``defect_charge``/``defect_value`` wie beim ganzen
  Fehldruck (nichts, anteilig, voll); die guten Teile werden normal berechnet (app/defects.py).
* Im Auftrag (app/plates.py) haken nur die guten Teile ihr Feld ab, die misslungenen bleiben offen bis zum Nachdruck.

Teile kennt printlog nur bei Drucken eines Auftrags (aus der Slicer-Datei oder „Was ist auf dieser Platte?“).
"""

from __future__ import annotations

import json
from typing import Any

from .db import Store
from .defects import fail_parts, fail_share, partial
from .i18n import t
from .ui import e, fmt_input, fmt_num

SOURCES = ("weight", "count", "manual")


def info(store: Store, job: dict[str, Any]) -> dict[str, Any] | None:
    """Teile des Drucks: {item, parts: [{n, name, g}], cols, names}. None ohne Auftrag/Teile."""
    from . import orders as od
    from . import parts as _parts
    from . import plates as pl

    if job.get("kind"):
        return None
    item = od.item_of_job(store, job)
    if item and not own_names(job):
        plates = pl.plates_of(store, item)
        names = {p["plate"]: p["name"] for p in plates}
        grams = {p["plate"]: p.get("g") for p in plates}
        objs = {p["plate"]: p.get("parts") for p in plates}
        cols = [c for c in _parts.job_cols(job, _parts.context(store, item.get("model_id")))[0] if c in names]
        if cols:
            return {"item": item, "cols": cols, "names": names,
                    "parts": [{"n": c, "name": names[c], "g": grams.get(c), "objs": objs.get(c)} for c in cols]}
    own = own_names(job)
    if len(own) < 2:
        return None
    # Teile, die du am Druck eingetragen hast (ohne Auftrag; Gewicht unbekannt → Anteil nach Anzahl)
    parts = [{"n": k + 1, "name": n, "g": None} for k, n in enumerate(own)]
    return {"item": None, "cols": [p["n"] for p in parts], "names": {p["n"]: p["name"] for p in parts}, "parts": parts}


def own_names(job: dict[str, Any]) -> list[str]:
    """Am Druck eingetragene Teile (Druck ohne Auftrag)."""
    try:
        v = json.loads(job.get("fail_names") or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x).strip()[:80] for x in v if str(x).strip()] if isinstance(v, list) else []


_SEP = r"\s*(?:&|\+|,|/|\bund\b|\band\b)\s*"


def _split_name(v: Any) -> list[str]:
    import re

    names = [x.strip() for x in re.split(_SEP, str(v or "")) if x.strip()]
    return names[:12] if len(names) >= 2 else []


def name_suggestions(store: Store, job: dict[str, Any], part: dict[str, Any] | None = None) -> list[str]:
    """Vorschlag, was auf der Platte lag. Bei einem Teil im Auftrag: dessen Name getrennt an „&“, „+“, „,“ oder „und“
    (z. B. „Brustschild & Fahne“), sonst die Objekte der Slicer-Datei. Ohne Auftrag: Objekte einer hochgeladenen
    Slicer-Datei (gleiche Datei und Platte), sonst der Druckname nach dem letzten „_“, ebenso getrennt."""
    from .orders import same_file

    if part:
        names = _split_name(part.get("name")) or [x.strip() for x in str(part.get("objs") or "").split(",") if x.strip()]
        if len(names) >= 2:
            return names[:12]
    f, p = job.get("gcode_file"), job.get("gcode_plate")
    if f and p:
        for r in store._conn.execute(
                "SELECT i.slicer_file, i.name, pi.parts FROM plate_info pi JOIN order_items i ON i.id = pi.item_id "
                "WHERE pi.plate = ? AND pi.parts IS NOT NULL AND pi.parts <> '' ORDER BY pi.id DESC", (int(p),)):
            if same_file(r["slicer_file"], f) or same_file(r["name"], f):
                names = [x.strip() for x in str(r["parts"]).split(",") if x.strip()]
                if len(names) >= 2:
                    return names[:12]
    return _split_name(str(job.get("task_name") or "").rsplit("_", 1)[-1])


def set_names(store: Store, job_id: int, names: list[str]) -> None:
    """Teile eines Drucks ohne Auftrag eintragen. Ändert sich die Liste, gilt wieder die ganze Platte als Fehldruck."""
    job = store.get(job_id)
    if not job:
        return
    clean = [n.strip()[:80] for n in names if n and n.strip()][:12]
    if clean == own_names(job):
        return
    store.update(job_id, fail_names=json.dumps(clean, ensure_ascii=False) if len(clean) >= 2 else None,
                 **({"scrap": 1, "fail_parts": None, "fail_share": None, "fail_src": None} if partial(job) else {}))
    store.refresh_projects()


def suggest(parts: list[dict[str, Any]], failed: list[int], src: str | None = None) -> tuple[float, str]:
    """Vorschlag für den Anteil: (Anteil 0–1, Quelle). Nach Gewicht nur, wenn alle Teile Gramm haben."""
    if not parts or not failed:
        return 0.0, src or "count"
    have_g = all((p.get("g") or 0) > 0 for p in parts)
    if src != "count" and have_g:
        tot = sum(p["g"] for p in parts)
        return round(sum(p["g"] for p in parts if p["n"] in failed) / tot, 4), "weight"
    return round(sum(1 for p in parts if p["n"] in failed) / len(parts), 4), "count"


def set_failed(store: Store, job_id: int, failed: list[int]) -> None:
    """Misslungene Teile festlegen. Keins = kein Fehldruck, alle = ganzer Fehldruck, sonst Teil-Fehldruck."""
    job = store.get(job_id)
    if not job:
        return
    inf = info(store, job)
    if not inf:
        return
    failed = sorted({c for c in failed if c in inf["cols"]})
    if not failed:
        store.update(job_id, scrap=0, fail_parts=None, fail_share=None, fail_src=None)
    elif len(failed) == len(inf["cols"]):
        store.update(job_id, scrap=1, fail_parts=None, fail_share=None, fail_src=None)
    else:
        src = job.get("fail_src") if job.get("fail_src") in SOURCES else None
        if src == "manual" and partial(job):
            share = fail_share(job)
        else:
            share, src = suggest(inf["parts"], failed, src)
        store.update(job_id, scrap=0, fail_parts=json.dumps(failed), fail_share=share, fail_src=src)
    store.refresh_projects()


def set_share(store: Store, job_id: int, src: str, pct: float | None = None) -> None:
    """Anteil setzen: weight | count (neu vorschlagen) oder manual (``pct`` in %)."""
    job = store.get(job_id)
    if not job or not partial(job):
        return
    if src == "manual":
        if pct is None:
            return
        store.update(job_id, fail_share=round(min(100.0, max(0.0, pct)) / 100, 4), fail_src="manual")
    else:
        inf = info(store, job)
        if not inf:
            return
        share, got = suggest(inf["parts"], fail_parts(job), src if src in SOURCES else None)
        store.update(job_id, fail_share=share, fail_src=got)
    store.refresh_projects()


def names_of(store: Store, job: dict[str, Any], which: str = "failed") -> list[str]:
    """Namen der misslungenen (``failed``) bzw. guten (``good``) Teile."""
    inf = info(store, job)
    if not inf:
        return []
    bad = set(fail_parts(job))
    return [p["name"] for p in inf["parts"] if (p["n"] in bad) == (which == "failed")]


# ---- Anzeige ---------------------------------------------------------------------------

def section(store: Store, job: dict[str, Any]) -> str:
    """Abschnitt „Was ist misslungen?“ im Fehldruck-Kasten (nur für Drucke mit bekannten Teilen)."""
    inf = info(store, job)
    jid = job["id"]
    act = f"api/jobs/{jid}/failparts"
    if not inf:
        return _names_form(store, job, act)
    part = partial(job)
    failed = set(fail_parts(job)) if part else set(inf["cols"])
    if len(inf["parts"]) < 2:
        # Nur ein Teil bekannt (z. B. „Brustschild & Fahne“): eintragen, was darauf lag
        return _names_form(store, job, act, part=inf["parts"][0])
    hid = '<input type="hidden" name="back" value="fd">'
    rows = ""
    for p in inf["parts"]:
        bad = p["n"] in failed
        others = sorted(failed - {p["n"]}) if bad else sorted(failed | {p["n"]})
        tog = "".join(f'<input type="hidden" name="part" value="{c}">' for c in others)
        g = f'~{fmt_num(p["g"], 0, "g")} · ' if p.get("g") else ""
        hint = t("bleibt im Auftrag offen") if bad else t("zählt im Auftrag als fertig")
        rows += (f'<form class="tp{" bad" if bad else ""}" method="post" action="{act}">{hid}<input type="hidden" name="do" value="parts">{tog}'
                 f'<div><b>{e(p["name"])}</b><small>{e(g + hint)}</small></div>'
                 f'<div class="tgl"><button{"" if bad else " disabled"} class="{"" if bad else "ok"}" title="{e(t("Teil ist gut"))}">✓ {e(t("gut"))}</button>'
                 f'<button{" disabled" if bad else ""} class="{"ko" if bad else ""}" title="{e(t("Teil ist misslungen"))}">✕ {e(t("misslungen"))}</button></div></form>')
    whole_btn = (f'<form method="post" action="{act}">{hid}<input type="hidden" name="do" value="whole">'
                 f'<button class="{"" if part else "on"}"{"" if part else " disabled"}>{e(t("Ganze Platte"))}</button></form>')
    seg = (f'<div class="tfseg">{whole_btn}<span class="{"on" if part else ""}">{e(t("Einzelne Teile"))}</span></div>')
    tip = "" if part else f'<p class="muted tftip">{e(t("Ist nur ein Teil misslungen? Tippe bei den guten Teilen auf „✓ gut“."))}</p>'
    if inf["item"] is None:  # Teile am Druck eingetragen: änderbar
        tip += f'<details class="tfedit"><summary>{e(t("Teile ändern"))}</summary>{_names_form(store, job, act, bare=True)}</details>'
    left = f'<div><h4>{e(t("Was ist misslungen?"))}</h4>{seg}{tip}<div class="tparts">{rows}</div></div>'
    right = ""
    if part:
        s = fail_share(job)
        pct = round(s * 100)
        cost = job.get("cost_total")
        src = job.get("fail_src") if job.get("fail_src") in SOURCES else "count"
        bad_names = [p["name"] for p in inf["parts"] if p["n"] in failed]
        have_g = all((p.get("g") or 0) > 0 for p in inf["parts"])
        g_bad = sum(p["g"] or 0 for p in inf["parts"] if p["n"] in failed) if have_g else 0
        g_all = sum(p["g"] or 0 for p in inf["parts"]) if have_g else 0
        chips = ""
        if have_g:
            chips += (f'<button name="src" value="weight" class="{"on" if src == "weight" else ""}">'
                      f'{e(t("nach Gewicht ({a} von {b} g)", a=fmt_input(round(g_bad)), b=fmt_input(round(g_all))))}</button>')
        chips += (f'<button name="src" value="count" class="{"on" if src == "count" else ""}">'
                  f'{e(t("nach Anzahl ({a} von {b})", a=len(failed), b=len(inf["parts"])))}</button>')
        chips += f'<span class="{"on" if src == "manual" else ""}">{e(t("von Hand"))}</span>'
        right = (f'<div><h4>{e(t("Anteil des Fehldrucks"))}</h4><div class="share">'
                 f'<div class="sh"><b>{pct} %</b><span class="muted">{e(t("der Druckkosten"))}</span><span class="sp"></span>'
                 f'<span class="muted calc">{e(t("{a} von {b}", a=fmt_num((cost or 0) * s, 2, "€"), b=fmt_num(cost, 2, "€")))}</span></div>'
                 f'<form method="post" action="{act}" class="tfsl">{hid}<input type="hidden" name="do" value="share"><input type="hidden" name="src" value="manual">'
                 f'<input type="range" name="pct" min="0" max="100" step="1" value="{pct}" aria-label="{e(t("Anteil des Fehldrucks"))}" '
                 f'style="--p:{pct}%" oninput="this.style.setProperty(\'--p\',this.value+\'%\');this.form.querySelector(\'output\').value=this.value+\' %\'" '
                 f'onchange="this.form.requestSubmit()"><output>{pct} %</output><noscript><button class="btn sm">OK</button></noscript></form>'
                 f'<div class="slab"><span class="r">✕ {e(", ".join(bad_names))} {pct} %</span><span class="g">✓ {e(t("gute Teile"))} {100 - pct} %</span></div>'
                 f'<form method="post" action="{act}" class="chipsrc">{hid}<input type="hidden" name="do" value="share">{chips}</form>'
                 f'<small>{e(t("Vorschlag nach Gewicht, wenn printlog die Gramm aller Teile kennt, sonst nach Anzahl. Mit dem Schieber anpassbar."))}</small>'
                 f'</div></div>')
    return f'<div class="tf"><div class="tfrow">{left}{right}</div></div>'


def _names_form(store: Store, job: dict[str, Any], act: str, bare: bool = False, part: dict[str, Any] | None = None) -> str:
    """Druck ohne Auftrag, ohne bekannte Teile oder mit nur einem Teil: eintragen, was auf der Platte lag."""
    names = own_names(job) or name_suggestions(store, job, part)
    rows = names + [""] * max(1, 3 - len(names))
    fields = "".join(f'<input name="name" maxlength="80" value="{e(n)}" placeholder="{e(t("Teil {n}", n=k + 1))}" '
                     f'aria-label="{e(t("Teil {n}", n=k + 1))}">' for k, n in enumerate(rows))
    form = (f'<form method="post" action="{act}" class="tfnames"><input type="hidden" name="do" value="names">{fields}'
            f'<button class="btn sm">{e(t("Teile übernehmen"))}</button></form>')
    if bare:
        return form
    if part:
        why = t("Was lag auf der Platte? Trag die Teile ein und tippe danach beim guten Teil auf „✓ gut“.")
        link = ""
    elif job.get("order_item_id"):
        why = t("printlog kennt die Teile dieser Platte nicht. Trag ein, was darauf lag – dann kannst du einzelne Teile als misslungen markieren.")
        link = ""
    else:
        why = t("Ist nur ein Teil der Platte misslungen? Trag ein, was darauf lag (mindestens zwei Teile) – dann markierst du einzelne Teile als misslungen.")
        link = (f'<p class="muted tfhint">{e(t("Gehört der Druck zu einem Auftrag? Dann ordne ihn zuerst zu (oben „📋 Zu Auftrag …“): Dort zählen die guten Teile gleich als fertig."))}</p>')
    return (f'<div class="tf"><h4>{e(t("Was ist misslungen?"))}</h4><p class="muted tfone">{e(why)}</p>'
            f'{form}{link}</div>')


CSS = """
.tf{margin:0 0 16px}.tf h4{margin:0 0 8px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.tfrow{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:22px;align-items:start}
.tfrow>div:only-child{grid-column:1/-1;max-width:640px}
.tfseg{display:flex;border:1px solid var(--line);border-radius:10px;overflow:hidden;margin:0 0 10px;max-width:420px}
.tfseg form{flex:1;margin:0;display:flex}.tfseg button,.tfseg span{flex:1;text-align:center;padding:9px 4px;font-weight:600;color:var(--muted);font-size:14px;border:0;border-radius:0;background:none;font-family:inherit}
.tfseg button{cursor:pointer}.tfseg span{border-left:1px solid var(--line)}
.tfseg .on{background:var(--accent);color:var(--bg)}.tfseg button:disabled{cursor:default}
.tftip,.tfone{font-size:13.5px;margin:0 0 10px}
.tparts{display:flex;flex-direction:column;gap:8px}
.tp{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:10px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px 10px 8px 14px;margin:0}
.tp b{font-size:15px;display:block}.tp small{display:block;color:var(--muted);font-size:12.5px}
.tp.bad{border-color:color-mix(in srgb,var(--bad) 65%,var(--line));background:color-mix(in srgb,var(--bad) 10%,var(--card))}.tp.bad b{color:var(--bad)}
.tgl{display:flex;border:1px solid var(--line);border-radius:9px;overflow:hidden}
.tgl button{padding:7px 12px;font-size:13.5px;font-weight:700;color:var(--muted);background:none;border:0;border-radius:0;cursor:pointer;font-family:inherit;min-height:36px}
.tgl button+button{border-left:1px solid var(--line)}.tgl button:disabled{cursor:default}
.tgl button.ok{background:color-mix(in srgb,var(--ok) 22%,var(--card));color:var(--ok)}
.tgl button.ko{background:color-mix(in srgb,var(--bad) 25%,var(--card));color:var(--bad)}
.share{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.share .sh{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}.share .sh b{font-size:22px;color:var(--bad)}.share .sh .sp{flex:1}
.share small{color:var(--muted);font-size:12.5px;display:block;line-height:1.4;margin-top:8px}
.tfsl{display:flex;align-items:center;gap:10px;margin:12px 0 4px}.tfsl output{font-weight:700;font-variant-numeric:tabular-nums;min-width:44px;text-align:right}
.tfsl input[type=range]{flex:1;-webkit-appearance:none;appearance:none;height:10px;border-radius:6px;padding:0;border:0;min-height:0;
 background:linear-gradient(90deg,var(--bad) 0 var(--p),color-mix(in srgb,var(--ok) 45%,var(--line)) var(--p) 100%)}
.tfsl input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:22px;height:22px;border-radius:50%;background:var(--fg);box-shadow:0 1px 4px #0008;cursor:pointer}
.tfsl input[type=range]::-moz-range-thumb{width:22px;height:22px;border-radius:50%;background:var(--fg);border:0;box-shadow:0 1px 4px #0008;cursor:pointer}
.slab{display:flex;justify-content:space-between;gap:10px;font-size:12.5px}.slab .r{color:var(--bad);font-weight:700}.slab .g{color:var(--ok);font-weight:700}
.chipsrc{display:flex;gap:6px;margin-top:10px;flex-wrap:wrap}
.chipsrc button,.chipsrc span{border:1px solid var(--line);border-radius:999px;padding:3px 10px;font-size:12.5px;color:var(--muted);background:none;font-family:inherit;cursor:pointer;min-height:0}
.chipsrc span{cursor:default;line-height:1.4;display:inline-flex;align-items:center}.chipsrc button{line-height:1.4}
.chipsrc .on{border-color:color-mix(in srgb,var(--accent) 60%,var(--line));color:var(--fg);background:color-mix(in srgb,var(--accent) 15%,var(--card))}
.tfnames{display:flex;flex-wrap:wrap;gap:8px;align-items:center;max-width:720px}.tfnames input{flex:1 1 160px;min-width:0}
.tfhint{font-size:13px;margin:8px 0 0}.tfedit{margin:0 0 10px;font-size:13.5px}.tfedit summary{cursor:pointer;color:var(--accent)}.tfedit form{margin-top:8px}
.tfsplit{margin-top:4px}.tfsplit form{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}.tfsplit form p{flex-basis:100%;margin:0;font-size:13px}
@media (max-width:760px){.tfrow{grid-template-columns:1fr;gap:14px}.tfseg{max-width:none}.tp{padding:8px 8px 8px 12px}.tgl button{padding:7px 9px}}
"""
