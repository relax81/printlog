"""Stück eines Drucks auf mehrere Aufträge und den Vorrat verteilen.

Beispiel: Auf einer Platte liegen zwei Köpfe, einer gehört zu Auftrag A, einer zu Auftrag B (oder in den Vorrat).
Der Druck bleibt der Position zugeordnet, für die er gedruckt wurde („Heimat“, ``jobs.order_item_id``). Tabelle
``job_alloc`` hält, wie viele Stück davon woanders hingehen: ``item_id`` = Position eines anderen Auftrags,
``item_id`` NULL = Vorrat. Der Heimat bleibt der Rest.

Bis zur Abrechnung ist das nur eine Vormerkung: Jede Position sieht den Druck mit ihrem Anteil (Stückzahl und
Kosten anteilig, siehe ``portion``). Ist ein beteiligter Auftrag über ein Projekt abgerechnet, wird der Druck
aufgeteilt (app/db.py ``set_split``): Jedes abgerechnete Projekt bekommt einen Anteil (share_kind „project“), alles
andere liegt im Vorrat, bis der nächste Auftrag abgerechnet wird (``sync``).
"""

from __future__ import annotations

from typing import Any

from .db import Store
from .i18n import t

# Spalten, die beim Anteil mitskaliert werden (wie die Anteile in db.refresh_shares)
_SCALE = ("cost_total", "bill_base", "cost", "cost_filament", "cost_printer", "cost_extras", "kwh", "cost_work",
          "bill_work", "filament_g", "weight_g")


def allocs(store: Store, job_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Verteilung je Druck: [{item_id (None = Vorrat), qty}]."""
    out: dict[int, list[dict[str, Any]]] = {}
    if not job_ids:
        return out
    marks = ", ".join("?" for _ in job_ids)
    for r in store._conn.execute(f"SELECT job_id, item_id, qty FROM job_alloc WHERE job_id IN ({marks}) ORDER BY rowid", job_ids):
        out.setdefault(r["job_id"], []).append({"item_id": r["item_id"], "qty": int(r["qty"])})
    return out


def portion(j: dict[str, Any], qty: int) -> dict[str, Any]:
    """Druck als Anteil von ``qty`` Stück: Stückzahl und Kosten anteilig, das Original bleibt in ``full_qty``."""
    q = int(j.get("full_qty") or j.get("quantity") or 1)
    f = qty / q if q else 0
    x = dict(j)
    x["full_qty"] = q
    x["quantity"] = qty
    for c in _SCALE:
        if x.get(c) is not None:
            x[c] = round(x[c] * f, 4)
    return x


def home_qty(j: dict[str, Any], rows: list[dict[str, Any]]) -> int:
    return int(j.get("quantity") or 1) - sum(r["qty"] for r in rows)


def linked(store: Store, item_ids: list[int], base: dict[int, list[dict[str, Any]]]) -> dict[int, list[dict[str, Any]]]:
    """Zu den Drucken je Position (``base``, Heimat) die Anteile dazu: Heimat-Drucke mit Verteilung bekommen nur ihren
    Rest, Drucke anderer Positionen mit einem Anteil für diese Position kommen anteilig dazu."""
    if not item_ids:
        return base
    marks = ", ".join("?" for _ in item_ids)
    home_ids = [j["id"] for js in base.values() for j in js]
    rows = allocs(store, home_ids)
    for iid, js in base.items():
        base[iid] = [portion(j, home_qty(j, rows[j["id"]])) | {"dist": rows[j["id"]]} if j["id"] in rows else j for j in js]
    extra = store._conn.execute(
        f"SELECT a.item_id AS alloc_item, a.qty AS alloc_qty, jobs.*, {Store.SCRAP_SQL} AS is_scrap, "
        "(SELECT o.title FROM order_items hi JOIN orders o ON o.id = hi.order_id WHERE hi.id = jobs.order_item_id) AS home_title "
        f"FROM job_alloc a JOIN jobs ON jobs.id = a.job_id WHERE a.item_id IN ({marks}) ORDER BY jobs.start_ts DESC, jobs.id DESC",
        item_ids).fetchall()
    dist = allocs(store, [r["id"] for r in extra])
    for r in extra:
        j = dict(r)
        j["dist"] = dist.get(j["id"], [])
        base.setdefault(r["alloc_item"], []).append(portion(j, int(r["alloc_qty"])))
    return base


def billed_project(store: Store, item_id: int | None) -> tuple[bool, int | None]:
    """(abgerechnet?, Projekt-ID) des Auftrags einer Position. Abgerechnet als einzelner Druck: (True, None)."""
    if not item_id:
        return False, None
    r = store._conn.execute("SELECT o.billed_job, j.kind FROM order_items i JOIN orders o ON o.id = i.order_id "
                            "LEFT JOIN jobs j ON j.id = o.billed_job WHERE i.id = ?", (item_id,)).fetchone()
    if not r or not r["billed_job"]:
        return False, None
    return True, (r["billed_job"] if r["kind"] == "project" else None)


def _order_customer(store: Store, item_id: int | None) -> int | None:
    r = store._conn.execute("SELECT o.customer_id FROM order_items i JOIN orders o ON o.id = i.order_id WHERE i.id = ?",
                            (item_id or 0,)).fetchone()
    return r[0] if r else None


def sync(store: Store, job_id: int) -> str | None:
    """Aufteilung des Drucks an Verteilung und Abrechnungsstand anpassen. Gibt einen Fehlertext zurück."""
    j = store.get(job_id)
    if not j or j.get("kind"):
        return None
    rows = allocs(store, [job_id]).get(job_id, [])
    q = int(j.get("quantity") or 1)
    home = j.get("order_item_id")
    portions: dict[int | None, int] = {home: q - sum(r["qty"] for r in rows)} if home else {}
    for r in rows:
        if r["item_id"]:
            portions[r["item_id"]] = portions.get(r["item_id"], 0) + r["qty"]
    need: dict[int, int] = {}
    for iid, n in portions.items():
        billed, pid = billed_project(store, iid)
        if billed and pid is None and rows:
            return t("Ein beteiligter Auftrag ist als einzelner Druck abgerechnet. Bitte dort erst „Wieder öffnen“.")
        if pid and n > 0:
            need[pid] = need.get(pid, 0) + n
    old = store.shares([job_id]).get(job_id, []) if j.get("split") else []
    old_proj = {s["project_id"]: s for s in old if s.get("share_kind") == "project" and s.get("project_id")}
    touched = set(need) | set(old_proj) | ({j["project_id"]} if j.get("project_id") else set())
    # Ein abgerechnetes Projekt darf nicht leer werden (sonst verschwindet die Abrechnung)
    for pid in set(old_proj) | ({j["project_id"]} if j.get("project_id") else set()):
        if pid in need:
            continue
        others = store._conn.execute("SELECT COUNT(*) FROM jobs WHERE project_id = ? AND id != ? AND id != ?",
                                     (pid, job_id, (old_proj.get(pid) or {}).get("id") or 0)).fetchone()[0]
        if not others:
            return t("Mindestens ein Stück muss im abgerechneten Auftrag bleiben.")
    if not rows:
        # Keine Verteilung mehr: wieder ein ganzer Druck (im Projekt seines Auftrags, falls abgerechnet)
        if j.get("split"):
            if any(s.get("share_kind") != "project" for s in old):
                return None  # anders aufgeteilt (Kunden, ausgebucht): so lassen
            _, hpid = billed_project(store, home)
            with store._lock, store._conn:
                store._conn.execute("DELETE FROM jobs WHERE kind = 'share' AND share_of = ?", (job_id,))
                store._conn.execute("UPDATE jobs SET split = NULL, project_id = ? WHERE id = ?", (hpid, job_id))
            store.update(job_id, customer_id=_order_customer(store, home))
            for pid in touched | ({hpid} if hpid else set()):
                store.refresh_project(pid)
        return None
    if not need and not j.get("split") and not j.get("project_id"):
        return None  # noch nichts abgerechnet: nur vorgemerkt
    detached = False
    if j.get("project_id"):  # ganzer Druck im abgerechneten Projekt: lösen, damit er sich aufteilen lässt
        with store._lock, store._conn:
            store._conn.execute("UPDATE jobs SET project_id = NULL WHERE id = ?", (job_id,))
        detached = True
    keep = [{"sid": s["id"], "customer_id": s["customer_id"], "qty": s["quantity"]} for s in old
            if s.get("share_kind") not in ("project", "out", "stock") and s.get("customer_id") and not s.get("share_part")]
    new_rows = keep + [{"sid": old_proj[pid]["id"], "qty": n} if pid in old_proj else {"project_id": pid, "qty": n}
                       for pid, n in need.items()]
    drop = [s["id"] for pid, s in old_proj.items() if pid not in need]
    err = store.set_split(job_id, new_rows, force=drop)
    if err:
        if detached:
            with store._lock, store._conn:
                store._conn.execute("UPDATE jobs SET project_id = ? WHERE id = ?", (j["project_id"], job_id))
        return t(err)
    for pid in touched:
        store.refresh_project(pid)
    return None


def set_dist(store: Store, job_id: int, rows: list[dict[str, Any]]) -> str | None:
    """Verteilung eines Drucks speichern ([{item_id oder None, qty}]) und anwenden. Gibt einen Fehlertext zurück."""
    j = store.get(job_id)
    if not j or j.get("kind") or j.get("state") != "done":
        return t("Nur fertige Drucke lassen sich verteilen.")
    q = int(j.get("quantity") or 1)
    rows = [{"item_id": r.get("item_id") or None, "qty": int(r["qty"])} for r in rows if int(r.get("qty") or 0) > 0
            and (r.get("item_id") or None) != j.get("order_item_id")]
    if sum(r["qty"] for r in rows) > q:
        return t("Mehr verteilt als gedruckt ({n} Stk.).", n=q)
    merged: dict[int | None, int] = {}
    for r in rows:
        merged[r["item_id"]] = merged.get(r["item_id"], 0) + r["qty"]
    before = allocs(store, [job_id]).get(job_id, [])

    def write(rs: list[dict[str, Any]]) -> None:
        with store._lock, store._conn:
            store._conn.execute("DELETE FROM job_alloc WHERE job_id = ?", (job_id,))
            store._conn.executemany("INSERT INTO job_alloc (job_id, item_id, qty) VALUES (?, ?, ?)",
                                    [(job_id, r["item_id"], r["qty"]) for r in rs])

    write([{"item_id": k, "qty": v} for k, v in merged.items()])
    err = sync(store, job_id)
    if err:
        write(before)
        sync(store, job_id)
    return err


def drop_item(store: Store, job_id: int, item_id: int) -> str | None:
    """Anteil einer Position wieder lösen (zurück an die Heimat)."""
    rows = [r for r in allocs(store, [job_id]).get(job_id, []) if r["item_id"] != item_id]
    return set_dist(store, job_id, rows)


def choices(store: Store, exclude_item: int | None, model_id: int | None) -> list[dict[str, Any]]:
    """Positionen anderer Aufträge, an die Stück gehen können (gleiches Modell zuerst; keine „pro Platte“-Positionen)."""
    rs = store._conn.execute(
        "SELECT i.id, COALESCE(m.name, i.name) AS label, o.title, c.name AS customer, i.model_id "
        "FROM order_items i JOIN orders o ON o.id = i.order_id LEFT JOIN models m ON m.id = i.model_id "
        "LEFT JOIN customers c ON c.id = o.customer_id "
        "WHERE o.closed IS NULL AND COALESCE(i.by_plate, 0) = 0 AND i.id != ? "
        "ORDER BY (i.model_id IS ? AND i.model_id IS NOT NULL) DESC, o.created_at DESC LIMIT 80",
        (exclude_item or 0, model_id)).fetchall()
    return [dict(r) for r in rs]


def forget_items(store: Store, item_ids: list[int]) -> None:
    """Position gelöscht: ihre Anteile gehen an die Heimat der Drucke zurück."""
    if not item_ids:
        return
    marks = ", ".join("?" for _ in item_ids)
    jobs = [r[0] for r in store._conn.execute(f"SELECT DISTINCT job_id FROM job_alloc WHERE item_id IN ({marks})", item_ids)]
    with store._lock, store._conn:
        store._conn.execute(f"DELETE FROM job_alloc WHERE item_id IN ({marks})", item_ids)
    for jid in jobs:
        sync(store, jid)
