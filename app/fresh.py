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

# Druck gehört eindeutig zu einer Auftragsposition und nichts ist offen (keine Modellfrage, kein Nachdruck?, keine
# Teile-Frage, kein Abbruch/Fehldruck): dann keine Karte – Kunde, Modell und Stückzahl kommen vom Auftrag.
SETTLED_SQL = ("(jobs.order_item_id IS NOT NULL AND COALESCE(jobs.model_hint, 0) = 0 AND COALESCE(jobs.reprint_hint, '') = '' "
               "AND NOT (COALESCE(jobs.parts_ask, 0) = 1 AND jobs.parts IS NULL) "
               "AND NOT COALESCE(jobs.scrap, jobs.status = 'abgebrochen'))")
OPEN_SQL = ("jobs.kind IS NULL AND jobs.state = 'done' AND jobs.fresh IS NULL AND jobs.project_id IS NULL "
            f"AND COALESCE(jobs.split, 0) = 0 AND NOT {SETTLED_SQL} AND COALESCE(jobs.end_ts, jobs.start_ts) >= ?")


# Druck wartet in „Neu gedruckt“ – ohne Parameter (Startpunkt aus den Einstellungen), für Abfragen anderer Module:
# Fragen zu so einem Druck stehen in seiner Karte und zählen nicht ein zweites Mal in der Glocke.
QUEUED_SQL = ("(jobs.kind IS NULL AND jobs.state = 'done' AND jobs.fresh IS NULL AND jobs.project_id IS NULL "
              f"AND COALESCE(jobs.split, 0) = 0 AND NOT {SETTLED_SQL} AND COALESCE(jobs.end_ts, jobs.start_ts) >= "
              "COALESCE((SELECT CAST(value AS REAL) FROM settings WHERE key = 'fresh_since'), 1e18))")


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


def _field(label: str, body: str, warn: bool = False, wide: bool = False, color: str = "", tip: str = "") -> str:
    from .extras import tip as _tip

    sty = f' style="--c:var({color})"' if color else ""
    return (f'<div class="ngf{" warn" if warn else ""}{" wide" if wide else ""}{" cc" if color else ""}"{sty}><small>{e(label)}{_tip(tip) if tip else ""}</small>'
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
        body = f'<select name="model" aria-label="{e(t("Modell"))}">{sel}</select>{_chip(t("Vorschlag, bitte prüfen"), "m")}'
        best = next((c for c in json.loads(job.get("model_cands") or "[]") if c and c[0] in names), None)
        if best:  # Bildvergleich direkt in der Karte: Vorschlag als Bild + Ampel (Name, Bild, Gewicht)
            st = mdl._mstats(store, best[0])
            img = f'<img src="images/{e(st["image"])}" alt="" loading="lazy">' if st["image"] else ""
            body += (f'<span class="ngmc">{img}<span><small>{e(t("Vorschlag: Modell"))} „{e(names[best[0]])}“ · '
                     f'{e(tn(st["n"], "{n} Druck", "{n} Drucke"))}</small>'
                     f'<span class="achs">{mdl._chips(store, job, best[0], best[2] if len(best) > 2 else [], st)}</span></span></span>')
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
    # Vorschlag aus einem abgerechneten Auftrag (früher „Zum Projekt?“): dieselbe Auswahl wie offene Aufträge
    pid = int(job["proj_hint"]) if str(job.get("proj_hint") or "").isdigit() else None
    p = store.get(pid) if pid else None
    proj = ""
    why = ""
    if p and p.get("kind") == "project":
        m = ph.match(store, job, only=pid)
        why = {"model": t("gleiches Modell"), "learned": t("lag schon zusammen"), "sibling": t("gleicher Anfang")}.get(m[1] if m else "", "")
        r = store._conn.execute("SELECT title FROM orders WHERE billed_job = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        name = (r["title"] if r and r["title"] else None) or p.get("task_name") or t("Auftrag")
        cust = ""
        if p.get("customer_id"):
            c = store._conn.execute("SELECT name FROM customers WHERE id = ?", (p["customer_id"],)).fetchone()
            cust = c["name"] if c else ""
        proj = f'📋 {name}' + (f' · {cust}' if cust else "") + f' · {t("abgerechnet")}'
    out, warn = "", False
    if cands or proj:
        pre = "proj" if proj and not asked else (cands[0]["id"] if cands and (asked or len(cands) == 1) else "")
        sel = f'<option value="">{e(t("– kein Auftrag –"))}</option>'
        if proj:
            sel += f'<option value="proj"{" selected" if pre == "proj" else ""}>{e(proj)}</option>'
        sel += "".join(
            f'<option value="{i["id"]}"{" selected" if i["id"] == pre else ""}>📋 {e(i["order"].get("title") or t("Auftrag"))} · '
            f'{e(i["order"].get("customer_name") or "")} · {e(i.get("model_name") or i.get("name") or "")}</option>' for i in cands)
        sel += f'<option value="new">＋ {e(t("Neuer Auftrag aus diesem Druck"))}</option>'
        out += f'<select name="order_item" aria-label="{e(t("Auftrag"))}">{sel}</select>'
        if asked or (proj and cands):
            out += _chip(t("passt zu mehreren"), "m")
            warn = True
        if proj:
            out += _chip(why, "m") if why else ""
            warn = True
    else:
        out += (f'<label class="ngp" title="{e(t("Legt einen Auftrag mit Name, Kunde, Modell-Link und Platte dieses Drucks an und ordnet den Druck zu."))}">'
                f'<input type="checkbox" name="order_item" value="new"> 📋 {e(t("Neuer Auftrag daraus"))}</label>')
    return out, warn


def _reprint_field(store: Store, job: dict[str, Any]) -> str:
    """„Nachdruck?“ (bisher nur in der Glocke): Ja mit Berechnung des Fehldrucks oder kein Nachdruck."""
    from . import defhints as dh
    from .defects import CHARGES, partial
    from .pages import has_billing

    f = dh.reprint_source(store, job)
    if not f:
        return ""
    ref = code_label(f.get("code")) or "#" + str(f["id"])
    part = partial(f)
    bad = []
    if part:
        from . import partfail

        bad = partfail.names_of(store, f)
    head = (t("Sind das die fehlenden {p} aus {ref}?", p=", ".join(bad), ref=ref) if part
            else t("Ist das der Nachdruck von {ref}?", ref=ref))
    if f.get("status") == "abgebrochen":
        state = t("Abgebrochen bei {p} %", p=int(f["progress"])) if f.get("progress") is not None else t("Abgebrochen")
    else:
        state = t("Fehldruck")

    def rb(v: str, label: str, on: bool, extra: str = "") -> str:
        return f'<label><input type="radio" name="reprint" value="{v}"{" checked" if on else ""}> {label}{extra}</label>'

    if has_billing(f):
        cur = f.get("defect_charge") if f.get("defect_charge") in CHARGES else "none"
        pct = f.get("defect_value") if cur == "pct" and f.get("defect_value") is not None else dh.PCT_DEFAULT
        opts = (rb("none", e(t("Ja – Fehldruck nicht berechnen")), cur == "none")
                + rb("pct", e(t("Ja – anteilig")), cur in ("pct", "amount"),
                     f' <span class="ngpct"><input name="reprint_pct" inputmode="decimal" value="{fmt_input(pct)}" '
                     f'aria-label="{e(t("Anteil in %"))}"> %</span>')
                + rb("full", e(t("Ja – voll berechnen")), cur == "full"))
    else:
        opts = rb("yes", e(t("Ja, ist der Nachdruck")), True)
    opts += rb("no", e(t("Kein Nachdruck")), False)
    body = (_orig_tile(store, f, state, bad) + f'<b>{e(head)}</b>'
            f'<div class="ngr">{opts}</div>')
    return _field("🔁 " + t("Nachdruck?"), body, True, True)


def _orig_tile(store: Store, f: dict[str, Any], state: str, bad: list[str]) -> str:
    """Kachel des Fehldrucks in „Nachdruck?“: Bild, Name, wann/welcher Drucker/Gramm/Kunde und was schiefging –
    damit man ohne die Druck-ID nachzuschlagen sieht, wofür das der Nachdruck wäre. Öffnet in neuem Tab."""
    from . import models as mdl
    from .defects import defect_label
    from .ui import printer_names

    title, sub = mdl.hint_names(store, f)
    dur = ((f.get("end_ts") or 0) - (f.get("start_ts") or 0)) / 3600
    meta = " · ".join(x for x in (
        fmt_date(f.get("start_ts"), "dm_hm"), printer_names(store).get(f.get("printer") or "", f.get("printer_name") or ""),
        fmt_hours(dur) if dur > 0 else "", fmt_num(_grams(f), 0, "g") if _grams(f) else "",
        code_label(f.get("code")), f.get("customer_name") or "") if x)
    cause = defect_label(f) if not bad else ""
    pill = "⚠ " + (t("{p} misslungen", p=", ".join(bad)) if bad else state) + (f" · {cause}" if cause else "")
    img = f'<img src="images/{e(f["image"])}" alt="" loading="lazy">' if f.get("image") else '<span class="ph"></span>'
    nm = f'<b>{e(title)}</b>' + (f'<small>📄 {e(f.get("task_name") or "")}</small>' if sub else "")
    return (f'<a class="ngo" href="job?id={f["id"]}" target="_blank" rel="noopener" title="{e(t("Original in neuem Tab öffnen"))}">'
            f'{img}<span class="nm"><small class="lb">{e(t("Original"))}</small>{nm}<small>{e(meta)}</small>'
            f'<span class="ach m">{e(pill)}</span></span><span class="go" aria-hidden="true">↗</span></a>')


def _parts_field(store: Store, job: dict[str, Any]) -> str:
    """„Was ist auf dieser Platte?“ (bisher nur in der Glocke): Teile ankreuzen, neues Teil, für die Datei merken."""
    from . import orders as od
    from . import parts as pt

    if job.get("parts_ask") != 1 or job.get("parts") or not job.get("order_item_id"):
        return ""
    r = store._conn.execute("SELECT order_id FROM order_items WHERE id = ?", (job["order_item_id"],)).fetchone()
    o = od.order(store, r["order_id"]) if r else None
    item = next((i for i in (o or {}).get("items", []) if i["id"] == job["order_item_id"]), None)
    if not item:
        return ""
    ctx = pt.context(store, item.get("model_id"))
    cols, src = pt.job_cols(job, ctx)
    checks = "".join(f'<label class="ptck"><input type="checkbox" name="part" value="{n}"{" checked" if n in cols else ""}> {e(name)}</label>'
                     for n, name in pt._names(store, item))
    new = (f'<input name="new_part" maxlength="80" placeholder="＋ {e(t("Neues Teil (Name)"))}" aria-label="{e(t("Neues Teil"))}">'
           if item.get("model_id") else "")
    remember = ""
    if src in ("new", "map") and pt.file_key(job):
        remember = (f'<label class="ptck muted"><input type="checkbox" name="parts_remember" value="1" checked> '
                    f'{e(t("Für diese Datei merken ({f}, Platte {n})", f=pt.file_key(job)[:60], n=job.get("gcode_plate") or "?"))}</label>')
    body = (f'<input type="hidden" name="parts_set" value="1"><div class="ngr">{checks}</div>'
            f'<div class="ngr">{new}{remember}</div>')
    return _field("▦ " + t("Was ist auf dieser Platte?"), body, True, True)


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


def card(store: Store, job: dict[str, Any], pos: int = 0, total: int = 1, back: str = "hints") -> str:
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
    # Modelle sind nur noch der interne Fingerabdruck: das Feld erscheint nur, wenn es wirklich eine Frage gibt
    mfield = _field(t("Modell"), model_html, mw) if job.get("model_hint") else ""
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
        fields = (_defect_field(job) + mfield + _field(t("Auftrag"), order_html, ow)
                  + _field(t("Kunde"), cust_html, bool(csrc) and not job.get("customer_id")))
    else:
        fields = (_reprint_field(store, job) + _parts_field(store, job)
                  + mfield + _field(t("Auftrag"), order_html, ow)
                  + _field(t("Kunde"), cust_html, bool(csrc) and not job.get("customer_id")) + _field(t("Stückzahl"), qty_html, qw, tip=t("Objekte auf der Platte. Die Kosten werden durch die Stückzahl geteilt (€ pro Stück)."))
                  + _field(t("Arbeit & Zubehör"), _work_field(store, job, qty), color="--s2", tip=t("Arbeitszeit und Zubehör zählen in die Kosten und damit in den Preis. „Einmalig“ gilt für den ganzen Druck, sonst pro Stück.")) + _field(t("Lagerort"), loc_html))
    skip = f'<a class="btn" href="hints?n={pos + 1}#neu">{e(t("Später"))}</a>' if back.startswith("hints") else ""
    return (f'<div class="ng" id="ng{job["id"]}"><div class="ngh"><b>🆕 {e(t("Neu gedruckt"))}</b>{head_n}<span class="sp"></span>'
            f'<form method="post" action="{act}">{hid}<input type="hidden" name="do" value="skip">'
            f'<button class="btn sm" title="{e(t("Nichts übernehmen, nicht mehr fragen"))}">✕ {e(t("Nicht nötig"))}</button></form></div>'
            f'<a class="ngtop" href="job?id={job["id"]}">{img}<span class="nm">{nm}<small>{e(meta)}</small></span></a>'
            f'<form method="post" action="{act}" class="ngform">{hid}<input type="hidden" name="do" value="ok">'
            f'<div class="ngg">{fields}</div>'
            f'<div class="ngb"><button class="btn big">✓ {e(t("Passt, alles übernehmen"))}</button>{skip}<span class="sp"></span>'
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
    new_order = False
    m = str(form.get("model") or "")
    if m == "new":
        mdl.make_new(store, job_id)
    elif m.isdigit() and (int(m) != job.get("model_id") or job.get("model_hint")):
        mdl.assign(store, job_id, int(m))
    if "order_item" in form:
        oi = str(form.get("order_item") or "")
        if oi.isdigit():
            od.answer(store, job_id, int(oi))
        elif oi == "new":
            new_order = True
        elif job.get("order_state") == "ask" and oi != "proj":
            od.answer(store, job_id, None)
    reprinted = False
    rp = str(form.get("reprint") or "")
    if rp and str(job.get("reprint_hint") or "").isdigit():
        from . import defhints as dh

        if rp == "no":
            dh.answer_reprint(store, job_id, False)
        else:
            charge = rp if rp in ("none", "pct", "full") else ""
            reprinted = dh.answer_reprint(store, job_id, True, charge,
                                          parse_num(form.get("reprint_pct")) if charge == "pct" else None) is not None
    if str(job.get("proj_hint") or "").isdigit():  # Nachdruck liegt schon im Projekt des Fehldrucks
        ph.answer(store, job_id, add=not reprinted and (str(form.get("proj") or "") == "1" or str(form.get("order_item") or "") == "proj"))
    if str(form.get("parts_set") or "") == "1":
        _apply_parts(store, job_id, form)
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
    if new_order:  # nach Kunde und Stückzahl, damit der neue Auftrag beides übernimmt
        od.from_job(store, job_id)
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


def _apply_parts(store: Store, job_id: int, form: Any) -> None:
    """Feld „Was ist auf dieser Platte?“ (wie orders/parts)."""
    from . import parts as pt

    j = store.get(job_id)
    if not j or not j.get("order_item_id"):
        return
    it = store._conn.execute("SELECT model_id FROM order_items WHERE id = ?", (j["order_item_id"],)).fetchone()
    mid = it["model_id"] if it else None
    raw = form.getall("part", []) if hasattr(form, "getall") else form.get("part") or []
    cols = [int(x) for x in (raw if isinstance(raw, list) else [raw]) if str(x).isdigit()]
    new = str(form.get("new_part") or "").strip()
    if new and mid:
        cols.append(pt.add_part(store, mid, new))
    if cols:
        pt.set_job(store, job_id, cols, remember=str(form.get("parts_remember") or "") == "1", model_id=mid)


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
    """Leiste über der Druckliste: führt zu „Zu erledigen“ (gleiche Zahl wie die Glocke)."""
    from . import models as mdl

    n = count(store)
    other = mdl.hint_count(store) - (n if mdl.bell_on(store, "fresh") else 0)
    total = other + n  # steht „Neu gedruckt“ nicht in der Glocke, zeigt die Leiste die Drucke trotzdem
    if not total:
        return ""
    parts = [tn(n, "{n} neuer Druck", "{n} neue Drucke")] if n else []
    if other:
        parts.append(tn(other, "{n} weitere Frage", "{n} weitere Fragen"))
    imgs = "".join(f'<img src="images/{e(j["image"])}" alt="" loading="lazy">' for j in open_jobs(store, 3) if j.get("image"))
    return (f'<a class="ngstrip" href="hints">{imgs}<b>🔔 {e(tn(total, "{n} zu erledigen", "{n} zu erledigen"))}</b>'
            f'<span class="muted">{e(" · ".join(parts))}</span><span class="sp"></span>'
            f'<span class="btn primary">{e(t("Durchsehen"))}</span></a>')


def banner(store: Store, job: dict[str, Any]) -> str:
    """Hinweis auf der Druckseite, solange der Druck nicht durchgesehen ist."""
    if not is_open(store, job):
        return ""
    return (f'<a class="ngstrip one" href="fresh?id={job["id"]}"><b>🆕 {e(t("Neu gedruckt"))}</b>'
            f'<span class="muted">{e(t("Modell, Kunde, Stückzahl und Arbeit auf einen Blick prüfen"))}</span><span class="sp"></span>'
            f'<span class="btn primary">{e(t("Durchsehen"))}</span></a>')


CSS = """
.ng{border:2px solid var(--warn);border-radius:14px;background:color-mix(in srgb,var(--warn) 7%,var(--card));padding:14px 16px;margin:0 0 16px}
.ng .btn.big{min-height:46px;padding:0 20px;font-size:16px;font-weight:800;border-radius:12px;border:0;background:var(--warn);color:#201500}
.ngf>small .ico-i{min-width:0;min-height:0;width:18px;height:18px;aspect-ratio:1;padding:0;line-height:1;text-transform:none}.ngf.cc{border-top:3px solid var(--c);background:color-mix(in srgb,var(--c) 6%,var(--card))}.ngf.cc>small{color:var(--c);font-weight:700}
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
.ngo{display:flex;gap:12px;align-items:center;border:1px solid var(--line);border-radius:10px;padding:8px;margin:2px 0 10px;color:inherit;text-decoration:none;background:var(--card)}
.ngo:hover{border-color:var(--accent)}.ngo img,.ngo .ph{width:64px;height:64px;object-fit:contain;border-radius:8px;background:color-mix(in srgb,var(--fg) 5%,var(--bg));flex:none}
.ngo .nm{min-width:0;flex:1}.ngo .nm b{display:block;font-size:14.5px;overflow-wrap:anywhere}.ngo .nm small{display:block;color:var(--muted);font-size:12px;overflow-wrap:anywhere;margin-top:2px}
.ngo .nm small.lb{text-transform:uppercase;letter-spacing:.05em;font-weight:700;font-size:10.5px;margin:0 0 1px}.ngo .ach{display:inline-block;margin-top:5px}
.ngo .go{color:var(--muted);font-size:16px;align-self:flex-start}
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
.ngdone{text-align:center;padding:40px 10px}.ng.ngdone{padding:22px 16px}.ng.ngdone p{margin:6px 0 12px}
.ngmc{display:flex;gap:10px;align-items:center;flex-basis:100%;margin-top:4px}.ngmc img{width:52px;height:52px;object-fit:contain;border-radius:8px;
 background:color-mix(in srgb,var(--fg) 5%,var(--bg));flex:none}.ngmc small{display:block;color:var(--muted);font-size:12.5px;margin-bottom:4px}
.ngmc .achs{display:flex;gap:4px;flex-wrap:wrap}.ng .ach.n{color:var(--bad);border-color:color-mix(in srgb,var(--bad) 50%,transparent)}
.ng a.ach{text-decoration:none}.ngpct input{width:54px;text-align:right;padding:2px 6px;min-height:0}.ngr .ptck{font-size:14px}
.ngr input[name=new_part]{flex:1 1 200px;min-width:0;max-width:320px}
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


def section(store: Store, n: int = 0, job_id: int | None = None) -> tuple[str, str, str]:
    """Karte „Neu gedruckt“ mit Auswahl-Dialogen: (HTML, CSS, JS). Ohne ``job_id`` die ``n``-te wartende Karte
    für die Seite „Zu erledigen“, mit ``job_id`` genau dieser Druck (Hinweis auf der Druckseite)."""
    from . import extras as ex
    from . import orders as od
    from . import parts as pt
    from . import storage

    css = CSS + pt.CSS
    js = JS.replace("%DEC%", "'.'" if is_en() else "','").replace("%PER%", json.dumps(t("pro Stk."))).replace("%RM%", json.dumps(t("Entfernen")))
    jobs = open_jobs(store)
    if job_id:
        j = store.get(job_id)
        jobs = [j] if j else []
        n = 0
    total = len(jobs)
    if not jobs:
        return "", css, ""
    if n >= total:
        return (f'<div class="ng ngdone"><b>{e(t("Alle neuen Drucke einmal angesehen"))}</b>'
                f'<p class="muted">{e(tn(total, "{n} wartet noch auf „Passt“.", "{n} warten noch auf „Passt“."))}</p>'
                f'<a class="btn" href="hints?n=0#neu">{e(t("Von vorn"))}</a></div>'), css, ""
    job = jobs[n]
    back = f"job?id={job_id}" if job_id else ("hints" if not n else f"hints?n={n}")
    body = card(store, job, n, total, back)
    if not job.get("is_scrap"):
        qs = qty_suggest(store, job)
        body += ex.picker(store, job, int(qs["qty"]) if qs else None)
        css += ex.BOX_CSS
        js = ex.box_js(job).replace(f"const per={job.get('quantity') or 1}",
                                    "const per=+(document.querySelector('.ngform input[name=quantity]')||{}).value||1") + js
    body += od._custlist(store) + '<datalist id="loclist">' + "".join(
        f'<option value="{e(loc["name"])}">' for loc in storage.locations(store)) + "</datalist>"
    return body, css, js


def page(store: Store, job_id: int) -> str:
    """Einzelner Druck (von der Druckseite aus); die Liste aller neuen Drucke steht auf „Zu erledigen“."""
    body, css, js = section(store, 0, job_id)
    if not body:
        body = (f'<div class="ngdone"><h2>✓ {e(t("Schon durchgesehen"))}</h2>'
                f'<a class="btn" href="job?id={job_id}">{e(t("Zur Druckseite"))}</a></div>')
    return layout(t("Neu gedruckt"), "jobs", f'<style>{css}</style><a class="back" href="job?id={job_id}">← {e(t("Druckseite"))}</a>{body}', js)
