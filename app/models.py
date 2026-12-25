"""Modelle: ein Design, das wiederholt gedruckt wird – mit Erkennung, Designkosten und Hinweisen.

* **Modell** = das Design (Name + gelernte Aliase), nicht die Platte. Platten werden zwischen Druckern
  neu zusammengestellt, deshalb zählt die Plattennummer nur wenig.
* **Erkennung** im Sweeper (``recognize_pending``) mit Punkten. Laufende Drucke werden schon erkannt, wenn das Modell
  sicher ist (≥85, ohne Gewicht); alles andere wartet aufs Druckende. Mit dem Modell erbt der Druck Projektlink,
  -titel und Ordner vom letzten Druck des Modells (``inherit_links``). Punkte:
  Name gleich (auch Alias) +60, ähnlich +35, Cover-Bild sehr ähnlich +25, gleiche Druckdatei +10,
  gleiche Platte +5, Gramm pro Stück ±15 % +5. Stufen: ≥85 automatisch, 60–84 vorläufig mit Hinweis,
  35–59 nur Vorschlag, <35 neues Modell. Kritisch (zwei Modelle fast gleich gut) fragt immer.
  Abgelehnte Paare (Name ↔ Modell) werden nie wieder vorgeschlagen.
* **Design** (Minuten am Modell) wird einmal beim ersten berechneten Druck berechnet oder auf die
  ersten N berechneten Drucke verteilt (``apply_design`` schreibt dafür ``jobs.design_min``).
* **Hinweise**: offene Erkennungsfragen (``jobs.model_hint``), „Zum Projekt?“ (app/projhints.py) und Zubehör, das bald nachgekauft werden
  muss (zählt nicht in der Glocke). Glocke im Kopf, Seite „Hinweise“, Punkte in der Liste, Banner auf der Druckseite.
"""

from __future__ import annotations

import json
import logging
import re
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import gallery
from .db import Store, code_label
from .i18n import N_, t, tn
from .ui import e, fmt_date, fmt_input, fmt_num, page_head

log = logging.getLogger("printlog.models")

AUTO, TENTATIVE, SUGGEST = 85, 60, 35
STAGES = {"auto": "g", "confirmed": "g", "new": "w", "tentative": "y", "suggest": "o", "critical": "r"}
REASONS = {
    "name": ("Name gleich", 60), "alias": ("Name bekannt", 60), "similar": ("Name ähnlich", 35),
    "img": ("Bild sehr ähnlich", 25), "file": ("gleiche Druckdatei", 10), "plate": ("gleiche Platte", 5),
    "gpp": ("Gewicht pro Stück passt", 5),
}


# ---- Erkennen -------------------------------------------------------------------

def clean_name(name: str | None) -> str:
    """Anzeigename aus dem Aufgabennamen: ohne Upload-Nummer, Endung und Platte."""
    s = (name or "").strip()
    s = re.sub(r"^\d{4,}-", "", s)
    s = re.sub(r"(\.gcode|\.3mf)+$", "", s, flags=re.I)
    s = re.sub(r"[\s_-]*plate[\s_-]*\d+$", "", s, flags=re.I)
    return s.replace("_", " ").strip() or (name or "").strip()


def normalize(name: str | None) -> str:
    """Vergleichsform: klein, ohne Upload-Nummer, Endung, Platte, Kopie-Zusätze und Satzzeichen."""
    s = clean_name(name).lower()
    s = re.sub(r"\((\d+|copy|kopie)\)$", "", s)
    s = re.sub(r"[^\w]+", " ", s)
    return " ".join(s.split())


def similar(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if SequenceMatcher(None, a, b).ratio() >= 0.8:
        return True
    short, long_ = sorted((a, b), key=len)
    if len(short) >= 6 and short in long_:
        return True
    ta, tb = set(a.split()), set(b.split())
    return len(ta | tb) >= 3 and len(ta & tb) / len(ta | tb) >= 0.6


def siblings(a: str, b: str) -> bool:
    """Gleicher Stamm, aber auf beiden Seiten ein eigener Zusatz („figur hat“ / „figur korpus“): eher zwei Teile
    desselben Projekts als dasselbe Modell. Ein Tippfehler im Zusatz („name“ / „namen“) zählt nicht."""
    if not a or not b or a == b:
        return False
    sa, sb = set(a.split()), set(b.split())
    ua = [x for x in a.split() if x not in sb]
    ub = [x for x in b.split() if x not in sa]
    # mindestens ein gemeinsames Wort, das keine bloße Zahl ist: „card 1“ und
    # „toy set 1 plate 2“ teilen nur die „1“ und sind keine Geschwister
    if not ua or not ub or not any(not x.isdigit() for x in sa & sb):
        return False
    return SequenceMatcher(None, " ".join(ua), " ".join(ub)).ratio() < 0.6


def name_match(n: str, m: dict[str, Any]) -> str | None:
    """Wie passt der Name ``n`` zu Modell ``m``: name | alias | similar | sibling | None."""
    if n == m["norm"]:
        return "name"
    if n in m["aliases"]:
        return "alias"
    names = [m["norm"], *m["aliases"]]
    if any(similar(n, x) and not siblings(n, x) for x in names):
        return "similar"
    if any(siblings(n, x) for x in names):
        return "sibling"
    return None


def dhash(path: Path) -> str | None:
    """64-Bit-Differenz-Hash eines Bilds als Hex (gleiche Cover → gleiche oder sehr ähnliche Hashes)."""
    try:
        from PIL import Image

        with Image.open(path) as im:
            g = im.convert("L").resize((9, 8), Image.LANCZOS)
            px = list(g.getdata())
    except Exception:  # noqa: BLE001
        return None
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (px[y * 9 + x] > px[y * 9 + x + 1])
    return f"{bits:016x}"


def hamming(a: str | None, b: str | None) -> int:
    if not a or not b:
        return 64
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _gpp(job: dict[str, Any]) -> float | None:
    g = job.get("weight_g") or job.get("filament_g")
    return g / (job.get("quantity") or 1) if g else None


def _index(store: Store, skip_job: int | None = None) -> list[dict[str, Any]]:
    """Alle Modelle mit Namen, Aliasen, Ablehnungen und den Merkmalen ihrer Drucke."""
    models = {r["id"]: {**dict(r), "aliases": set(), "rejects": set(), "hashes": [], "files": set(),
                        "plates": set(), "gpp": []}
              for r in store._conn.execute("SELECT * FROM models")}
    for r in store._conn.execute("SELECT * FROM model_aliases"):
        if r["model_id"] in models:
            models[r["model_id"]]["aliases"].add(r["alias"])
    for r in store._conn.execute("SELECT * FROM model_rejects"):
        if r["model_id"] in models:
            models[r["model_id"]]["rejects"].add(r["alias"])
    for r in store._conn.execute(
            "SELECT id, model_id, img_hash, gcode_file, gcode_plate, weight_g, filament_g, quantity FROM jobs "
            "WHERE kind IS NULL AND model_id IS NOT NULL AND model_state IN ('auto', 'confirmed', 'new', 'tentative')"):
        m = models.get(r["model_id"])
        if not m or r["id"] == skip_job:
            continue
        if r["img_hash"]:
            m["hashes"].append(r["img_hash"])
        if r["gcode_file"]:
            m["files"].add(r["gcode_file"])
        if r["gcode_plate"]:
            m["plates"].add(r["gcode_plate"])
        g = _gpp(dict(r))
        if g:
            m["gpp"].append(g)
    for m in models.values():
        m["norm"] = normalize(m["name"])
    return list(models.values())


def score(job: dict[str, Any], m: dict[str, Any]) -> tuple[int, list[str]]:
    """Punkte (0–100) und Gründe, warum der Druck zu Modell ``m`` gehört."""
    n = normalize(job.get("task_name"))
    if not n or n in m["rejects"]:
        return 0, []
    pts, why = 0, []
    nm = name_match(n, m)
    if nm in ("name", "alias"):
        pts, why = 60, [nm]
    elif nm == "similar":
        pts, why = 35, ["similar"]
    h = job.get("img_hash")
    if h and any(hamming(h, x) <= 6 for x in m["hashes"]):
        pts += 25
        why.append("img")
    if job.get("gcode_file") and job["gcode_file"] in m["files"]:
        pts += 10
        why.append("file")
    if job.get("gcode_plate") and job["gcode_plate"] in m["plates"]:
        pts += 5
        why.append("plate")
    g = _gpp(job)
    if g and m["gpp"]:
        avg = sum(m["gpp"]) / len(m["gpp"])
        if avg and abs(g - avg) / avg <= 0.15:
            pts += 5
            why.append("gpp")
    if not pts or (why and why[0] not in ("name", "alias", "similar") and pts < 35):
        return 0, []
    return min(pts, 100), why


def candidates(store: Store, job: dict[str, Any]) -> list[tuple[int, int, list[str]]]:
    """[(Modell-ID, Punkte, Gründe), …] absteigend, nur mit Punkten."""
    out = []
    for m in _index(store, skip_job=job["id"]):
        s, why = score(job, m)
        if s:
            out.append((m["id"], s, why))
    out.sort(key=lambda c: -c[1])
    return out[:4]


def recognize(store: Store, job_id: int, image_dir: Path, silent: bool = False, sure_only: bool = False) -> str | None:
    """Modell für einen fertigen Druck bestimmen. Gibt einen Hinweistext zurück, wenn nachgefragt wird.
    ``sure_only`` (laufender Druck): nur ein sicheres Modell übernehmen, sonst nichts speichern außer dem Bild-Hash,
    damit die Erkennung am Druckende mit Gewicht noch einmal läuft."""
    job = _job(store, job_id)
    if not job or job.get("kind") is not None:
        return None
    fields: dict[str, Any] = {}
    if not job.get("img_hash") and job.get("image"):
        h = dhash(image_dir / job["image"])
        if h:
            fields["img_hash"] = job["img_hash"] = h
    if not normalize(job.get("task_name")):
        if not sure_only:
            store.update(job_id, model_state="none", **fields)
        elif fields:
            store.update(job_id, **fields)
        return None
    cands = candidates(store, job)
    best = cands[0] if cands else None
    second = cands[1] if len(cands) > 1 else None
    state, model_id, hint = "new", None, None
    if best and best[1] >= TENTATIVE and second and second[1] >= TENTATIVE and best[1] - second[1] < 10:
        state = "critical"
    elif best and best[1] >= AUTO:
        state, model_id = "auto", best[0]
    elif best and best[1] >= TENTATIVE:
        state, model_id = "tentative", best[0]
    elif best and best[1] >= SUGGEST:
        state = "suggest"
    if sure_only and state != "auto":
        if fields:
            store.update(job_id, **fields)
        return None
    if not silent and state in ("tentative", "suggest", "critical") and not order_relevant(store, job, cands):
        silent = True  # Rückfrage nur, wenn davon ein offener Auftrag abhängt; sonst still entscheiden
    if silent and state in ("tentative", "critical"):
        state, model_id = "auto", best[0]
    elif silent and state == "suggest":
        state = "new"
    if state == "new":
        model_id = create_model(store, clean_name(job["task_name"]))
    fields.update(model_id=model_id, model_state=state, model_score=best[1] if best and state != "new" else None,
                  model_cands=json.dumps([[c[0], c[1], c[2]] for c in cands]) if cands else None,
                  model_hint=1 if state in ("tentative", "suggest", "critical") else None)
    store.update(job_id, **fields)
    if model_id:
        unhide(store, model_id)
        _adopt_design(store, model_id, job)
        apply_design(store, model_id)
        if state == "auto" and not silent and job.get("quantity") is None:
            _prefill_qty(store, job_id, model_id)
        if state == "auto":
            inherit_links(store, job_id, model_id)
    if fields["model_hint"]:
        m = model(store, best[0]) if best else None
        hint = t("„{job}“ – Modell „{m}“? ({p} %)", job=job.get("task_name") or "?", m=(m or {}).get("name") or "?",
                 p=best[1] if best else 0)
    return hint


def _prefill_qty(store: Store, job_id: int, model_id: int) -> None:
    """Stück pro Platte wie beim letzten guten Druck des Modells vorbelegen (nur wenn mehr als 1)."""
    from . import orders

    j = store._conn.execute("SELECT gcode_plate FROM jobs WHERE id = ?", (job_id,)).fetchone()
    pp = orders.per_plate(store, model_id, j["gcode_plate"] if j else None)
    if pp and pp > 1:
        store.update(job_id, quantity=int(pp))


def inherit_links(store: Store, job_id: int, model_id: int) -> None:
    """Projektlink/-titel und Ordner vom letzten Druck des Modells übernehmen, wenn der Druck selbst keine hat."""
    j = store._conn.execute("SELECT project_url, project_title, local_path FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not j:
        return
    fields: dict[str, Any] = {}
    if not j["project_url"] and not j["project_title"]:
        r = store._conn.execute(
            "SELECT project_url, project_title FROM jobs WHERE model_id = ? AND id <> ? AND kind IS NULL "
            "AND (COALESCE(project_url, '') <> '' OR COALESCE(project_title, '') <> '') "
            "ORDER BY start_ts DESC, id DESC LIMIT 1", (model_id, job_id)).fetchone()
        if r:
            fields.update(project_url=r["project_url"], project_title=r["project_title"])
    if not j["local_path"]:
        r = store._conn.execute(
            "SELECT local_path FROM jobs WHERE model_id = ? AND id <> ? AND kind IS NULL AND COALESCE(local_path, '') <> '' "
            "ORDER BY start_ts DESC, id DESC LIMIT 1", (model_id, job_id)).fetchone()
        if r:
            fields["local_path"] = r["local_path"]
    if fields:
        store.update(job_id, links_inherited=json.dumps(sorted(fields)), **fields)


def drop_inherited(store: Store, job_id: int) -> None:
    """Geerbte Links wieder entfernen (nach dem Trennen); von Hand geänderte bleiben."""
    r = store._conn.execute("SELECT links_inherited FROM jobs WHERE id = ?", (job_id,)).fetchone()
    keys = [k for k in json.loads((r["links_inherited"] if r else None) or "[]")
            if k in ("project_url", "project_title", "local_path")]
    store.update(job_id, links_inherited=None, **{k: None for k in keys})


def split_off(store: Store, job_id: int) -> int | None:
    """„Nicht dieses Modell“: Druck vom Modell trennen, Name ↔ Modell nie wieder vorschlagen, geerbte Links weg,
    eigenes Modell (für weitere Drucke mit diesem Namen)."""
    job = _job(store, job_id)
    if not job or not job.get("model_id"):
        return None
    old = job["model_id"]
    if old_only(store, old, job_id):
        return old
    _reject(store, old, job)
    drop_inherited(store, job_id)
    mid = create_model(store, clean_name(job.get("task_name")))
    store.update(job_id, model_id=mid, model_state="confirmed", model_hint=None, model_score=None)
    for m in (old, mid):
        apply_design(store, m)
    return mid


def recognize_pending(store: Store, image_dir: Path) -> list[str]:
    """Alle fertigen Drucke ohne Modell, laufende nur bei sicherem Treffer. Beim ersten Lauf (vorhandene Historie)
    still, ohne Hinweise."""
    silent = store.settings().get("models_ready") != "1"
    if not silent:
        recheck_hints(store)
    rows = store._conn.execute(
        "SELECT id FROM jobs WHERE kind IS NULL AND state = 'done' AND model_state IS NULL "
        "ORDER BY start_ts, id").fetchall()
    hints = []
    for r in rows:
        try:
            h = recognize(store, r["id"], image_dir, silent=silent)
        except Exception:  # noqa: BLE001
            log.exception("Modell-Erkennung für Job %s fehlgeschlagen", r["id"])
            store.update(r["id"], model_state="none")
            continue
        if h:
            hints.append(h)
    if not silent:
        for r in store._conn.execute(
                "SELECT id FROM jobs WHERE kind IS NULL AND state IN ('running', 'closing') AND model_state IS NULL "
                "ORDER BY start_ts, id").fetchall():
            try:
                recognize(store, r["id"], image_dir, sure_only=True)
            except Exception:  # noqa: BLE001
                log.exception("Modell-Erkennung für laufenden Job %s fehlgeschlagen", r["id"])
    if silent:
        store.set_setting("models_ready", "1")
        if rows:
            log.info("Modelle für %s vorhandene Drucke angelegt", len(rows))
    return hints


def open_item_models(store: Store) -> set[int]:
    """Modelle in Positionen offener Aufträge (nicht abgerechnet, nicht erledigt)."""
    return {r[0] for r in store._conn.execute(
        "SELECT i.model_id FROM order_items i JOIN orders o ON o.id = i.order_id "
        "WHERE i.model_id IS NOT NULL AND o.billed_job IS NULL AND COALESCE(o.closed, 0) = 0")}


def order_relevant(store: Store, job: dict[str, Any], cands: list[tuple[int, int, list[str]]] | list[list[Any]]) -> bool:
    """Hängt an der Modellfrage ein offener Auftrag? Dann fragt die Glocke, sonst entscheidet printlog still
    (Modelle sind nur noch der interne Fingerabdruck; sichtbar ist die Sammlung)."""
    if not bell_on(store, "model"):
        return False  # Glocke fragt nicht nach Modellen: sichere Treffer still übernehmen, sonst eigenes Modell
    if store.settings().get("model_ask") == "always" or job.get("order_item_id"):
        return True
    mids = open_item_models(store)
    if not mids:
        return False
    return any(c[0] in mids for c in cands if c and c[1] >= SUGGEST) or bool(job.get("model_id") and job["model_id"] in mids)


def recheck_hints(store: Store) -> None:
    """Offene Vorschläge mit den aktuellen Regeln neu bewerten. Passt kein Modell mehr (z. B. nur noch „gleicher
    Anfang, anderer Zusatz“), bekommt der Druck still sein eigenes Modell; der Hinweis verschwindet. Hängt kein offener
    Auftrag an der Frage, entscheidet printlog still: vorläufig/kritisch → bestes Modell, Vorschlag → eigenes Modell."""
    for r in store._conn.execute("SELECT id FROM jobs WHERE kind IS NULL AND model_hint = 1").fetchall():
        job = _job(store, r["id"])
        if not job:
            continue
        cands = [c for c in candidates(store, job) if c[1] >= SUGGEST]
        if order_relevant(store, job, cands):
            continue
        st = job.get("model_state")
        if st == "tentative" and job.get("model_id"):
            store.update(job["id"], model_state="auto", model_hint=None)
        elif st == "critical" and cands:
            store.update(job["id"], model_id=cands[0][0], model_state="auto", model_hint=None)
            unhide(store, cands[0][0])
            apply_design(store, cands[0][0])
        else:
            make_new(store, job["id"], reject=False)
    rows = store._conn.execute(
        "SELECT id FROM jobs WHERE kind IS NULL AND model_hint = 1 AND model_state IN ('suggest', 'critical')").fetchall()
    for r in rows:
        job = _job(store, r["id"])
        if not job:
            continue
        cands = [c for c in candidates(store, job) if c[1] >= SUGGEST]
        if not cands:
            make_new(store, job["id"], reject=False)
        else:
            store.update(job["id"], model_cands=json.dumps([[c[0], c[1], c[2]] for c in cands]))


# ---- Ändern ---------------------------------------------------------------------

def _job(store: Store, job_id: int) -> dict[str, Any] | None:
    r = store._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(r) if r else None


def model(store: Store, model_id: int | None) -> dict[str, Any] | None:
    if not model_id:
        return None
    r = store._conn.execute("SELECT * FROM models WHERE id = ?", (model_id,)).fetchone()
    return dict(r) if r else None


def unhide(store: Store, model_id: int) -> None:
    """Ein neuer Druck holt ein ausgeblendetes Modell in die Liste zurück."""
    with store._lock, store._conn:
        store._conn.execute("UPDATE models SET hidden = NULL WHERE id = ? AND hidden = 1", (model_id,))


def create_model(store: Store, name: str, design_min: float | None = None) -> int:
    with store._lock, store._conn:
        cur = store._conn.execute("INSERT INTO models (name, design_min, created_at) VALUES (?, ?, ?)",
                                  ((name or "?")[:120], design_min, time.time()))
        return int(cur.lastrowid)


def _learn(store: Store, model_id: int, job: dict[str, Any]) -> None:
    n = normalize(job.get("task_name"))
    m = model(store, model_id)
    if n and m and n != normalize(m["name"]):
        with store._lock, store._conn:
            store._conn.execute("INSERT OR IGNORE INTO model_aliases (model_id, alias) VALUES (?, ?)", (model_id, n))
            store._conn.execute("DELETE FROM model_rejects WHERE model_id = ? AND alias = ?", (model_id, n))


def _reject(store: Store, model_id: int, job: dict[str, Any]) -> None:
    n = normalize(job.get("task_name"))
    if n:
        with store._lock, store._conn:
            store._conn.execute("INSERT OR IGNORE INTO model_rejects (model_id, alias) VALUES (?, ?)", (model_id, n))
            store._conn.execute("DELETE FROM model_aliases WHERE model_id = ? AND alias = ?", (model_id, n))


def _adopt_design(store: Store, model_id: int, job: dict[str, Any]) -> None:
    """Designzeit, die direkt am Druck stand (vor den Modellen), wandert ans Modell."""
    m = model(store, model_id)
    if m and not m.get("design_min") and job.get("design_min"):
        with store._lock, store._conn:
            store._conn.execute("UPDATE models SET design_min = ? WHERE id = ?", (job["design_min"], model_id))


def assign(store: Store, job_id: int, model_id: int) -> None:
    """Bestätigen bzw. von Hand zuordnen: Name wird als Alias gelernt."""
    job = _job(store, job_id)
    if not job or not model(store, model_id):
        return
    old = job.get("model_id")
    store.update(job_id, model_id=model_id, model_state="confirmed", model_hint=None)
    unhide(store, model_id)
    _learn(store, model_id, job)
    _adopt_design(store, model_id, job)
    inherit_links(store, job_id, model_id)
    _drop_if_empty(store, old, keep=model_id)
    for mid in {old, model_id} - {None}:
        apply_design(store, mid)


def make_new(store: Store, job_id: int, reject: bool = True) -> int | None:
    """„Passt so, eigenes Modell“: vorgeschlagene/vorläufige Modelle für diesen Namen ablehnen (nie wieder
    vorschlagen), eigenes Modell anlegen."""
    job = _job(store, job_id)
    if not job:
        return None
    old = job.get("model_id")
    for c in json.loads(job.get("model_cands") or "[]") if reject else []:
        _reject(store, c[0], job)
    state = "confirmed" if reject else "new"
    if old and old_only(store, old, job_id):
        store.update(job_id, model_state=state, model_hint=None)
        return old
    mid = create_model(store, clean_name(job.get("task_name")))
    store.update(job_id, model_id=mid, model_state=state, model_hint=None)
    _drop_if_empty(store, old, keep=mid)
    for m in {old, mid} - {None}:
        apply_design(store, m)
    return mid


def old_only(store: Store, model_id: int, job_id: int) -> bool:
    """Ist der Druck der einzige seines Modells (dann reicht Bestätigen)?"""
    r = store._conn.execute("SELECT COUNT(*) FROM jobs WHERE model_id = ? AND id <> ?", (model_id, job_id)).fetchone()
    return not r[0]


def dismiss(store: Store, job_id: int) -> None:
    """Vorläufige Zuordnung so lassen (bzw. beim Vorschlag: eigenes Modell behalten)."""
    job = _job(store, job_id)
    if not job:
        return
    if job.get("model_id"):
        store.update(job_id, model_state="confirmed", model_hint=None)
        _learn(store, job["model_id"], job)
    else:
        make_new(store, job_id)


def _drop_if_empty(store: Store, model_id: int | None, keep: int | None = None) -> None:
    """Modell ohne Drucke und ohne Designzeit entfernen."""
    if not model_id or model_id == keep:
        return
    m = model(store, model_id)
    used = store._conn.execute("SELECT 1 FROM jobs WHERE model_id = ? LIMIT 1", (model_id,)).fetchone()
    used = used or store._conn.execute("SELECT 1 FROM order_items WHERE model_id = ? LIMIT 1", (model_id,)).fetchone()
    used = used or store._conn.execute("SELECT 1 FROM plate_info WHERE part_model_id = ? LIMIT 1", (model_id,)).fetchone()
    if m and not used and not m.get("design_min") and not m.get("fav") and not m.get("collected"):
        delete_model(store, model_id)


def delete_model(store: Store, model_id: int) -> None:
    with store._lock, store._conn:
        store._conn.execute("UPDATE order_items SET name = COALESCE(name, (SELECT name FROM models WHERE id = ?)) WHERE model_id = ?",
                            (model_id, model_id))
        store._conn.execute("DELETE FROM models WHERE id = ?", (model_id,))
        store._conn.execute("DELETE FROM model_aliases WHERE model_id = ?", (model_id,))
        store._conn.execute("DELETE FROM model_rejects WHERE model_id = ?", (model_id,))
        store._conn.execute("UPDATE jobs SET model_id = NULL, model_state = NULL WHERE model_id = ?", (model_id,))
        store._conn.execute("UPDATE order_items SET model_id = NULL WHERE model_id = ?", (model_id,))  # bleibt als Freitext
        store._conn.execute("DELETE FROM plate_info WHERE model_id = ?", (model_id,))
        store._conn.execute("DELETE FROM plate_layout WHERE model_id = ?", (model_id,))
        store._conn.execute("UPDATE plate_info SET part_model_id = NULL WHERE part_model_id = ?", (model_id,))


def merge(store: Store, src: int, dst: int) -> None:
    """Modell ``src`` in ``dst`` aufgehen lassen (Drucke, Aliase; Designzeit, falls dst keine hat)."""
    a, b = model(store, src), model(store, dst)
    if not a or not b or src == dst:
        return
    with store._lock, store._conn:
        store._conn.execute("UPDATE jobs SET model_id = ?, model_hint = NULL, "
                            "model_state = CASE WHEN model_state IN ('tentative', 'suggest', 'critical') THEN 'confirmed' ELSE model_state END "
                            "WHERE model_id = ?", (dst, src))
        store._conn.execute("INSERT OR IGNORE INTO model_aliases (model_id, alias) SELECT ?, alias FROM model_aliases WHERE model_id = ?",
                            (dst, src))
        store._conn.execute("INSERT OR IGNORE INTO model_aliases (model_id, alias) VALUES (?, ?)", (dst, normalize(a["name"])))
        store._conn.execute("UPDATE order_items SET model_id = ? WHERE model_id = ?", (dst, src))
        store._conn.execute("UPDATE plate_info SET model_id = ? WHERE model_id = ? AND plate NOT IN "
                            "(SELECT plate FROM plate_info WHERE model_id = ?)", (dst, src, dst))
        store._conn.execute("UPDATE plate_info SET part_model_id = ? WHERE part_model_id = ?", (dst, src))
        store._conn.execute("INSERT OR IGNORE INTO plate_layout (model_id, file, plate, parts) "
                            "SELECT ?, file, plate, parts FROM plate_layout WHERE model_id = ?", (dst, src))
        if a.get("fav") and not b.get("fav"):
            store._conn.execute("UPDATE models SET fav = 1 WHERE id = ?", (dst,))
        if a.get("collected") and not b.get("collected"):
            store._conn.execute("UPDATE models SET collected = 1 WHERE id = ?", (dst,))
        if a.get("card_id") and not b.get("card_id"):
            store._conn.execute("UPDATE models SET card_id = ? WHERE id = ?", (a["card_id"], dst))
        if not b.get("design_min") and a.get("design_min"):
            store._conn.execute("UPDATE models SET design_min = ?, design_mode = ?, spread_n = ? WHERE id = ?",
                                (a["design_min"], a.get("design_mode"), a.get("spread_n"), dst))
    delete_model(store, src)
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM model_aliases WHERE model_id = ? AND alias = ?", (dst, normalize(b["name"])))
    apply_design(store, dst)


def save_model(store: Store, model_id: int, **f: Any) -> None:
    allowed = {k: v for k, v in f.items() if k in ("name", "design_min", "design_mode", "spread_n", "note", "fav", "hidden",
                                                    "collected")}
    if not allowed:
        return
    if allowed.get("fav"):
        allowed["collected"] = 1  # ★ Favorit gehört immer in die Sammlung
    sets = ", ".join(f"{k} = ?" for k in allowed)
    old = model(store, model_id) if "name" in allowed else None
    with store._lock, store._conn:
        store._conn.execute(f"UPDATE models SET {sets} WHERE id = ?", [*allowed.values(), model_id])
        # Umbenennen: alten Namen als Alias behalten, damit neue Drucke mit dem alten Datei-/Projektnamen
        # weiter erkannt werden. Der neue Name braucht keinen Alias mehr.
        if old:
            on, nn = normalize(old["name"]), normalize(allowed["name"])
            if on and on != nn:
                store._conn.execute("INSERT OR IGNORE INTO model_aliases (model_id, alias) VALUES (?, ?)", (model_id, on))
                store._conn.execute("DELETE FROM model_rejects WHERE model_id = ? AND alias = ?", (model_id, on))
            if nn:
                store._conn.execute("DELETE FROM model_aliases WHERE model_id = ? AND alias = ?", (model_id, nn))
    apply_design(store, model_id)


def remove_alias(store: Store, model_id: int, alias: str) -> None:
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM model_aliases WHERE model_id = ? AND alias = ?", (model_id, alias))


# ---- Designkosten ---------------------------------------------------------------

def _billed(store: Store, job: dict[str, Any]) -> bool:
    """Wird dieser Druck einem Kunden berechnet (direkt, über ein Projekt oder über Anteile)?"""
    if job.get("is_scrap") and job.get("defect_charge") not in ("pct", "amount", "full"):
        return False
    q = ("SELECT 1 FROM customers WHERE id = ? AND COALESCE(no_billing, 0) = 0")
    if job.get("project_id"):
        p = store._conn.execute("SELECT customer_id, gift FROM jobs WHERE id = ?", (job["project_id"],)).fetchone()
        return bool(p and p["customer_id"] and not p["gift"] and store._conn.execute(q, (p["customer_id"],)).fetchone())
    if job.get("split"):
        for sh in store._conn.execute("SELECT customer_id, gift FROM jobs WHERE kind = 'share' AND share_of = ?", (job["id"],)):
            if sh["customer_id"] and not sh["gift"] and store._conn.execute(q, (sh["customer_id"],)).fetchone():
                return True
        return False
    return bool(job.get("customer_id") and not job.get("gift") and store._conn.execute(q, (job["customer_id"],)).fetchone())


def design_plan(store: Store, model_id: int) -> dict[int, float | None]:
    """Designminuten pro Druck des Modells: einmal beim ersten berechneten Druck oder verteilt."""
    m = model(store, model_id)
    jobs = [dict(r) for r in store._conn.execute(
        f"SELECT *, {Store.SCRAP_SQL} AS is_scrap FROM jobs WHERE kind IS NULL AND model_id = ? ORDER BY start_ts, id", (model_id,))]
    plan: dict[int, float | None] = {j["id"]: None for j in jobs}
    dm = (m or {}).get("design_min") or 0
    if not dm:
        return plan
    n = max(1, int((m or {}).get("spread_n") or 3)) if (m or {}).get("design_mode") == "spread" else 1
    billed = [j for j in jobs if _billed(store, j)][:n]
    for j in billed:
        plan[j["id"]] = round(dm / n, 2)
    return plan


def apply_design(store: Store, model_id: int) -> None:
    from . import extras  # Kreisimport vermeiden

    plan = design_plan(store, model_id)
    for jid, dm in plan.items():
        row = store._conn.execute("SELECT design_min, project_id, split FROM jobs WHERE id = ?", (jid,)).fetchone()
        if row and (row["design_min"] or None) != dm:
            store.update(jid, design_min=dm)
            extras.refresh(store, jid)
            if row["project_id"]:
                store.refresh_project(row["project_id"])
            if row["split"]:
                store.refresh_shares(jid)


def apply_all(store: Store) -> None:
    """Nach Änderungen an Kunden, Geschenken, Projekten …: Designkosten aller betroffenen Modelle neu verteilen."""
    ids = [r[0] for r in store._conn.execute(
        "SELECT id FROM models WHERE COALESCE(design_min, 0) > 0 UNION "
        "SELECT DISTINCT model_id FROM jobs WHERE model_id IS NOT NULL AND COALESCE(design_min, 0) > 0")]
    for mid in ids:
        apply_design(store, mid)


def design_note(store: Store, job: dict[str, Any]) -> str:
    """Erklärung im Kasten „Arbeit & Zubehör“: wo die Designzeit des Modells berechnet wird."""
    m = model(store, job.get("model_id"))
    if not m or not m.get("design_min"):
        return t("einmal pro Modell · eigener Stundensatz")
    plan = design_plan(store, m["id"])
    here = plan.get(job["id"])
    others = [j for j, v in plan.items() if v and j != job["id"]]
    spread = m.get("design_mode") == "spread"
    if here:
        return (t("verteilt: {v} min bei diesem Druck", v=fmt_input(here)) if spread
                else t("wird bei diesem Druck berechnet (erster berechneter)"))
    if others:
        r = store._conn.execute("SELECT code FROM jobs WHERE id = ?", (others[0],)).fetchone()
        return t("schon bei {c} berechnet", c=code_label(r["code"]) if r else "?")
    return t("noch bei keinem berechneten Druck")


# ---- Hinweise -------------------------------------------------------------------

def open_hints(store: Store) -> list[dict[str, Any]]:
    return [dict(r) for r in store._conn.execute(
        "SELECT * FROM jobs WHERE kind IS NULL AND model_hint = 1 ORDER BY "
        "CASE model_state WHEN 'critical' THEN 0 WHEN 'suggest' THEN 1 ELSE 2 END, start_ts DESC")]


_HINT_CACHE: dict[int, tuple[int, float, int]] = {}
_HINT_TTL_S = 300.0


# Glocke: eine Frageart pro Zeile (Schlüssel, Standard an?, Text bei „aus“). Einstellung ``bell_<Schlüssel>`` = 1/0;
# ausgeschaltete Fragen werden nur ausgeblendet, nicht gelöscht. Einkaufspreis-Fragen (app/buy.py) gibt es nicht mehr.
BELL_KINDS: list[tuple[str, bool]] = [
    ("book", True), ("order", True), ("backup", True),
    ("fresh", False), ("reprint", False), ("parts", False), ("cause", False), ("model", False), ("proj", False),
]


def bell_on(store: Store, kind: str) -> bool:
    v = store.settings().get(f"bell_{kind}")
    if v in ("0", "1"):
        return v == "1"
    return dict(BELL_KINDS)[kind]


def hint_count(store: Store) -> int:
    """Glockenzahl, zwischengespeichert: neu gezählt wird nur, wenn sich in der Datenbank etwas geändert hat
    (``total_changes`` zählt jede geschriebene Zeile dieser Verbindung) oder nach 5 Minuten zur Sicherheit.
    Ein Seitenwechsel ohne Änderung kostet so keine Abfragen."""
    import time

    key, now = int(store._conn.total_changes), time.time()
    hit = _HINT_CACHE.get(id(store))
    if hit and hit[0] == key and now - hit[1] < _HINT_TTL_S:
        return hit[2]
    n = _hint_count(store)
    # Die Zählung selbst kann schreiben (Startpunkt) – danach den Stand erneut lesen.
    _HINT_CACHE[id(store)] = (int(store._conn.total_changes), now, n)
    return n


def _hint_count(store: Store) -> int:
    """Zahl an der Glocke = alles auf „Zu erledigen“: neue Drucke (je eine Karte) + weitere Fragen.

    Fragen zu einem Druck, der noch in „Neu gedruckt“ wartet, stehen in seiner Karte und zählen nicht doppelt.
    Zubehör zum Nachkaufen zählt nicht mit: es bleibt, bis gekauft ist, und würde die Glocke dauerhaft belegen."""
    from . import defhints, fresh, orders

    fn = fresh.count(store)  # setzt beim ersten Mal den Startpunkt, den QUEUED_SQL liest
    on = lambda k: bell_on(store, k)  # noqa: E731
    n = fn if on("fresh") else 0
    q = fresh.QUEUED_SQL
    if on("model"):
        n += int(store._conn.execute(f"SELECT COUNT(*) FROM jobs WHERE kind IS NULL AND model_hint = 1 AND NOT {q}").fetchone()[0])
    if on("parts"):
        n += int(store._conn.execute(
            "SELECT COUNT(*) FROM jobs JOIN order_items i ON i.id = jobs.order_item_id "
            f"WHERE jobs.kind IS NULL AND jobs.parts_ask = 1 AND jobs.parts IS NULL AND NOT {q}").fetchone()[0])
    if on("proj"):
        from .projhints import OPEN_SQL as PH_SQL

        n += int(store._conn.execute(f"SELECT COUNT(*) FROM jobs WHERE {PH_SQL} AND NOT {q}").fetchone()[0])
    from . import fmbook, gdrive

    n += defhints.count(store, reprint=on("reprint"), cause=on("cause"))
    return (n + (orders.question_count(store) if on("order") else 0) + (fmbook.count(store) if on("book") else 0)
            + (gdrive.count(store) if on("backup") else 0))


def names(store: Store) -> dict[int, str]:
    return {r["id"]: r["name"] for r in store._conn.execute("SELECT id, name FROM models")}


def dot(job: dict[str, Any]) -> str:
    """Farbiger Punkt in der Liste für offene Erkennungsfragen."""
    if not job.get("model_hint"):
        return ""
    c = STAGES.get(job.get("model_state") or "", "y")
    return f'<a class="mdot {c}" href="job?id={job["id"]}#mh" title="{e(t("Modell prüfen"))}"></a>'


def chip(store: Store, job: dict[str, Any]) -> str:
    """Schild „🧩 Modell“ im Kopf der Druckseite."""
    m = model(store, job.get("model_id"))
    if not m:
        return ""
    c = STAGES.get(job.get("model_state") or "", "g")
    sc = f' <i>{job["model_score"]} %</i>' if job.get("model_score") and job.get("model_state") in ("auto", "tentative") else ""
    link = (f'<a class="bdg mchip {c}" href="models#m{m["id"]}" title="{e(t("Modell"))}">'
            f'🧩 {e(m["name"])}{sc}</a>')
    if job.get("kind") is not None or old_only(store, m["id"], job["id"]):
        return link
    # Menü wie beim Kunden: Modell öffnen | ✕ Nicht dieses Modell (mit zweitem Schritt zur Bestätigung)
    return (f'<details class="mmenu"><summary class="bdg mchip {c}" title="{e(t("Modell"))}">🧩 {e(m["name"])}{sc}</summary>'
            f'<div class="mmenuf"><a class="btn sm" href="models#m{m["id"]}">🧩 {e(t("Modell öffnen"))}</a>'
            f'<details class="mcut"><summary class="btn sm">✕ {e(t("Nicht dieses Modell …"))}</summary>'
            f'<form method="post" action="api/jobs/{job["id"]}/model" class="mcutf">'
            f'<input type="hidden" name="do" value="split"><input type="hidden" name="back" value="job?id={job["id"]}">'
            f'<small>{e(t("Wirklich trennen? Der Druck bekommt ein eigenes Modell, geerbte Links werden entfernt, und dieser Name wird „{m}“ nie wieder zugeordnet.", m=m["name"]))}</small>'
            f'<button class="btn sm bad">✕ {e(t("Ja, trennen"))}</button></form></details></div></details>')


def _why(codes: list[str]) -> str:
    return " · ".join(f"{t(REASONS[c][0])} +{REASONS[c][1]}" for c in codes if c in REASONS)


def _mstats(store: Store, model_id: int) -> dict[str, Any]:
    """Kurzinfo zu einem Modell für den Bildvergleich: Anzahl, zuletzt, Bild, Ø Gramm pro Stück, Bild-Hashes."""
    rows = [dict(r) for r in store._conn.execute(
        "SELECT start_ts, image, img_hash, weight_g, filament_g, quantity FROM jobs WHERE kind IS NULL AND model_id = ? "
        "AND model_state IN ('auto', 'confirmed', 'new', 'tentative') ORDER BY start_ts DESC", (model_id,))]
    gpp = [g for g in (_gpp(r) for r in rows) if g]
    return {"n": len(rows), "last": rows[0]["start_ts"] if rows else None,
            "image": next((r["image"] for r in rows if r.get("image")), None),
            "gpp": sum(gpp) / len(gpp) if gpp else None, "hashes": [r["img_hash"] for r in rows if r.get("img_hash")]}


def _mark(name: str, other: str | None) -> str:
    """Name als HTML; Wörter, die im anderen Namen fehlen, sind markiert (der Teil, in dem sie sich unterscheiden).
    Ohne Vergleichsnamen bleibt alles unmarkiert."""
    if not other:
        return e(name)
    ot = set(normalize(other).split())
    out = ""
    for part in re.split(r"([\s_]+)", name or ""):
        nw = normalize(part)
        out += f"<mark>{e(part)}</mark>" if nw and not part.isspace() and nw not in ot else e(part)
    return out.replace("</mark> <mark>", " ").replace("</mark>_<mark>", "_")


def _chips(store: Store, job: dict[str, Any], mid: int, why: list[str], st: dict[str, Any]) -> str:
    """Ampel statt Punkte: grün passt, gelb unsicher, rot passt nicht (Name, Bild, Gewicht)."""
    out = []
    m = {"norm": normalize((model(store, mid) or {}).get("name")), "aliases": set()}
    m["aliases"] = {r[0] for r in store._conn.execute("SELECT alias FROM model_aliases WHERE model_id = ?", (mid,))}
    nm = name_match(normalize(job.get("task_name")), m)
    if nm == "name":
        out.append(("y", t("Name gleich")))
    elif nm == "alias":
        out.append(("y", t("Name schon einmal bestätigt")))
    elif nm == "similar":
        out.append(("m", t("Name ähnlich")))
    elif nm == "sibling":
        out.append(("m", t("Name: gleicher Anfang, anderer Zusatz")))
    else:
        out.append(("n", t("Name verschieden")))
    if "img" in why:
        out.append(("y", t("Bild sehr ähnlich")))
    elif job.get("img_hash") and st["hashes"]:
        out.append(("n", t("Bild verschieden")))
    g = _gpp(job)
    if "gpp" in why:
        out.append(("y", t("Gewicht pro Stück passt")))
    elif g and st["gpp"]:
        out.append(("n", t("Gewicht: {a} statt {b} pro Stück", a=fmt_num(g, 0, "g"), b=fmt_num(st["gpp"], 0, "g"))))
    if "file" in why:
        out.append(("y", t("gleiche Druckdatei")))
    if "plate" in why:
        out.append(("y", t("gleiche Platte")))
    return "".join(f'<span class="ach {c}">{e(x)}</span>' for c, x in out)


def hint_card(store: Store, job: dict[str, Any], back: str, all_models: dict[int, str] | None = None,
              with_job: bool = False) -> str:
    """Frage zur Modell-Zuordnung (Banner auf der Druckseite und Seite „Hinweise“): Druck und Vorschlag als Bilder
    nebeneinander, Ampel-Chips statt Punkten, ✕ „Passt so, eigenes Modell“."""
    if not job.get("model_hint"):
        return ""
    all_models = all_models if all_models is not None else names(store)
    st = job.get("model_state") or "tentative"
    cands = [c for c in json.loads(job.get("model_cands") or "[]") if c[0] in all_models]
    act = f"api/jobs/{job['id']}/model"
    hid = f'<input type="hidden" name="back" value="{e(back)}">'
    head = {
        "tentative": t("Vorläufig zugeordnet – gleiches Design?"),
        "suggest": t("Gleiches Design oder etwas anderes?"),
        "critical": t("Zwei Modelle passen fast gleich gut – welches ist es?"),
    }.get(st, "")
    x = (f'<form method="post" action="{act}" class="mhx">{hid}<input type="hidden" name="do" value="new">'
         f'<button class="btn sm" title="{e(t("Eigenes Modell behalten, dieses Paar nie wieder vorschlagen"))}">✕ '
         f'{e(t("Passt so, eigenes Modell"))}</button></form>')
    title, sub = hint_names(store, job)
    best = cands[0] if cands else None
    mname = all_models[best[0]] if best else ""
    jmeta = [code_label(job.get("code")), fmt_date(job.get("start_ts"))]
    if job.get("gcode_plate"):
        jmeta.append(t("Platte {n}", n=job["gcode_plate"]))
    g = _gpp(job)
    if g:
        jmeta.append(t("{g} pro Stück", g=fmt_num(g, 0, "g")))
    file = job.get("task_name") or title
    jname = (f'<b>{e(title)}</b><small class="mhf" title="{e(t("Dateiname im Slicer"))}">📄 {_mark(file, mname)}</small>' if sub
             else f'<b>{_mark(file, mname)}</b>')
    jside = (f'<a class="mside" href="job?id={job["id"]}">{_img(job)}<span><small class="lb">{e(t("Dieser Druck"))}</small>'
             f'{jname}<small>{e(" · ".join(x_ for x_ in jmeta if x_))}</small></span></a>')
    cmp = f'<div class="mcmp one">{jside}</div>'
    chips = ""
    if best:
        stt = _mstats(store, best[0])
        meta = [tn(stt["n"], "{n} Druck", "{n} Drucke")]
        if stt["last"]:
            meta.append(t("zuletzt {d}", d=fmt_date(stt["last"])))
        if stt["gpp"]:
            meta.append(t("Ø {g} pro Stück", g=fmt_num(stt["gpp"], 0, "g")))
        mimg = (f'<img src="images/{e(stt["image"])}" alt="" loading="lazy">' if stt["image"] else '<span class="ph"></span>')
        cmp = (f'<div class="mcmp">{jside}<span class="mvs" aria-hidden="true">⇄</span>'
               f'<a class="mside" href="models#m{best[0]}">{mimg}<span><small class="lb">{e(t("Vorschlag: Modell"))}</small>'
               f'<b>{_mark(mname, file)}</b><small>{e(" · ".join(meta))}</small></span></a></div>')
        chips = f'<div class="achs">{_chips(store, job, best[0], best[2], stt)}</div>'
    opts = ""
    for i, c in enumerate(cands[:3] if st == "critical" else cands[:1]):
        lab = t("Ja, gleiches Modell") if st != "critical" else f"„{all_models[c[0]]}“"
        opts += (f'<form method="post" action="{act}">{hid}<input type="hidden" name="model" value="{c[0]}">'
                 f'<button class="btn {"primary" if i == 0 and st != "critical" else ""}">✓ {e(lab)}</button></form>')
    other = "".join(f'<option value="{e(n)}">' for mid, n in sorted(all_models.items(), key=lambda x: x[1].casefold())
                    if mid != job.get("model_id"))
    # Suchfeld mit eigener Auswahlliste (wie überall), Auswahl schickt sofort ab
    pick = (f'<form method="post" action="{act}" class="mpick">{hid}<input name="model_name" list="mol{job["id"]}" required '
            f'placeholder="{e(t("Anderes Modell …"))}" aria-label="{e(t("Anderes Modell …"))}" '
            f'onchange="if(this.value.trim())this.form.requestSubmit()"><datalist id="mol{job["id"]}">{other}</datalist></form>') if other else ""
    return (f'<div class="mhint {STAGES.get(st, "y")}" id="mh"><div class="mhq"><div class="mhh"><b>🧩 {e(head)}</b>{x}</div>'
            f'{cmp}{chips}<div class="mhopts">{opts}{pick}</div></div></div>')


def hint_names(store: Store, job: dict[str, Any]) -> tuple[str, str]:
    """(Überschrift, Dateiname) für eine Hinweis-Karte: Projektname bzw. MakerWorld-Titel vor dem Slicer-Namen."""
    file = (job.get("task_name") or "").strip()
    title = ""
    if job.get("project_id"):
        r = store._conn.execute("SELECT task_name FROM jobs WHERE id = ? AND kind = 'project'", (job["project_id"],)).fetchone()
        title = (r["task_name"] or "").strip() if r else ""
    title = title or (job.get("project_title") or "").strip()
    if not title or title.casefold() == file.casefold():
        return file or "–", ""
    return title, file


def _img(job: dict[str, Any]) -> str:
    return (f'<img src="images/{e(job["image"])}" alt="" loading="lazy">' if job.get("image")
            else '<span class="ph"></span>')


def page_hints(store: Store, n: int = 0) -> str:
    """Seite „Zu erledigen“ hinter Glocke und Leiste: oben die Karte „Neu gedruckt“ (alle Fragen zu diesem Druck),
    darunter weitere Fragen zu Drucken, die schon durchgesehen sind oder gerade laufen, und Zubehör zum Nachkaufen."""
    from . import bulkdismiss as _bd, defhints, extras, fresh, orders, parts, projhints
    from .ui import layout

    queued = set(r[0] for r in store._conn.execute(f"SELECT id FROM jobs WHERE {fresh.QUEUED_SQL}")) if fresh.count(store) else set()

    def rest(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [j for j in jobs if j["id"] not in queued]

    new_n = fresh.count(store)
    fbody, fcss, fjs = fresh.section(store, n)
    allm = names(store)
    cards = "".join(hint_card(store, j, "hints", allm, with_job=True) for j in rest(open_hints(store)))
    ocards = orders.hint_cards(store)
    tcards = "".join(parts.card(store, j, "hints") for j in rest(parts.questions(store)))
    pcards = "".join(projhints.card(store, j, "hints") for j in rest(projhints.open_jobs(store)))
    rcards = "".join(defhints.reprint_card(store, j, "hints") for j in rest(defhints.reprint_jobs(store)))
    from . import fmbook as _fmbook

    bcards = _fmbook.cards(store, "hints") if bell_on(store, "book") else ""
    from . import gdrive as _gdrive

    if bell_on(store, "backup"):
        bcards = _gdrive.card(store, "hints") + bcards
    fcards = "".join(defhints.cause_card(store, j, "hints") for j in defhints.cause_jobs(store))
    # ausgeschaltete Fragearten (Einstellungen → Glocke) bleiben gespeichert, stehen hier aber nicht
    if not bell_on(store, "model"):
        cards = ""
    if not bell_on(store, "order"):
        ocards = ""
    if not bell_on(store, "parts"):
        tcards = ""
    if not bell_on(store, "proj"):
        pcards = ""
    if not bell_on(store, "reprint"):
        rcards = ""
    if not bell_on(store, "cause"):
        fcards = ""
    other_n = hint_count(store) - (new_n if bell_on(store, "fresh") else 0)
    older = defhints.older_without_cause(store)
    more = (f'<p class="muted">{e(tn(older, "Dazu {n} älterer Fehldruck ohne Ursache", "Dazu {n} ältere Fehldrucke ohne Ursache"))}'
            f' – <a href="./?status=fd:none">{e(t("in der Druckliste ansehen"))} →</a></p>') if fcards and older else ""
    low = extras.low_stock(store)
    stock = ""
    if low:
        rows = ""
        for a in low:
            buy = (f' <a href="{e(a["url"])}" target="_blank" rel="noopener">🛒 {e(t("Kaufen"))}</a>'
                   if a.get("url") and str(a["url"]).startswith(("http://", "https://")) else "")
            free = (a.get("stock") or 0) - (a.get("reserved") or 0)
            rows += (f'<li><span>{e(a.get("icon") or "🔹")} <b>{e(a["name"])}</b></span>'
                     f'<span class="muted">{e(t("{n} frei", n=fmt_input(round(free, 2))))}</span>{buy}</li>')
        stock = (f'<h2 id="kaufen">🧰 {e(t("Zubehör bald nachkaufen"))}</h2><p class="muted">{e(t("Zählt nicht in der Glocke mit."))}</p>'
                 f'<ul class="lowl">{rows}</ul><p><a href="storage">{e(t("Zum Lager"))} →</a></p>')
    others = rcards + fcards + ocards + tcards + pcards + bcards + cards
    tabs = ""
    for href, label, cnt, on in (("#neu", "🆕 " + t("Neu gedruckt"), new_n, bool(fbody)),
                                 ("#weitere", "❓ " + t("Weitere Fragen"), other_n, bool(others)),
                                 ("#kaufen", "🧰 " + t("Nachkaufen"), len(low), bool(low))):
        if on:
            tabs += f'<a class="tdtab" href="{href}">{e(label)} <b>{cnt}</b></a>'
    intro = (f'<p class="muted">{e(t("Alles, was printlog von dir wissen will, an einem Ort. Ein neuer Druck ohne eindeutigen Auftrag kommt einmal als Karte – alle Fragen zu ihm stehen darin. Drucke, die klar zu einem Auftrag gehören, brauchen keine Karte. Darunter stehen Fragen zu Drucken, die schon durchgesehen sind oder gerade laufen. Deine Antwort merkt es sich, ✕ fragt nie wieder."))}'
             f' <a href="ideas">📚 {e(t("Sammlung"))} →</a></p>')
    body = f'{page_head(t("Zu erledigen"))}' + (f'<div class="tdtabs">{tabs}</div>' if tabs else "") + intro
    if fbody:
        body += f'<div id="neu">{fbody}</div>'
    if others:
        body += (f'<h2 id="weitere">❓ {e(t("Weitere Fragen"))}</h2>{_bd.toolbar()}<div id="bdroot">'
                 f'<div class="mhl">{rcards}</div><div class="mhl">{fcards}</div>{more}<div class="mhl">{ocards}</div>'
                 f'<div class="mhl">{tcards}</div><div class="mhl">{pcards}</div><div class="mhl">{bcards}</div><div class="mhl">{cards}</div></div>')
    if not fbody and not others:
        body += f'<p class="muted tdempty">✓ {e(t("Alles erledigt."))}</p>'
    body += stock
    css = (".tdtabs{display:flex;gap:8px;flex-wrap:wrap;margin:2px 0 12px}.tdtab{border:1px solid var(--line);border-radius:999px;"
           "padding:5px 13px;color:inherit;text-decoration:none;background:var(--card);font-size:14px}.tdtab b{margin-left:2px}"
           ".tdtab:first-child{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 10%,var(--card))}"
           ".tdempty{font-size:16px;padding:18px 0}#neu{margin-top:6px}")
    return layout(t("Zu erledigen"), "", f'<style>{CSS}{defhints.CSS}{parts.CSS}{_fmbook.CSS}{fcss}{_bd.CSS}{css}</style>{body}', fjs + _bd.JS)

FILTERS = {"": N_("Alle"), "fav": N_("★ Favoriten"), "often": N_("Oft gedruckt (5+)"), "old": N_("Lange nicht gedruckt"),
           "hidden": N_("🙈 Ausgeblendet")}
OFTEN_N = 5
OLD_DAYS = 90


def page_models(store: Store, q: str | None = None, flt: str | None = None, cid: int | None = None) -> str:
    from . import orders as od
    from .ui import layout

    rows = [dict(r) for r in store._conn.execute(
        "SELECT models.*, COUNT(jobs.id) AS n, MAX(jobs.start_ts) AS last, "
        "COALESCE(" + gallery.MODEL_PHOTO_SQL.format(m="models.id") + ", "
        "(SELECT image FROM jobs j2 WHERE j2.model_id = models.id AND j2.image IS NOT NULL ORDER BY j2.start_ts DESC LIMIT 1)) AS image, "
        "SUM(CASE WHEN jobs.model_hint = 1 THEN 1 ELSE 0 END) AS open "
        "FROM models LEFT JOIN jobs ON jobs.model_id = models.id AND jobs.kind IS NULL "
        "GROUP BY models.id ORDER BY last DESC NULLS LAST, models.name COLLATE NOCASE")]
    aliases: dict[int, list[str]] = {}
    for r in store._conn.execute("SELECT * FROM model_aliases ORDER BY alias"):
        aliases.setdefault(r["model_id"], []).append(r["alias"])
    used = {r[0] for r in store._conn.execute("SELECT model_id FROM order_items WHERE model_id IS NOT NULL UNION "
                                              "SELECT part_model_id FROM plate_info WHERE part_model_id IS NOT NULL")}
    # Modelle ohne Drucke (z. B. Testdruck gelöscht) stehen nicht in der Liste, solange nichts anderes an ihnen hängt;
    # sie bleiben gespeichert, damit ein Druck aus dem Papierkorb sein Modell wiederfindet
    rows = [r for r in rows if r["n"] or r.get("fav") or r.get("design_min") or r["id"] in used]
    all_rows = sorted(rows, key=lambda r: r["name"].casefold())
    by_id = {r["id"]: r for r in rows}
    n_hidden = sum(1 for r in rows if r.get("hidden"))
    total = len(rows) - n_hidden
    n_fav = sum(1 for r in rows if r.get("fav") and not r.get("hidden"))
    flt = flt if flt in FILTERS else ""
    if flt == "hidden":
        rows = [r for r in rows if r.get("hidden")]
    elif not q:
        rows = [r for r in rows if not r.get("hidden")]  # bei der Suche auch ausgeblendete finden
    if q:
        qn = normalize(q)
        rows = [r for r in rows if qn in normalize(r["name"]) or any(qn in a for a in aliases.get(r["id"], []))]
    if cid:
        mine = {r[0]: r[1] for r in store._conn.execute(
            "SELECT model_id, COUNT(*) FROM jobs WHERE kind IS NULL AND customer_id = ? AND model_id IS NOT NULL GROUP BY model_id", (cid,))}
        rows = sorted((r for r in rows if r["id"] in mine), key=lambda r: -mine[r["id"]])
    if flt == "fav":
        rows = [r for r in rows if r.get("fav")]
    elif flt == "often":
        rows = sorted((r for r in rows if r["n"] >= OFTEN_N), key=lambda r: -r["n"])
    elif flt == "old":
        rows = sorted((r for r in rows if r.get("last") and r["last"] < time.time() - OLD_DAYS * 86400), key=lambda r: r["last"])
    elif not cid:
        rows = sorted(rows, key=lambda r: not r.get("fav"))  # Favoriten zuerst, sonst wie bisher (zuletzt gedruckt)
    tops = od.top_customers(store)
    from . import projhints

    groups = projhints.group_of(store)
    plates = {r["model_id"]: r["quantity"] for r in store._conn.execute(
        f"SELECT model_id, quantity FROM jobs WHERE kind IS NULL AND model_id IS NOT NULL AND state = 'done' AND NOT {Store.SCRAP_SQL} "
        "ORDER BY start_ts")}
    here = "models" + ("?" + "&".join(p for p in (f"f={flt}" if flt else "", f"c={cid}" if cid else "", ) if p) if flt or cid else "")
    favs = ""
    links = order_links(store)
    rendered: list[tuple[int, str]] = []
    for r in rows:
        mid = r["id"]
        act = f"api/models/{mid}"
        fav = bool(r.get("fav"))
        hid = bool(r.get("hidden"))
        favs += (f'<form id="hd{mid}" method="post" action="{act}" hidden><input type="hidden" name="hidden" value="{"0" if hid else "1"}">'
                 f'<input type="hidden" name="back" value="{e(here)}"></form>')
        favs += (f'<form id="fav{mid}" method="post" action="{act}" hidden><input type="hidden" name="fav" value="{"0" if fav else "1"}">'
                 f'<input type="hidden" name="back" value="{e(here)}"></form>')
        top = tops.get(mid)
        meta = []
        if top:
            meta.append(t("meist für {c} ({n}×)", c=top[1], n=top[2]))
        if plates.get(mid):
            meta.append(tn(plates[mid], "zuletzt {n} Stk. pro Platte", "zuletzt {n} Stk. pro Platte"))
        meta_html = f'<span class="mfor">{e(" · ".join(meta))}</span>' if meta else ""
        if hid:
            meta_html = f'<span class="mhid">🙈 {e(t("ausgeblendet"))}</span>' + meta_html
        # Teile eines Projekts stehen in der Projektkarte, dort ist „gehört zu“ überflüssig
        star = (f'<button form="fav{mid}" class="mstar{" on" if fav else ""}" title="{e(t("Favorit entfernen") if fav else t("Als Favorit markieren"))}" '
                f'aria-pressed="{"true" if fav else "false"}">{"★" if fav else "☆"}</button>')
        # Alias-Formulare liegen außerhalb des Modell-Formulars (verschachtelte <form> beendet sonst das äußere zu früh)
        al = ""
        for i, a in enumerate(aliases.get(mid, [])):
            favs += (f'<form id="al{mid}_{i}" method="post" action="{act}" hidden>'
                     f'<input type="hidden" name="unalias" value="{e(a)}"></form>')
            al += (f'<span class="al"><span>{e(a)}</span>'
                   f'<button form="al{mid}_{i}" title="{e(t("Alias entfernen"))}">×</button></span>')
        strip, upf = gallery.model_strip(store, mid, (f"models?q={quote(q)}" if q else here) + f"#m{mid}")
        favs += upf
        spread = r.get("design_mode") == "spread"
        dot_ = f' <a class="mdot y" href="hints" title="{e(t("offene Hinweise"))}"></a>' if r.get("open") else ""
        dm = fmt_input(r.get("design_min")) if r.get("design_min") else ""
        rendered.append((mid, 
            f'<div class="mdrow" id="m{mid}" data-n="{e(r["name"].casefold())}"><div class="mimg">{_img(r)}</div>'
            f'<form method="post" action="{act}" class="mdf"><div class="mdname">{title_edit(mid, r["name"], star)}'
            f'<small class="muted">{dot_.strip()}<a href="./?model={mid}">{e(t("{n} Drucke", n=r["n"]))}</a>'
            + (f' · {e(t("zuletzt {d}", d=fmt_date(r["last"])))}' if r.get("last") else "") + f'</small>{meta_html}'
            f'{_order_line(links.get(mid))}{strip}'
            f'<div class="als">{al}</div></div>'
            f'<div class="mdbox"><label class="mdes"><span class="lb">✏️ {e(t("Design"))}</span>'
            f'<span class="mv"><input class="num" name="design_min" value="{dm}" inputmode="decimal" placeholder="0"> min</span></label>'
            f'<div class="mr2"><div class="mseg" role="radiogroup" aria-label="{e(t("Berechnen"))}">'
            f'<label title="{e(t("beim ersten berechneten Druck"))}"><input type="radio" name="design_mode" value="first"{"" if spread else " checked"}><span>{e(t("Einmalig"))}</span></label>'
            f'<label><input type="radio" name="design_mode" value="spread"{" checked" if spread else ""}><span>{e(t("Verteilt"))}</span></label></div>'
            f'<span class="spn"{"" if spread else " hidden"}>{e(t("auf"))} <input class="num" name="spread_n" value="{r.get("spread_n") or 3}" inputmode="numeric"> {e(t("Drucke"))}</span></div></div>'
            f'<div class="mact"><span class="msv" aria-live="polite"></span>'
            f'<button type="button" class="btn oagain" data-model="{mid}">↻\u00a0{e(t("Nochmal drucken"))}</button>'
            f'<a class="btn mrep" href="export/model/{mid}.pdf" target="_blank" rel="noopener" title="{e(t("Bericht zum Archivieren: Fotos, Platten, Drucke, Links und QR-Codes"))}">📄\u00a0{e(t("Bericht"))}</a>'
            f'<button type="button" class="btn mmb" data-id="{mid}" data-name="{e(r["name"])}">⇢\u00a0{e(t("Zusammenlegen"))}</button>'
            + (f'<button form="hd{mid}" class="btn mhide" title="{e(t("Wieder in der Liste zeigen"))}">👁\u00a0{e(t("Einblenden"))}</button>' if hid else
               f'<button form="hd{mid}" class="btn mhide" title="{e(t("Aus der Liste nehmen. Drucke und Kosten bleiben; druckst du es wieder, taucht es von selbst auf."))}">🙈\u00a0{e(t("Ausblenden"))}</button>')
            + '</div></form></div>'))
    items, pforms = _bundle(store, rendered, groups, by_id, opened=bool(q or cid or flt))
    favs += pforms
    data = json.dumps([{"id": r["id"], "name": r["name"], "n": r["n"], "img": r.get("image") or ""} for r in all_rows],
                      ensure_ascii=False).replace("</", "<\\/")
    if not items:
        items = (f'<p class="muted">{e(t("Keine Modelle für diesen Filter."))}</p>' if total else
                 f'<p class="muted">{e(t("Noch keine Modelle. Sie entstehen automatisch, sobald ein Druck fertig ist."))}</p>')
    custs = [c for c in store.customers() if c.get("id")]
    copt = "".join(f'<option value="{c["id"]}"{" selected" if c["id"] == cid else ""}>{e(c["name"])}</option>' for c in custs)
    qs = lambda f_: "models" + ("?" + "&".join(x for x in (f"f={f_}" if f_ else "", f"c={cid}" if cid else "") if x) if f_ or cid else "")  # noqa: E731
    chips = "".join(f'<a href="{qs(k)}" class="{"on" if k == flt else ""}">{e(t(v))}'
                    f'{"<i>" + str(total) + "</i>" if k == "" else "<i>" + str(n_fav) + "</i>" if k == "fav" else "<i>" + str(n_hidden) + "</i>" if k == "hidden" else ""}</a>'
                    for k, v in FILTERS.items() if k != "hidden" or n_hidden or flt == "hidden")
    chips += (f'<form method="get" class="mcf">{f"<input type=hidden name=f value={flt}>" if flt else ""}'
              f'<select name="c" class="fsel" onchange="this.form.submit()" aria-label="{e(t("Kunde"))}"><option value="">{e(t("Kunde: alle"))}</option>{copt}</select></form>')
    intro = e(t("Ein Modell ist ein Design, das du öfter druckst, egal auf welchem Drucker oder welcher Platte. printlog erkennt es am Namen, am Vorschaubild und an der Druckdatei. Die Designzeit wird einmal beim ersten berechneten Druck berechnet oder auf mehrere verteilt."))
    search = (f'<form class="msrch" method="get"><input type="search" name="q" value="{e(q or "")}" placeholder="{e(t("Modell suchen …"))}"></form>')
    js = MODELS_JS.replace("%Q%", json.dumps(t("„{a}“ mit „{b}“ zusammenlegen? Drucke und Namen wandern in „{b}“.")))
    merge_dlg = merge_dialog(data)
    body = (f'{page_head(t("Modelle"))}<p class="muted">{intro} <a href="hints">🔔 {e(t("Hinweise"))}</a></p>'
            f'{search}<div class="mchips">{chips}</div><div class="ml">{items}</div>{favs}{merge_dlg}{od.again_dialog(store)}')
    return layout(t("Modelle"), "models", f'<style>{CSS}{od.CSS}{gallery.CSS}</style>{body}', js + od.AGAIN_JS + gallery.JS)


def title_edit(mid: int, name: str, star: str = "", tag: str = "a") -> str:
    """Modellname als Link zur Modellseite + ✏️ zum Umbenennen (Feld erscheint erst beim Klick, speichert wie der Rest des Formulars).

    Das Feld ``name`` liegt versteckt im Formular des Modells; ``tag="span"`` zeigt den Namen ohne Link (auf der Modellseite selbst)."""
    href = f' href="model?id={mid}"' if tag == "a" else ""
    return (f'<div class="mnl">{star}<{tag} class="mttl"{href}>{e(name)}</{tag}>'
            f'<input class="mtin" name="name" value="{e(name)}" maxlength="120" aria-label="{e(t("Name"))}" hidden>'
            f'<button type="button" class="mren" title="{e(t("Umbenennen"))}" aria-label="{e(t("Umbenennen"))}">✏️</button></div>')


def merge_dialog(data: str) -> str:
    """Auswahl „Zusammenlegen mit …“ (mit Suche); ``data`` = JSON-Liste [{id, name, n, img}]."""
    return (f'<script type="application/json" id="mdata">{data}</script>'
            f'<div id="mmpop" class="mmpop" hidden role="dialog"><div class="hd"></div>'
            f'<label class="srch">🔍<input type="search" autocomplete="off" placeholder="{e(t("Modell suchen …"))}"></label>'
            f'<div class="lst"></div><form method="post" class="mmf"><input type="hidden" name="merge"></form></div><div id="mmbg" class="mmbg" hidden></div>')


def merge_data(store: Store) -> str:
    """Alle Modelle mit Drucken für die Zusammenlegen-Auswahl (auf der Modellseite)."""
    rows = [{"id": r["id"], "name": r["name"], "n": r["n"], "img": r["image"] or ""} for r in store._conn.execute(
        "SELECT m.id, m.name, COUNT(j.id) n, (SELECT image FROM jobs j2 WHERE j2.model_id = m.id AND j2.image IS NOT NULL "
        "ORDER BY j2.start_ts DESC LIMIT 1) image FROM models m LEFT JOIN jobs j ON j.model_id = m.id AND j.kind IS NULL "
        "GROUP BY m.id HAVING n > 0 ORDER BY m.name COLLATE NOCASE")]
    return json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")


def order_links(store: Store) -> dict[int, list[dict[str, Any]]]:
    """Aufträge je Modell (über die Position oder über zugeordnete Drucke, z. B. einzeln gedruckte Teile), neueste zuerst."""
    rows = store._conn.execute(
        "SELECT DISTINCT mid, oid FROM ("
        " SELECT i.model_id AS mid, i.order_id AS oid FROM order_items i WHERE i.model_id IS NOT NULL"
        " UNION SELECT j.model_id, i.order_id FROM jobs j JOIN order_items i ON i.id = j.order_item_id"
        " WHERE j.model_id IS NOT NULL AND j.kind IS NULL)").fetchall()
    if not rows:
        return {}
    from . import orders as od

    info: dict[int, dict[str, Any] | None] = {}
    out: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        if r["oid"] not in info:
            o = od.order(store, r["oid"])
            info[r["oid"]] = {"id": o["id"], "title": o.get("title") or t("Auftrag"), "state": o["state"],
                              "ts": o["created_at"]} if o else None
        if info[r["oid"]]:
            out.setdefault(r["mid"], []).append(info[r["oid"]])
    for v in out.values():
        v.sort(key=lambda o: -o["ts"])
    return out


def _order_line(orders: list[dict[str, Any]] | None) -> str:
    """„📋 Auftrag: …“ unter dem Modellnamen, höchstens zwei, dann +n."""
    if not orders:
        return ""
    from . import orders as od

    lab = t("Auftrag:") if len(orders) == 1 else t("Aufträge:")
    a = " · ".join(f'<a href="order?id={o["id"]}">{e(o["title"])}</a> <span class="mst">({e(t(od.STATES.get(o["state"], "")))})</span>'
                   for o in orders[:2])
    more = f' <span class="mst">+{len(orders) - 2}</span>' if len(orders) > 2 else ""
    return f'<span class="mord">📋 {e(lab)} {a}{more}</span>'


def _bundle(store: Store, rendered: list[tuple[int, str]], groups: dict[int, tuple[int, str]],
            by_id: dict[int, dict[str, Any]], opened: bool) -> tuple[str, str]:
    """Modelle, die zu einem Projekt gehören, unter einer Projektkarte bündeln (Bild, Teile, Set wieder drucken,
    aufklappbar). Die Karte steht dort, wo ihr erstes Teil in der Sortierung stünde. Bei Suche/Filter ist sie
    aufgeklappt, damit der Treffer sichtbar ist. Liefert (Liste, versteckte Formulare)."""
    seq: list[tuple[str, Any]] = []
    cards: dict[int, list[tuple[int, str]]] = {}
    for mid, html in rendered:
        g = groups.get(mid)
        if not g:
            seq.append(("m", html))
            continue
        if g[0] not in cards:
            cards[g[0]] = []
            seq.append(("p", g[0]))
        cards[g[0]].append((mid, html))
    if not cards:
        return "".join(x for k, x in seq), ""
    members: dict[int, list[int]] = {}
    for mid, g in groups.items():
        members.setdefault(g[0], []).append(mid)
    ph = ",".join("?" * len(cards))
    info = {r["id"]: dict(r) for r in store._conn.execute(
        f"SELECT p.id, p.task_name, p.customer_id, COUNT(k.id) AS n, MAX(k.start_ts) AS last FROM jobs p "
        f"LEFT JOIN jobs k ON k.project_id = p.id AND k.kind IS NULL AND NOT {Store.SCRAP_SQL.replace('jobs.', 'k.')} "
        f"WHERE p.id IN ({ph}) GROUP BY p.id", list(cards))}
    cname = {c["id"]: c["name"] for c in store.customers() if c.get("id")}
    out, forms = "", ""
    for kind, x in seq:
        if kind == "m":
            out += x
            continue
        pid, parts_ = x, cards[x]
        p = info.get(pid) or {"task_name": groups[parts_[0][0]][1], "n": 0}
        allm = [m for m in members.get(pid, []) if m in by_id] or [m for m, _ in parts_]
        allm.sort(key=lambda m: (m not in dict(parts_), -(by_id.get(m, {}).get("last") or 0)))
        imgs = [by_id[m]["image"] for m in allm if by_id.get(m, {}).get("image")][:4]
        mos = (f'<div class="pmos n{len(imgs)}">' + "".join(f'<img src="images/{e(i)}" alt="" loading="lazy">' for i in imgs) + "</div>"
               if imgs else '<span class="ph"></span>')
        meta = [tn(len(allm), "{n} Teil", "{n} Teile"), t("{n} Drucke im Auftrag", n=p.get("n") or 0)]
        if p.get("last"):
            meta.append(t("zuletzt {d}", d=fmt_date(p["last"])))
        if p.get("customer_id") in cname:
            meta.append(t("für {c}", c=cname[p["customer_id"]]))
        if len(parts_) < len(allm):
            meta.append(t("{n} passend", n=len(parts_)))
        oid = store._conn.execute("SELECT id FROM orders WHERE billed_job = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        if not p.get("n"):
            again = ""
        elif oid:  # gleicher Dialog wie am Auftrag: „↻ Nochmal drucken“
            again = (f'<a class="btn" href="order?id={oid[0]}&again=1#oagain" title="{e(t("Neuer Auftrag mit denselben Positionen"))}">'
                     f'↻\u00a0{e(t("Nochmal drucken"))}</a>')
        else:
            forms += (f'<form id="pa{pid}" method="post" action="orders/from_project" hidden>'
                      f'<input type="hidden" name="project" value="{pid}"></form>')
            again = (f'<button form="pa{pid}" class="btn" title="{e(t("Neuer Auftrag mit einer Position pro Teil, je 1 Stück. Danach kannst du Stückzahlen anpassen."))}">'
                     f'↻\u00a0{e(t("Nochmal drucken"))}</button>')
        op = " open" if opened else ""
        out += (f'<div class="mproj{op}" id="p{pid}"><div class="mphd"><div class="mpimg">{mos}</div>'
                f'<div class="mpinfo"><small class="lb">📦 {e(t("Auftrag"))}</small><a class="mpn" href="job?id={pid}">{e(p.get("task_name") or "–")}</a>'
                f'<small class="muted">{e(" · ".join(meta))}</small></div>'
                f'<div class="mact">{again}<button type="button" class="btn mptog" aria-expanded="{"true" if opened else "false"}" aria-controls="pp{pid}">'
                f'<span class="ar">▸</span>\u00a0{e(tn(len(parts_), "{n} Teil", "{n} Teile"))}</button></div></div>'
                f'<div class="mpparts" id="pp{pid}">{"".join(h for _, h in parts_)}</div></div>')
    return out, forms


MODELS_JS = r"""
// Projektkarten auf- und zuklappen; Sprung auf ein Teil (#m…) öffnet seine Karte
document.querySelectorAll('.mproj').forEach(c=>{const b=c.querySelector('.mptog');
  const set=o=>{c.classList.toggle('open',o);b.setAttribute('aria-expanded',o)};
  b.onclick=()=>set(!c.classList.contains('open'));
  c.querySelector('.mphd').addEventListener('click',ev=>{if(!ev.target.closest('a,button'))set(!c.classList.contains('open'))});
  if(location.hash&&c.querySelector(location.hash.replace(/[^#\w-]/g,'')))set(true)});
// Design und Name speichern sofort (wie Stepper und Chips anderswo), Umschalter einmalig / verteilt
// Name: Link zur Modellseite, ✏️ blendet das Feld ein; Enter/Verlassen speichert, Esc verwirft
document.querySelectorAll('.mren').forEach(b=>{const w=b.closest('.mnl'),a=w.querySelector('.mttl'),i=w.querySelector('.mtin');
  const show=on=>{a.hidden=on;b.hidden=on;i.hidden=!on};
  b.onclick=()=>{i.dataset.v=i.value;show(true);i.focus();i.select()};
  i.addEventListener('keydown',ev=>{if(ev.key==='Escape'){ev.preventDefault();ev.stopPropagation();i.value=i.dataset.v;i.blur()}
    else if(ev.key==='Enter'){ev.preventDefault();i.blur()}});
  i.addEventListener('blur',()=>{const v=i.value.trim();if(!v)i.value=i.dataset.v;else{i.value=v;a.textContent=v;
      document.querySelectorAll('.mmb[data-id="'+(i.form&&i.form.action.split('/').pop())+'"]').forEach(x=>x.dataset.name=v)}
    show(false)})});
document.querySelectorAll('.mdf').forEach(f=>{
  const sync=()=>{const r=f.querySelector('input[name=design_mode][value=spread]'),sp=f.querySelector('.mr2 .spn');if(r&&sp)sp.hidden=!r.checked};
  const st=f.querySelector('.msv');let tm=null;
  const save=async()=>{if(!st){await fetch(f.action,{method:'POST',body:new FormData(f)});return}st.textContent=_t("Speichert …");st.className='msv';
    try{const r=await fetch(f.action,{method:'POST',body:new FormData(f)});if(!r.ok)throw 0;
      st.textContent='✓ '+_t("Gespeichert");st.className='msv ok';setTimeout(()=>{if(st.classList.contains('ok'))st.textContent=''},2500)}
    catch(_){st.textContent=_t("Nicht gespeichert");st.className='msv bad'}};
  f.addEventListener('change',()=>{sync();clearTimeout(tm);tm=setTimeout(save,150)});
  f.addEventListener('submit',ev=>{ev.preventDefault();clearTimeout(tm);save()})});
if(location.hash){const el=document.querySelector(location.hash);if(el)el.classList.add('mdhl')}
// Zusammenlegen: Auswahl mit Suche
(()=>{let all=[];try{all=JSON.parse(document.getElementById('mdata').textContent)}catch(_){}
  const pop=document.getElementById('mmpop'),bg=document.getElementById('mmbg');if(!pop)return;
  const q=pop.querySelector('input[type=search]'),lst=pop.querySelector('.lst'),f=pop.querySelector('.mmf');
  let src=null,anchor=null;const norm=x=>x.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,'');
  function render(){lst.textContent='';const term=norm(q.value.trim());let i=0;
    all.filter(m=>m.id!==+src.id&&(!term||norm(m.name).includes(term))).forEach(m=>{
      const b=document.createElement('button');b.type='button';b.className='it'+(i++===0&&term?' hl':'');
      const im=document.createElement(m.img?'img':'span');if(m.img){im.src='images/'+m.img;im.loading='lazy'}else im.className='ph';
      const n=document.createElement('span');n.className='n';n.textContent=m.name;
      const s=document.createElement('small');s.textContent=_t("{n} Drucke").replace('{n}',m.n);
      b.append(im,n,s);b.onclick=()=>pick(m);lst.append(b)});
    if(!lst.children.length){const d=document.createElement('div');d.className='none';d.textContent=_t("Kein passendes Modell.");lst.append(d)}}
  function place(){if(innerWidth<=700){pop.style.left='';pop.style.top='';return}
    const r=anchor.getBoundingClientRect(),w=pop.offsetWidth,h=pop.offsetHeight;
    let left=Math.min(Math.max(8,r.right-w),innerWidth-w-8),top=r.bottom+8;
    if(top+h>innerHeight-8&&r.top-h-8>8)top=r.top-h-8;
    pop.style.left=(left+scrollX)+'px';pop.style.top=(top+scrollY)+'px'}
  function open(b){anchor=b;src={id:b.dataset.id,name:b.dataset.name};
    const hd=pop.querySelector('.hd');hd.textContent='';const x=document.createElement('b');x.textContent=src.name;
    hd.append(x,' '+_t("zusammenlegen mit …"));
    q.value='';render();pop.hidden=false;bg.hidden=false;place();if(matchMedia('(pointer:fine)').matches)q.focus()}
  function close(){pop.hidden=true;bg.hidden=true}
  function pick(m){if(!confirm(%Q%.replaceAll('{a}',src.name).replaceAll('{b}',m.name)))return;
    f.action='api/models/'+src.id;f.querySelector('input').value=m.id;
    if(/\/model$/.test(location.pathname)){const b=document.createElement('input');b.type='hidden';b.name='back';b.value='model?id='+m.id;f.append(b)}
    f.submit()}
  document.querySelectorAll('.mmb').forEach(b=>b.onclick=()=>open(b));
  q.addEventListener('input',render);
  q.addEventListener('keydown',ev=>{if(ev.key==='Enter'){ev.preventDefault();const b=lst.querySelector('.it.hl')||lst.querySelector('.it');if(b)b.click()}});
  bg.onclick=close;document.addEventListener('keydown',ev=>{if(ev.key==='Escape')close()});
  addEventListener('resize',()=>{if(!pop.hidden)place()})})();
"""


def notify_text(hints: list[str]) -> str:
    return "\n".join(hints[:5]) + (f"\n… +{len(hints) - 5}" if len(hints) > 5 else "")


CSS = """
.mdot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-left:6px;vertical-align:middle;background:var(--warn)}
.mdot.o{background:#e8873a}.mdot.r{background:var(--bad)}.mdot.y{background:#e3b505}
.mchip{text-decoration:none;color:var(--fg)}.mchip i{font-style:normal;color:var(--muted);font-size:12px;margin-left:2px}
.mmenu{position:relative;display:inline-block}.mmenu>summary{list-style:none;cursor:pointer}.mmenu>summary::-webkit-details-marker{display:none}
.mmenu>summary:after{content:"▾";color:var(--fg);opacity:.75;font-size:14px;line-height:1;margin-left:5px}.mmenu>summary:hover{border-color:var(--accent)}
.mmenuf{position:absolute;left:0;top:calc(100% + 6px);z-index:40;width:min(300px,86vw);display:grid;gap:8px;padding:10px;border:1px solid var(--line);
 border-radius:12px;background:var(--card);box-shadow:0 8px 24px rgba(0,0,0,.25)}.mmenuf .btn{width:100%;justify-content:flex-start;text-align:left}
.mcut>summary{list-style:none;cursor:pointer}.mcut>summary::-webkit-details-marker{display:none}.mcut[open]>summary{display:none}
@media(max-width:700px){.mmenu[open]{flex-basis:100%}.mmenu[open]>.mmenuf{position:static;margin-top:6px;width:auto}}
.mcutf{display:grid;gap:8px}.mcutf small{font-size:12.5px;color:var(--muted);line-height:1.4}.mcutf .bad{color:var(--bad);border-color:var(--bad)}
.mchip.y{border-color:#e3b505}.mchip.o{border-color:#e8873a}.mchip.r{border-color:var(--bad)}
.mhint{display:flex;gap:14px;align-items:flex-start;border:1px solid var(--line);border-left:5px solid #e3b505;border-radius:14px;padding:12px 16px;
 background:var(--card);margin-bottom:14px}
.mhint.o{border-left-color:#e8873a}.mhint.ord{border-left-color:var(--accent)}.mhint.r{border-left-color:var(--bad)}
.mhq{flex:1;min-width:0}.mhq>b{display:block;margin-bottom:8px}
.mhopts{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-start}
.mhopts form{display:flex;flex-direction:column;gap:3px;margin:0}.mhopts small{color:var(--muted);font-size:11.5px;max-width:260px}
.mhopts .btn i{font-style:normal;opacity:.7;font-size:12px;margin-left:4px}.mhopts select{min-height:38px}.mhopts .mpick input{min-width:220px}
.mhj{display:flex;gap:10px;align-items:center;text-decoration:none;color:var(--fg);width:250px;flex:none}
.mhj img,.mhj .ph{width:54px;height:54px;border-radius:10px;object-fit:cover;background:var(--bg);flex:none}
.mhj b{display:block;font-size:14.5px;overflow-wrap:anywhere}.mhj small{display:block;color:var(--muted);font-size:12px}.mhj small.mhf{overflow-wrap:anywhere}
.mhh{display:flex;align-items:flex-start;gap:10px;margin-bottom:10px}.mhh>b{flex:1;min-width:0}
.mhx{margin:0}.mhx .btn{white-space:nowrap;font-size:13px;min-height:32px;padding:4px 10px;color:var(--muted)}
.mcmp{display:grid;grid-template-columns:minmax(0,1fr) 28px minmax(0,1fr);gap:8px;align-items:stretch;margin-bottom:8px}
.mside{display:flex;gap:12px;align-items:center;border:1px solid var(--line);border-radius:12px;padding:8px;text-decoration:none;color:var(--fg);
 background:color-mix(in srgb,var(--fg) 3%,transparent);min-width:0}
.mside>img,.mside>.ph{width:84px;height:84px;border-radius:10px;object-fit:contain;background:var(--bg);flex:none}
.mside>span:last-child{min-width:0}.mside b{display:block;font-size:14.5px;overflow-wrap:anywhere;margin:1px 0}
.mside small{display:block;color:var(--muted);font-size:12px;overflow-wrap:anywhere}.mside small.lb{text-transform:uppercase;letter-spacing:.05em;font-weight:700;font-size:10.5px}
.mside mark{background:color-mix(in srgb,#e8873a 28%,transparent);color:inherit;border-radius:5px;padding:0 4px}
.mcmp.one{grid-template-columns:minmax(0,1fr)}.mvs{display:flex;align-items:center;justify-content:center;color:var(--muted);font-size:18px}
.pmos{display:grid;width:84px;height:84px;gap:2px;flex:none;border-radius:10px;overflow:hidden;background:var(--bg)}
.pmos.n2,.pmos.n3,.pmos.n4{grid-template-columns:1fr 1fr}.pmos img{width:100%;height:100%;object-fit:contain;min-height:0}
.achs{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px}
.ach{font-size:12px;border-radius:999px;padding:2px 9px;border:1px solid var(--line)}
.ach.y{color:var(--ok);border-color:color-mix(in srgb,var(--ok) 50%,var(--line))}
.ach.m{color:#c9701e;border-color:color-mix(in srgb,#e8873a 55%,var(--line))}
.ach.n{color:var(--bad);border-color:color-mix(in srgb,var(--bad) 50%,var(--line))}
@media(max-width:700px){.mcmp{grid-template-columns:minmax(0,1fr)}.mvs{transform:rotate(90deg);height:16px}.mhh{flex-wrap:wrap}}
.mhl{display:flex;flex-direction:column}.lowl{list-style:none;padding:0;margin:0 0 8px}
.lowl li{display:flex;gap:12px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line);flex-wrap:wrap}
.msrch input{width:100%;max-width:420px;margin:4px 0 10px}
.ml{display:flex;flex-direction:column;gap:10px}
.mproj{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:14px;padding:12px 14px}
.mphd{display:grid;grid-template-columns:64px minmax(0,1fr) auto;gap:14px;align-items:center;cursor:pointer}
.mpimg .pmos{width:64px;height:64px}.mpimg .ph{width:64px;height:64px;border-radius:10px;display:block;background:var(--bg)}
.mpinfo{min-width:0}.mpinfo .lb{display:block;text-transform:uppercase;letter-spacing:.05em;font-weight:700;font-size:10.5px;color:var(--muted)}
.mpn{display:block;font-weight:700;font-size:16px;color:var(--fg);text-decoration:none;overflow-wrap:anywhere;margin:1px 0 3px}.mpn:hover{text-decoration:underline}
.mpinfo small.muted{display:block}
.mphd .mact .btn{white-space:nowrap;width:auto}.mptog .ar{display:inline-block;transition:transform .15s}.mproj.open .mptog .ar{transform:rotate(90deg)}
.mpparts{display:none;flex-direction:column;gap:8px;margin-top:12px;padding-left:14px;border-left:2px solid var(--line)}
.mproj.open .mpparts{display:flex}.mpparts .mdrow{background:color-mix(in srgb,var(--fg) 3%,var(--card))}
.mdrow{display:grid;grid-template-columns:64px minmax(0,1fr);gap:14px;align-items:center;background:var(--card);border:1px solid var(--line);
 border-radius:14px;padding:12px 14px}
.mdrow.mdhl{box-shadow:0 0 0 2px var(--accent)}
.mimg img,.mimg .ph{width:64px;height:64px;border-radius:10px;object-fit:cover;display:block;background:var(--bg)}
.mdf{display:grid;grid-template-columns:minmax(0,1fr) 270px auto;gap:16px;align-items:center;margin:0}
.mdname input{font-weight:700;width:100%;box-sizing:border-box}.mnl{display:flex;align-items:center;gap:6px}
.mttl{font-weight:700;font-size:15.5px;color:var(--fg);text-decoration:none;min-width:0;overflow-wrap:anywhere;padding:6px 0}a.mttl:hover{color:var(--accent);text-decoration:underline}
.mtin{flex:1;min-width:0}.mren{border:0;background:none;cursor:pointer;padding:2px 6px;min-height:0;font-size:14px;opacity:.55;border-radius:6px;flex:0 0 auto}
.mren:hover,.mren:focus-visible{opacity:1;background:color-mix(in srgb,var(--fg) 8%,transparent)}
.mstar{border:0;background:none;font-size:22px;line-height:1;cursor:pointer;color:var(--muted);padding:2px 4px;min-height:0}.mstar.on{color:#e3b505}
.mfor{display:block;font-size:12.5px;color:var(--muted);margin-top:3px}
.mord{display:block;font-size:12.5px;margin-top:3px;color:var(--muted)}.mord a{font-weight:600}.mst{font-size:12px}
.mhid{display:inline-block;font-size:12px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:0 8px;margin-top:4px}
.mchips{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 12px}
.mchips a{border:1px solid var(--line);border-radius:999px;padding:5px 12px;font-size:13.5px;font-weight:600;color:var(--muted);text-decoration:none;background:var(--card)}
.mchips a.on{background:color-mix(in srgb,var(--accent) 20%,var(--card));color:var(--fg);border-color:color-mix(in srgb,var(--accent) 55%,var(--line))}
.mchips a i{font-style:normal;opacity:.7;margin-left:5px}.mcf{margin:0}.mcf select{min-height:34px;border-radius:999px;padding:0 10px;width:auto;max-width:240px}.mdname small{display:block;margin-top:5px}
.als{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}.als:empty{display:none}
.al{display:inline-flex;align-items:center;gap:2px;border:1px solid var(--line);border-radius:999px;padding:0 2px 0 9px;font-size:12px;color:var(--muted);margin:0}
.al button{border:0;background:none;color:var(--muted);cursor:pointer;padding:2px 6px;min-height:0}
.mdbox{justify-self:stretch;display:flex;flex-direction:column;align-items:flex-start;gap:6px;border:1px solid var(--line);border-radius:11px;padding:5px 8px;background:color-mix(in srgb,var(--fg) 3%,transparent)}
.mdes{display:flex;align-items:center;gap:6px}.mdes .lb{font-size:12.5px;color:var(--muted);font-weight:700;white-space:nowrap}
.mdes .mv{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--muted)}.mdes input{width:48px;text-align:right;padding:3px 6px;min-height:0;height:28px}
.mr2{display:flex;align-items:center;gap:8px}
.mseg{display:grid;grid-template-columns:1fr 1fr;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.mseg label{position:relative;cursor:pointer}.mseg input{position:absolute;opacity:0;pointer-events:none}
.mseg span{display:block;text-align:center;padding:4px 9px;font-size:12px;font-weight:700;color:var(--muted)}
.mseg label+label span{border-left:1px solid var(--line)}
.mseg input:checked+span{background:var(--accent);color:var(--bg)}.mseg input:focus-visible+span{outline:2px solid var(--accent);outline-offset:-2px}
.mr2 .spn{display:flex;align-items:center;gap:5px;font-size:12.5px;color:var(--muted);white-space:nowrap}.mr2 .spn[hidden]{display:none}
.mr2 .spn input{width:38px;text-align:right;padding:4px 6px;min-height:0;height:28px}
.mact{display:flex;gap:6px;align-items:stretch}.mact .btn{min-height:0;padding:6px 12px;flex:0 0 auto;width:min-content;justify-content:center;text-align:center;white-space:normal;line-height:1.25}
.msv{font-size:13px;color:var(--muted);min-width:0;align-self:center}.msv.ok{color:var(--ok)}.msv.bad{color:var(--bad)}
.mmpop{position:absolute;z-index:70;width:360px;max-width:calc(100vw - 16px);background:var(--card);border:1px solid var(--line);border-radius:16px;
 box-shadow:0 24px 70px rgba(0,0,0,.45);padding:12px;font-size:14px;display:flex;flex-direction:column}
.mmpop[hidden],.mmbg[hidden]{display:none}.mmbg{position:fixed;inset:0;z-index:69;background:transparent}
.mmpop .hd{font-size:12.5px;color:var(--muted);margin:0 4px 8px}.mmpop .hd b{color:var(--fg);margin-right:4px}
.mmpop .srch{display:flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:11px;padding:0 12px;background:var(--bg);margin-bottom:6px}
.mmpop .srch:focus-within{border-color:var(--accent)}.mmpop .srch input{flex:1;border:0;background:transparent;color:var(--fg);font:inherit;padding:10px 0;outline:0;min-width:0}
.mmpop .lst{overflow:auto;max-height:min(380px,55vh);overscroll-behavior:contain}
.mmpop .it{display:flex;align-items:center;gap:10px;padding:7px 8px;border-radius:10px;width:100%;border:0;background:none;color:var(--fg);font:inherit;font-weight:600;text-align:left;cursor:pointer}
.mmpop .it:hover,.mmpop .it.hl{background:color-mix(in srgb,var(--fg) 7%,transparent)}
.mmpop .it img,.mmpop .it .ph{width:34px;height:34px;border-radius:8px;object-fit:cover;background:var(--bg);flex:none}
.mmpop .it .n{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.mmpop .it small{margin-left:auto;color:var(--muted);font-weight:500;font-size:12px;white-space:nowrap;padding-left:8px}
.mmpop .none{color:var(--muted);padding:10px 8px}.mmf{display:none}
@media (max-width:1000px){.mdf{grid-template-columns:minmax(0,1fr) 270px}.mact{grid-column:1/-1;justify-content:flex-end}}
@media (max-width:760px){.mhint{flex-direction:column}.mhj{width:auto}
 .mdbox{justify-self:stretch}.mact{justify-content:stretch;flex-wrap:wrap}.mact .btn{flex:1 1 auto}
 .mphd{grid-template-columns:52px minmax(0,1fr)}.mphd .mact{grid-column:1/-1}.mpimg .pmos,.mpimg .ph{width:52px;height:52px}
 .mpparts{padding-left:0;border-left:0}
 .mdrow{grid-template-columns:52px minmax(0,1fr);align-items:start}.mimg img,.mimg .ph{width:52px;height:52px}
 .mdf{grid-template-columns:minmax(0,1fr)}.mdf>*{min-width:0}
 .mmpop{position:fixed;left:0!important;right:0;bottom:0;top:auto!important;width:auto;max-width:none;border-radius:22px 22px 0 0;padding:10px 16px calc(18px + env(safe-area-inset-bottom))}
 .mmbg{background:rgba(0,0,0,.55)}}
"""
