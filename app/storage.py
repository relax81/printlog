"""Lager: Zubehör-Inventar und Lagerorte (Kiste, Regal, Schublade …).

* Lagerorte werden wie Kunden gehandhabt: im Auswahlfenster neu anlegen, später wieder auswählen.
  Zubehör und fertige Drucke (z. B. Vorrat) bekommen einen Lagerort.
* Zubehör und Lagerorte haben eine feste Kennung (A-XXXX bzw. L-XXXX) und eine eigene Seite
  (``item?c=XXXX``, ``loc?c=XXXX``). Die Adressen bleiben gleich, auch wenn der Name sich ändert –
  gedacht für spätere QR-Codes zum schnellen Zuweisen und Verschieben.
"""

from __future__ import annotations

import json
import time
from typing import Any

from .db import CODE_ALPHABET, CODE_LEN, Store, code_label
from .i18n import t, tn
from .tag import ASSETS as B1_LIB
from .tag import JS as B1_JS
from .tag import b1_button
from .ui import e, fmt_date, fmt_input, fmt_num

LOC_PREFIX = "L-"
ACC_PREFIX = "A-"


def parse_item_code(text: str | None) -> tuple[str, str] | None:
    """„L-7K3Q“, „l7k3q“, „A-2HXP“ → ("L", "7K3Q"); ohne Präfix oder unbekannt → None."""
    s = "".join(ch for ch in (text or "").upper() if ch.isalnum())
    if len(s) == CODE_LEN + 1 and s[0] in "LA" and all(ch in CODE_ALPHABET for ch in s[1:]):
        return s[0], s[1:]
    return None


# ---- Datenbank ------------------------------------------------------------------

def locations(store: Store) -> list[dict[str, Any]]:
    """Alle Lagerorte mit Anzahl Zubehör und Drucke."""
    rows = store._conn.execute(
        "SELECT l.*, (SELECT COUNT(*) FROM accessories a WHERE a.location_id = l.id) AS n_acc, "
        "(SELECT COUNT(*) FROM jobs j WHERE j.location_id = l.id) AS n_jobs "
        "FROM locations l ORDER BY l.name COLLATE NOCASE").fetchall()
    return [dict(r) for r in rows]


def location(store: Store, lid: int) -> dict[str, Any] | None:
    r = store._conn.execute("SELECT * FROM locations WHERE id = ?", (lid,)).fetchone()
    return dict(r) if r else None


def by_code(store: Store, table: str, code: str) -> dict[str, Any] | None:
    r = store._conn.execute(f"SELECT id FROM {table} WHERE code = ?", (code.upper(),)).fetchone()
    if not r:
        return None
    if table == "locations":
        return location(store, r[0])
    from .extras import accessory
    return accessory(store, r[0])


def create_location(store: Store, name: str, note: str | None = None) -> int:
    with store._lock, store._conn:
        cur = store._conn.execute("INSERT INTO locations (code, name, note, created_at) VALUES (?, ?, ?, ?)",
                                  (store.new_item_code("locations"), name.strip()[:80], note, time.time()))
        return int(cur.lastrowid)


def location_by_name(store: Store, name: str) -> int:
    """Lagerort mit diesem Namen (Groß/klein egal) oder neu angelegt."""
    name = name.strip()[:80]
    r = store._conn.execute("SELECT id FROM locations WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    return int(r[0]) if r else create_location(store, name)


def save_location(store: Store, lid: int, name: str, note: str | None) -> None:
    with store._lock, store._conn:
        store._conn.execute("UPDATE locations SET name = ?, note = ? WHERE id = ?", (name.strip()[:80], note, lid))


def delete_location(store: Store, lid: int) -> None:
    """Lagerort löschen; Zubehör und Drucke darin sind danach ohne Lagerort."""
    with store._lock, store._conn:
        store._conn.execute("UPDATE accessories SET location_id = NULL WHERE location_id = ?", (lid,))
        store._conn.execute("UPDATE jobs SET location_id = NULL WHERE location_id = ?", (lid,))
        store._conn.execute("DELETE FROM locations WHERE id = ?", (lid,))


def _touch(store: Store, lid: int | None) -> None:
    if lid:
        store._conn.execute("UPDATE locations SET used_at = ? WHERE id = ?", (time.time(), lid))


def assign_jobs(store: Store, ids: list[int], lid: int | None) -> dict[int, int | None]:
    """Lagerort für Drucke setzen; gibt die vorherigen Lagerorte zurück (für „Rückgängig“)."""
    if not ids or (lid and not location(store, lid)):
        return {}
    marks = ", ".join("?" for _ in ids)
    prev = {r[0]: r[1] for r in store._conn.execute(f"SELECT id, location_id FROM jobs WHERE id IN ({marks})", ids)}
    with store._lock, store._conn:
        store._conn.execute(f"UPDATE jobs SET location_id = ? WHERE id IN ({marks})", [lid, *prev])
        _touch(store, lid)
    return prev


def assign_accessories(store: Store, ids: list[int], lid: int | None) -> dict[int, int | None]:
    if not ids or (lid and not location(store, lid)):
        return {}
    marks = ", ".join("?" for _ in ids)
    prev = {r[0]: r[1] for r in store._conn.execute(f"SELECT id, location_id FROM accessories WHERE id IN ({marks})", ids)}
    with store._lock, store._conn:
        store._conn.execute(f"UPDATE accessories SET location_id = ? WHERE id IN ({marks})", [lid, *prev])
        _touch(store, lid)
    return prev


def jobs_at(store: Store, lid: int) -> list[dict[str, Any]]:
    rows = store._conn.execute(
        "SELECT j.*, c.name AS customer_name, "
        "(SELECT k.image FROM jobs k WHERE k.project_id = j.id AND k.image IS NOT NULL ORDER BY k.start_ts LIMIT 1) AS kid_image "
        "FROM jobs j LEFT JOIN customers c ON c.id = j.customer_id WHERE j.location_id = ? "
        "ORDER BY j.start_ts DESC", (lid,)).fetchall()
    return [dict(r) for r in rows]


def item_uses(store: Store, aid: int) -> list[dict[str, Any]]:
    """Drucke, an denen dieses Zubehör hängt (neueste zuerst)."""
    rows = store._conn.execute(
        "SELECT x.*, j.task_name, j.code, j.start_ts, j.quantity, j.image FROM job_extras x JOIN jobs j ON j.id = x.job_id "
        "WHERE x.accessory_id = ? ORDER BY j.start_ts DESC LIMIT 50", (aid,)).fetchall()
    return [dict(r) for r in rows]


def item_open_left(x: dict[str, Any]) -> float:
    """Stück, die für diesen Druck noch reserviert sind (zugeordnet, aber noch nicht montiert)."""
    from .extras import need
    return max(need(x, x.get("quantity") or 1) - (x.get("used") or 0), 0)


def stored_prints(store: Store) -> list[dict[str, Any]]:
    """Eingelagerte Drucke/Projekte für den Tab „Drucke“: alles mit Lagerort plus alles mit Vorrat.

    Jeder Eintrag bekommt ``_free`` (frei verfügbar: Stück bzw. Sätze), ``_loose`` (lose Einzelteile),
    ``_open`` (für Kunden reserviert, noch nicht übergeben) und ``_status``:
    ``free`` = etwas frei verfügbar, ``cust`` = nur für Kunden, ``gone`` = alles übergeben.
    """
    rows = [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, customers.name AS customer_name, COALESCE(customers.no_billing, 0) AS customer_nobill, "
        f"(SELECT name FROM locations l WHERE l.id = jobs.location_id) AS location_name, "
        f"{Store.SCRAP_SQL} AS is_scrap, {Store.DELIVERED_SQL} AS delivered FROM jobs "
        "LEFT JOIN customers ON customers.id = jobs.customer_id "
        "WHERE jobs.location_id IS NOT NULL AND jobs.kind IS NOT 'share' ORDER BY jobs.start_ts DESC, jobs.id DESC")]
    seen = {r["id"] for r in rows}
    rows += [r for r in store.stock_items() if r["id"] not in seen]
    split = [r for r in rows if r.get("split") and "_shares" not in r]
    if split:
        shares = store.shares([r["id"] for r in split])
        kids = store.children([r["id"] for r in split if r.get("kind") == "project"])
        for r in split:
            r["_shares"], r["_kids"] = shares.get(r["id"], []), kids.get(r["id"], [])
            r["_stock"] = store.stock(r, r["_shares"], r["_kids"] if r.get("kind") == "project" else None)
    for r in rows:
        qty = r.get("quantity") or 1
        if r.get("split"):
            st = r["_stock"]
            r["_free"] = max(st["units"], 0)
            r["_loose"] = round(sum(n for n in st["loose"].values() if n > 0), 2)
            r["_open"] = sum(max((s.get("quantity") or 0) - (s.get("delivered") or 0), 0) for s in r["_shares"]
                             if s.get("customer_id") and not s.get("customer_nobill") and s.get("share_kind") not in ("out",))
        elif r.get("is_scrap"):
            r["_free"], r["_loose"], r["_open"] = 0, 0, 0
        elif r.get("customer_id") and not r.get("customer_nobill"):
            r["_free"], r["_loose"] = 0, 0
            r["_open"] = max(qty - (r.get("delivered") or 0), 0)
        else:  # ohne Kunde oder Eigenbedarf („Keine Abrechnung“): alles frei
            r["_free"], r["_loose"], r["_open"] = qty, 0, 0
        r["_status"] = "free" if r["_free"] > 0 or r["_loose"] > 0 else "cust" if r["_open"] > 0 else "gone"
    rows.sort(key=lambda r: (-(r.get("start_ts") or 0), -r["id"]))
    return rows


# ---- Auswahlfenster (wie bei Kunden) ------------------------------------------------

def picker_data(store: Store) -> str:
    """Lagerorte für das Auswahlfenster; „Zuletzt“ = zuletzt zugewiesen."""
    from .pages import _ago

    data = [{"id": r["id"], "name": r["name"], "last": r.get("used_at") or 0, "ago": _ago(r["used_at"]) if r.get("used_at") else ""}
            for r in locations(store)]
    raw = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return f'<script type="application/json" id="ldata">{raw}</script>'


def loc_chip(j: dict[str, Any], cls: str = "bdg", link: bool = True) -> str:
    """Chip „📦 Lagerort“ an einem Druck.

    Mit Lagerort: der Name führt zur Seite des Lagerorts (alles, was dort liegt), „▾“ öffnet die Auswahl
    zum Verschieben. Ohne Lagerort (oder ``link=False``) öffnet der ganze Chip die Auswahl.
    """
    attrs = f'data-lid="{j["id"]}" data-lname="{e(j.get("task_name") or "")}"'
    if j.get("location_id") and j.get("location_name"):
        if link:
            return (f'<span class="{cls} lcx"><a class="lcl" href="loc?id={j["location_id"]}" title="{e(t("Alles an diesem Lagerort"))}">'
                    f'📦 {e(j["location_name"])}</a><span role="button" tabindex="0" class="lc lcm" {attrs} data-cur="{j["location_id"]}" '
                    f'title="{e(t("Lagerort ändern"))}" aria-label="{e(t("Lagerort ändern"))}">▾</span></span>')
        return (f'<span role="button" tabindex="0" class="{cls} kset lc" {attrs} data-cur="{j["location_id"]}" '
                f'title="{e(t("Lagerort ändern"))}">📦 {e(j["location_name"])}</span>')
    return f'<span role="button" tabindex="0" class="kchip lc lnone" {attrs}>📦 {t("＋ Lagerort")}</span>'


def _here_chip(j: dict[str, Any]) -> str:
    """Auf der Seite des Lagerorts: nur „Verschieben“ (der Ort steht schon oben)."""
    return (f'<span role="button" tabindex="0" class="tag kset lc" data-lid="{j["id"]}" data-lname="{e(j.get("task_name") or "")}" '
            f'data-cur="{j.get("location_id") or ""}" title="{e(t("Lagerort ändern"))}">⇄ {t("Verschieben")}</span>')


def acc_pic(a: dict[str, Any], cls: str = "ic") -> str:
    """Foto des Zubehörs, sonst sein Symbol."""
    if a.get("image"):
        return f'<img class="{cls} aph" src="images/{e(a["image"])}" alt="" loading="lazy">'
    return f'<span class="{cls}">{e(a.get("icon") or "🔹")}</span>'


def loc_split(lid: Any, name: str, trigger: str) -> str:
    """Einheitlicher Lagerort-Chip: Name führt zur Seite des Lagerorts, „▾“ (``trigger`` = Klassen + Daten) wählt neu."""
    return (f'<span class="tag lcx"><a class="lcl" href="loc?id={int(lid)}" title="{e(t("Alles an diesem Lagerort"))}">📦 {e(name)}</a>'
            f'<span role="button" tabindex="0" class="lcm {trigger} title="{e(t("Lagerort ändern"))}" '
            f'aria-label="{e(t("Lagerort ändern"))}">▾</span></span>')


def loc_cell(aid: Any, a: dict[str, Any]) -> str:
    """Lagerort im Inventar: Chip mit Auswahlfenster, Wert in versteckten Feldern des Formulars."""
    cur = a.get("location_id") or ""
    data = f'data-acc="{aid}" data-cur="{cur}" data-lname="{e(a.get("name") or t("Neues Zubehör"))}"'
    chip = (loc_split(cur, a["loc_name"], f'lacc" {data}') if a.get("loc_name") and cur else
            f'<span role="button" tabindex="0" class="tag kchip lnone lacc" {data}>📦 {t("＋ Lagerort")}</span>')
    return (f'<span class="lacw">{chip}</span>'
            f'<input type="hidden" name="acc_loc__{aid}" value="{cur}"><input type="hidden" name="acc_locnew__{aid}" value="">')


LPICK_JS = r"""
// Lagerort-Auswahl: gleiches Fenster wie bei Kunden (mkPick aus KPICK_JS)
const LP=mkPick({data:'ldata',id:'lpop',api:'api/locations/assign',field:'location_id',icon:'📦',
  ph:_t("Lagerort suchen …"),nw:_t("＋ Neuer Lagerort"),none:_t("Ohne Lagerort"),nwph:_t("z. B. Kiste 3, Regal oben"),forp:_t("Lagerort für"),
  all:_t("Alle Lagerorte"),empty:_t("Noch keine Lagerorte."),mk:_t("＋ „{name}“ als neuen Lagerort anlegen")});
function lpChip(ev,done){
  if(document.body.classList.contains('selmode'))return false;
  const c=ev.target.closest('.lc');if(!c)return false;ev.preventDefault();ev.stopPropagation();
  LP.open(c,{ids:[c.dataset.lid],title:c.dataset.lname,cur:c.dataset.cur,done:d=>done&&done(d,c)});return true}
// Inventar: Auswahl landet in versteckten Feldern, gespeichert wird mit dem Formular
document.addEventListener('click',ev=>{const c=ev.target.closest('.lacc');if(!c)return;ev.preventDefault();ev.stopPropagation();
  LP.open(c,{ids:[],title:c.dataset.lname,cur:c.dataset.cur,onpick:fd=>{
    const id=fd.get('location_id'),nn=fd.get('new_name'),a=c.dataset.acc;
    const f1=document.querySelector('input[name="acc_loc__'+a+'"]'),f2=document.querySelector('input[name="acc_locnew__'+a+'"]');
    f1.value=nn?'':(id||'');f2.value=nn||'';c.dataset.cur=f1.value;
    const x=id?LP.custs.find(y=>String(y.id)===String(id)):null,name=nn||(x&&x.name);
    // Chip neu aufbauen: mit Ort Name + „▾“ (Link nur bei bestehendem Ort), sonst „＋ Lagerort“
    const w=c.closest('.lacw'),d=c.dataset,t=document.createElement('span');t.setAttribute('role','button');t.tabIndex=0;
    Object.assign(t.dataset,{acc:d.acc,cur:f1.value,lname:d.lname});
    if(name){const x=document.createElement('span');x.className='tag lcx';const l=document.createElement('a');l.className='lcl';
      l.textContent='📦 '+name;if(id&&!nn)l.href='loc?id='+id;t.className='lcm lacc';t.textContent='▾';x.append(l,t);w.replaceChildren(x)}
    else{t.className='tag kchip lnone lacc';t.textContent='📦 '+_t("＋ Lagerort");w.replaceChildren(t)}
    f1.dispatchEvent(new Event('change',{bubbles:true}))}})},true);
document.addEventListener('keydown',ev=>{if((ev.key==='Enter'||ev.key===' ')&&ev.target.matches('.lc,.lacc,.amove')){ev.preventDefault();ev.target.click()}});
"""

LPICK_RELOAD_JS = """
document.addEventListener('click',ev=>{lpChip(ev,()=>{const u=new URL(location.href);u.searchParams.set('saved','1');u.hash='';location.replace(u)})},true);
"""

LOC_CSS = """
.lc.kset,.lacc.kset,.amove.kset{border:1px solid var(--line);border-radius:999px;padding:2px 11px;font-weight:700;background:color-mix(in srgb,var(--fg) 5%,transparent)}
.lc.kset:hover,.lacc.kset:hover,.amove.kset:hover{border-color:var(--accent)}
.amove{cursor:pointer;display:inline-flex;white-space:nowrap}.lghead .amove,.lghead .lcx{font-size:14px}
.vloc{display:block;margin-top:5px}.vloc .tag{font-size:12.5px}
.lc.lnone,.lacc.lnone,.amove.lnone{border-color:color-mix(in srgb,var(--fg) 30%,var(--line));color:var(--muted)}
.lc.lnone:hover,.lacc.lnone:hover,.amove.lnone:hover{color:var(--accent);border-color:var(--accent)}
.lacc{cursor:pointer;display:inline-flex;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lacw{display:inline-flex;max-width:100%;margin-top:4px}
.lcx{display:inline-flex!important;align-items:stretch;padding:0!important;border:1px solid var(--line);border-radius:999px;overflow:hidden;
 background:color-mix(in srgb,var(--fg) 5%,transparent);font-weight:700;max-width:100%;vertical-align:middle}
.lcx .lcl{padding:2px 6px 2px 11px;color:var(--fg);text-decoration:none;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.lcx .lcl:hover{color:var(--accent);text-decoration:underline}
.lcx .lcm{cursor:pointer;padding:2px 10px 2px 7px;border-left:1px solid var(--line);color:var(--fg);opacity:.75;display:inline-flex;align-items:center;font-size:14px;line-height:1}.lcx .lcm:hover{opacity:1}
.lcx .lcm:hover{color:var(--accent);background:color-mix(in srgb,var(--accent) 10%,transparent)}
.lcx:hover{border-color:var(--accent)}
img.aph{object-fit:cover!important;background:color-mix(in srgb,var(--fg) 5%,var(--bg))}
"""


# ---- Seite „Lager“ --------------------------------------------------------------------

STORAGE_CSS = """
.lgact{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 12px}
.lglab{display:flex;flex-direction:column;gap:12px;align-items:flex-start}
.lglab img{max-width:100%;height:auto;background:#fff;border-radius:6px;box-shadow:0 2px 10px rgba(0,0,0,.25)}
.lglab img.sm{max-height:70px}
.accg{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:14px;margin:6px 0 14px}
.accg .gc{display:flex;flex-direction:column;background:var(--card,var(--bg2,#1c1c1c));border:1px solid var(--line);border-radius:12px;overflow:hidden}
.accg .gc[hidden]{display:none}
.accg .gp{position:relative;display:block;aspect-ratio:4/3;background:color-mix(in srgb,var(--line) 35%,transparent);text-decoration:none}
.accg .gp img{width:100%;height:100%;object-fit:cover;display:block}
.accg .gp .big{display:flex;align-items:center;justify-content:center;height:100%;font-size:64px}
.accg .gp .pill{position:absolute;top:8px;right:8px;background:rgba(0,0,0,.72);color:#fff;border-radius:999px;padding:3px 11px;font-weight:800;font-size:13.5px}
.accg .gp .pill.low{background:#b8860b}.accg .gp .pill.out{background:#c0392b}
.accg .gb{padding:10px 12px 12px;display:flex;flex-direction:column;gap:4px;flex:1}
.accg .gb b{font-size:15.5px;line-height:1.25}.accg .gb b a{color:inherit;text-decoration:none}
.accg .gb small{color:var(--muted)}
.accg .ga{display:flex;gap:6px;flex-wrap:wrap;margin-top:auto;padding-top:8px;align-items:center}
.lgbar .vsw{display:flex;gap:6px}.lgbar .vsw .btn{min-height:0}
.lglab img.tg{width:300px;max-width:100%;image-rendering:auto}
.b1wrap{display:inline-flex;align-items:center;gap:8px;flex-wrap:wrap}
.lglab .row{display:flex;gap:8px;flex-wrap:wrap}
.lghead{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:0 0 12px}.lghead h1{margin:0;font-size:24px}
.lgtabs{display:inline-flex;gap:4px;border:1px solid var(--line);border-radius:14px;padding:4px;background:var(--card);margin:0 0 14px}
.lgtabs a{padding:8px 16px;border-radius:10px;text-decoration:none;font-weight:700;color:var(--muted)}
.lgtabs a.on{background:var(--accent);color:var(--bg)}
.lgbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 10px}.lgbar input[type=search]{flex:1 1 240px;min-width:0}
.lgbar .chs{display:flex;gap:6px;flex-wrap:wrap}.lgbar .chs button{border:1px solid var(--line);background:none;color:var(--muted);border-radius:999px;padding:4px 12px;font-weight:700;cursor:pointer;min-height:0}
.lgbar .chs button.on{color:var(--accent);border-color:var(--accent);background:color-mix(in srgb,var(--accent) 10%,transparent)}
table.acc a.acode{display:inline-block;margin-top:4px;font-size:11.5px;color:var(--muted);text-decoration:none;font-family:ui-monospace,monospace}
table.acc a.acode:hover{color:var(--accent)}

.locs{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}
.locc{border:1px solid var(--line);border-radius:16px;background:var(--card);padding:14px 16px;text-decoration:none;color:var(--fg);display:flex;flex-direction:column;gap:6px}
.locc:hover{border-color:var(--accent)}.locc b{font-size:17px}.locc .cd{font-family:ui-monospace,monospace;font-size:12px;color:var(--muted)}
.locc small{color:var(--muted)}.locc .imgs{display:flex;gap:4px;margin-top:4px}.locc .imgs img,.locc .imgs i{width:38px;height:38px;border-radius:8px;object-fit:contain;
 background:color-mix(in srgb,var(--fg) 5%,var(--bg));font-style:normal;display:inline-flex;align-items:center;justify-content:center;font-size:20px}
.locnew{border:1.5px dashed var(--line);border-radius:16px;padding:14px 16px;display:flex;flex-direction:column;gap:8px}
.locnew input{width:100%;box-sizing:border-box}
.lgx{display:grid;gap:2px}.lgx .r{display:grid;grid-template-columns:44px minmax(0,1fr) auto;gap:12px;align-items:center;padding:8px 4px;border-bottom:1px solid var(--line)}
.lgx .r:last-child{border-bottom:0}.lgx .r[hidden]{display:none}.lgx .r .ic{font-size:24px;text-align:center}.lgx .r img,.lgx .r .ph{width:44px;height:44px;border-radius:8px;object-fit:contain;background:color-mix(in srgb,var(--fg) 5%,var(--bg))}
.lgx .r b a{color:var(--fg);text-decoration:none}.lgx .r b a:hover{color:var(--accent)}.lgx .r small{display:block;color:var(--muted);font-size:12.5px}
.lgx .r .tag{font-size:12.5px}.lgx .r:has(.zopen){background:color-mix(in srgb,var(--warn,#e0a800) 12%,transparent);border-radius:8px}.zopen{display:flex;gap:8px;align-items:center;flex-wrap:wrap;justify-content:flex-end}.lgx .r .zopen .btn.primary{background:var(--warn);color:#201500;border:0;font-weight:800}
@media (max-width:760px){.lgx .r:has(.zopen){flex-wrap:wrap}.lgx .r:has(.zopen)>.zopen{flex-basis:100%;justify-content:flex-start}}
.lgcard{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 18px;margin-bottom:16px}
.lgcard h2{margin-top:0}
.idbox{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:13px;color:var(--muted)}
.idbox code{font-size:15px;font-weight:800;color:var(--fg);background:color-mix(in srgb,var(--fg) 7%,transparent);border-radius:8px;padding:3px 10px}
.idbox button{min-height:0;padding:4px 10px;font-size:12.5px}
.lgform{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);gap:10px;align-items:end}
.lgform label{display:grid;gap:5px;font-size:13px;font-weight:700;color:var(--muted)}
.lgform .row{grid-column:1/-1;display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.ifacts{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:0 0 14px}
.ifacts div{border:1px solid var(--line);border-radius:14px;background:var(--card);padding:10px 14px}
.ifacts span{display:block;font-size:12px;color:var(--muted);font-weight:600}.ifacts b{font-size:18px}
.ifacts .lowv b{color:var(--warn)}.ifacts .outv b{color:var(--bad)}
.lgform.b3{grid-template-columns:repeat(3,minmax(0,180px))}.lgform.b3 input{width:100%;box-sizing:border-box}
.lgp{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:4px 14px}
.lgp .r{grid-template-columns:52px minmax(0,1fr) auto 170px 120px}.lgp .ga{text-align:right}.lgp .ga .btn{white-space:nowrap}.lgp .r[hidden]{display:none}
.lgp .r .pic{display:block;width:52px;height:52px}.lgp .r .pic img,.lgp .r .pic .ph,.lgp .r .pic .mos{width:52px;height:52px;border-radius:10px;object-fit:contain}
.lgp .nm b{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.lgp .nm .pid{font-size:11.5px;color:var(--muted);font-family:ui-monospace,monospace;font-weight:600}
.lgp .av{text-align:right}.lgp .av b{display:block;font-size:16px}.lgp .av small{display:block;color:var(--muted);font-size:12px}
.lgp .av.ok b{color:var(--ok)}.lgp .av.run b{color:var(--warn)}.lgp .av.gone b{color:var(--muted)}
.lgp .av small.opn{color:var(--warn);white-space:nowrap}
.lgp .nm .lgpills{color:inherit;text-decoration:none;display:flex;flex-wrap:wrap;gap:4px;margin-top:4px}.lgp .r.st-gone{opacity:.65}
@media (max-width:700px){.lgp{padding:2px 10px}.lgp .r{grid-template-columns:52px minmax(0,1fr) auto;gap:4px 10px}
 .lgp .r .pic{grid-row:span 2}.lgp .r .lo{grid-column:2;grid-row:2;justify-self:start;max-width:100%;min-width:0}.lgp .r .av{grid-column:3;grid-row:1/span 2}
 .lgp .r .ga{grid-column:2/-1;grid-row:3}.lgp .r .ga:empty{display:none}}
.lgcard .lgp{border:0;padding:0;background:none}.lgnote{margin:-6px 0 12px}
.lgx .r .pic{display:block;text-decoration:none}.lgx .r .pic>img,.lgx .r .pic>.ic{width:44px;height:44px;display:flex;align-items:center;justify-content:center}
.lgx .r small .neg{color:var(--bad);font-weight:700}
.lgedit summary{cursor:pointer;font-weight:700;color:var(--muted)}.lgedit[open] summary{margin-bottom:12px}
.lgedit summary code{font-size:12.5px}
.locc .go{margin-top:auto;font-size:13px;font-weight:700;color:var(--accent)}
.lgopen{font-weight:700;font-size:14px;white-space:nowrap}
.ihero{display:grid;grid-template-columns:220px minmax(0,1fr);gap:18px;align-items:start;margin:0 0 14px}
.iph{border:1px solid var(--line);border-radius:16px;background:var(--card);padding:10px;display:grid;gap:8px}
.iph img{width:100%;aspect-ratio:1;object-fit:cover;border-radius:12px;display:block;cursor:zoom-in}
.iph .none{aspect-ratio:1;border-radius:12px;display:flex;align-items:center;justify-content:center;font-size:64px;background:color-mix(in srgb,var(--fg) 5%,var(--bg))}
.iph form{margin:0;display:flex;gap:6px;flex-wrap:wrap}.iph .btn{flex:1;justify-content:center;min-height:0;padding:7px 10px;font-size:13.5px}
.iph input[type=file]{display:none}
.ihero .ifacts{margin:0}
@media (max-width:700px){.ihero{grid-template-columns:1fr}.iph{max-width:260px}}
@media (max-width:700px){
 table.acc tr{grid-template-columns:repeat(6,minmax(0,1fr))!important}
 table.acc td:nth-child(1){grid-column:span 1}table.acc td:nth-child(1):before,table.acc td:nth-child(9):before{display:none}
 table.acc td:nth-child(2){grid-column:span 5}table.acc td:nth-child(3),table.acc td:nth-child(4),table.acc td:nth-child(5),table.acc td:nth-child(6){grid-column:span 3}
 table.acc td:nth-child(7){grid-column:span 2}table.acc td:nth-child(8){grid-column:span 3}table.acc td:nth-child(9){grid-column:span 1;align-self:end}
 table.acc td.nm{min-width:0}table.acc .pk input{width:auto;flex:1 1 0;min-width:0}table.acc .zg input{width:auto;flex:1 1 0;min-width:0}
 table.acc input.num{width:100%}table.acc .lacc{max-width:100%}
 .lgbar .chs{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;max-width:100%}.lgbar .chs button{white-space:nowrap}
 .kpis{grid-template-columns:repeat(2,minmax(0,1fr))!important}}
@media (max-width:700px){.lgform.b3{grid-template-columns:1fr 1fr}.lgform{grid-template-columns:1fr}.lgtabs{display:flex}.lgtabs a{flex:1;text-align:center;padding:8px 6px;white-space:nowrap}}
"""

TABS_JS = """
document.querySelectorAll('.lgbar').forEach(bar=>{const s=bar.querySelector('input[type=search]'),rows=[...document.querySelectorAll('table.acc tbody tr:not(.new),.accg .gc,.lgp .r,.lgx.la .r')],none=document.querySelector('.lgnone');
  const open=bar.querySelector('.lgopen');let g=null,l=null;
  function apply(){const q=(s.value||'').trim().toLowerCase();rows.forEach(r=>{r.hidden=!!((q&&!r.dataset.n.includes(q))||(g!==null&&r.dataset.g!==g)||(l!==null&&r.dataset.l!==l))});
    if(none)none.hidden=rows.some(r=>!r.hidden);
    // Ein Lagerort gewählt: Link zur Seite mit allem, was dort liegt
    if(open){open.hidden=!l;if(l)open.href='loc?id='+encodeURIComponent(l)}}
  s.addEventListener('input',apply);
  bar.querySelectorAll('.chs').forEach(ch=>ch.addEventListener('click',ev=>{const b=ev.target.closest('button');if(!b)return;
    ch.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));
    const v=b.dataset.v===undefined?null:b.dataset.v;if(ch.dataset.k==='g')g=v;else l=v;apply()}));
  // Vorauswahl aus der Adresse, z. B. storage?tab=drucke&f=free (Link „Vorrat“ in der Druckliste)
  const P=new URLSearchParams(location.search);
  bar.querySelectorAll('.chs').forEach(ch=>{const v=P.get(ch.dataset.k==='g'?'f':'l');if(v===null)return;
    const b=[...ch.querySelectorAll('button[data-v]')].find(x=>x.dataset.v===v);if(b)b.click()})});
document.querySelectorAll('a.abs').forEach(a=>{const u=new URL(a.href);a.textContent=u.pathname+u.search});
document.querySelectorAll('[data-copy]').forEach(b=>b.addEventListener('click',()=>{try{navigator.clipboard.writeText(b.dataset.copy);
  const o=b.textContent;b.textContent=_t("Kopiert");setTimeout(()=>b.textContent=o,1200)}catch(_){}}));
"""


def _kpis(store: Store, accs: list[dict[str, Any]], locs: list[dict[str, Any]]) -> str:
    from .extras import low_stock

    value = sum(max(a.get("stock") or 0, 0) * (a.get("unit_price") or 0) for a in accs)
    low = low_stock(store)
    return (f'<div class="kpis"><div class="kpi"><span>🧰 {t("Zubehör")}</span><b>{tn(len(accs), "{n} Artikel", "{n} Artikel")}</b>'
            f'<small>{t("{n} Gruppen", n=len({a["grp"] for a in accs if a.get("grp")}))}</small></div>'
            f'<div class="kpi run"><span>{t("Lagerwert Zubehör")}</span><b class="calc">{fmt_num(value, 2, "€")}</b><small>{t("Bestand × Stückpreis")}</small></div>'
            f'<div class="kpi"><span>{t("Bald nachkaufen")}</span><b>{len(low)}</b><small>{e(", ".join(a["name"] for a in low[:3]))}</small></div>'
            f'<div class="kpi"><span>📦 {t("Lagerorte")}</span><b>{len(locs)}</b><small>{t("{n} Drucke eingelagert", n=sum(r["n_jobs"] for r in locs))}</small></div></div>')


def _print_row(store: Store, j: dict[str, Any], here: bool = False, full: dict[str, Any] | None = None) -> str:
    """Eine Zeile eingelagerter Druck: Bild, Name, Lagerort, verfügbar, „Abgeben …“ bei Vorrat.

    ``here`` = auf der Seite des Lagerorts (Chip zeigt dann nur „Verschieben“ statt des Ortsnamens als Link).
    """
    from .pages import _pid, _thumb, mosaic
    from .split import give_config, stock_text, stock_value, unit_word

    proj = j.get("kind") == "project"
    pic = mosaic(j.get("_kids") or store.children([j["id"]]).get(j["id"], [])) if proj else _thumb(j)
    sub = [fmt_date(j.get("start_ts"), "date") if j.get("start_ts") else ""]
    if j.get("split"):
        sub.append(t("{n} gedruckt", n=unit_word(j, j["_stock"]["total"])))
    elif (j.get("quantity") or 1) > 1:
        sub.append(t("{n} Stk.", n=j["quantity"]))
    if j.get("customer_name") and not j.get("split"):
        sub.append("👤 " + j["customer_name"])
    if j.get("is_scrap"):
        sub.append("⚠ " + t("Fehldruck"))
    if j["_status"] == "free":
        avail = stock_text(j, short=True) if j.get("split") else unit_word(j, j["_free"])
        big, small, cls = avail, t("verfügbar"), "ok"
    elif j["_status"] == "cust":
        big, small, cls = unit_word(j, j["_open"]), t("für Kunden"), "run"
    else:
        big, small, cls = "–", t("übergeben") if not j.get("is_scrap") else t("nicht verfügbar"), "gone"
    extra = (f'<small class="opn">{t("+ {n} für Kunden", n=unit_word(j, j["_open"]))}</small>'
             if j["_status"] == "free" and j["_open"] else "")
    pill_html = ""
    if full is not None:
        # Zahlung/Übergabe direkt hier, gleiche Menüs wie in der Druckliste
        from .pages import customer_badges
        pills = customer_badges({**full, "_shares": j["_shares"]} if j.get("split") else full)
        if not pills and full.get("in_order"):
            # Wird über den Auftrag abgerechnet: dorthin führen statt nichts zu zeigen
            pill_html = (f'<a class="lgpills" href="order?id={int(full["in_order"])}">'
                         f'<span class="bdg">📋 {t("Zahlung im Auftrag")}</span></a>')
        if pills:
            # Aufgeteilt: Zusammenfassung aller Anteile, antippen öffnet die Aufteilung (wie in der Druckliste)
            pill_html = (f'<a class="lgpills" href="job?id={j["id"]}#split">{pills}</a>' if j.get("split")
                      else f'<span class="lgpills">{pills}</span>')
    give = ""
    if j["_status"] == "free" and not j.get("split") and store.can_give_unsplit(j):
        # Noch nicht aufgeteilt, ohne Kunde: alles ist Vorrat (beim Abgeben wird still aufgeteilt)
        kids = (j.get("_kids") or store.children([j["id"]]).get(j["id"], [])) if j.get("kind") == "project" else []
        j = {**j, "_kids": kids, "_stock": store.stock(j, [], kids if j.get("kind") == "project" else None)}
    if j.get("_stock") and j["_status"] == "free":
        val = stock_value(j, j.get("_kids") or [])
        if val:
            extra += f'<small class="calc">{t("Wert {v}", v=fmt_num(val, 2, "€"))}</small>'
        cfg = json.dumps(give_config(store, j, j.get("_kids") or [], projects=False), ensure_ascii=False)
        give = f'<button type="button" class="btn sm primary spgive" data-give="{e(cfg)}">↗ {t("Abgeben …")}</button>'
    hay = " ".join(x for x in (j.get("task_name"), code_label(j.get("code")), j.get("location_name"), j.get("customer_name"),
                                 j.get("project_title"), *(s.get("customer_name") for s in j.get("_shares") or [])) if x).casefold()
    href = f'job?id={j["id"]}' + ("#split" if j.get("split") else "")
    chip = _here_chip(j) if here else loc_chip(j, "tag")
    return (f'<div class="r st-{j["_status"]}" data-n="{e(hay)}" data-g="{j["_status"]}" data-l="{j.get("location_id") or ""}">'
            f'<a class="pic" href="{href}">{pic}</a>'
            f'<div class="nm"><b><a href="{href}">{"📦 " if proj else ""}{e(j.get("task_name") or "–")}</a>{_pid(j)}</b>'
            f'<small>{e(" · ".join(x for x in sub if x))}</small>{pill_html}</div>'
            f'<span class="lo">{chip}</span>'
            f'<div class="av {cls}"><b>{e(big)}</b><small>{e(small)}</small>{extra}</div>'
            f'<span class="ga">{give}</span></div>')


def _prints_tab(store: Store, locs: list[dict[str, Any]]) -> str:
    """Tab „Drucke“: Heimat des Vorrats. Eingelagerte Drucke mit Suche, Filter nach Stand und Lagerort,
    verfügbarer Stückzahl und „Abgeben …“ für Vorrat (früher Ansicht „Vorrat“ der Druckliste)."""
    items = stored_prints(store)
    if not items:
        return (f'<p class="muted">{t("Noch keine Drucke im Lager. Einen Lagerort bekommt ein Druck über den Chip „📦 Lagerort“ auf der Detailseite "
                "oder für mehrere Drucke über „Auswählen“ in der Druckliste. Was beim Aufteilen keinem Kunden "
                "zugeordnet wird, erscheint hier automatisch als Vorrat.")}</p>')
    n = {k: sum(1 for r in items if r["_status"] == k) for k in ("free", "cust", "gone")}
    sch = (f'<span class="chs" data-k="g"><button type="button" class="on">{t("Alle")} ({len(items)})</button>'
           f'<button type="button" data-v="free">✅ {t("Verfügbar")} ({n["free"]})</button>'
           + (f'<button type="button" data-v="cust">👤 {t("Für Kunden")} ({n["cust"]})</button>' if n["cust"] else "")
           + (f'<button type="button" data-v="gone">{t("Übergeben")} ({n["gone"]})</button>' if n["gone"] else "") + '</span>')
    used = [r for r in locs if any(i.get("location_id") == r["id"] for i in items)]
    lch = (f'<span class="chs" data-k="l"><button type="button" class="on">{t("Alle Orte")}</button>'
           + "".join(f'<button type="button" data-v="{r["id"]}">📦 {e(r["name"])}</button>' for r in used)
           + (f'<button type="button" data-v="">{t("ohne Ort")}</button>' if any(not i.get("location_id") for i in items) else "")
           + '</span>')
    want = [r["id"] for r in items if r["_status"] == "cust" or r.get("_open")]
    full = {r["id"]: r for r in store.list_jobs(limit=len(want) or 1, ids=want)} if want else {}
    rows = "".join(_print_row(store, j, full=full.get(j["id"])) for j in items)
    return f"""<div class="lgbar"><input type="search" placeholder="{e(t("Drucke suchen … (Name, PL-ID, Kunde, Lagerort)"))}" autocomplete="off">{sch}{lch}
<a class="lgopen" hidden href="#">{t("Alles an diesem Ort ansehen →")}</a></div>
<p class="muted">{t("Alle Drucke mit Lagerort und alles im Vorrat. „Verfügbar“ = frei, also nicht für einen Kunden reserviert (nach dem Aufteilen der Rest im Vorrat, ohne Kunde oder mit „Keine Abrechnung“ die ganze Stückzahl). „Abgeben“ gibt Stück aus dem Vorrat an einen Kunden, in einen Auftrag oder bucht sie aus. Der Ortsname im Chip öffnet den Lagerort, „▾“ verschiebt.")}</p>
<div class="lgx lgp">{rows}</div><p class="muted lgnone" hidden>{t("Nichts gefunden.")}</p>"""


def _acc_gallery(accs: list[dict[str, Any]]) -> str:
    """Zubehör als Galerie: großes Foto, Bestand als Pille, Knöpfe für Seite und Etikett (B1)."""
    cards = ""
    for a in accs:
        stock = a.get("stock") or 0
        free = stock - (a.get("reserved") or 0)
        cls = "out" if stock <= 0 else "low" if a.get("warn_at") is not None and free <= a["warn_at"] else ""
        href = f'item?c={e(a.get("code") or "")}'
        pic = (f'<img src="images/{e(a["image"])}" alt="" loading="lazy">' if a.get("image")
               else f'<span class="big">{e(a.get("icon") or "🔹")}</span>')
        sub = " · ".join(x for x in (a.get("grp") or "", f'📦 {a["loc_name"]}' if a.get("loc_name") else "") if x)
        res = f' · {t("{n} reserviert", n=fmt_input(round(a["reserved"], 2)))}' if a.get("reserved") else ""
        lab = (b1_button([f"export/item/{a['code']}.png?size=t&dpi=203"], t("Etikett"), "btn sm") if a.get("code") else "")
        cards += (f'<div class="gc" data-n="{e((a.get("name") or "").casefold() + " " + (a.get("grp") or "").casefold())}" '
                  f'data-g="{e(a.get("grp") or "")}" data-l="{a.get("location_id") or ""}">'
                  f'<a class="gp" href="{href}">{pic}<span class="pill {cls}">{e(fmt_input(round(stock, 2)))}</span></a>'
                  f'<div class="gb"><b><a href="{href}">{e(a["name"])}</a></b><small>{e(sub)}</small>'
                  f'<small>{t("{n} auf Lager", n=fmt_input(round(stock, 2)))}{res}</small>'
                  f'<div class="ga">{lab}<a class="btn sm" href="{href}">{t("Öffnen")}</a></div></div></div>')
    new = f'<p class="muted"><a href="storage?view=tabelle#neu">＋ {t("Neues Zubehör")}</a> · {t("Zugang und Preise bearbeitest du in der Tabelle oder auf der Seite des Artikels.")}</p>'
    return (f'<div class="accbar" style="margin-bottom:6px"><a class="btn" href="export/zubehoer.pdf" target="_blank" rel="noopener">🏷 {t("Alle Etiketten (PDF)")}</a>'
            + b1_button([f"export/item/{a['code']}.png?size=t&dpi=203" for a in accs if a.get("code")], t("Alle auf Niimbot B1 drucken"))
            + f'</div><div class="accg">{cards}</div><p class="muted lgnone" hidden>{t("Nichts gefunden.")}</p>{new}')


def page_storage(store: Store, tab: str | None, saved: str | None, view: str | None = None) -> str:
    from .extras import SETTINGS_CSS, accessories, inventory_rows
    from .pages import ACT_CSS, ACT_JS, BDG_CSS, KPICK_CSS, KPICK_JS, MOS_CSS, customer_picker
    from .split import SPLIT_CSS, SPLIT_JS, projects_data, stock_kpis
    from .ui import layout, page_head

    accs = accessories(store)
    locs = locations(store)
    tab = tab if tab in ("orte", "drucke") else "zubehoer"
    banner = f'<div class="banner">{t("Gespeichert.")}</div>' if saved else ""
    tabs = (f'<nav class="lgtabs"><a href="storage" class="{"on" if tab == "zubehoer" else ""}">🧰 {t("Zubehör")}</a>'
            f'<a href="storage?tab=drucke" class="{"on" if tab == "drucke" else ""}">🧩 {t("Drucke & Vorrat")}</a>'
            f'<a href="storage?tab=orte" class="{"on" if tab == "orte" else ""}">📦 {t("Lagerorte")}</a></nav>')
    kpis = _kpis(store, accs, locs)
    if tab == "zubehoer":
        # Handlungsbedarf oben (Designsprache): offene Montagen (reserviert, aber noch nicht abgebucht) und fehlender Bestand
        pend = [(a, sum(1 for x in item_uses(store, a["id"]) if item_open_left(x) > 1e-9)) for a in accs if (a.get("reserved") or 0) > 0]
        pend = [(a, n) for a, n in pend if n]
        todo = ""
        if pend:
            n_jobs = sum(n for _, n in pend)
            todo += (f'<div class="dstep todo"><span class="mi">🔧</span><div class="mt"><b>{e(tn(n_jobs, "{n} Druck wartet auf „Montiert“", "{n} Drucke warten auf „Montiert“"))}</b>'
                     f'<small>{e(t("Betrifft: {names}. Erst „Montiert“ nimmt das Zubehör vom Bestand.", names=", ".join(a["name"] for a, _ in pend[:4])))}</small></div>'
                     f'<a class="big" href="item?c={e(pend[0][0]["code"])}#uses">{e(t("Jetzt montieren"))}</a></div>')
        short = [a for a in accs if (a.get("stock") or 0) < 0]
        if short:
            todo += (f'<div class="dstep todo"><span class="mi">🛒</span><div class="mt"><b>{e(t("{n} Artikel fehlen im Bestand", n=len(short)))}</b>'
                     f'<small>{e(", ".join(a["name"] for a in short[:4]))}</small></div>'
                     f'<a class="big" href="item?c={e(short[0]["code"])}#zugang">{e(t("Zugang buchen"))}</a></div>')
        kpis += f'<div class="dsteps">{todo}</div>' if todo else ""
        groups = sorted({a["grp"] for a in accs if a.get("grp")}, key=str.casefold)
        gch = (f'<span class="chs" data-k="g"><button type="button" class="on">{t("Alle Gruppen")}</button>'
               + "".join(f'<button type="button" data-v="{e(g)}">{e(g)}</button>' for g in groups) + '</span>') if groups else ""
        used = [r for r in locs if r["n_acc"]]
        lch = (f'<span class="chs" data-k="l"><button type="button" class="on">{t("Alle Orte")}</button>'
               + "".join(f'<button type="button" data-v="{r["id"]}">📦 {e(r["name"])}</button>' for r in used)
               + f'<button type="button" data-v="">{t("ohne Ort")}</button></span>') if used else ""
        gallery = view != "tabelle"
        vsw = (f'<span class="chs vsw"><a class="btn sm{" primary" if gallery else ""}" href="storage">▦ {t("Galerie")}</a>'
               f'<a class="btn sm{"" if gallery else " primary"}" href="storage?view=tabelle">☰ {t("Tabelle")}</a></span>')
        content = f"""<form method="post" action="storage" class="settings">
<div class="lgbar"><input type="search" placeholder="{e(t("Zubehör suchen …"))}" autocomplete="off">{vsw}{gch}{lch}
<a class="lgopen" hidden href="#">{t("Alles an diesem Ort ansehen →")}</a></div>
<p class="muted">{t("Preis pro Stück = Packungspreis ÷ Menge. Zugeordnetes Zubehör ist reserviert, vom Bestand abgebucht wird es beim Montieren (oder bei der Übergabe). Zugang = neue Packung gekauft: Menge und Preis eintragen, der Stückpreis wird gemittelt. Ein Foto bekommt ein Artikel auf seiner eigenen Seite (Kennung A-… antippen).")}</p>
{_acc_gallery(accs) if gallery else inventory_rows(store)}
<p class="muted">{t("Geänderte Preise gelten gleich für alle Drucke (werden neu berechnet).")}</p></form>"""
    elif tab == "drucke":
        kpis = stock_kpis(store)
        content = _prints_tab(store, locs) + projects_data(store)
    else:
        cards = ""
        for r in locs:
            shown = jobs_at(store, r["id"])[:4]
            imgs = "".join(f'<img src="images/{e(j.get("image") or j.get("kid_image"))}" alt="" loading="lazy">'
                           if j.get("image") or j.get("kid_image") else "<i>🧩</i>" for j in shown)
            here = [a for a in accs if a.get("location_id") == r["id"]][:6 - len(shown)]
            imgs += "".join(f'<img class="aph" src="images/{e(a["image"])}" alt="" loading="lazy">' if a.get("image")
                            else f'<i>{e(a.get("icon") or "🔹")}</i>' for a in here)
            sub = " · ".join(x for x in (tn(r["n_acc"], "{n} Zubehör", "{n} Zubehör") if r["n_acc"] else "",
                                         tn(r["n_jobs"], "{n} Druck", "{n} Drucke") if r["n_jobs"] else "") if x) or t("leer")
            cards += (f'<a class="locc" href="loc?c={e(r["code"])}"><b>📦 {e(r["name"])}</b><span class="cd">{LOC_PREFIX}{e(r["code"])}</span>'
                      + (f'<small>{e(r["note"])}</small>' if r.get("note") else "")
                      + f'<small>{e(sub)}</small>' + (f'<span class="imgs">{imgs}</span>' if imgs else "")
                      + f'<span class="go">{t("Inhalt ansehen →")}</span></a>')
        cards += (f'<form class="locnew" method="post" action="storage/locations"><b>＋ {t("Neuer Lagerort")}</b>'
                  f'<input name="name" maxlength="80" required placeholder="{e(t("z. B. Kiste 3, Regal oben"))}">'
                  f'<input name="note" maxlength="200" placeholder="{e(t("Notiz (optional)"))}">'
                  f'<button class="btn primary">{t("Anlegen")}</button></form>')
        labels = (f'<p class="lgact"><a class="btn" href="export/lagerorte.pdf" target="_blank" rel="noopener">🏷 {t("Alle Etiketten (PDF)")}</a>'
                  f'{b1_button([f"export/loc/{r["code"]}.png?size=t&dpi=203" for r in locs], t("Alle auf Niimbot B1 drucken"))} '
                  f'<span class="muted">{t("QR-Code am Lagerort scannen öffnet „Was nimmst du raus?“.")}</span></p>') if locs else ""
        content = (f'<p class="muted">{t("Lagerorte gelten für Zubehör und für fertige Drucke (z. B. Vorrat). Antippen zeigt alles, was dort liegt. Zuweisen geht über den Chip „📦 Lagerort“ im Inventar, auf der Detailseite eines Drucks, im Tab „Drucke & Vorrat“ oder für mehrere Drucke über „Auswählen“. Jeder Lagerort hat eine feste Kennung (L-…) und eine eigene Seite.")}</p>'
                   f'{labels}<div class="locs">{cards}</div>')
    body = (f'<style>{SETTINGS_CSS}{KPICK_CSS}{MOS_CSS}{LOC_CSS}{STORAGE_CSS}{(SPLIT_CSS + BDG_CSS + ACT_CSS) if tab == "drucke" else ""}</style>{banner}'
            f'{page_head(t("Lager"))}{kpis}{tabs}{content}{picker_data(store)}'
            + (customer_picker(store.customers()) if tab == "drucke" else ""))
    js = KPICK_JS + LPICK_JS + (LPICK_RELOAD_JS + SPLIT_JS + ACT_JS + "bindAct(()=>location.reload());" if tab == "drucke" else "") + TABS_JS
    return layout(t("Lager"), "storage", body + B1_LIB, js + B1_JS)


def _id_box(prefix: str, code: str, kind: str) -> str:
    link = f"{kind}?c={code}"
    return (f'<div class="idbox">{t("Kennung")} <code>{prefix}{e(code)}</code>'
            f'<button type="button" class="btn" data-copy="{prefix}{e(code)}">{t("Kopieren")}</button>'
            f'<span>{t("Feste Adresse: {link} (bleibt gleich, auch wenn sich der Name ändert)", link=f"<a class=abs href={link}>{link}</a>")}</span></div>')


def page_location(store: Store, loc: dict[str, Any], saved: str | None) -> str:
    """Seite eines Lagerorts: alles, was dort liegt (Zubehör mit Foto und Drucke mit verfügbarer Stückzahl)."""
    from .extras import SETTINGS_CSS, accessories
    from .pages import KPICK_CSS, KPICK_JS, MOS_CSS, customer_picker
    from .split import SPLIT_CSS, SPLIT_JS, projects_data
    from .ui import layout

    lid = loc["id"]
    accs = [a for a in accessories(store) if a.get("location_id") == lid]
    prints = [j for j in stored_prints(store) if j.get("location_id") == lid]
    banner = f'<div class="banner">{t("Gespeichert.")}</div>' if saved else ""
    arows = ""
    for a in accs:
        stock, res = a.get("stock") or 0, a.get("reserved") or 0
        warn = f' · <span class="neg">{t("fehlt für reservierte Stück")}</span>' if stock < 0 else ""
        arows += (f'<div class="r" data-n="{e((a.get("name") or "").casefold() + " " + (a.get("grp") or "").casefold())}">'
                  f'<a href="item?c={e(a["code"])}" class="pic">{acc_pic(a)}</a><div><b><a href="item?c={e(a["code"])}">{e(a["name"])}</a></b>'
                  f'<small>{t("{n} auf Lager", n=fmt_input(round(stock, 2)))}'
                  f'{" · " + t("{n} reserviert", n=fmt_input(round(res, 2))) if res else ""}{" · " + e(a["grp"]) if a.get("grp") else ""}{warn}</small></div>'
                  f'<span>{_acc_move(a, here=True)}</span></div>')
    jrows = "".join(_print_row(store, j, here=True) for j in prints)
    n_free = sum(1 for j in prints if j["_status"] == "free")
    summary = " · ".join(x for x in (tn(len(accs), "{n} Zubehör", "{n} Zubehör") if accs else "",
                                     tn(len(prints), "{n} Druck", "{n} Drucke") if prints else "",
                                     t("{n} davon verfügbar", n=n_free) if prints else "") if x) or t("leer")
    search = (f'<div class="lgbar"><input type="search" placeholder="{e(t("Hier suchen …"))}" autocomplete="off"></div>'
              if len(accs) + len(prints) > 6 else "")
    body = f"""<style>{SETTINGS_CSS}{KPICK_CSS}{MOS_CSS}{LOC_CSS}{STORAGE_CSS}{SPLIT_CSS}</style>{banner}
<p><a href="storage?tab=orte">← {t("Lagerorte")}</a></p>
<div class="lghead"><h1>📦 {e(loc["name"])}</h1><span class="muted">{e(summary)}</span></div>
{f'<p class="muted lgnote">{e(loc["note"])}</p>' if loc.get("note") else ""}
<p class="lgact"><a class="btn primary" href="loc?c={e(loc["code"])}&amp;scan=1">▣ {t("Entnehmen")}</a>
<a class="btn" href="#etikett" onclick="document.getElementById('etikett').open=true">🏷 {t("Etikett")}</a>{b1_button([f"export/loc/{loc['code']}.png?size=t&dpi=203"])}</p>
{search}
<div class="lgcard"><h2>🧩 {t("Drucke hier")} <small class="muted">({len(prints)})</small></h2>
{f'<div class="lgx lgp in">{jrows}</div>' if jrows else f'<p class="muted">{t("Keine Drucke an diesem Ort. Zuweisen über den Chip „📦 Lagerort“ auf der Detailseite oder im Lager unter „Drucke & Vorrat“.")}</p>'}</div>
<div class="lgcard"><h2>🧰 {t("Zubehör hier")} <small class="muted">({len(accs)})</small></h2>
{f'<div class="lgx la">{arows}</div>' if arows else f'<p class="muted">{t("Kein Zubehör an diesem Ort.")}</p>'}</div>
<p class="muted lgnone" hidden>{t("Nichts gefunden.")}</p>
<details class="lgcard lgedit" id="etikett"><summary>🏷 {t("Etikett mit QR-Code")}</summary>
<p class="muted">{t("Zum Aufkleben an den Lagerort. Der QR-Code öffnet „Was nimmst du raus?“ (Adresse unter Einstellungen → Bon & PDF → „Adresse für QR-Codes“).")}</p>
<div class="lglab"><img class="tg" src="export/loc/{e(loc["code"])}.png?size=t" alt="" loading="lazy"><img src="export/loc/{e(loc["code"])}.png" alt="" loading="lazy"><img class="sm" src="export/loc/{e(loc["code"])}.png?size=s" alt="" loading="lazy">
<div class="row">{b1_button([f"export/loc/{loc['code']}.png?size=t&dpi=203"], cls="btn primary")}<a class="btn" href="export/loc/{e(loc["code"])}.png?size=t&amp;dl=1">⬇ 40 × 30 mm (PNG)</a><a class="btn" href="export/loc/{e(loc["code"])}.png?dl=1">⬇ {t("Groß (PNG)")}</a><a class="btn" href="export/loc/{e(loc["code"])}.png?size=s&amp;dl=1">⬇ {t("Schmal (PNG)")}</a>
<a class="btn" href="export/lagerorte.pdf?ids={lid}" target="_blank" rel="noopener">⬇ PDF (A4)</a></div></div></details>
<details class="lgcard lgedit"><summary>{t("Lagerort bearbeiten")} · <code>{LOC_PREFIX}{e(loc["code"])}</code></summary>
{_id_box(LOC_PREFIX, loc["code"], "loc")}
<form method="post" action="storage/locations" class="lgform" style="margin-top:12px"><input type="hidden" name="id" value="{lid}">
<label>{t("Name")}<input name="name" value="{e(loc["name"])}" maxlength="80" required></label>
<label>{t("Notiz")}<input name="note" value="{e(loc.get("note") or "")}" maxlength="200" placeholder="{e(t("z. B. Keller, linkes Regal"))}"></label>
<div class="row"><button class="btn primary">{t("Speichern")}</button><span class="sp" style="flex:1"></span>
<button class="btn danger" name="delete" value="1" formnovalidate onclick="return confirm({e(json.dumps(t("Lagerort löschen? Zubehör und Drucke darin sind danach ohne Lagerort.")))})">🗑 {t("Löschen")}</button></div></form></details>
{picker_data(store)}{projects_data(store)}{customer_picker(store.customers())}"""
    return layout(loc["name"], "storage", body + B1_LIB, KPICK_JS + LPICK_JS + LPICK_RELOAD_JS + MOVE_JS + SPLIT_JS + TABS_JS + B1_JS)


def _acc_move(a: dict[str, Any], here: bool = False) -> str:
    """Chip zum Verschieben eines Zubehörs (speichert sofort), gleicher Stil wie bei Drucken."""
    cur = a.get("location_id") or ""
    data = f'data-aid="{a["id"]}" data-cur="{cur}" data-lname="{e(a.get("name") or "")}"'
    if here:
        return f'<span role="button" tabindex="0" class="tag kset amove" {data}>⇄ {t("Verschieben")}</span>'
    if a.get("loc_name") and cur:
        return loc_split(cur, a["loc_name"], f'amove" {data}')
    return f'<span role="button" tabindex="0" class="tag kchip lnone amove" {data}>📦 {t("＋ Lagerort")}</span>'


MOVE_JS = """
// Zubehör verschieben: speichert sofort und lädt neu
document.addEventListener('click',ev=>{const c=ev.target.closest('.amove');if(!c)return;ev.preventDefault();ev.stopPropagation();
  LP.open(c,{ids:[],title:c.dataset.lname,cur:c.dataset.cur,onpick:async fd=>{fd.append('acc',c.dataset.aid);
    await fetch('api/locations/assign',{method:'POST',body:fd});const u=new URL(location.href);u.searchParams.set('saved','1');location.replace(u)}})},true);
"""


def page_item(store: Store, a: dict[str, Any], saved: str | None, scan: bool = False) -> str:
    from .extras import SETTINGS_CSS, need, tip
    from .pages import KPICK_CSS, KPICK_JS
    from .ui import layout

    aid = a["id"]
    res = sum(max(need(x, x.get("quantity") or 1) - (x.get("used") or 0), 0) for x in item_uses(store, aid))
    stock = a.get("stock") or 0
    free = stock - res
    cls = "outv" if stock <= 0 else "lowv" if a.get("warn_at") is not None and free <= a["warn_at"] else ""
    banner = (f'<div class="banner">{t("Entnommen. Jetzt {n} auf Lager.", n=fmt_input(round(a.get("stock") or 0, 2)))}</div>'
              if saved == "took" else f'<div class="banner">{t("Gespeichert.")}</div>' if saved else "")
    buy = (f' · <a href="{e(a["url"])}" target="_blank" rel="noopener">🛒 {t("Kauflink öffnen")}</a>'
           if a.get("url") and str(a["url"]).startswith(("http://", "https://")) else "")
    facts = (f'<div class="ifacts"><div class="{cls}"><span>{t("Bestand")}</span><b>{fmt_input(round(stock, 2))}</b></div>'
             f'<div><span>{t("reserviert")}{tip(t("Dem Druck zugeordnet, aber noch nicht als montiert gebucht."))}</span><b>{fmt_input(round(res, 2))}</b></div>'
             f'<div class="{cls}"><span>{t("frei")}{tip(t("Bestand minus reserviert: so viel ist wirklich noch verfügbar."))}</span><b>{fmt_input(round(free, 2))}</b></div>'
             f'<div><span>{t("Preis pro Stück")}</span><b>{fmt_num(a.get("unit_price"), 3, "€")}</b></div>'
             f'<div><span>{t("Warnen ab")}</span><b>{fmt_input(a.get("warn_at")) or "–"}</b></div></div>')
    uses = ""
    all_uses = sorted(item_uses(store, aid), key=lambda x: item_open_left(x) <= 1e-9)  # offene zuerst, sonst neueste zuerst
    n_open = sum(1 for x in all_uses if item_open_left(x) > 1e-9)
    for x in all_uses[:20]:
        pic = f'<img src="images/{e(x["image"])}" alt="" loading="lazy">' if x.get("image") else '<div class="ph"></div>'
        n = need(x, x.get("quantity") or 1)
        left = item_open_left(x)
        if left > 1e-9:
            state = (f'<form method="post" action="api/jobs/{x["job_id"]}/mounted?back=item?c={e(a.get("code") or "")}" class="zopen">'
                     f'<span class="tag lowv">{t("{n} noch nicht montiert", n=fmt_input(round(left, 2)))}</span>'
                     f'<button class="btn primary sm" name="mounted" value="{x.get("quantity") or 1}" '
                     f'title="{e(t("Bucht diesen Druck als montiert: alles Zubehör daran geht vom Bestand ab."))}">✓ {t("Montiert")}</button></form>')
        else:
            state = f'<span class="muted">✓ {t("montiert")}</span>'
        uses += (f'<div class="r">{pic}<div><b><a href="job?id={x["job_id"]}">{e(x.get("task_name") or "–")}</a></b>'
                 f'<small>{e(fmt_date(x.get("start_ts"), "date"))} · {e(code_label(x.get("code")))} · {t("{n} Stk.", n=fmt_input(round(n, 2)))}</small></div>'
                 f'{state}</div>')
    steps = ""
    if n_open:
        steps += (f'<div class="dstep todo"><span class="mi">🔧</span><div class="mt"><b>{e(tn(n_open, "{n} Druck wartet auf „Montiert“", "{n} Drucke warten auf „Montiert“"))}</b>'
                  f'<small>{e(t("Reserviert = dem Druck zugeordnet, aber noch nicht als montiert gebucht. Erst „Montiert“ nimmt die Stück vom Bestand. Nicht gebraucht? Im Druck beim Zubehör mit ✕ entfernen."))}</small></div>'
                  f'<a class="big" href="#uses">{e(t("Zu den Drucken"))}</a></div>')
    if free < 0:
        steps += (f'<div class="dstep todo"><span class="mi">🛒</span><div class="mt"><b>{e(t("{n} fehlen", n=fmt_input(round(-free, 2))))}</b>'
                  f'<small>{e(t("Es sind mehr Stück reserviert oder gebraucht, als auf Lager sind."))}</small></div>'
                  f'<a class="big" href="#zugang">{e(t("Zugang buchen"))}</a></div>')
    elif a.get("warn_at") is not None and free <= a["warn_at"]:
        steps += (f'<div class="dstep todo"><span class="mi">🛒</span><div class="mt"><b>{e(t("Bald nachbestellen"))}</b>'
                  f'<small>{e(t("Frei: {n}, Warnschwelle: {w}", n=fmt_input(round(free, 2)), w=fmt_input(a["warn_at"])))}</small></div>'
                  f'<a class="big" href="#zugang">{e(t("Zugang buchen"))}</a></div>')
    explain = ""
    steps = f'<div class="dsteps">{steps}</div>' if steps else ""
    if a.get("image"):
        pic = f'<a href="images/{e(a["image"])}" target="_blank" rel="noopener"><img src="images/{e(a["image"])}" alt="{e(a["name"])}"></a>'
        drop = (f'<button class="btn" name="remove" value="1" formnovalidate '
                f'onclick="return confirm({e(json.dumps(t("Foto entfernen?")))})" title="{e(t("Foto entfernen"))}">🗑</button>')
    else:
        pic, drop = f'<div class="none">{e(a.get("icon") or "🔹")}</div>', ""
    photo = (f'<div class="iph">{pic}<form method="post" action="storage/item/photos" enctype="multipart/form-data">'
             f'<input type="hidden" name="id" value="{aid}">'
             f'<label class="btn">📷 {t("Foto ändern") if a.get("image") else t("Foto hinzufügen")}'
             f'<input type="file" name="photo" accept="image/*" onchange="this.form.submit()"></label>{drop}</form></div>')
    labels = (f'<div class="lgcard"><h2>🏷 {t("Etikett mit QR-Code")}</h2><div class="lglab">'
              f'<img class="tg" src="export/item/{e(a["code"])}.png?size=t" alt="" loading="lazy"><img src="export/item/{e(a["code"])}.png" alt="" loading="lazy">'
              f'<div class="row">{b1_button([f"export/item/{a["code"]}.png?size=t&dpi=203"], cls="btn primary")}<a class="btn" href="export/item/{e(a["code"])}.png?size=t&amp;dl=1">⬇ 40 × 30 mm (PNG)</a><a class="btn" href="export/item/{e(a["code"])}.png?dl=1">⬇ {t("Etikett (PNG)")}</a>'
              f'<a class="btn" href="export/zubehoer.pdf?ids={aid}" target="_blank" rel="noopener">⬇ PDF (A4)</a>'
              f'<a class="btn" href="export/zubehoer.pdf" target="_blank" rel="noopener">{t("Alle Etiketten (PDF)")}</a></div></div></div>')
    if scan:
        take_card = (f'<form method="post" action="storage/item" class="dcard" style="--c:var(--warn);margin:8px 0 12px">'
                     f'<input type="hidden" name="id" value="{aid}"><input type="hidden" name="scan" value="1">'
                     f'<h4>{t("Entnehmen")}</h4><div class="lgform" style="align-items:end">'
                     f'<label>{t("Entnehmen (Stk.)")}<input class="num" name="take" inputmode="decimal" value="1" autofocus></label>'
                     f'<div class="row"><button class="btn primary">{t("Entnehmen")}</button></div></div>'
                     f'<small class="muted">{t("Aktuell {n} auf Lager", n=fmt_input(round(stock, 2)))}</small></form>')
    else:
        take_card = ""
    if saved == "nophoto":
        banner = f'<div class="banner warn">{t("Das Foto konnte nicht gelesen werden (JPG, PNG, WebP oder HEIC, bis 20 MB).")}</div>'
    body = f"""<style>{SETTINGS_CSS}{KPICK_CSS}{LOC_CSS}{STORAGE_CSS}</style>{banner}
<p><a href="storage">← {t("Lager")}</a></p>
<div class="lghead"><h1>{e(a.get("icon") or "🔹")} {e(a["name"])}</h1>{_acc_move(a)}</div>
<p class="muted">{e(a.get("grp") or "")}{buy}</p>
{take_card}{steps}
<div class="ihero">{photo}<div>{facts}</div></div>
<div class="dcard" style="--c:var(--s7);margin-bottom:16px"><h4>📝 {t("Notiz")}</h4><form method="post" action="storage/item" class="lgform"><input type="hidden" name="id" value="{aid}"><input type="hidden" name="notesave" value="1">
<label><textarea name="note" rows="2" maxlength="300" placeholder="{e(t("z. B. Abmessungen, Maße, Material"))}">{e(a.get("note") or "")}</textarea></label>
<div class="row"><button class="btn">{t("Notiz speichern")}</button></div></form></div>
<div class="dcard" id="zugang" style="--c:var(--s3);margin-bottom:16px"><h4>📥 {t("Zugang & Entnahme")}{tip(t("Zugang = neue Packung gekauft (Menge und Preis, der Stückpreis wird gemittelt). Entnehmen = Stück ohne Druck herausnehmen, z. B. kaputt."))}</h4>{_id_box(ACC_PREFIX, a["code"], "item")}
<form method="post" action="storage/item" class="lgform b3" style="margin-top:12px"><input type="hidden" name="id" value="{aid}">
<label>{t("Zugang (Stk.)")}<input class="num" name="aq" inputmode="decimal" placeholder="100"></label>
<label>{t("Preis der Packung €")}<input class="num" name="ap" inputmode="decimal" placeholder="6,99"></label>
<label>{t("Entnehmen (Stk.)")}<input class="num" name="take" inputmode="decimal" placeholder="1"></label>
<div class="row"><button class="btn primary">{t("Buchen")}</button><a href="storage#a{aid}">{t("Im Inventar bearbeiten")} →</a></div></form></div>
{labels}
<div class="dcard" id="uses" style="--c:var(--s1);margin-bottom:16px"><h4>🧩 {t("Verwendet in")}</h4>{explain}{f'<div class="lgx">{uses}</div>' if uses else f'<p class="muted">{t("Noch an keinem Druck.")}</p>'}</div>
{picker_data(store)}"""
    return layout(a["name"], "storage", body + B1_LIB, KPICK_JS + LPICK_JS + MOVE_JS + TABS_JS + B1_JS)


def item_booking(store: Store, aid: int, aq: float | None, ap: float | None, take: float | None) -> None:
    """Zugang (neue Packung) oder Entnahme ohne Druck (z. B. kaputt, anderweitig verwendet)."""
    from .extras import accessory, restock, save_accessory

    if aq and aq > 0:
        restock(store, aid, aq, ap)
    if take and take > 0:
        a = accessory(store, aid)
        if a:
            save_accessory(store, aid, stock=(a.get("stock") or 0) - take)
