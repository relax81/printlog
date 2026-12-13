"""Umstellung „Projekte → Aufträge“ (einmalig, per Klick unter Einstellungen → Daten & Backup).

Jedes Projekt, das noch zu keinem Auftrag gehört, bekommt einen Auftrag: gleicher Kunde (aufgeteilte Projekte: ohne
festen Kunden), gleicher Titel, Datum des ersten Drucks, eine Position pro Modell bzw. Freitext-Name, die Drucke des
Projekts sind diesen Positionen zugeordnet. Das Projekt bleibt die Abrechnungszeile (``orders.billed_job``), Zahlungen,
Übergaben, Fotos und Kosten bleiben, wo sie sind. Es wird nur hinzugefügt: Rückgängig löscht genau die Aufträge mit
``orders.from_project`` und löst die Zuordnung der Drucke wieder.

Danach (Einstellung ``orders_from_projects``) wird auch ein neu per „Auswählen → Zusammenfassen“ angelegtes Projekt
gleich ein Auftrag.
"""

from __future__ import annotations

from typing import Any

from . import orders as od
from .db import Store
from .i18n import t

FLAG = "orders_from_projects"


def active(store: Store) -> bool:
    return store.settings().get(FLAG) == "1"


def candidates(store: Store) -> list[dict[str, Any]]:
    """Projekte ohne Auftrag (nicht im Papierkorb), mit dem, was die Vorschau zeigt."""
    rows = store._conn.execute(
        "SELECT p.id FROM jobs p WHERE p.kind = 'project' "
        "AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.billed_job = p.id) "
        "AND NOT EXISTS (SELECT 1 FROM jobs k JOIN order_items i ON i.id = k.order_item_id WHERE k.project_id = p.id) "
        "ORDER BY p.start_ts DESC, p.id DESC").fetchall()
    out = []
    for (pid,) in rows:
        p = store.get(pid)
        if not p:
            continue
        kids = store.children([pid]).get(pid, [])
        if not kids:
            continue
        out.append({"id": pid, "title": p.get("task_name") or t("Projekt"), "code": p.get("code"),
                    "customer": None if p.get("split") else p.get("customer_name"), "split": bool(p.get("split")),
                    "n": len(kids), "start": min((k["start_ts"] for k in kids if k.get("start_ts")), default=p.get("start_ts")),
                    "payments": len(store.payments(pid)), "items": len(_groups(kids))})
    return out


def _key(k: dict[str, Any]) -> tuple[Any, str | None]:
    from . import models as mdl

    mid = k.get("model_id") if k.get("model_state") not in ("suggest", "critical") else None
    return (mid, None) if mid else (None, mdl.clean_name(k.get("task_name")) or t("Position"))


def _groups(kids: list[dict[str, Any]]) -> dict[tuple[Any, str | None], list[dict[str, Any]]]:
    """Drucke je Modell bzw. Freitext-Name; Fehldrucke ohne eigenes gutes Gegenstück kommen zur ersten Gruppe."""
    groups: dict[tuple[Any, str | None], list[dict[str, Any]]] = {}
    for k in kids:
        if not k.get("is_scrap"):
            groups.setdefault(_key(k), []).append(k)
    for k in kids:
        if k.get("is_scrap"):
            key = _key(k)
            if key in groups:
                groups[key].append(k)
            elif groups:
                next(iter(groups.values())).append(k)
            else:
                groups.setdefault(key, []).append(k)
    return groups


def to_order(store: Store, pid: int, mark: bool = True) -> int | None:
    """Auftrag für ein Projekt anlegen (abgerechnet über das Projekt). Gibt die Auftrags-ID zurück."""
    p = store.get(pid)
    if not p or p.get("kind") != "project" or od.order_of_project(store, pid):
        return None
    kids = [k for k in store.children([pid]).get(pid, []) if k.get("kind") is None]
    if not kids:
        return None
    cid = None if p.get("split") else p.get("customer_id")
    oid = od.create_order(store, cid, p.get("task_name"), None, gift=bool(p.get("gift")))
    for (mid, name), js in _groups(kids).items():
        url = next((k.get("project_url") for k in js if k.get("project_url")), None) or p.get("project_url")
        # vorläufig so viele, wie Stück gedruckt wurden (bei Platten = genug Sätze für das Raster), unten genau gesetzt
        iid = od._add_item(store, oid, mid, name, sum((k.get("quantity") or 1) for k in js))
        if url:
            od.set_item(store, iid, url=url)
        with store._lock, store._conn:  # nur zuordnen: Kunde, Fehldruck und Teile der Drucke bleiben unverändert
            store._conn.executemany("UPDATE jobs SET order_item_id = ?, order_state = 'confirmed', order_cands = NULL WHERE id = ?",
                                    [(iid, k["id"]) for k in js])
    o = od.order(store, oid) or {"items": []}
    with store._lock, store._conn:
        for i in o["items"]:  # Stückzahl = was gedruckt wurde (Sätze bei Modellen mit Platten), damit der Auftrag fertig ist
            qty = i["pl"]["sets_done"] if i.get("pl") else sum((j.get("quantity") or 1) for j in i["jobs"]
                                                                if j["state"] == "done" and not j["is_scrap"])
            store._conn.execute("UPDATE order_items SET qty = ? WHERE id = ?", (max(1, int(qty or 0)), i["id"]))
        start = min((k["start_ts"] for k in kids if k.get("start_ts")), default=None)
        store._conn.execute("UPDATE orders SET billed_job = ?, work_moved = 1, from_project = ?, created_at = COALESCE(?, created_at), "
                            "done_at = ? WHERE id = ?", (pid, pid if mark else None, start, p.get("end_ts") or start, oid))
    return oid


def apply(store: Store) -> int:
    """Alle Kandidaten umstellen, danach Neues gleich als Auftrag. Gibt die Zahl der neuen Aufträge zurück."""
    n = sum(1 for c in candidates(store) if to_order(store, c["id"]))
    store.set_setting(FLAG, "1")
    return n


def undo(store: Store) -> int:
    """Rückgängig: die von der Umstellung angelegten Aufträge löschen (Drucke, Projekte, Zahlungen bleiben)."""
    ids = [r[0] for r in store._conn.execute("SELECT id FROM orders WHERE from_project IS NOT NULL")]
    with store._lock, store._conn:
        store._conn.execute("UPDATE jobs SET order_state = NULL WHERE order_item_id IN (SELECT i.id FROM order_items i "
                            "JOIN orders o ON o.id = i.order_id WHERE o.from_project IS NOT NULL)")
    for oid in ids:
        od.delete_order(store, oid)
    store.set_setting(FLAG, None)
    return len(ids)


def count_done(store: Store) -> int:
    return store._conn.execute("SELECT COUNT(*) FROM orders WHERE from_project IS NOT NULL").fetchone()[0]
