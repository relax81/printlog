"""Teile eines Satzes: welche Platte eines Drucks welche Teile enthält.

Die Zeilen der Tabelle Platte × Satz (app/plates.py) sind *Teile*. Standardmäßig ist Teil n die Platte n der
Druckdatei, mit der das Modell zuerst gedruckt wurde (die „Stammdatei“). Druckst du dieselbe Figur später anders
aufgeteilt – alles auf einer Platte oder feiner auf einem kleineren Drucker – gilt:

- **Zuordnung pro Datei und Platte** (Tabelle ``plate_layout``): Platte p der Datei f enthält die Teile [a, b, …].
  Einmal beantwortet, gilt sie für alle späteren Drucke dieser Datei und Platte.
- **Korrektur am Druck** (``jobs.parts``): überschreibt alles für genau diesen Druck.
- **Rückfrage** (``jobs.parts_ask``): Druck einer Position „pro Platte“ aus einer neuen Datei, oder Gewicht passt
  nicht zum Teil → die Glocke fragt „Was ist auf dieser Platte?“. Passt das Gewicht eindeutig zu einer anderen Platte
  (z. B. nach Druckerwechsel in Bambu Studio umsortiert), zählt der Druck dort (``parts_ask = 2``, siehe plates.weight_fit).
- **Aufteilen / Zusammenlegen**: Ein Teil wird zu zwei (alte Drucke enthalten dann beide), zwei werden zu einem.

Drucke, die mehrere Teile enthalten, haken in einem Satz alle diese Teile ab. In die Durchschnittswerte pro Teil
(Zeit, Gramm, Kosten) gehen sie nur ein, wenn es für das Teil keinen Einzeldruck gibt (dann anteilig).
"""

from __future__ import annotations

import json
import time

MINE = "(model_id = ? OR order_item_id IN (SELECT id FROM order_items WHERE model_id = ?))"  # Drucke eines Modells
from typing import Any

from .db import Store
from .i18n import t

WEIGHT_LOW, WEIGHT_HIGH = 0.6, 1.6
AUTO_WEIGHT = 2  # jobs.parts_ask: Platte am Gewicht erkannt und umgestellt (Nummer vom Drucker passte nicht)


def load(v: Any) -> list[int]:
    """``jobs.parts`` / ``plate_layout.parts`` → sortierte Liste von Teilnummern."""
    try:
        lst = json.loads(v) if isinstance(v, str) else (v or [])
    except (ValueError, TypeError):
        return []
    return sorted({int(x) for x in lst if str(x).isdigit() and 0 < int(x) <= 999}) if isinstance(lst, list) else []


def file_key(job: dict[str, Any]) -> str:
    return str(job.get("gcode_file") or "").strip()


def since(store: Store) -> float:
    """Ab wann neue Dateien als „andere Aufteilung“ gelten. Ältere Drucke bleiben wie bisher (Platte = Teil)."""
    v = store.settings().get("parts_since")
    if not v:
        v = f"{time.time():.0f}"
        store.set_setting("parts_since", v)
    return float(v)


def context(store: Store, model_id: int | None) -> dict[str, Any]:
    """Stammdatei und gespeicherte Zuordnungen eines Modells."""
    ctx: dict[str, Any] = {"model_id": model_id, "home": None, "lay": {}, "since": since(store)}
    if not model_id:
        return ctx
    r = store._conn.execute("SELECT gcode_file FROM jobs WHERE model_id = ? AND kind IS NULL AND gcode_file IS NOT NULL "
                            "AND gcode_file != '' ORDER BY start_ts, id LIMIT 1", (model_id,)).fetchone()
    ctx["home"] = r["gcode_file"] if r else None
    for r in store._conn.execute("SELECT file, plate, parts FROM plate_layout WHERE model_id = ?", (model_id,)):
        ctx["lay"][(r["file"], int(r["plate"]))] = load(r["parts"])
    return ctx


def job_cols(job: dict[str, Any], ctx: dict[str, Any] | None) -> tuple[list[int], str]:
    """Teile, die ein Druck enthält, und woher das kommt: job | map | home | new | none."""
    own = load(job.get("parts"))
    if own:
        return own, "job"
    p = job.get("gcode_plate")
    if not p:
        return [], "none"
    p = int(p)
    key = file_key(job)
    if ctx and (key, p) in ctx["lay"] and ctx["lay"][(key, p)]:
        return ctx["lay"][(key, p)], "map"
    if not ctx or not key or not ctx.get("home") or key == ctx["home"] or (job.get("start_ts") or 0) < ctx["since"]:
        return [p], "home"
    return [p], "new"


def columns(store: Store, model_id: int) -> set[int]:
    """Alle Teilnummern eines Modells: benannte, zugeordnete und die Platten der Stammdatei."""
    ctx = context(store, model_id)
    nums = {int(r[0]) for r in store._conn.execute("SELECT plate FROM plate_info WHERE model_id = ?", (model_id,))}
    for v in ctx["lay"].values():
        nums |= set(v)
    for r in store._conn.execute(f"SELECT gcode_plate, gcode_file, parts, start_ts FROM jobs WHERE {MINE} AND kind IS NULL "
                                 "AND (gcode_plate IS NOT NULL OR parts IS NOT NULL)", (model_id, model_id)):
        cols, src = job_cols(dict(r), ctx)
        if src in ("job", "home"):
            nums |= set(cols)
    return {n for n in nums if 0 < n <= 999}


def describe(cols: list[int], names: dict[int, str]) -> str:
    return ", ".join(names.get(c) or t("Platte {n}", n=c) for c in cols)


# ---- Ändern ---------------------------------------------------------------------------

def set_job(store: Store, job_id: int, cols: list[int] | None, remember: bool = False, model_id: int | None = None) -> None:
    """Teile eines Drucks festlegen (leer = wieder automatisch). Mit ``remember`` gilt es für Datei + Platte."""
    j = store.get(job_id)
    if not j:
        return
    cols = load(cols or [])
    mid = model_id or j.get("model_id")
    home = context(store, mid).get("home") if mid else None  # vor dem Sperren: context() kann eine Einstellung schreiben
    with store._lock, store._conn:
        store._conn.execute("UPDATE jobs SET parts = ?, parts_ask = 0 WHERE id = ?", (json.dumps(cols) if cols else None, job_id))
        if remember and cols and mid and file_key(j) and file_key(j) != home and j.get("gcode_plate"):
            store._conn.execute("INSERT OR REPLACE INTO plate_layout (model_id, file, plate, parts) VALUES (?, ?, ?, ?)",
                                (mid, file_key(j), int(j["gcode_plate"]), json.dumps(cols)))


def new_number(store: Store, model_id: int) -> int:
    used = columns(store, model_id)
    used |= {int(r[0]) for r in store._conn.execute(
        "SELECT DISTINCT gcode_plate FROM jobs WHERE model_id = ? AND gcode_plate IS NOT NULL", (model_id,))}
    return max(used or {0}) + 1


def add_part(store: Store, model_id: int, name: str) -> int:
    """Neues Teil am Modell anlegen, gibt seine Nummer zurück."""
    n = new_number(store, model_id)
    with store._lock, store._conn:
        store._conn.execute("INSERT INTO plate_info (model_id, plate, name, created_at) VALUES (?, ?, ?, ?)",
                            (model_id, n, (name or "").strip()[:80] or None, time.time()))
    return n


def _pin_defaults(store: Store, model_id: int, part: int, new: list[int]) -> None:
    """Drucke, die Teil ``part`` nur über die Standardregel (Platte = Teil) haben, bekommen eine feste Zuordnung."""
    ctx = context(store, model_id)
    keys = set()
    for r in store._conn.execute(f"SELECT gcode_plate, gcode_file, parts, start_ts FROM jobs WHERE {MINE} AND kind IS NULL "
                                 "AND gcode_plate = ?", (model_id, model_id, part)):
        cols, src = job_cols(dict(r), ctx)
        if src == "home":
            keys.add(file_key(dict(r)))
    for k in keys:
        store._conn.execute("INSERT OR REPLACE INTO plate_layout (model_id, file, plate, parts) VALUES (?, ?, ?, ?)",
                            (model_id, k, part, json.dumps(sorted(set(new)))))


def _rewrite(store: Store, model_id: int, fn) -> None:  # noqa: ANN001
    """Alle gespeicherten Teil-Listen eines Modells (Zuordnungen und Korrekturen an Drucken) umschreiben."""
    for r in store._conn.execute("SELECT file, plate, parts FROM plate_layout WHERE model_id = ?", (model_id,)).fetchall():
        store._conn.execute("UPDATE plate_layout SET parts = ? WHERE model_id = ? AND file = ? AND plate = ?",
                            (json.dumps(fn(load(r["parts"]))), model_id, r["file"], r["plate"]))
    for r in store._conn.execute(f"SELECT id, parts FROM jobs WHERE {MINE} AND parts IS NOT NULL", (model_id, model_id)).fetchall():
        store._conn.execute("UPDATE jobs SET parts = ? WHERE id = ?", (json.dumps(fn(load(r["parts"]))), r["id"]))
    # misslungene Teile eines Teil-Fehldrucks wandern mit (aufgeteilt: beide neuen Teile gelten als misslungen)
    for r in store._conn.execute(f"SELECT id, fail_parts FROM jobs WHERE {MINE} AND fail_parts IS NOT NULL", (model_id, model_id)).fetchall():
        store._conn.execute("UPDATE jobs SET fail_parts = ? WHERE id = ?", (json.dumps(fn(load(r["fail_parts"]))), r["id"]))


def split(store: Store, model_id: int, part: int, name_a: str | None, name_b: str | None) -> int | None:
    """Teil ``part`` in zwei aufteilen. Alles, was bisher ``part`` enthielt, enthält danach beide Teile.
    Gibt die Nummer des neuen Teils zurück."""
    if part not in columns(store, model_id):
        return None
    m = new_number(store, model_id)
    with store._lock, store._conn:
        _pin_defaults(store, model_id, part, [part, m])
        _rewrite(store, model_id, lambda cs: sorted(set(cs) | {m}) if part in cs else cs)
        old = store._conn.execute("SELECT * FROM plate_info WHERE model_id = ? AND plate = ?", (model_id, part)).fetchone()
        if old:
            if name_a and name_a.strip():
                store._conn.execute("UPDATE plate_info SET name = ? WHERE id = ?", (name_a.strip()[:80], old["id"]))
        else:
            store._conn.execute("INSERT INTO plate_info (model_id, plate, name, created_at) VALUES (?, ?, ?, ?)",
                                (model_id, part, (name_a or "").strip()[:80] or None, time.time()))
        store._conn.execute("INSERT INTO plate_info (model_id, plate, name, grp, part_model_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                            (model_id, m, (name_b or "").strip()[:80] or None, old["grp"] if old else None, None, time.time()))
        items = [r[0] for r in store._conn.execute("SELECT id FROM order_items WHERE model_id = ?", (model_id,))]
        for iid in items:
            store._conn.execute("INSERT OR REPLACE INTO plate_cells (item_id, set_no, plate, state) "
                                "SELECT item_id, set_no, ?, state FROM plate_cells WHERE item_id = ? AND plate = ?", (m, iid, part))
            store._conn.execute("INSERT OR REPLACE INTO plate_colors (item_id, plate, colors) "
                                "SELECT item_id, ?, colors FROM plate_colors WHERE item_id = ? AND plate = ?", (m, iid, part))
    return m


def merge(store: Store, model_id: int, keep: int, drop: int, name: str | None = None) -> bool:
    """Teil ``drop`` geht in Teil ``keep`` auf."""
    cols = columns(store, model_id)
    if keep == drop or keep not in cols or drop not in cols:
        return False
    with store._lock, store._conn:
        _pin_defaults(store, model_id, drop, [keep])
        _rewrite(store, model_id, lambda cs: sorted((set(cs) - {drop}) | {keep}) if drop in cs else cs)
        store._conn.execute("DELETE FROM plate_info WHERE model_id = ? AND plate = ?", (model_id, drop))
        if name and name.strip():
            if store._conn.execute("SELECT 1 FROM plate_info WHERE model_id = ? AND plate = ?", (model_id, keep)).fetchone():
                store._conn.execute("UPDATE plate_info SET name = ? WHERE model_id = ? AND plate = ?", (name.strip()[:80], model_id, keep))
            else:
                store._conn.execute("INSERT INTO plate_info (model_id, plate, name, created_at) VALUES (?, ?, ?, ?)",
                                    (model_id, keep, name.strip()[:80], time.time()))
        for (iid,) in store._conn.execute("SELECT id FROM order_items WHERE model_id = ?", (model_id,)).fetchall():
            store._conn.execute("DELETE FROM plate_cells WHERE item_id = ? AND plate = ?", (iid, drop))
            store._conn.execute("DELETE FROM plate_colors WHERE item_id = ? AND plate = ?", (iid, drop))
    return True


# ---- Rückfrage in der Glocke ------------------------------------------------------------

def pending(store: Store) -> list[str]:
    """Drucke für Positionen „pro Platte“ prüfen: neue Datei oder unpassendes Gewicht → nachfragen."""
    from . import plates as pl

    start = since(store)
    rows = [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, i.model_id AS item_model, i.by_plate FROM jobs JOIN order_items i ON i.id = jobs.order_item_id "
        f"WHERE jobs.kind IS NULL AND jobs.parts_ask IS NULL AND jobs.parts IS NULL AND jobs.start_ts >= ? AND NOT {Store.SCRAP_SQL}",
        (start,))]
    hints = []
    for j in rows:
        mid = j["item_model"]
        if not j.get("by_plate") or not j.get("gcode_plate"):
            store.update(j["id"], parts_ask=0)
            continue
        ctx = context(store, mid)
        cols, src = job_cols(j, ctx)
        ask = src == "new" and bool(mid)
        if not ask and src == "home" and len(cols) == 1:
            if j["state"] != "done" and not pl.job_grams(j):
                continue  # Gewicht erst nach Druckende
            item = {"id": j["order_item_id"], "model_id": mid}
            how, best = pl.weight_fit(pl.plate_grams(store, item, skip_job=j["id"]), pl.job_grams(j), cols[0])
            if how == "move" and best:
                set_job(store, j["id"], [best])
                store.update(j["id"], parts_ask=AUTO_WEIGHT)
                hints.append(t("„{job}“: laut Drucker Platte {a}, das Gewicht passt zu Platte {b} – dort gezählt.",
                               job=j.get("task_name") or "?", a=cols[0], b=best))
                continue
            if how == "unknown" and j["state"] != "done":
                continue  # Gewicht bzw. Schätzung fehlt noch: nach Druckende nochmal prüfen
            ask = how == "ask" and (not mid or len(columns(store, mid)) >= 2)
        store.update(j["id"], parts_ask=1 if ask else 0)
        if ask:
            hints.append(t("„{job}“ – was ist auf dieser Platte?", job=j.get("task_name") or "?"))
    return hints


def questions(store: Store) -> list[dict[str, Any]]:
    return [dict(r) for r in store._conn.execute(
        "SELECT jobs.*, i.model_id AS item_model, i.order_id, i.id AS item_id FROM jobs JOIN order_items i ON i.id = jobs.order_item_id "
        "WHERE jobs.kind IS NULL AND jobs.parts_ask = 1 AND jobs.parts IS NULL ORDER BY jobs.start_ts DESC")]


def question_count(store: Store) -> int:
    return int(store._conn.execute(
        "SELECT COUNT(*) FROM jobs JOIN order_items i ON i.id = jobs.order_item_id "
        "WHERE jobs.kind IS NULL AND jobs.parts_ask = 1 AND jobs.parts IS NULL").fetchone()[0])


# ---- Anzeige ------------------------------------------------------------------------------

def _names(store: Store, item: dict[str, Any]) -> list[tuple[int, str]]:
    from . import plates as pl

    return [(p["plate"], p["name"]) for p in pl.plates_of(store, item)]


def _checks(form_id: str, opts: list[tuple[int, str]], cols: list[int]) -> str:
    from .ui import e

    return "".join(f'<label class="ptck"><input type="checkbox" name="part" value="{n}" form="{form_id}"{" checked" if n in cols else ""}> '
                   f'{e(name)}</label>' for n, name in opts)


def editor(store: Store, job: dict[str, Any], item: dict[str, Any], back: str, ctx: dict[str, Any] | None = None) -> str:
    """Häkchen „Was ist auf dieser Platte?“ für einen Druck (Glocke und Auftrag), mit Aufteilen und neuem Teil."""
    from .ui import e

    ctx = ctx or context(store, item.get("model_id"))
    cols, src = job_cols(job, ctx)
    opts = _names(store, item)
    fid = f"pq{job['id']}"
    hid = f'<input type="hidden" name="job" value="{job["id"]}"><input type="hidden" name="back" value="{e(back)}">'
    rows = ""
    for n, name in opts:
        split = ""
        if item.get("model_id"):
            split = (f'<details class="ptsp"><summary title="{e(t("Teil aufteilen"))}">✂</summary>'
                     f'<form method="post" action="orders/parts">{hid}<input type="hidden" name="do" value="split"><input type="hidden" name="part" value="{n}">'
                     f'<p class="muted">{e(t("Alles, was bisher „{p}“ enthielt, enthält danach beide Teile.", p=name))}</p>'
                     f'<input name="name_a" maxlength="80" placeholder="{e(t("Name Teil 1, z. B. Arme"))}" aria-label="{e(t("Name Teil 1"))}">'
                     f'<input name="name_b" maxlength="80" placeholder="{e(t("Name Teil 2, z. B. Beine"))}" aria-label="{e(t("Name Teil 2"))}">'
                     f'<button class="btn sm">✂ {e(t("Aufteilen"))}</button></form></details>')
        rows += f'<div class="ptrow">{_checks(fid, [(n, name)], cols)}{split}</div>'
    remember = ""
    if src in ("new", "map") and file_key(job):
        remember = (f'<label class="ptck muted"><input type="checkbox" name="remember" value="1" checked> '
                    f'{e(t("Für diese Datei merken ({f}, Platte {n})", f=file_key(job)[:60], n=job.get("gcode_plate") or "?"))}</label>')
    new = (f'<input name="new_part" maxlength="80" placeholder="＋ {e(t("Neues Teil (Name)"))}" aria-label="{e(t("Neues Teil"))}">'
           if item.get("model_id") else "")
    reset = (f'<button class="btn lnk" name="do" value="auto">{e(t("Wieder automatisch"))}</button>' if src == "job" else "")
    return (f'<div class="ptedit">{rows}<form method="post" action="orders/parts" id="{fid}" class="ptsave">{hid}{new}{remember}'
            f'<div class="obtns"><button class="btn primary">{e(t("Speichern"))}</button>{reset}</div></form></div>')


def card(store: Store, job: dict[str, Any], back: str = "hints") -> str:
    """Glocke: „Was ist auf dieser Platte?“."""
    from . import orders as od
    from . import plates as pl
    from .ui import e, fmt_date, fmt_num, printer_names

    o = od.order(store, job["order_id"])
    item = next((i for i in (o or {}).get("items", []) if i["id"] == job["item_id"]), None)
    if not item:
        return ""
    ctx = context(store, item.get("model_id"))
    cols, src = job_cols(job, ctx)
    names = printer_names(store)
    sub = [fmt_date(job.get("start_ts"), "dm_hm"), names.get(job["printer"], job.get("printer_name") or job["printer"])]
    if job.get("gcode_plate"):
        sub.append(t("Platte {n}", n=job["gcode_plate"]))
    g = job.get("filament_g") if job.get("filament_g") is not None else job.get("weight_g")
    if g:
        sub.append(fmt_num(g, 0, "g"))
    if src == "new":
        why = t("Andere Druckdatei als sonst ({f}). Ist die Figur anders aufgeteilt?", f=file_key(job)[:60])
    else:
        ref = pl.plate_grams(store, item, skip_job=job["id"]).get(cols[0]) if cols else None
        why = (t("Das Gewicht passt nicht zu „{p}“ (sonst ~{g}). Ist die Figur anders aufgeteilt?",
                 p=dict(_names(store, item)).get(cols[0], "?"), g=fmt_num(ref[0], 0, "g")) if ref and not ref[1] else
               t("Das Gewicht passt nicht zu „{p}“ (geschätzt ~{g}). Welche Platte ist es?",
                 p=dict(_names(store, item)).get(cols[0], "?"), g=fmt_num(ref[0], 0, "g")) if ref else
               t("Ist die Figur anders aufgeteilt?"))
    img = f'<img src="images/{e(job["image"])}" alt="" loading="lazy">' if job.get("image") else '<span class="ph"></span>'
    ttl = (o or {}).get("title") or item["label"]
    return (f'<div class="mhint ord"><a class="mhj" href="job?id={job["id"]}">{img}<span><b>{e(job.get("task_name") or t("Druck"))}</b>'
            f'<small>{e(" · ".join(x for x in sub if x))}</small></span></a><div class="mhq"><b>▦ {e(t("Was ist auf dieser Platte?"))}</b>'
            f'<p class="muted">{e(why)} <a href="order?id={item["order_id"]}#pb{item["id"]}">{e(ttl)} →</a></p>'
            f'{editor(store, job, item, back, ctx)}</div></div>')


CSS = """
.ptedit{display:flex;flex-direction:column;gap:6px}.ptrow{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.ptck{display:inline-flex;align-items:center;gap:8px;font-size:14px;cursor:pointer}.ptck input{width:18px;height:18px}
.ptsp{display:inline-block}.ptsp[open]{display:block;flex-basis:100%;order:2}.ptsp summary{display:inline-block;list-style:none;cursor:pointer;color:var(--muted);padding:2px 6px;border-radius:6px}
.ptsp summary::-webkit-details-marker{display:none}.ptsp[open] summary{background:var(--line)}
.ptsp form{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:6px 0 4px}.ptsp form p{flex-basis:100%;margin:0;font-size:12.5px}
.ptsp input{min-width:0;flex:1 1 140px}.ptsave{display:flex;flex-direction:column;gap:6px;margin:4px 0 0}.ptsave input[name=new_part]{max-width:320px}
.ptsave .obtns{display:flex;gap:8px;align-items:center}
details.pjm{display:inline-block}details.pjm>summary{list-style:none;cursor:pointer;display:inline-flex;gap:4px;align-items:center;
 border:1px solid var(--line);border-radius:999px;padding:1px 8px;font-size:12px;color:var(--muted)}
details.pjm>summary::-webkit-details-marker{display:none}details.pjm[open]>summary{border-color:var(--accent);color:var(--text)}
details.pjm .ptedit{margin-top:8px;padding:10px;border:1px solid var(--line);border-radius:10px;background:var(--card)}
.pmerge{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:6px;font-size:13px}.pmerge select{min-height:34px}
"""
