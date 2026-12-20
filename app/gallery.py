"""Fotos über Auftrag und Modell hinweg: ein Foto liegt immer an genau einem Druck bzw. Projekt (Tabelle ``photos``).

Auftragsseite und Modelle-Seite zeigen dieselben Fotos, gesammelt aus ihren Drucken – es gibt keinen zweiten
Speicherort. Ein neues Foto vom Auftrag aus landet am Abrechnungs-Projekt, sonst am neuesten zugeordneten Druck
(bzw. an dessen Projekt); vom Modell aus am neuesten Druck des Modells. Fasst „Zur Abrechnung“ die Drucke zu einem
Projekt zusammen, bleiben die Fotos an ihren Drucken; gesammelt wird auch aus den Projekten, also bleibt alles sichtbar.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from .db import Store, code_label
from .i18n import t, tn
from .ui import e, fmt_date


# ---- Welche Drucke gehören dazu? ---------------------------------------------------

def _with_projects(store: Store, ids: list[int]) -> list[int]:
    """Drucke plus die Projekte, in denen sie stecken (dort liegen die Fotos nach dem Zusammenfassen)."""
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    proj = [r[0] for r in store._conn.execute(
        f"SELECT DISTINCT project_id FROM jobs WHERE id IN ({marks}) AND project_id IS NOT NULL", ids)]
    return list(dict.fromkeys(ids + proj))


def order_jobs(store: Store, o: dict[str, Any]) -> list[int]:
    ids = [j["id"] for i in o["items"] for j in i.get("jobs") or []]
    if o.get("billed_job"):
        ids.append(o["billed_job"])
    return _with_projects(store, ids)


def model_jobs(store: Store, model_id: int) -> list[int]:
    ids = [r[0] for r in store._conn.execute(
        "SELECT id FROM jobs WHERE model_id = ? AND kind IS NULL", (model_id,))]
    return _with_projects(store, ids)


# Neuestes eigenes Foto eines Modells (Platzhalter {m} = Spalte/Wert der Modell-ID): Fotos seiner Drucke und von
# Projekten, die nur aus diesem Modell bestehen. Ein Foto vom ganzen Set (Projekt mit mehreren Modellen) bleibt beim
# Projekt bzw. Auftrag, die Teile behalten ihre Slicer-Ansicht.
MODEL_PHOTO_SQL = (
    "(SELECT p.file FROM photos p JOIN jobs pj ON pj.id = p.job_id WHERE (pj.kind IS NULL AND pj.model_id = {m}) "
    "OR (pj.kind = 'project' AND EXISTS (SELECT 1 FROM jobs k WHERE k.project_id = pj.id AND k.model_id = {m}) "
    "AND NOT EXISTS (SELECT 1 FROM jobs k WHERE k.project_id = pj.id AND k.kind IS NULL AND COALESCE(k.model_id, 0) <> {m})) "
    "ORDER BY p.id DESC LIMIT 1)")


def model_photo(store: Store, model_id: int) -> str | None:
    r = store._conn.execute("SELECT " + MODEL_PHOTO_SQL.format(m="?"), [model_id] * 3).fetchone()
    return r[0] if r else None


def order_photo(store: Store, o: dict[str, Any]) -> str | None:
    ph = photos(store, order_jobs(store, o), limit=1)
    return ph[0]["file"] if ph else None


def photos(store: Store, job_ids: list[int], limit: int | None = None) -> list[dict[str, Any]]:
    """Fotos dieser Drucke, neueste zuerst, mit PL-Nummer und Name des Drucks für die Beschriftung."""
    if not job_ids:
        return []
    marks = ",".join("?" * len(job_ids))
    sql = (f"SELECT p.id, p.file, p.job_id, p.created_at, j.code, j.task_name FROM photos p JOIN jobs j ON j.id = p.job_id "
           f"WHERE p.job_id IN ({marks}) ORDER BY p.created_at DESC, p.id DESC")
    if limit:
        sql += f" LIMIT {int(limit)}"
    return [dict(r) for r in store._conn.execute(sql, job_ids)]


def count(store: Store, job_ids: list[int]) -> int:
    if not job_ids:
        return 0
    marks = ",".join("?" * len(job_ids))
    return store._conn.execute(f"SELECT COUNT(*) FROM photos WHERE job_id IN ({marks})", job_ids).fetchone()[0]


def _home(store: Store, job_id: int | None) -> int | None:
    """Ein Druck in einem Projekt zeigt seine Fotos im Projekt: dort ablegen."""
    if not job_id:
        return None
    r = store._conn.execute("SELECT project_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return (r["project_id"] if r and r["project_id"] else job_id)


def order_target(store: Store, o: dict[str, Any]) -> int | None:
    """Wo ein neues Foto vom Auftrag aus landet: Abrechnungs-Projekt, sonst neuester zugeordneter Druck."""
    if o.get("billed_job") and store._conn.execute("SELECT 1 FROM jobs WHERE id = ?", (o["billed_job"],)).fetchone():
        return o["billed_job"]
    js = [j for i in o["items"] for j in i.get("jobs") or []]
    js.sort(key=lambda j: (j.get("start_ts") or 0, j["id"]), reverse=True)
    return _home(store, js[0]["id"]) if js else None


def model_target(store: Store, model_id: int) -> int | None:
    r = store._conn.execute("SELECT id FROM jobs WHERE model_id = ? AND kind IS NULL ORDER BY start_ts DESC, id DESC LIMIT 1",
                            (model_id,)).fetchone()
    return _home(store, r["id"]) if r else None


def safe_back(back: str | None) -> str | None:
    """Rücksprung nach Upload/Löschen: nur Seiten dieser App (Auftrag, Modelle)."""
    b = (back or "").strip()
    return b if b.startswith(("order?", "models", "model?")) and "//" not in b and "\\" not in b else None


# ---- Anzeige ---------------------------------------------------------------------------

def order_box(store: Store, o: dict[str, Any]) -> str:
    """Kasten „Fotos“ auf der Auftragsseite: alle Fotos der zugeordneten Drucke + Foto hinzufügen."""
    ids = order_jobs(store, o)
    ph = photos(store, ids)
    target = order_target(store, o)
    back = f"order?id={o['id']}#oph"
    tiles = "".join(_tile(p, back, caption=True) for p in ph)
    if target:
        tiles += _add_tile(target, back)
        note = t("Fotos hängen an den Drucken dieses Auftrags. Dieselben Fotos siehst du am Modell und in der Galerie.") + " " + t("Am PC geht auch Strg+V zum Einfügen.")
    else:
        note = t("Fotos kannst du hinzufügen, sobald der erste Druck zugeordnet ist.")
    if not ph and not target:
        return (f'<div class="obox oempty1" id="oph"><h3>📷 {e(t("Fotos"))} <small class="muted">{e(t("noch keine"))}</small></h3>'
                f'<p class="muted gnote">{e(note)}</p></div>')
    n = f' <small class="muted">{len(ph)}</small>' if ph else ""
    return (f'<div class="obox" id="oph"><h3>📷 {e(t("Fotos"))}{n}</h3><div class="gph">{tiles}</div>'
            f'<p class="muted gnote">{e(note)}</p></div>')


def model_box(store: Store, model_id: int) -> str:
    """Kasten „Fotos“ auf der Modellseite: dieselben Fotos wie am Auftrag und in der Modellzeile + Foto hinzufügen."""
    ph = photos(store, model_jobs(store, model_id))
    target = model_target(store, model_id)
    back = f"model?id={model_id}#oph"
    tiles = "".join(_tile(p, back, caption=True) for p in ph) + (_add_tile(target, back) if target else "")
    if not tiles:
        return ""
    n = f' <small class="muted">{len(ph)}</small>' if ph else ""
    return f'<div class="obox" id="oph"><h3>📷 {e(t("Fotos"))}{n}</h3><div class="gph">{tiles}</div></div>'


def model_strip(store: Store, model_id: int, back: str, n_show: int = 4) -> tuple[str, str]:
    """Kleine Fotoleiste in einer Modell-Zeile (dieselben Fotos wie am Auftrag) + Foto hinzufügen.

    Liefert (Leiste, Upload-Formular): Das Formular muss außerhalb des Modell-Formulars stehen (keine verschachtelten
    <form>), das Dateifeld in der Leiste hängt per ``form=`` daran."""
    ids = model_jobs(store, model_id)
    total = count(store, ids)
    target = model_target(store, model_id)
    if not total and not target:
        return "", ""
    ph = photos(store, ids, limit=n_show)
    imgs = "".join(f'<img src="images/{e(p["file"])}" alt="" loading="lazy" title="{e(code_label(p.get("code")) or "")}">' for p in ph)
    more = f'<span class="gmore">+{total - len(ph)}</span>' if total > len(ph) else ""
    add = form = ""
    if target:
        fid = f"gu{model_id}"
        form = (f'<form id="{fid}" method="post" action="api/jobs/{target}/photos?back={quote(back, safe="")}" '
                f'enctype="multipart/form-data" hidden></form>')
        add = (f'<span class="gup gsm"><label title="{e(t("Foto hinzufügen"))}">＋ {e(t("Foto"))}'
               f'<input type="file" name="photo" accept="image/*" multiple hidden form="{fid}"></label></span>')
    return f'<div class="gstrip">{imgs}{more}{add}</div>', form


def _tile(p: dict[str, Any], back: str, caption: bool = False) -> str:
    cap = code_label(p.get("code")) or fmt_date(p.get("created_at"), "dm")
    return (f'<figure><img src="images/{e(p["file"])}" alt="" loading="lazy" class="gz">'
            + (f'<figcaption><a href="job?id={p["job_id"]}">{e(cap)}</a></figcaption>' if caption else "")
            + f'<form method="post" action="api/photos/{p["id"]}/delete?back={quote(back, safe="")}" class="gdel">'
            f'<button title="{e(t("Foto löschen"))}">×</button></form></figure>')


def _add_tile(target: int, back: str) -> str:
    return (f'<form method="post" action="api/jobs/{target}/photos?back={quote(back, safe="")}" enctype="multipart/form-data" class="gup gadd">'
            f'<label><b>📷</b>{e(t("Foto aufnehmen"))}<input type="file" name="photo" accept="image/*" capture="environment" hidden></label>'
            f'<label><b>🖼</b>{e(t("Aus Galerie"))}<input type="file" name="photo" accept="image/*" multiple hidden></label></form>')


def n_photos_label(n: int) -> str:
    return tn(n, "{n} Foto", "{n} Fotos")


CSS = """
.gph{display:flex;gap:10px;flex-wrap:wrap}
.gph figure{margin:0;position:relative;width:118px;height:118px}
.gph img{width:100%;height:100%;object-fit:cover;border-radius:12px;display:block;cursor:zoom-in}
.gph figcaption{position:absolute;left:6px;bottom:6px;background:rgba(0,0,0,.62);border-radius:7px;padding:1px 7px;font-size:11px}
.gph figcaption a{color:#fff;text-decoration:none}
.gdel{position:absolute;top:5px;right:5px;margin:0}.gdel button{min-height:0;background:rgba(0,0,0,.6);color:#fff;border:0;border-radius:8px;padding:2px 8px;font-size:15px;cursor:pointer}
.gadd{display:flex;flex-direction:column;gap:6px;width:118px;height:118px;margin:0}
.gadd label{flex:1;border:2px dashed var(--line);border-radius:12px;display:flex;align-items:center;justify-content:center;gap:6px;
  font-size:12.5px;font-weight:600;color:var(--muted);cursor:pointer;padding:0 6px;text-align:center}
.gadd label:hover{border-color:var(--accent);color:var(--fg)}
.gnote{font-size:13px;margin:10px 0 0}
.gstrip{display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap}
.gstrip img{width:44px;height:44px;object-fit:cover;border-radius:8px;cursor:zoom-in}
.gmore{font-size:12px;color:var(--muted)}
.gsm{margin:0}.gsm label{display:inline-flex;align-items:center;font-size:12px;font-weight:600;color:var(--muted);border:1px dashed var(--line);
  border-radius:8px;padding:0 8px;height:30px;cursor:pointer}.gsm label:hover{color:var(--fg);border-color:var(--accent)}
.gzoom{position:fixed;inset:0;background:rgba(0,0,0,.85);display:flex;align-items:center;justify-content:center;z-index:99;cursor:zoom-out}
.gzoom img{max-width:94vw;max-height:94vh;border-radius:10px}
"""

JS = r"""
(()=>{document.querySelectorAll('.gup input[type=file]').forEach(inp=>inp.onchange=()=>{
  if(!inp.files.length)return;const f=inp.form;inp.closest('.gup').querySelectorAll('label').forEach(l=>l.style.opacity=.5);f.submit()});
 document.querySelectorAll('.gdel').forEach(f=>f.onsubmit=()=>confirm(_t("Foto löschen?")));
 document.querySelectorAll('.gph img,.gstrip img').forEach(i=>i.onclick=()=>{const d=document.createElement('div');d.className='gzoom';
  d.innerHTML='<img alt="">';d.firstChild.src=i.src;d.onclick=()=>d.remove();document.body.appendChild(d)});})();
"""
