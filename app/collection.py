"""Sammlung: alles, was man (wieder) drucken möchte, als Karten in einem Raster (Aufträge → 📚 Sammlung).

Eine Karte durchläuft 💡 Idee → 🖨 im Auftrag → ✅ gedruckt. Ideen bleiben nach „→ Auftrag“ stehen; sobald die
Position ihres Auftrags ein Modell hat und gedruckt wurde, zeigt die Karte echte Zahlen (Ø aus den letzten guten
Drucken) und daneben klein, was vorher geschätzt war.

Dazu kommen Modelle mit ``models.collected = 1``: ★ Favoriten und alles, was über „📚 Aufnehmen“ an einem fertigen
Auftrag bzw. im Archiv aufgenommen wurde. Das Modell selbst bleibt der interne Fingerabdruck für Erkennung,
Schätzung und Automatik (app/models.py); die Sammlung zeigt nur, was man sehen will. Teile eines Satzes stehen in
ihrer Karte, nicht als eigene Karten.
"""

from __future__ import annotations

import json
from typing import Any

from . import gallery as _gallery
from . import plates as _plates
from .db import Store
from .i18n import t, tn
from .ui import e, fmt_date, fmt_hours, fmt_num

STATS_N = 6  # Ø aus den letzten N guten Drucken (wie orders.STATS_N)


# ---- Daten -------------------------------------------------------------------------

def set_collected(store: Store, model_ids: list[int], on: bool = True) -> None:
    ids = [int(m) for m in model_ids if m]
    if not ids:
        return
    with store._lock, store._conn:
        store._conn.execute(f"UPDATE models SET collected = ? WHERE id IN ({', '.join('?' * len(ids))})", [1 if on else None, *ids])


def idea_models(store: Store) -> dict[int, int]:
    """Idee → Modell: das Modell der ersten Position ihres Auftrags (sobald es erkannt ist)."""
    out: dict[int, int] = {}
    for r in store._conn.execute(
            "SELECT i.id, (SELECT oi.model_id FROM order_items oi WHERE oi.order_id = i.order_id AND oi.model_id IS NOT NULL "
            "ORDER BY oi.id LIMIT 1) AS mid FROM ideas i WHERE i.order_id IS NOT NULL"):
        if r["mid"]:
            out[r["id"]] = int(r["mid"])
    return out


def real(store: Store, mid: int) -> dict[str, Any] | None:
    """Echte Werte eines Modells: pro Satz (Summe der Platten) bei mehreren Platten, sonst Ø pro Druck."""
    from .db import Store as _S

    good = [dict(r) for r in store._conn.execute(
        f"SELECT quantity, start_ts, end_ts, filament_g, weight_g, cost_total, cost, cost_filament FROM jobs "
        f"WHERE model_id = ? AND kind IS NULL AND state = 'done' AND NOT {_S.SCRAP_SQL} ORDER BY start_ts DESC", (mid,))]
    if not good:
        return None
    out: dict[str, Any] = {"n": len(good), "last": good[0]["start_ts"], "plates": 1, "pieces": max(1, int(good[0]["quantity"] or 1))}
    ps = _plates.plate_stats(store, mid) if _plates.has_plates(store, mid) else {}
    if len(ps) >= 2:
        def tot(k: str) -> float | None:
            vals = [p[k] for p in ps.values() if p.get(k) is not None]
            return sum(vals) if vals else None
        out.update(min=tot("min"), g=tot("g"), raw=tot("raw"), cost=tot("cost"), plates=len(ps), per_set=True)
        return out
    rs = good[:STATS_N]

    def avg(vals: list[float]) -> float | None:
        return sum(vals) / len(vals) if vals else None

    out.update(min=avg([(r["end_ts"] - r["start_ts"]) / 60 for r in rs if r["start_ts"] and r["end_ts"] and r["end_ts"] > r["start_ts"]]),
               g=avg([g for g in ((r["filament_g"] if r["filament_g"] is not None else r["weight_g"]) for r in rs) if g]),
               raw=avg([(r["cost"] or 0) + (r["cost_filament"] or 0) for r in rs if r["cost_total"] is not None]),
               cost=avg([r["cost_total"] for r in rs if r["cost_total"] is not None]), per_set=False)
    return out


def customers_of(store: Store, mid: int) -> list[dict[str, Any]]:
    """Kunden, für die das Modell gedruckt oder bestellt wurde (Aufträge zuerst)."""
    rows = store._conn.execute(
        "SELECT c.id, c.name FROM order_items i JOIN orders o ON o.id = i.order_id JOIN customers c ON c.id = o.customer_id "
        "WHERE i.model_id = ? UNION SELECT c.id, c.name FROM jobs j JOIN customers c ON c.id = j.customer_id "
        "WHERE j.model_id = ? AND j.kind IS NULL", (mid, mid)).fetchall()
    return [{"id": r["id"], "name": r["name"]} for r in rows]


def n_orders(store: Store, mid: int) -> int:
    return int(store._conn.execute(
        "SELECT COUNT(DISTINCT oid) FROM (SELECT order_id AS oid FROM order_items WHERE model_id = ? "
        "UNION SELECT i.order_id FROM jobs j JOIN order_items i ON i.id = j.order_item_id WHERE j.model_id = ? AND j.kind IS NULL)",
        (mid, mid)).fetchone()[0])


def model_image(store: Store, mid: int) -> str | None:
    r = store._conn.execute("SELECT image FROM jobs WHERE model_id = ? AND image IS NOT NULL AND kind IS NULL "
                            "ORDER BY start_ts DESC LIMIT 1", (mid,)).fetchone()
    return _gallery.model_photo(store, mid) or (r["image"] if r else None)


def collected_models(store: Store, skip: set[int] | None = None) -> list[dict[str, Any]]:
    skip = skip or set()
    return [dict(r) for r in store._conn.execute("SELECT * FROM models WHERE collected = 1 ORDER BY name COLLATE NOCASE")
            if r["id"] not in skip]


def count(store: Store) -> int:
    """Karten in der Sammlung (offene und beauftragte Ideen + aufgenommene Modelle ohne eigene Idee)."""
    n_ideas = int(store._conn.execute("SELECT COUNT(*) FROM ideas WHERE state IN ('open', 'order')").fetchone()[0])
    via = set(idea_models(store).values())
    n_models = sum(1 for r in store._conn.execute("SELECT id FROM models WHERE collected = 1") if r["id"] not in via)
    return n_ideas + n_models


# ---- Aufnehmen (fertiger Auftrag, Archiv) ------------------------------------------

def order_positions(store: Store, o: dict[str, Any]) -> list[dict[str, Any]]:
    """Positionen eines Auftrags zum Aufnehmen: Modell, Name, schon in der Sammlung?"""
    out = []
    flags = {r["id"]: bool(r["collected"]) for r in store._conn.execute("SELECT id, collected FROM models")}
    via = set(idea_models(store).values())
    for i in o["items"]:
        mid = i.get("model_id")
        out.append({"mid": mid, "label": i.get("label") or i.get("name") or "?",
                    "on": bool(mid and (flags.get(mid) or mid in via))})
    return out


def collect_button(store: Store, o: dict[str, Any], back: str) -> str:
    """„📚 Aufnehmen“ (öffnet den Dialog) bzw. „📚 in Sammlung“, wenn schon alles drin ist."""
    pos = order_positions(store, o)
    if not any(p["mid"] for p in pos):
        return ""
    if all(p["on"] for p in pos if p["mid"]):
        return f'<a class="btn ocoll on" href="ideas" title="{e(t("Alle Positionen sind in der Sammlung"))}">📚\u00a0{e(t("in Sammlung"))}</a>'
    data = json.dumps({"back": back, "title": o.get("title") or t("Auftrag"), "pos": pos}, ensure_ascii=False)
    return (f'<button type="button" class="btn ocoll" data-c="{e(data)}" '
            f'title="{e(t("In die Sammlung aufnehmen, wenn du es wieder drucken willst"))}">📚\u00a0{e(t("Aufnehmen"))}</button>')


def collect_dialog() -> str:
    return (f'<dialog id="colldlg" class="odlg"><form method="post" action="collection/add">'
            f'<input type="hidden" name="back"><h3>📚 {e(t("In die Sammlung aufnehmen?"))}</h3>'
            f'<p class="muted" style="margin:0 0 8px">{e(t("Nur was du wieder drucken willst. Jede Position wird eine Karte, ihre Teile stehen darin."))}</p>'
            f'<div class="collpos"></div><div class="collbtn">'
            f'<button type="button" class="btn" data-close>{e(t("Nicht jetzt"))}</button>'
            f'<button class="btn primary">{e(t("Übernehmen"))}</button></div></form></dialog>')


COLLECT_JS = r"""
(()=>{const dlg=document.getElementById('colldlg');if(!dlg)return;const box=dlg.querySelector('.collpos'),f=dlg.querySelector('form');
 const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
 document.querySelectorAll('.ocoll[data-c]').forEach(b=>b.addEventListener('click',ev=>{ev.preventDefault();ev.stopPropagation();
  const d=JSON.parse(b.dataset.c);f.back.value=d.back;
  box.innerHTML=d.pos.map(p=>p.mid?`<label class="collrow"><input type="checkbox" name="mid" value="${p.mid}"${p.on?' checked disabled':' checked'}> <span>${esc(p.label)}</span>${p.on?' <small class="muted">'+esc(_t("schon drin"))+'</small>':''}</label>`
   :`<label class="collrow muted"><input type="checkbox" disabled> <span>${esc(p.label)}</span> <small>${esc(_t("noch nicht gedruckt"))}</small></label>`).join('');
  dlg.showModal()}));
 dlg.querySelector('[data-close]').onclick=()=>dlg.close()})();
"""

COLLECT_CSS = """
#colldlg label.collrow{display:flex;flex-direction:row;gap:10px;align-items:center;justify-content:flex-start;text-align:left;
 padding:8px 0;margin:0;border-bottom:1px solid var(--line);font-size:15px;font-weight:600;color:var(--fg)}
#colldlg label.collrow.muted{color:var(--muted);font-weight:500}
#colldlg .collrow input{width:18px;height:18px;min-height:0;margin:0;flex:0 0 auto}
#colldlg .collbtn{display:flex;justify-content:flex-end;gap:8px;margin-top:14px}
.ocoll.on{color:var(--ok);border-color:color-mix(in srgb,var(--ok) 45%,var(--line))}
.oarow .ocoll{flex:0 0 auto;white-space:nowrap}
.oarch.grid .ocoll{margin:auto 12px 6px;justify-content:center}.oarch.grid .ocoll+.oaagain{margin-top:0}
"""


# ---- Karten ------------------------------------------------------------------------

def real_box(r: dict[str, Any] | None, est: dict[str, Any] | None = None) -> str:
    """Echte Zahlen (grün umrandet) + was vorher geschätzt war."""
    if not r:
        return ""
    unit = t("pro Satz") if r.get("per_set") else t("pro Druck")
    cells = [(t("Roh"), r.get("raw"), t("Rohkosten: Filament + Strom, Ø {u}", u=unit)),
             (t("Kosten"), r.get("cost"), t("Filament, Strom und Drucker, Ø {u}", u=unit))]
    if r.get("pieces", 1) > 1 and r.get("cost") is not None and not r.get("per_set"):
        cells.append((t("€/Stk."), r["cost"] / r["pieces"], t("Kosten ÷ {n} Stück pro Platte", n=r["pieces"])))
    box = (f'<div class="icost real" style="--n:{len(cells)}">'
           + "".join(f'<span title="{e(tip)}">{e(lab)} · {e(t("echt"))}<b>{fmt_num(v, 2, "€") if v is not None else "–"}</b></span>'
                     for lab, v, tip in cells) + "</div>")
    was = ""
    if est and (est.get("minutes") or est.get("grams")):
        bits = [x for x in ("≈ " + fmt_hours(est["minutes"] / 60) if est.get("minutes") else "",
                            fmt_num(est["grams"], 0, "g") if est.get("grams") else "") if x]
        was = f'<div class="iwas muted">{e(t("vorher geschätzt:"))} {e(" · ".join(bits))}</div>'
    return box + was


def real_meta(r: dict[str, Any] | None) -> str:
    if not r:
        return ""
    bits = []
    if r.get("min"):
        bits.append("Ø " + fmt_hours(r["min"] / 60))
    if r.get("g"):
        bits.append(fmt_num(r["g"], 0, "g"))
    if r.get("plates", 1) > 1:
        bits.append(tn(r["plates"], "{n} Platte", "{n} Platten"))
    elif r.get("pieces", 1) > 1:
        bits.append(t("{n} Stk./Platte", n=r["pieces"]))
    return f'<div class="imeta">{" · ".join(e(b) for b in bits)}</div>' if bits else ""


def history(store: Store, mid: int, r: dict[str, Any] | None, custs: list[dict[str, Any]]) -> str:
    if not r:
        return ""
    bits = [tn(r["n"], "{n}× gedruckt", "{n}× gedruckt")]
    no = n_orders(store, mid)
    if no:
        bits.append(tn(no, "{n} Auftrag", "{n} Aufträge"))
    bits.append(t("zuletzt {d}", d=fmt_date(r["last"], "date_s")))
    if custs:
        names = ", ".join(c["name"] for c in custs[:2]) + (f" +{len(custs) - 2}" if len(custs) > 2 else "")
        bits.append(names)
    return f'<div class="ihist">{e(" · ".join(bits))}</div>'


def badge(status: str, r: dict[str, Any] | None = None) -> str:
    if status == "done":
        lab = tn(r["n"], "✅ {n}× gedruckt", "✅ {n}× gedruckt") if r else "✅ " + t("erledigt")
        return f'<span class="ist done">{e(lab)}</span>'
    if status == "order":
        return f'<span class="ist order">🖨 {e(t("Im Auftrag"))}</span>'
    return f'<span class="ist idea">💡 {e(t("Idee"))}</span>'


def model_card(store: Store, m: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Karte eines aufgenommenen Modells (ohne eigene Idee). Gibt HTML und Filterdaten zurück."""
    from .db import norm

    mid = m["id"]
    r = real(store, mid)
    custs = customers_of(store, mid)
    img = model_image(store, mid)
    pic = f'<img src="images/{e(img)}" alt="" loading="lazy">' if img else '<div class="noimg">🧩</div>'
    star = "★ " if m.get("fav") else ""
    ov = (f'<div class="iov"><button type="button" class="oagain" data-model="{mid}" title="{e(t("Neuer Auftrag mit diesem Modell"))}">'
          f'↻ {e(t("Nochmal"))}</button></div>')
    chips = "".join(_kchip(c) for c in custs[:3])
    s = norm(" ".join([m["name"], *(c["name"] for c in custs)]))
    html = (f'<div class="ic mc" tabindex="0" data-href="model?id={mid}" data-s="{e(s)}"><div class="im">{pic}{badge("done" if r else "idea", r)}{ov}</div>'
            f'<div class="bd"><b class="t">{e(star + m["name"])}</b>{real_meta(r)}{real_box(r)}'
            f'{history(store, mid, r, custs)}<div class="ichips">{chips}</div></div></div>')
    return html, {"status": "done", "fav": bool(m.get("fav")), "custs": [c["id"] for c in custs],
                  "ts": (r or {}).get("last") or m["created_at"], "first_cust": custs[0] if custs else None}


def _kchip(c: dict[str, Any]) -> str:
    from .ideas import kchip

    return kchip(c)


CSS = """
.ist{position:absolute;left:8px;top:8px;border-radius:999px;padding:3px 9px;font-size:12px;font-weight:700;box-shadow:0 1px 4px rgba(0,0,0,.15)}
.ist.idea{background:#fff4c2;color:#6d5200}.ist.order{background:#dbe9ff;color:#1b4d9c}.ist.done{background:#d5f2e3;color:#0f5b3e}
.icost.real{border-color:color-mix(in srgb,var(--ok) 55%,var(--line))}
.icost.real span{color:color-mix(in srgb,var(--ok) 70%,var(--muted))}
.iwas{font-size:11.5px;margin:-4px 0 7px}
.ihist{font-size:12px;color:var(--muted);border-top:1px dashed var(--line);padding-top:6px;margin:2px 0 7px}
.ihist a{color:inherit}
.iord{display:inline-flex;font-size:12px;font-weight:600;border-radius:999px;padding:2px 8px;background:color-mix(in srgb,var(--run,#3b82f6) 14%,var(--card));
 color:var(--fg);text-decoration:none;white-space:nowrap}
.ist2{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 10px}
"""
