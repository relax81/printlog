"""Glocke rund um Fehldrucke: „Ist das der Nachdruck?“ und „Fehldruck: Ursache fehlt“.

**Nachdruck erkennen.** Wird ein Druck fertig (kein Fehldruck), sucht printlog einen Fehldruck aus den
``WINDOW_DAYS`` Tagen davor, der noch keinen Nachdruck hat und

* dasselbe **Modell** hat (bzw. ohne Modell den gleichen Namen) und
* keinen **anderen Kunden** (gleicher Kunde oder einer von beiden ohne Kunde).

Gibt es mehrere, gewinnt der mit gleichem Kunden, dann der jüngste. Die Glocke fragt dann
*„Ist das der Nachdruck von PL-XXXX?“* und bei einem Kunden mit Abrechnung gleich mit, was aus dem
Fehldruck wird: *nicht berechnen*, *anteilig* oder *voll*. ``jobs.reprint_hint`` hält die ID des Fehldrucks,
``''`` heißt geprüft bzw. beantwortet.

**Ursache fehlt.** Fehldrucke ohne Ursache stehen als Frage in der Glocke, mit den Ursachen als Knöpfe.
✕ setzt ``jobs.defect_ask = 0`` (nicht mehr fragen).

Beides gilt nur für Drucke, die nach dem ersten Start dieser Funktion fertig wurden (Einstellung
``defhints_since``), damit ältere Drucke keine Flut auslösen.
"""

from __future__ import annotations

import time
from typing import Any

from .db import Store, code_label
from .defects import CHARGES, DEFECTS, defect_label, fail_parts, partial
from .i18n import t
from .ui import e, fmt_date, fmt_input

WINDOW_DAYS = 7
PCT_DEFAULT = 50.0

_SCRAP = Store.SCRAP_SQL
_PARTIAL = Store.PARTIAL_SQL

# Offene Frage „Nachdruck?“: Druck ohne Nachdruck-Zuordnung, dessen Fehldruck noch keinen Nachdruck hat.
REPRINT_OPEN_SQL = (
    "jobs.kind IS NULL AND jobs.reprint_of IS NULL AND COALESCE(jobs.reprint_hint, '') <> '' "
    f"AND EXISTS (SELECT 1 FROM jobs f WHERE f.id = CAST(jobs.reprint_hint AS INTEGER) AND f.kind IS NULL "
    f"AND ({_SCRAP.replace('jobs.', 'f.')} = 1 OR {_PARTIAL.replace('jobs.', 'f.')})) "
    "AND NOT EXISTS (SELECT 1 FROM jobs r WHERE r.reprint_of = CAST(jobs.reprint_hint AS INTEGER))")


def _since(store: Store) -> float | None:
    since = store.settings().get("defhints_since")
    return float(since) if since else None


def _cause_open_sql(since: float) -> tuple[str, tuple[Any, ...]]:
    return (f"jobs.kind IS NULL AND {_SCRAP} = 1 AND jobs.defect IS NULL AND COALESCE(jobs.defect_ask, 1) <> 0 "
            "AND jobs.state <> 'running' AND COALESCE(jobs.end_ts, jobs.start_ts) >= ? "
            # liegt der Druck noch auf der Karte „Neu gedruckt“ (app/fresh.py), fragt die Karte – nicht doppelt
            "AND NOT (jobs.fresh IS NULL AND jobs.state = 'done' AND jobs.project_id IS NULL AND COALESCE(jobs.split, 0) = 0 "
            "AND COALESCE(jobs.end_ts, jobs.start_ts) >= COALESCE((SELECT CAST(value AS REAL) FROM settings "
            "WHERE key = 'fresh_since'), 1e18))", (since,))


# ---- Nachdruck erkennen ----------------------------------------------------------

def match(store: Store, job: dict[str, Any], only: int | None = None) -> tuple[dict[str, Any], list[str]] | None:
    """(Fehldruck, Gründe) oder None. Gründe: model | name, customer, Zeitabstand als Text.
    ``only``: nur diesen Fehldruck prüfen (für die Begründung auf der Karte)."""
    from .models import normalize

    if job.get("kind") or job.get("reprint_of") or job.get("state") != "done" or job.get("is_scrap"):
        return None
    ts = job.get("start_ts")
    if not ts:
        return None
    rows = [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, {_SCRAP} AS is_scrap FROM jobs WHERE jobs.kind IS NULL AND jobs.id <> ? AND ({_SCRAP} = 1 OR {_PARTIAL}) "
        "AND jobs.state <> 'running' AND jobs.start_ts < ? AND jobs.start_ts >= ? "
        "AND NOT EXISTS (SELECT 1 FROM jobs r WHERE r.reprint_of = jobs.id) ORDER BY jobs.start_ts DESC",
        (job["id"], ts, ts - WINDOW_DAYS * 86400))]
    if only is not None:
        rows = [r for r in rows if r["id"] == only]
    n = normalize(job.get("task_name"))
    best: tuple[tuple[int, float], dict[str, Any], list[str]] | None = None
    mine: list[int] | None = None  # Teile dieses Drucks (nur für Teil-Fehldrucke gebraucht)
    for f in rows:
        if job.get("customer_id") and f.get("customer_id") and job["customer_id"] != f["customer_id"]:
            continue
        if partial(f) and not f.get("fail_names"):
            # Teil-Fehldruck: nur ein Druck, der eins der misslungenen Teile enthält, ist sein Nachdruck
            if mine is None:
                from . import partfail
                inf = partfail.info(store, job)
                mine = inf["cols"] if inf else []
            if mine and not set(mine) & set(fail_parts(f)):
                continue
        if job.get("order_item_id") and job["order_item_id"] == f.get("order_item_id") and not (
                job.get("model_id") and f.get("model_id") and job["model_id"] == f["model_id"]):
            # gleiche Position im Auftrag (z. B. Fahne einzeln nachgedruckt, eigener Dateiname) – aber nur mit gleichem Teil
            from . import orders as od
            from . import parts as _parts
            it = od.item_of_job(store, job)
            ctx = _parts.context(store, it.get("model_id") if it else None)
            a, b = set(_parts.job_cols(job, ctx)[0]), set(_parts.job_cols(f, ctx)[0])
            if not a or not b or not a & b:
                continue
            why = ["order"]
        elif job.get("model_id") and f.get("model_id"):
            if job["model_id"] != f["model_id"]:
                continue
            why = ["model"]
        elif n and n == normalize(f.get("task_name")):
            why = ["name"]
        else:
            continue
        same = bool(job.get("customer_id") and job["customer_id"] == f.get("customer_id"))
        if same:
            why.append("customer")
        key = (0 if same else 1, ts - (f["start_ts"] or 0))
        if best is None or key < best[0]:
            best = (key, f, why)
    return (best[1], best[2]) if best else None


def check_pending(store: Store) -> list[str]:
    """Neue fertige Drucke prüfen (nach der Modell-Erkennung). Gibt Hinweistexte für neue Fragen zurück."""
    since = _since(store)
    if since is None:
        store.set_setting("defhints_since", f"{time.time():.0f}")
        return []
    rows = [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, {_SCRAP} AS is_scrap FROM jobs WHERE kind IS NULL AND state = 'done' AND reprint_hint IS NULL "
        "AND model_state IS NOT NULL AND COALESCE(end_ts, start_ts) >= ? ORDER BY start_ts", (since,))]
    hints = []
    for j in rows:
        if j.get("is_scrap"):
            continue  # Fehldrucke bleiben ungeprüft: wird „Kein Fehldruck“ gewählt, kommt die Frage noch
        m = match(store, j)
        store.update(j["id"], reprint_hint=str(m[0]["id"]) if m else "")
        if m:
            hints.append(t("„{job}“ – Nachdruck von {ref}?", job=j.get("task_name") or "?",
                           ref=code_label(m[0].get("code")) or m[0].get("task_name") or "?"))
    # Fehldrucke ohne Ursache, die seit dem letzten Lauf dazukamen, einmal melden
    seen = float(store.settings().get("defhints_cause_seen") or since)
    now = time.time()
    for r in store._conn.execute(
            f"SELECT task_name FROM jobs WHERE {_cause_open_sql(since)[0]} AND COALESCE(jobs.end_ts, jobs.start_ts) >= ?",
            (since, seen)):
        hints.append(t("Fehldruck „{job}“: Ursache fehlt", job=r["task_name"] or "?"))
    store.set_setting("defhints_cause_seen", f"{now:.0f}")
    return hints


def reprint_jobs(store: Store) -> list[dict[str, Any]]:
    return [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, {_SCRAP} AS is_scrap, customers.name AS customer_name FROM jobs "
        f"LEFT JOIN customers ON customers.id = jobs.customer_id WHERE {REPRINT_OPEN_SQL} ORDER BY jobs.start_ts DESC")]


def answer_reprint(store: Store, job_id: int, yes: bool, charge: str = "", value: float | None = None) -> int | None:
    """Ja (mit Berechnung des Fehldrucks) oder ✕ kein Nachdruck. Gibt bei Ja die ID des Fehldrucks zurück."""
    job = store.get(job_id)
    if not job:
        return None
    fid = int(job["reprint_hint"]) if str(job.get("reprint_hint") or "").isdigit() else None
    store.update(job_id, reprint_hint="")
    if not yes or not fid or job.get("reprint_of"):
        return None
    f = store.get(fid)
    if not f or not (f.get("is_scrap") or partial(f)):
        return None
    store.set_reprint(fid, job_id)  # legt den Nachdruck auch ins Projekt des Fehldrucks
    if not job.get("customer_id") and f.get("customer_id") and not job.get("project_id"):
        store.update(job_id, customer_id=f["customer_id"])
    if charge == "none":
        store.update(fid, defect_charge=None, defect_value=None)
    elif charge == "full":
        store.update(fid, defect_charge="full", defect_value=None)
    elif charge == "pct":
        store.update(fid, defect_charge="pct", defect_value=min(100.0, max(0.0, PCT_DEFAULT if value is None else value)))
    return fid


def reprint_source(store: Store, job: dict[str, Any]) -> dict[str, Any] | None:
    """Der Fehldruck, nach dem „Nachdruck?“ fragt – None, wenn nichts (mehr) zu fragen ist."""
    fid = int(job["reprint_hint"]) if str(job.get("reprint_hint") or "").isdigit() else None
    f = store.get(fid) if fid else None
    if not f or not (f.get("is_scrap") or partial(f)) or job.get("reprint_of") or store.reprints(fid):
        return None
    return f


def reprint_card(store: Store, job: dict[str, Any], back: str) -> str:
    """Karte „Ist das der Nachdruck von PL-XXXX?“ mit beiden Drucken als Bild und der Frage nach der Berechnung."""
    from .models import _img, hint_names
    from .pages import has_billing

    f = reprint_source(store, job)
    if not f:
        return ""
    fid = f["id"]
    part = partial(f)
    bad_names, good_names = [], []
    if part:
        from . import partfail
        bad_names, good_names = partfail.names_of(store, f), partfail.names_of(store, f, "good")
    m = match(store, store.get(job["id"]) or job, only=fid)
    why = m[1] if m else []
    ref = code_label(f.get("code")) or "#" + str(fid)
    act = f"api/jobs/{job['id']}/reprhint"
    hid = f'<input type="hidden" name="back" value="{e(back)}">'
    title, sub = hint_names(store, job)
    jmeta = " · ".join(x for x in (code_label(job.get("code")), job.get("customer_name") or "", fmt_date(job.get("start_ts"))) if x)
    if f["status"] == "abgebrochen":
        fstate = t("Abgebrochen bei {p} %", p=int(f["progress"])) if f.get("progress") is not None else t("Abgebrochen")
    else:
        fstate = t("Fehldruck")
    cause = defect_label(f) or t("Ursache fehlt")
    pills = f'<span class="fdpill">⚠ {e(fstate)} · {e(cause)}</span>'
    if part:
        pills = (f'<span class="fdpill">✕ {e(t("{p} misslungen", p=", ".join(bad_names)))}</span>'
                 + (f' <span class="fdpill ok">✓ {e(", ".join(good_names))}</span>' if good_names else ""))
    fmeta = " · ".join(x for x in (ref, f.get("customer_name") or "", fmt_date(f.get("start_ts"))) if x)
    gap = (job.get("start_ts") or 0) - (f.get("start_ts") or 0)
    gap_txt = (t("{n} Std. nach dem Fehldruck", n=max(1, round(gap / 3600))) if gap < 36 * 3600
               else t("{n} Tage nach dem Fehldruck", n=round(gap / 86400)))
    chips = [t("gleiches Modell") if "model" in why else t("gleicher Auftrag") if "order" in why else t("gleicher Name"), gap_txt]
    if part:
        chips.insert(0, t("enthält {p}", p=", ".join(bad_names)))
    if "customer" in why:
        chips.append(t("gleicher Kunde"))
    jname = f'<b>{e(title)}</b>' + (f'<small class="mhf">📄 {e(sub)}</small>' if sub else "")
    cmp = (f'<div class="mcmp"><a class="mside" href="job?id={job["id"]}">{_img(job)}<span><small class="lb">{e(t("Dieser Druck"))}</small>'
           f'{jname}<small>{e(jmeta)}</small></span></a>'
           f'<span class="mvs" aria-hidden="true">⇄</span>'
           f'<a class="mside" href="job?id={fid}">{_img(f)}<span><small class="lb">{e(t("Teil-Fehldruck") if part else t("Fehldruck"))}</small>'
           f'<b>{e(f.get("task_name") or "–")}</b>{pills}'
           f'<small>{e(fmeta)}</small></span></a></div>')
    chips_html = '<div class="achs">' + "".join(f'<span class="ach y">{e(c)}</span>' for c in chips) + "</div>"

    def btn(charge: str, label: str, primary: bool, extra: str = "") -> str:
        return (f'<form method="post" action="{act}">{hid}<input type="hidden" name="do" value="yes">'
                f'<input type="hidden" name="charge" value="{charge}">{extra}'
                f'<button class="btn{" primary" if primary else ""}">{label}</button></form>')

    if has_billing(f):
        cur = f.get("defect_charge") if f.get("defect_charge") in CHARGES else "none"
        pct = f.get("defect_value") if cur == "pct" and f.get("defect_value") is not None else PCT_DEFAULT
        name = f.get("customer_name") or t("Kunde")
        pct_in = (f'<span class="rpct"><input name="value" inputmode="decimal" value="{fmt_input(pct)}" '
                  f'aria-label="{e(t("Anteil in %"))}">%</span>')
        ask = (t("Ja, Nachdruck von {p} – und was zahlt {name} für die misslungenen Teile?", p=", ".join(bad_names), name=name) if part
               else t("Ja, ist der Nachdruck – und was zahlt {name} für den Fehldruck?", name=name))
        q = (f'<p class="rpq">✓ {e(ask)}</p>'
             '<div class="mhopts rpopts">'
             + btn("none", "✓ " + e(t("Nicht berechnen")), cur == "none")
             + f'<form method="post" action="{act}" class="rpp">{hid}<input type="hidden" name="do" value="yes">'
               f'<input type="hidden" name="charge" value="pct">{pct_in}'
               f'<button class="btn{" primary" if cur in ("pct", "amount") else ""}">✓ {e(t("Anteilig"))}</button></form>'
             + btn("full", "✓ " + e(t("Voll berechnen")), cur == "full")
             + "</div>"
             + f'<small class="rphint">{e(t("Der Nachdruck selbst wird ganz normal berechnet."))}'
               f'{" " + e(t("Die guten Teile bleiben unverändert.")) if part else ""}</small>')
    else:
        q = '<div class="mhopts">' + btn("", "✓ " + e(t("Ja, ist der Nachdruck")), True) + "</div>"
    head = (t("Sind das die fehlenden {p} aus {ref}?", p=", ".join(bad_names), ref=ref) if part
            else t("Ist das der Nachdruck von {ref}?", ref=ref))
    return (f'<div class="mhint r" id="rp{job["id"]}"><div class="mhq"><div class="mhh"><b>🔁 {e(head)}</b>'
            f'<form method="post" action="{act}" class="mhx">{hid}<input type="hidden" name="do" value="no">'
            f'<button class="btn sm" title="{e(t("Nicht mehr fragen"))}">✕ {e(t("Kein Nachdruck"))}</button></form></div>'
            f'{cmp}{chips_html}{q}</div></div>')


# ---- Fehldruck: Ursache fehlt ----------------------------------------------------

def cause_jobs(store: Store) -> list[dict[str, Any]]:
    since = _since(store)
    if since is None:
        return []
    sql, args = _cause_open_sql(since)
    return [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, {_SCRAP} AS is_scrap, customers.name AS customer_name FROM jobs "
        f"LEFT JOIN customers ON customers.id = jobs.customer_id WHERE {sql} ORDER BY jobs.start_ts DESC", args)]


def older_without_cause(store: Store) -> int:
    """Ältere Fehldrucke ohne Ursache (vor dem Start der Glocke-Frage): nur als Link erwähnt."""
    since = _since(store)
    if since is None:
        return 0
    return int(store._conn.execute(
        f"SELECT COUNT(*) FROM jobs WHERE kind IS NULL AND {_SCRAP} = 1 AND defect IS NULL "
        "AND COALESCE(end_ts, start_ts) < ?", (since,)).fetchone()[0])


def answer_cause(store: Store, job_id: int, do: str) -> str:
    """Ursache setzen (Schlüssel aus DEFECTS), ``ok`` = kein Fehldruck, ``no`` = nicht mehr fragen.
    Gibt ``'note'`` zurück, wenn noch eine Notiz gebraucht wird (Sonstiges)."""
    job = store.get(job_id)
    if not job:
        return ""
    if do in DEFECTS:
        store.update(job_id, defect=do)
        return "note" if do == "other" and not job.get("job_note") else ""
    if do == "ok":
        store.update(job_id, scrap=0)
    elif do == "no":
        store.update(job_id, defect_ask=0)
    return ""


def cause_card(store: Store, job: dict[str, Any], back: str) -> str:
    """Karte „Fehldruck: Ursache fehlt“ mit den Ursachen als Knöpfe."""
    from .models import _img, hint_names

    act = f"api/jobs/{job['id']}/defhint"
    hid = f'<input type="hidden" name="back" value="{e(back)}">'
    title, sub = hint_names(store, job)
    if job["status"] == "abgebrochen":
        state = t("Abgebrochen bei {p} %", p=int(job["progress"])) if job.get("progress") is not None else t("Abgebrochen")
    else:
        state = t("Als Fehldruck markiert")
    meta = " · ".join(x for x in (code_label(job.get("code")), job.get("customer_name") or "", fmt_date(job.get("start_ts")),
                                  job.get("printer_name") or "") if x)
    cats = "".join(f'<button class="cat" name="do" value="{k}"><i>{sym}</i>{e(t(name))}</button>' for k, (sym, name) in DEFECTS.items())
    return (f'<div class="mhint r" id="fc{job["id"]}"><div class="mhq"><div class="mhh"><b>⚠ {e(t("Fehldruck: Was war die Ursache?"))}</b>'
            f'<form method="post" action="{act}" class="mhx">{hid}<input type="hidden" name="do" value="no">'
            f'<button class="btn sm" title="{e(t("Nicht mehr fragen"))}">✕ {e(t("Weiß nicht"))}</button></form></div>'
            f'<div class="mcmp one"><a class="mside" href="job?id={job["id"]}#fd">{_img(job)}<span><small class="lb">{e(t("Fehldruck"))}</small>'
            f'<b>{e(title)}</b>' + (f'<small class="mhf">📄 {e(sub)}</small>' if sub else "")
            + f'<span class="fdpill">⚠ {e(state)}</span><small>{e(meta)}</small></span></a></div>'
            f'<form method="post" action="{act}" class="cats dfc">{hid}{cats}</form>'
            f'<form method="post" action="{act}" class="dfok">{hid}<input type="hidden" name="do" value="ok">'
            f'<button class="btn sm" title="{e(t("Doch in Ordnung: zählt dann wieder als normaler Druck"))}">{e(t("Kein Fehldruck"))}</button></form>'
            "</div></div>")


def count(store: Store, reprint: bool = True, cause: bool = True) -> int:
    """Offene Fragen für die Glocke; „Nachdruck?“ zu Drucken in „Neu gedruckt“ steht in deren Karte (app/fresh.py)."""
    from .fresh import QUEUED_SQL

    n = int(store._conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {REPRINT_OPEN_SQL} AND NOT {QUEUED_SQL}").fetchone()[0]) if reprint else 0
    since = _since(store) if cause else None
    if since is not None:
        sql, args = _cause_open_sql(since)
        n += int(store._conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {sql}", args).fetchone()[0])
    return n


CSS = """
.fdpill{display:inline-block;margin:2px 0;font-size:11.5px;font-weight:700;color:var(--bad);border:1px solid color-mix(in srgb,var(--bad) 45%,var(--line));
 border-radius:999px;padding:1px 8px}
.fdpill.ok{color:var(--ok);border-color:color-mix(in srgb,var(--ok) 45%,var(--line))}
.rpq{margin:2px 0 8px;font-weight:600;font-size:14px}
.rpopts{align-items:stretch}.rpp{flex-direction:row!important;align-items:center;gap:6px!important}
.rpct{display:inline-flex;align-items:center;gap:3px;border:1px solid var(--line);border-radius:10px;padding:0 8px;min-height:38px;background:var(--card)}
.rpct input{width:3.2em;border:0;background:transparent;color:var(--fg);font:inherit;text-align:right;padding:0;min-height:0}
.rphint{display:block;color:var(--muted);font-size:12px;margin-top:6px}
.dfc{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 8px}
.dfc .cat{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:10px;
 padding:6px 11px;font:inherit;font-size:13.5px;cursor:pointer;min-height:36px}
.dfc .cat:hover{border-color:var(--bad)}.dfc .cat i{font-style:normal}
.dfok{margin:0}
"""
