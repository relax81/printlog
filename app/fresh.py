"""Karte „Neu gedruckt“: alle Fragen zu einem fertigen Druck an einem Ort, vorbelegt, ein Tipp auf „Passt“.

Bisher verteilten sich die Fragen nach einem Druck auf vier Orte: Modell und Auftrag in der Glocke, Kunde als Chip in
der Druckliste, Stückzahl und Arbeit & Zubehör auf der Druckseite. Die Karte zeigt sie zusammen:

* **Modell** – erkannt (grün) oder Vorschlag aus der Glocke (gelb) mit Auswahl, „eigenes Modell“ inklusive.
* **Auftrag / Projekt** – zugeordnete Position, Frage der Glocke oder „Zum Projekt?“ (app/projhints.py).
* **Kunde** – vom Druck, vom Auftrag oder der Kunde, für den das Modell meist gedruckt wurde.
* **Stückzahl** – Vorschlag aus Gewicht pro Stück der letzten Drucke des Modells. Gleiche Platte heißt nicht gleiche
  Stückzahl (mal 6, mal 23 Objekte), deshalb gelb mit Begründung, sobald der Vorschlag vom letzten Mal abweicht.
* **Arbeit & Zubehör** – wie beim letzten Druck des Modells (Häkchen), rechnet mit der Stückzahl.
* **Lagerort** – optional.

``jobs.fresh``: NULL = noch nicht durchgesehen, 1 = durchgesehen. Gefragt wird nur für Drucke, die nach dem ersten Start
dieser Funktion fertig wurden (Einstellung ``fresh_since``), damit die Historie keine Flut auslöst.
"""

from __future__ import annotations

import json
import statistics
import time
from typing import Any

from .db import Store, code_label
from .i18n import is_en, t, tn
from .ui import e, fmt_date, fmt_hours, fmt_input, fmt_num, layout, parse_num

OPEN_SQL = ("jobs.kind IS NULL AND jobs.state = 'done' AND jobs.fresh IS NULL AND jobs.project_id IS NULL "
            "AND COALESCE(jobs.split, 0) = 0 AND COALESCE(jobs.end_ts, jobs.start_ts) >= ?")


def _since(store: Store) -> float:
    s = store.settings().get("fresh_since")
    if not s:
        now = time.time()
        store.set_setting("fresh_since", f"{now:.0f}")
        return now
    return float(s)


def open_jobs(store: Store, limit: int | None = None) -> list[dict[str, Any]]:
    """Fertige Drucke, die noch nicht durchgesehen sind, neueste zuerst."""
    ids = [r[0] for r in store._conn.execute(
        f"SELECT id FROM jobs WHERE {OPEN_SQL} ORDER BY start_ts DESC, id DESC" + (f" LIMIT {int(limit)}" if limit else ""),
        (_since(store),))]
    return [j for j in (store.get(i) for i in ids) if j]


def count(store: Store) -> int:
    return int(store._conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {OPEN_SQL}", (_since(store),)).fetchone()[0])


def is_open(store: Store, job: dict[str, Any]) -> bool:
    return bool(store._conn.execute(f"SELECT 1 FROM jobs WHERE id = ? AND {OPEN_SQL}", (job["id"], _since(store))).fetchone())


# ---- Vorschläge ----------------------------------------------------------------------

def _grams(j: dict[str, Any]) -> float | None:
    return j.get("weight_g") or j.get("filament_g")


def qty_suggest(store: Store, job: dict[str, Any]) -> dict[str, Any] | None:
    """Stückzahl aus Gewicht pro Stück der letzten guten Drucke desselben Modells.

    {"qty", "last" (letzter Druck), "gpp", "sure"} oder None ohne Modell/Gewicht/Historie."""
    g = _grams(job)
    if not job.get("model_id") or not g:
        return None
    rows = [dict(r) for r in store._conn.execute(
        f"SELECT id, quantity, weight_g, filament_g, start_ts, end_ts, gcode_plate FROM jobs WHERE kind IS NULL AND model_id = ? "
        f"AND id <> ? AND state = 'done' AND NOT {Store.SCRAP_SQL} AND COALESCE(weight_g, filament_g) > 0 "
        "ORDER BY start_ts DESC LIMIT 6", (job["model_id"], job["id"]))]
    if not rows:
        return None
    gpps = [_grams(r) / (r.get("quantity") or 1) for r in rows]
    gpp = statistics.median(gpps)
    last = rows[0]
    lq = last.get("quantity") or 1
    lg = _grams(last) or 0
    if lg and abs(g - lg) <= 0.1 * lg:  # praktisch gleiches Gewicht wie beim letzten Mal: gleiche Stückzahl
        qty = lq
    else:
        qty = max(1, round(g / gpp)) if gpp else lq
    return {"qty": int(qty), "last": last, "gpp": gpp, "sure": qty == lq}


def customer_suggest(store: Store, job: dict[str, Any]) -> tuple[int | None, str, str]:
    """(Kunde, Name, Herkunft) – vom Druck, sonst der Kunde, für den das Modell meist gedruckt wurde."""
    if job.get("customer_id"):
        src = t("vom Auftrag") if job.get("order_item_id") else t("eingetragen")
        return job["customer_id"], job.get("customer_name") or "", src
    s = store.customer_suggestions([job.get("task_name") or ""]).get(job.get("task_name") or "")
    if s:
        return s[0], s[1], tn(s[2], "gleiches Modell {n}× für diesen Kunden", "gleiches Modell {n}× für diesen Kunden")
    return None, "", ""


# ---- Karte -----------------------------------------------------------------------------

def _chip(text: str, tone: str = "y") -> str:
    return f'<span class="ach {tone}">{e(text)}</span>'


def _field(label: str, body: str, warn: bool = False, wide: bool = False) -> str:
    return (f'<div class="ngf{" warn" if warn else ""}{" wide" if wide else ""}"><small>{e(label)}</small>'
            f'<div class="v">{body}</div></div>')


def _model_field(store: Store, job: dict[str, Any]) -> tuple[str, bool]:
    from . import models as mdl

    names = mdl.names(store)
    cur = job.get("model_id")
    st = job.get("model_state") or ""
    cands = [c[0] for c in json.loads(job.get("model_cands") or "[]") if c and c[0] in names]
    if job.get("model_hint"):
        opts = list(dict.fromkeys([*([cur] if cur else []), *cands]))
        pre = cur if cur and st == "tentative" else (cands[0] if cands and st == "tentative" else "new")
        sel = "".join(f'<option value="{m}"{" selected" if m == pre else ""}>{e(names[m])}</option>' for m in opts)
        sel += f'<option value="new"{" selected" if pre == "new" else ""}>＋ {e(t("eigenes Modell"))}</option>'
        body = (f'<select name="model" aria-label="{e(t("Modell"))}">{sel}</select>{_chip(t("Vorschlag, bitte prüfen"), "m")}'
                f'<a class="chg" href="hints#mh{job["id"]}">{e(t("Bilder vergleichen"))}</a>')
        return body, True
    if not cur:
        return f'<span class="muted">{e(t("wird gleich erkannt"))}</span><input type="hidden" name="model" value="">', False
    why = {"auto": t("erkannt"), "confirmed": t("bestätigt"), "new": t("neues Modell")}.get(st, t("erkannt"))
    return (f'<b>{e(names.get(cur, "?"))}</b>{_chip("✓ " + why, "y")}<input type="hidden" name="model" value="{cur}">'
            f'<a class="chg" href="models?q={e(names.get(cur, ""))}">{e(t("ändern"))}</a>'), False


def _order_field(store: Store, job: dict[str, Any]) -> tuple[str, bool]:
    from . import orders as od
    from . import projhints as ph

    it = od.item_of_job(store, job)
    if it:
        label = it.get("model_name") or it.get("name") or t("Position")
        return (f'<b>📋 {e(it.get("title") or t("Auftrag"))}</b><span class="muted">{e(t("Position „{p}“", p=label))}</span>'
                f'<a class="chg" href="order?id={it["order_id"]}">{e(t("öffnen"))}</a>'), False
    items = {i["id"]: i for i in od._open_items(store)}
    asked = job.get("order_state") == "ask"
    cand_ids = json.loads(job.get("order_cands") or "[]") if asked else [i["id"] for i in od.matches(store, job, list(items.values()))]
    cands = [items[c] for c in cand_ids if c in items]
    out, warn = "", False
    if cands:
        pre = cands[0]["id"] if asked or len(cands) == 1 else ""
        sel = f'<option value="">{e(t("– kein Auftrag –"))}</option>' + "".join(
            f'<option value="{i["id"]}"{" selected" if i["id"] == pre else ""}>📋 {e(i["order"].get("title") or t("Auftrag"))} · '
            f'{e(i["order"].get("customer_name") or "")} · {e(i.get("model_name") or i.get("name") or "")}</option>' for i in cands)
        out += f'<select name="order_item" aria-label="{e(t("Auftrag"))}">{sel}</select>'
        if asked:
            out += _chip(t("passt zu mehreren"), "m")
            warn = True
    pid = int(job["proj_hint"]) if str(job.get("proj_hint") or "").isdigit() else None
    p = store.get(pid) if pid else None
    if p and p.get("kind") == "project":
        m = ph.match(store, job, only=pid)
        why = {"model": t("gleiches Modell"), "learned": t("lag schon zusammen"), "sibling": t("gleicher Anfang")}.get(m[1] if m else "", "")
        out += (f'<label class="ngp"><input type="checkbox" name="proj" value="1" checked> 📦 {e(t("zum Projekt „{p}“", p=p.get("task_name") or "–"))}</label>'
                + (_chip(why, "m") if why else ""))
        warn = True
    if not out:
        out = f'<span class="muted">{e(t("– keiner –"))}</span>'
    return out, warn


def _qty_field(store: Store, job: dict[str, Any]) -> tuple[str, bool]:
    s = qty_suggest(store, job)
    cur = job.get("quantity") or 1
    val, why, warn, chip = cur, "", False, ""
    if s:
        val = s["qty"]
        last = s["last"]
        lq = last.get("quantity") or 1
        jmin = ((job.get("end_ts") or 0) - (job.get("start_ts") or 0)) / 60
        why = t("Zuletzt {q} Stück mit {g} ({gpp} pro Stück).", q=lq, g=fmt_num(_grams(last), 0, "g"), gpp=fmt_num(s["gpp"], 1, "g"))
        why += " " + t("Dieser Druck: {g}{tm} → etwa {n}.", g=fmt_num(_grams(job), 0, "g"),
                       tm=(" · " + fmt_hours(jmin / 60)) if jmin > 0 else "", n=s["qty"])
        if s["sure"]:
            chip = _chip("✓ " + t("wie zuletzt"), "y")
        else:
            warn = True
            chip = _chip(t("Vorschlag, bitte prüfen"), "m")
            if s["qty"] > lq:
                why += " " + t("Gleiches Modell, aber wohl mehr Objekte auf der Platte.")
            elif s["qty"] < lq:
                why += " " + t("Gleiches Modell, aber wohl weniger Objekte auf der Platte.")
    body = (f'<span class="stp2"><button type="button" data-d="-1" aria-label="{e(t("eins weniger"))}">−</button>'
            f'<input name="quantity" type="number" min="1" inputmode="numeric" value="{int(val)}" aria-label="{e(t("Stückzahl"))}">'
            f'<button type="button" data-d="1" aria-label="{e(t("eins mehr"))}">＋</button></span>{chip}')
    if why:
        body += f'<span class="why">{e(why)}</span>'
    return body, warn


def _work_field(store: Store, job: dict[str, Any], qty: int) -> str:
    """Arbeit & Zubehör: Übernehmen vom letzten Mal plus Knöpfe, um direkt hier etwas einzutragen.

    Arbeit kommt als Felder ``prep_min``/``post_min``/``post_once`` (nur mit ``work_set=1``), Zubehör aus dem
    Inventar-Dialog als ``acc`` = JSON [[ID, Menge pro Stück], …], ein einmaliger Posten als ``xname`` + ``xamount``.
    Gespeichert wird alles erst mit „Passt, alles übernehmen“."""
    from . import extras as ex

    xs = ex.job_extras(store, job["id"])
    top, src = "", job  # Arbeitsfelder vorbelegt mit dem, was schon da ist bzw. übernommen würde
    if xs or job.get("prep_min") or job.get("post_min"):
        parts = [x.get("name") or "?" for x in xs][:3]
        top = f'<span>{e(t("schon eingetragen"))}{": " + e(", ".join(parts)) if parts else ""}</span>'
    else:
        like = ex.last_like(store, job)
        if like:
            src = like
            parts = [x.get("name") or "?" for x in ex.job_extras(store, like["id"])][:3]
            if like.get("prep_min"):
                parts.insert(0, t("{m} min Vorbereitung", m=fmt_num(like["prep_min"], 0)))
            if like.get("post_min"):
                parts.insert(0, t("{m} min Nacharbeit", m=fmt_num(like["post_min"], 0)))
            top = (f'<label><input type="checkbox" name="copy_work" value="{like["id"]}" checked> '
                   f'{e(t("wie beim letzten Mal ({ref}): {w}", ref=code_label(like.get("code")), w=", ".join(parts) or t("Arbeitszeit")))}</label>')

    def stp(name: str, val: Any, step: float, label: str) -> str:
        v = fmt_input(round(val, 1)) if val else ""
        return (f'<span class="stp2 w"><button type="button" data-d="-{step:g}" aria-label="{e(t("weniger"))}">−</button>'
                f'<input name="{name}" inputmode="decimal" value="{v}" placeholder="0" data-min="0" aria-label="{e(label)}">'
                f'<button type="button" data-d="{step:g}" aria-label="{e(t("mehr"))}">＋</button></span>')

    once = bool(src.get("post_once"))
    work = (f'<span class="ngwk" hidden><input type="hidden" name="work_set" value="">'
            f'<span class="ngwr"><b>{e(t("Vorbereitung"))}</b>{stp("prep_min", src.get("prep_min"), 5, t("Vorbereitung"))}<i>min</i></span>'
            f'<span class="ngwr"><b>{e(t("Nachbearbeitung"))}</b>{stp("post_min", src.get("post_min"), 1, t("Nachbearbeitung"))}'
            f'<i>{e(t("min pro Stück"))}</i><label class="ngo"><input type="checkbox" name="post_once" value="1"{" checked" if once else ""}> '
            f'{e(t("einmalig"))}</label></span></span>')
    free = (f'<span class="ngfree" hidden><input name="xname" maxlength="120" placeholder="{e(t("z. B. Geschenkbeutel"))}" '
            f'aria-label="{e(t("Einmaliger Posten"))}"><input name="xamount" inputmode="decimal" placeholder="€" class="num" '
            f'aria-label="€"></span>')
    btns = (f'<span class="ngadd"><button type="button" class="btn sm" data-ng-work>⏱ {e(t("Arbeit"))}</button>'
            f'<button type="button" class="btn sm" data-zk-pick>🔗 {e(t("Zubehör"))}</button>'
            f'<button type="button" class="btn sm" data-ng-free>✎ {e(t("Posten"))}</button></span>')
    hint = t("Zubehör pro Stück rechnet mit der Stückzahl mit.")
    return (top + work + '<span class="ngacc"></span><input type="hidden" name="acc" value="">' + free + btns
            + f'<span class="why">{e(hint)}</span>')


def _defect_field(job: dict[str, Any]) -> str:
    """Abgebrochener Druck bzw. Fehldruck: Ursache, behalten oder löschen, bei Kunde berechnen."""
    from .defects import DEFECTS

    cur = job.get("defect") or ""
    opts = f'<option value="">{e(t("– Ursache wählen –"))}</option>' + "".join(
        f'<option value="{k}"{" selected" if k == cur else ""}>{sym} {e(t(name))}</option>' for k, (sym, name) in DEFECTS.items())
    body = (f'<select name="defect" aria-label="{e(t("Ursache"))}">{opts}</select>'
            f'<span class="ngr"><label><input type="radio" name="keep" value="1" checked> {e(t("in der Historie behalten"))}</label>'
            f'<label><input type="radio" name="keep" value="0"> 🗑 {e(t("in den Papierkorb"))}</label></span>')
    if job.get("customer_id") and not job.get("customer_nobill"):
        ch = job.get("defect_charge") or ""
        body += (f'<span class="ngr">{e(t("Dem Kunden berechnen?"))} '
                 f'<label><input type="radio" name="defect_charge" value="none"{" checked" if ch not in ("pct", "amount", "full") else ""}> {e(t("nichts"))}</label>'
                 f'<label><input type="radio" name="defect_charge" value="pct"{" checked" if ch == "pct" else ""}> {e(t("anteilig"))} '
                 f'<input name="defect_value" inputmode="decimal" class="num" value="{int(job.get("defect_value") or 50) if ch == "pct" else 50}" '
                 f'style="width:56px" aria-label="%"> %</label>'
                 f'<label><input type="radio" name="defect_charge" value="full"{" checked" if ch == "full" else ""}> {e(t("voll"))}</label></span>')
    why = t("Der Druck wurde abgebrochen.") if job.get("status") == "abgebrochen" else t("Als Fehldruck markiert.")
    body += f'<span class="why">{e(why)} {e(t("Im Papierkorb bleibt er 30 Tage wiederherstellbar."))}</span>'
    return f'<div class="ngf warn wide bad"><small>⚠ {e(t("Fehldruck"))}</small><div class="v">{body}</div></div>'


def card(store: Store, job: dict[str, Any], pos: int = 0, total: int = 1, back: str = "fresh") -> str:
    from . import models as mdl
    from .ui import printer_names

    names = printer_names(store)
    act = f'api/jobs/{job["id"]}/fresh'
    hid = f'<input type="hidden" name="back" value="{e(back)}">'
    title, sub = mdl.hint_names(store, job)
    dur = ((job.get("end_ts") or 0) - (job.get("start_ts") or 0)) / 3600
    meta = " · ".join(x for x in (
        fmt_date(job.get("start_ts"), "dm_hm"), names.get(job.get("printer") or "", job.get("printer_name") or ""),
        fmt_hours(dur) if dur > 0 else "", fmt_num(_grams(job), 0, "g") if _grams(job) else "",
        code_label(job.get("code"))) if x)
    model_html, mw = _model_field(store, job)
    order_html, ow = _order_field(store, job)
    cid, cname, csrc = customer_suggest(store, job)
    cust_html = (f'<input name="customer" list="custlist" autocomplete="off" value="{e(cname)}" placeholder="{e(t("– kein Kunde –"))}" '
                 f'aria-label="{e(t("Kunde"))}">' + (_chip(csrc, "y" if job.get("customer_id") else "m") if csrc else ""))
    qty_html, qw = _qty_field(store, job)
    qs = qty_suggest(store, job)
    qty = int(qs["qty"]) if qs else int(job.get("quantity") or 1)
    loc = job.get("location_name") or ""
    loc_html = (f'<input name="loc" list="loclist" autocomplete="off" value="{e(loc)}" placeholder="{e(t("– keiner –"))}" '
                f'aria-label="{e(t("Lagerort"))}">')
    head_n = f'<span class="muted">{e(t("{i} von {n}", i=pos + 1, n=total))}</span>' if total > 1 else ""
    img = f'<img src="images/{e(job["image"])}" alt="" loading="lazy">' if job.get("image") else '<span class="ph"></span>'
    nm = f'<b>{e(title)}</b>' + (f'<small>📄 {e(job.get("task_name") or "")}</small>' if sub else "")
    if job.get("is_scrap"):  # abgebrochen/Fehldruck: Ursache statt Stückzahl, Arbeit und Lagerort
        fields = (_defect_field(job) + _field(t("Modell"), model_html, mw) + _field(t("Auftrag / Projekt"), order_html, ow)
                  + _field(t("Kunde"), cust_html, bool(csrc) and not job.get("customer_id")))
    else:
        fields = (_field(t("Modell"), model_html, mw) + _field(t("Auftrag / Projekt"), order_html, ow)
                  + _field(t("Kunde"), cust_html, bool(csrc) and not job.get("customer_id")) + _field(t("Stückzahl"), qty_html, qw)
                  + _field(t("Arbeit & Zubehör"), _work_field(store, job, qty)) + _field(t("Lagerort"), loc_html))
    skip = f'<a class="btn" href="fresh?n={pos + 1}">{e(t("Später"))}</a>' if back == "fresh" else ""
    return (f'<div class="ng" id="ng{job["id"]}"><div class="ngh"><b>🆕 {e(t("Neu gedruckt"))}</b>{head_n}<span class="sp"></span>'
            f'<form method="post" action="{act}">{hid}<input type="hidden" name="do" value="skip">'
            f'<button class="btn sm" title="{e(t("Nichts übernehmen, nicht mehr fragen"))}">✕ {e(t("Nicht nötig"))}</button></form></div>'
            f'<a class="ngtop" href="job?id={job["id"]}">{img}<span class="nm">{nm}<small>{e(meta)}</small></span></a>'
            f'<form method="post" action="{act}" class="ngform">{hid}<input type="hidden" name="do" value="ok">'
            f'<div class="ngg">{fields}</div>'
            f'<div class="ngb"><button class="btn primary">✓ {e(t("Passt, alles übernehmen"))}</button>{skip}<span class="sp"></span>'
            f'<span class="muted ngn">{e(t("Alles bleibt danach auf der Druckseite änderbar."))}</span></div></form></div>')


def apply(store: Store, job_id: int, form: Any) -> None:
    """„Passt, alles übernehmen“."""
    from . import extras as ex
    from . import models as mdl
    from . import orders as od
    from . import projhints as ph
    from . import storage

    job = store.get(job_id)
    if not job:
        return
    m = str(form.get("model") or "")
    if m == "new":
        mdl.make_new(store, job_id)
    elif m.isdigit() and (int(m) != job.get("model_id") or job.get("model_hint")):
        mdl.assign(store, job_id, int(m))
    if "order_item" in form:
        oi = str(form.get("order_item") or "")
        if oi.isdigit():
            od.answer(store, job_id, int(oi))
        elif job.get("order_state") == "ask":
            od.answer(store, job_id, None)
    if str(job.get("proj_hint") or "").isdigit():
        ph.answer(store, job_id, add=str(form.get("proj") or "") == "1")
    name = str(form.get("customer") or "").strip()
    job = store.get(job_id) or job
    if name:
        cid = store.customer_by_name(name)
        if cid != job.get("customer_id"):
            store.assign_customer([job_id], cid)
    q = str(form.get("quantity") or "")
    if q.isdigit() and int(q) >= 1 and int(q) != (job.get("quantity") or 1):
        store.update(job_id, quantity=int(q))
        ex.refresh(store, job_id)
    src = str(form.get("copy_work") or "")
    if src.isdigit():
        ex.copy_from(store, job_id, int(src))
    _apply_work(store, job_id, form)
    loc = str(form.get("loc") or "").strip()
    if loc and loc != (job.get("location_name") or ""):
        storage.assign_jobs(store, [job_id], storage.location_by_name(store, loc))
    if "defect" in form:
        from .defects import DEFECTS

        d = str(form.get("defect") or "")
        f: dict[str, Any] = {"scrap": 1, "defect": d if d in DEFECTS else None}
        ch = str(form.get("defect_charge") or "")
        if ch == "pct":
            try:
                v = float(str(form.get("defect_value") or "50").replace(",", "."))
            except ValueError:
                v = 50.0
            f.update(defect_charge="pct", defect_value=min(100.0, max(0.0, v)))
        elif ch == "full":
            f.update(defect_charge="full", defect_value=None)
        elif ch == "none":
            f.update(defect_charge=None, defect_value=None)
        store.update(job_id, **f)
    store.update(job_id, fresh=1)
    if str(form.get("keep") or "1") == "0":
        store.trash_job(job_id)


def _apply_work(store: Store, job_id: int, form: Any) -> None:
    """Direkt auf der Karte eingetragene Arbeit, Zubehör und einmaliger Posten."""
    from . import extras as ex

    changed = False
    if str(form.get("work_set") or "") == "1":
        f: dict[str, Any] = {}
        for k in ("prep_min", "post_min"):
            v = parse_num(form.get(k))
            f[k] = round(v, 2) if v and v > 0 else None
        f["post_once"] = 1 if str(form.get("post_once") or "") == "1" else None
        store.update(job_id, **f)
        changed = True
    raw = str(form.get("acc") or "")
    if raw.startswith("["):
        try:
            items = json.loads(raw)
        except ValueError:
            items = []
        for it in items[:50] if isinstance(items, list) else []:
            if isinstance(it, list) and len(it) == 2 and str(it[0]).isdigit():
                q = parse_num(it[1]) or 0
                if q > 0:
                    ex.add_extra(store, job_id, int(it[0]), q, True)
                    changed = True
    name = str(form.get("xname") or "").strip()
    amount = parse_num(form.get("xamount"))
    if name and amount is not None and amount >= 0:
        ex.add_extra(store, job_id, None, 1, False, name, round(amount, 2))
        changed = True
    if changed:
        ex.refresh(store, job_id)


def dismiss(store: Store, job_id: int) -> None:
    store.update(job_id, fresh=1)


def strip(store: Store) -> str:
    """Leiste über der Druckliste: „N neue Drucke durchsehen“."""
    n = count(store)
    if not n:
        return ""
    imgs = "".join(f'<img src="images/{e(j["image"])}" alt="" loading="lazy">' for j in open_jobs(store, 3) if j.get("image"))
    return (f'<a class="ngstrip" href="fresh">{imgs}<b>🆕 {e(tn(n, "{n} neuer Druck zum Durchsehen", "{n} neue Drucke zum Durchsehen"))}</b>'
            f'<span class="muted">{e(t("Modell, Kunde, Stückzahl, Arbeit"))}</span><span class="sp"></span>'
            f'<span class="btn primary">{e(t("Durchsehen"))}</span></a>')


def banner(store: Store, job: dict[str, Any]) -> str:
    """Hinweis auf der Druckseite, solange der Druck nicht durchgesehen ist."""
    if not is_open(store, job):
        return ""
    return (f'<a class="ngstrip one" href="fresh?id={job["id"]}"><b>🆕 {e(t("Neu gedruckt"))}</b>'
            f'<span class="muted">{e(t("Modell, Kunde, Stückzahl und Arbeit auf einen Blick prüfen"))}</span><span class="sp"></span>'
            f'<span class="btn primary">{e(t("Durchsehen"))}</span></a>')


CSS = """
.ng{border:1px solid var(--line);border-left:5px solid var(--accent);border-radius:14px;background:var(--card);padding:14px 16px;margin:0 0 16px}
.ngh{display:flex;align-items:center;gap:10px;margin-bottom:12px}.ngh b{font-size:17px}.ngh .sp,.ngb .sp,.ngstrip .sp{flex:1}
.ngh form{margin:0}
.ngtop{display:flex;gap:14px;align-items:center;padding-bottom:12px;border-bottom:1px solid var(--line);color:inherit;text-decoration:none}
.ngtop img,.ngtop .ph{width:84px;height:84px;object-fit:contain;border-radius:10px;background:color-mix(in srgb,var(--fg) 5%,var(--bg));flex:none}
.ngtop .nm b{display:block;font-size:16px}.ngtop .nm small{color:var(--muted);display:block;margin-top:3px}
.ngg{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 18px;margin-top:12px}
.ngf{border:1px solid var(--line);border-radius:10px;padding:9px 12px;min-width:0}
.ngf>small{display:block;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em;margin-bottom:5px}
.ngf .v{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.ngf .v b{font-size:15px}
.ngf .v select,.ngf .v input[name=customer],.ngf .v input[name=loc]{flex:1 1 180px;min-width:0;max-width:100%}
.ngf.warn{border-color:color-mix(in srgb,var(--warn) 60%,transparent);background:color-mix(in srgb,var(--warn) 6%,transparent)}
.ngf .why{flex-basis:100%;font-size:12.5px;color:var(--muted);line-height:1.4}
.ngf .chg{font-size:13px;margin-left:auto}
.ngp{display:flex;gap:6px;align-items:center}
.ngf.wide{grid-column:1/-1}.ngf.bad{border-color:color-mix(in srgb,var(--bad) 60%,transparent);background:color-mix(in srgb,var(--bad) 6%,transparent)}
.ngf.bad>small{color:var(--bad)}.ngr{display:flex;gap:14px;flex-wrap:wrap;align-items:center;flex-basis:100%}
.ngr label{display:inline-flex;gap:5px;align-items:center}
.ng .ach{font-size:12px;border-radius:999px;padding:2px 8px;border:1px solid;white-space:nowrap}
.ng .ach.y{color:var(--ok);border-color:color-mix(in srgb,var(--ok) 50%,transparent)}
.ng .ach.m{color:var(--warn);border-color:color-mix(in srgb,var(--warn) 50%,transparent)}
.stp2{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.stp2 button{border:0;background:none;color:inherit;padding:4px 11px;font-size:16px;cursor:pointer}
.stp2 input{width:56px;text-align:center;border:0;border-left:1px solid var(--line);border-right:1px solid var(--line);border-radius:0;font-weight:700;-moz-appearance:textfield}
.stp2 input::-webkit-inner-spin-button{display:none}
.ngb{display:flex;gap:10px;margin-top:14px;align-items:center;flex-wrap:wrap}.ngn{font-size:13px}
.ngadd{display:flex;gap:6px;flex-wrap:wrap}.ngadd .btn{font-weight:600}
.ngwk,.ngfree{display:flex;gap:8px 14px;flex-wrap:wrap;align-items:center;flex-basis:100%}.ngwk[hidden],.ngfree[hidden]{display:none}
.ngwr{display:inline-flex;gap:6px;align-items:center;flex-wrap:wrap}.ngf .v .ngwr b{font-size:13.5px;font-weight:600}.ngwr i{font-style:normal;color:var(--muted);font-size:13px}
.ngwr .ngo{display:inline-flex;gap:4px;align-items:center;font-size:13px}
.stp2.w input{width:48px;font-weight:600}.stp2.w button{padding:3px 9px}
.ngfree input[name=xname]{flex:1 1 160px;min-width:0}.ngfree input[name=xamount]{width:80px}
.ngacc{display:flex;gap:6px;flex-wrap:wrap;flex-basis:100%}.ngacc:empty{display:none}
.ngacc .c{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);border-radius:999px;padding:3px 4px 3px 10px;font-size:13px;background:var(--bg)}
.ngacc .c button{border:0;background:none;color:var(--muted);cursor:pointer;padding:0 6px;min-height:0;font-size:13px}
.ngstrip{display:flex;align-items:center;gap:12px;border:1px solid var(--line);border-left:5px solid var(--accent);border-radius:12px;padding:8px 12px;
 margin:0 0 14px;background:var(--card);color:inherit;text-decoration:none;flex-wrap:wrap}
.ngstrip img{width:38px;height:38px;object-fit:contain;border-radius:8px;background:color-mix(in srgb,var(--fg) 5%,var(--bg))}
.ngdone{text-align:center;padding:40px 10px}
@media (max-width:760px){.ngg{grid-template-columns:1fr}.ngn{display:none}.ngstrip .muted{display:none}
 .ngstrip{flex-wrap:nowrap;gap:8px;padding:6px 8px 6px 10px}.ngstrip img{width:30px;height:30px}.ngstrip img+img{display:none}
 .ngstrip b{font-size:14px;line-height:1.25;min-width:0}.ngstrip .btn{padding:0 12px;min-height:34px;font-size:14px}}
"""

JS = """
document.querySelectorAll('.stp2 button[data-d]').forEach(b=>b.onclick=()=>{const i=b.parentNode.querySelector('input');
  const mn=i.dataset.min!==undefined?+i.dataset.min:1,v=parseFloat(String(i.value).replace(',','.'))||0;
  const r=Math.round(Math.max(mn,v+parseFloat(b.dataset.d))*10)/10;i.value=mn===0&&!r?'':String(r).replace('.',%DEC%);});
(()=>{const f=document.querySelector('.ngform');if(!f)return;
 const wk=f.querySelector('.ngwk'),fr=f.querySelector('.ngfree'),acc=f.querySelector('input[name=acc]'),box=f.querySelector('.ngacc');
 const pick=document.getElementById('zkpick');
 f.addEventListener('click',ev=>{
  if(ev.target.closest('[data-ng-work]')&&wk){wk.hidden=!wk.hidden;wk.querySelector('[name=work_set]').value=wk.hidden?'':'1';
   if(!wk.hidden)wk.querySelector('input[name=prep_min]').focus();return}
  if(ev.target.closest('[data-ng-free]')&&fr){fr.hidden=!fr.hidden;if(!fr.hidden)fr.querySelector('input').focus();else fr.querySelectorAll('input').forEach(i=>i.value='');return}
  const x=ev.target.closest('[data-ng-x]');if(x&&pick){const tl=pick.querySelector('.tl[data-id="'+x.dataset.ngX+'"]');
   if(tl){tl.classList.remove('on');tl.querySelector('em').textContent=1}sync();}});
 if(!pick)return;
 const restore=()=>{let cur=[];try{cur=JSON.parse(acc.value||'[]')}catch(e){}const m=new Map(cur);
  pick.querySelectorAll('.tl').forEach(t=>{const q=m.get(+t.dataset.id);t.classList.toggle('on',!!q);t.querySelector('em').textContent=q||1})};
 const sync=()=>{const sel=[...pick.querySelectorAll('.tl.on')];
  acc.value=sel.length?JSON.stringify(sel.map(t=>[+t.dataset.id,+t.querySelector('em').textContent])):'';
  box.innerHTML='';sel.forEach(t=>{const c=document.createElement('span');c.className='c';
   const ic=t.querySelector('i');c.textContent=(ic?ic.textContent+' ':'')+t.querySelector('b').textContent+' × '+t.querySelector('em').textContent+' '+%PER%;
   const b=document.createElement('button');b.type='button';b.dataset.ngX=t.dataset.id;b.textContent='✕';b.title=%RM%;c.appendChild(b);box.appendChild(c)})};
 document.addEventListener('click',ev=>{if(ev.target.closest('[data-zk-pick]'))restore()},true);
 pick.querySelector('form').addEventListener('submit',ev=>{ev.preventDefault();pick.hidden=true;sync()});
})();
"""


def page(store: Store, n: int = 0, job_id: int | None = None) -> str:
    from . import extras as ex
    from . import orders as od
    from . import storage

    css, js = CSS, JS.replace("%DEC%", "'.'" if is_en() else "','").replace("%PER%", json.dumps(t("pro Stk."))).replace("%RM%", json.dumps(t("Entfernen")))
    jobs = open_jobs(store)
    if job_id:
        j = store.get(job_id)
        jobs = [j] if j else []
        n = 0
    total = len(jobs)
    if not jobs or n >= total:
        body = (f'<div class="ngdone"><h2>🎉 {e(t("Alles durchgesehen"))}</h2>'
                f'<p class="muted">{e(t("Neue Drucke erscheinen hier, sobald sie fertig sind."))}</p>'
                f'<a class="btn" href="./">{e(t("Zur Druckliste"))}</a></div>')
    else:
        job = jobs[n]
        body = card(store, job, n, total, "fresh" if not job_id else f"job?id={job_id}")
        if not job.get("is_scrap"):
            qs = qty_suggest(store, job)
            body += ex.picker(store, job, int(qs["qty"]) if qs else None)
            css += ex.BOX_CSS
            js = ex.box_js(job).replace(f"const per={job.get('quantity') or 1}",
                                        "const per=+(document.querySelector('.ngform input[name=quantity]')||{}).value||1") + js
    lists = od._custlist(store) + '<datalist id="loclist">' + "".join(
        f'<option value="{e(loc["name"])}">' for loc in storage.locations(store)) + "</datalist>"
    return layout(t("Neu gedruckt"), "jobs", f'<style>{css}</style><a class="back" href="./">← {e(t("Druckliste"))}</a>{body}{lists}', js)
