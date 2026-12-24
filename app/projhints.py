"""Hinweis „Gehört der Druck zu diesem Projekt?“ – gelernt aus den Projekten, die du selbst bildest.

Ein Projekt fasst Drucke zusammen, die zu einem Objekt gehören (z. B. Hut, Korpus und Fahnenhalter einer Figur).
Kommt danach ein fertiger Druck ohne Projekt dazu, sucht printlog ein Projekt, in dem in den letzten
``WINDOW_DAYS`` Tagen (vor oder nach dem Druck) gedruckt wurde und zu dem er passt:

* **gleiches Modell** wie ein Druck im Projekt (z. B. noch ein Hut),
* **zusammen gelernt**: sein Modell lag schon einmal mit einem Modell des Projekts im selben Projekt,
* **gleicher Anfang, anderer Zusatz** im Namen („…Figur_hat“ / „…Figur_Korpus“, siehe ``models.siblings``).

Dann fragt die Glocke mit einem Tipp: *＋ Zum Projekt* oder *✕ gehört nicht dazu*. ``jobs.proj_hint`` hält die
Projekt-ID der offenen Frage, ``''`` heißt geprüft bzw. beantwortet. Geprüft werden nur Drucke, die nach dem
ersten Start dieser Funktion fertig wurden (Einstellung ``projhints_since``), damit die Historie keine Flut auslöst.
"""

from __future__ import annotations

import time
from typing import Any

from .db import Store, code_label
from .defhints import REPRINT_OPEN_SQL
from .i18n import t, tn
from .ui import e, fmt_date

WINDOW_DAYS = 7

# Offene Frage: Druck ohne Projekt, dessen vorgeschlagenes Projekt es noch gibt. Solange die Glocke fragt, ob er der
# Nachdruck eines Fehldrucks ist (app/defhints.py), wartet diese Frage: ein Ja legt ihn ohnehin ins Projekt des Fehldrucks.
OPEN_SQL = ("jobs.kind IS NULL AND jobs.project_id IS NULL AND COALESCE(jobs.proj_hint, '') <> '' "
            "AND EXISTS (SELECT 1 FROM jobs p WHERE p.id = CAST(jobs.proj_hint AS INTEGER) AND p.kind = 'project') "
            f"AND NOT ({REPRINT_OPEN_SQL})")


# Projekte, deren Auftrag abgerechnet oder von Hand erledigt ist, bekommen keine neuen Drucke vorgeschlagen
CLOSED_SQL = ("AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.billed_job = k.project_id OR (COALESCE(o.closed, 0) = 1 AND o.id IN "
              "(SELECT oi.order_id FROM jobs c JOIN order_items oi ON oi.id = c.order_item_id WHERE c.project_id = k.project_id)))")


def _learned(store: Store, model_id: int | None) -> set[int]:
    """Modelle, die schon einmal mit ``model_id`` im selben Projekt lagen."""
    if not model_id:
        return set()
    return {r[0] for r in store._conn.execute(
        "SELECT DISTINCT b.model_id FROM jobs a JOIN jobs b ON b.project_id = a.project_id AND b.id <> a.id "
        "WHERE a.model_id = ? AND a.project_id IS NOT NULL AND b.model_id IS NOT NULL AND b.model_id <> ?",
        (model_id, model_id))}


def match(store: Store, job: dict[str, Any], only: int | None = None) -> tuple[int, str, dict[str, Any]] | None:
    """(Projekt-ID, Grund, passender Druck im Projekt) oder None. Grund: model | learned | sibling.
    ``only``: nur dieses Projekt prüfen (für die Begründung auf der Karte)."""
    from .models import normalize, siblings

    if job.get("kind") or job.get("project_id") or job.get("split") or job.get("order_item_id") or job.get("state") != "done":
        return None
    ts = job.get("start_ts") or time.time()
    win = WINDOW_DAYS * 86400
    # Projekte, in denen innerhalb des Zeitfensters gedruckt wurde; verglichen wird mit allen ihren Drucken.
    kids = [dict(r) for r in store._conn.execute(
        "SELECT k.id, k.project_id, k.model_id, k.task_name, k.start_ts FROM jobs k JOIN jobs p ON p.id = k.project_id "
        "AND p.kind = 'project' WHERE k.kind IS NULL AND k.id <> ? AND EXISTS (SELECT 1 FROM jobs w WHERE "
        "w.project_id = k.project_id AND w.kind IS NULL AND w.start_ts BETWEEN ? AND ?) " + CLOSED_SQL,
        (job["id"], ts - win, ts + win))]
    if only is not None:
        kids = [k for k in kids if k["project_id"] == only]
    if not kids:
        return None
    learned = _learned(store, job.get("model_id"))
    n = normalize(job.get("task_name"))
    best: tuple[int, float, str, dict[str, Any]] | None = None
    for k in kids:
        if job.get("model_id") and k["model_id"] == job["model_id"]:
            why, rank = "model", 0
        elif k["model_id"] in learned:
            why, rank = "learned", 1
        elif n and siblings(n, normalize(k["task_name"])):
            why, rank = "sibling", 2
        else:
            continue
        key = (rank, abs((k["start_ts"] or 0) - ts))
        if best is None or key < (best[1], abs((best[3]["start_ts"] or 0) - ts)):
            best = (k["project_id"], rank, why, k)
    return (best[0], best[2], best[3]) if best else None


def check_pending(store: Store) -> list[str]:
    """Neue fertige Drucke prüfen (nach der Modell-Erkennung). Gibt Hinweistexte für neue Fragen zurück."""
    since = store.settings().get("projhints_since")
    if not since:
        store.set_setting("projhints_since", f"{time.time():.0f}")
        return []
    rows = [dict(r) for r in store._conn.execute(
        "SELECT * FROM jobs WHERE kind IS NULL AND state = 'done' AND proj_hint IS NULL AND model_state IS NOT NULL "
        "AND COALESCE(end_ts, start_ts) >= ? ORDER BY start_ts", (float(since),))]
    hints = []
    for j in rows:
        m = match(store, j)
        store.update(j["id"], proj_hint=str(m[0]) if m else "")
        if m:
            p = store.get(m[0]) or {}
            hints.append(t("„{job}“ – gehört zu Auftrag „{p}“?", job=j.get("task_name") or "?", p=p.get("task_name") or "?"))
    return hints


def count(store: Store) -> int:
    return len(open_jobs(store))


def open_jobs(store: Store) -> list[dict[str, Any]]:
    """Offene Fragen; solche, die nach den heutigen Regeln nicht mehr gestellt würden (abgeschlossener Auftrag,
    kein echter gemeinsamer Anfang), werden nicht mehr gezeigt."""
    rows = [dict(r) for r in store._conn.execute(f"SELECT * FROM jobs WHERE {OPEN_SQL} ORDER BY start_ts DESC")]
    return [j for j in rows if match(store, j, only=int(j["proj_hint"])) is not None]


def answer(store: Store, job_id: int, add: bool) -> int | None:
    """＋ Zum Projekt (gibt die Projekt-ID zurück) oder ✕ gehört nicht dazu."""
    job = store.get(job_id)
    if not job:
        return None
    pid = int(job["proj_hint"]) if str(job.get("proj_hint") or "").isdigit() else None
    store.update(job_id, proj_hint="")
    if add and pid and not job.get("project_id"):
        return store.create_project([job_id], into=pid)
    return None


def card(store: Store, job: dict[str, Any], back: str) -> str:
    """Karte „Gehört der Druck zu diesem Projekt?“ mit beiden Seiten als Bild."""
    from .models import _img, _mark, hint_names

    pid = int(job["proj_hint"]) if str(job.get("proj_hint") or "").isdigit() else None
    p = store.get(pid) if pid else None
    if not p or p.get("kind") != "project" or job.get("project_id"):
        return ""
    m = match(store, job, only=pid)
    why, k = (m[1], m[2]) if m else ("", {})
    kids = [dict(r) for r in store._conn.execute(
        "SELECT id, image, start_ts FROM jobs WHERE project_id = ? AND kind IS NULL ORDER BY start_ts", (pid,))]
    act = f"api/jobs/{job['id']}/projhint"
    hid = f'<input type="hidden" name="back" value="{e(back)}">'
    title, sub = hint_names(store, job)
    reason = {
        "model": t("gleiches Modell wie „{k}“ im Auftrag", k=k.get("task_name") or "?"),
        "learned": t("lag schon einmal mit „{k}“ im selben Auftrag", k=k.get("task_name") or "?"),
        "sibling": t("gleicher Anfang wie „{k}“, anderer Zusatz", k=k.get("task_name") or "?"),
    }.get(why, "")
    thumbs = "".join(f'<img src="images/{e(x["image"])}" alt="" loading="lazy">' for x in kids[:4] if x.get("image"))
    pimg = f'<span class="pmos n{min(4, len([x for x in kids if x.get("image")]))}">{thumbs}</span>' if thumbs else '<span class="ph"></span>'
    cust = ""
    if p.get("customer_id"):
        r = store._conn.execute("SELECT name FROM customers WHERE id = ?", (p["customer_id"],)).fetchone()
        cust = r["name"] if r else ""
    pmeta = " · ".join(x for x in (code_label(p.get("code")), cust, tn(len(kids), "{n} Druck", "{n} Drucke"),
                                   t("zuletzt {d}", d=fmt_date(kids[-1]["start_ts"])) if kids else "") if x)
    jmeta = " · ".join(x for x in (code_label(job.get("code")), fmt_date(job.get("start_ts"))) if x)
    file = job.get("task_name") or title
    other = k.get("task_name") if why == "sibling" else None
    jname = (f'<b>{e(title)}</b><small class="mhf">📄 {_mark(file, other)}</small>' if sub else f'<b>{_mark(file, other)}</b>')
    return (f'<div class="mhint ord" id="ph{job["id"]}"><div class="mhq"><div class="mhh"><b>📦 {e(t("Gehört der Druck zu diesem Auftrag?"))}</b>'
            f'<form method="post" action="{act}" class="mhx">{hid}<input type="hidden" name="do" value="no">'
            f'<button class="btn sm" title="{e(t("Nicht mehr fragen"))}">✕ {e(t("Gehört nicht dazu"))}</button></form></div>'
            f'<div class="mcmp"><a class="mside" href="job?id={job["id"]}">{_img(job)}<span><small class="lb">{e(t("Dieser Druck"))}</small>'
            f'{jname}<small>{e(jmeta)}</small></span></a>'
            f'<span class="mvs" aria-hidden="true">⇄</span>'
            f'<a class="mside" href="job?id={pid}">{pimg}<span><small class="lb">{e(t("Auftrag"))}</small>'
            f'<b>{e(p.get("task_name") or "–")}</b><small>{e(pmeta)}</small></span></a></div>'
            + (f'<div class="achs"><span class="ach y">{e(reason)}</span></div>' if reason else "")
            + f'<div class="mhopts"><form method="post" action="{act}">{hid}<input type="hidden" name="do" value="add">'
            f'<button class="btn primary">＋ {e(t("Zu Auftrag „{p}“", p=p.get("task_name") or "–"))}</button></form></div></div></div>')


def group_of(store: Store) -> dict[int, tuple[int, str]]:
    """Modell → (Projekt-ID, Projektname) des neuesten Projekts, in dem es mit anderen Modellen lag („gehört zu“)."""
    out: dict[int, tuple[int, str]] = {}
    for r in store._conn.execute(
            "SELECT k.model_id, p.id pid, p.task_name, MAX(k.start_ts) ts FROM jobs k JOIN jobs p ON p.id = k.project_id "
            "WHERE k.kind IS NULL AND k.model_id IS NOT NULL AND p.kind = 'project' "
            "AND (SELECT COUNT(DISTINCT o.model_id) FROM jobs o WHERE o.project_id = p.id AND o.model_id IS NOT NULL) >= 2 "
            "GROUP BY k.model_id, p.id ORDER BY ts"):
        out[r["model_id"]] = (r["pid"], r["task_name"] or "")
    return out
