"""Ideen: Merkliste für Modelle, die man vielleicht drucken möchte (MakerWorld-, Printables-Links …).

Eine Idee hat Link, Titel, Bild, Notiz, Tags und optional Kunden, die damit „liebäugeln“.
Aus MakerWorld liest printlog wie beim Kalkulieren Druckzeit und Gramm pro Platte; daraus werden
Rohkosten (Filament + Strom), Kosten und der Preis mit Marge geschätzt. Mit „→ Auftrag“ wird aus der
Idee ein Auftrag (Freitext-Position mit derselben Kalkulation), die Idee wandert ins Archiv.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import calc as _calc
from . import orders as _od
from . import plates as _plates
from .db import Store, norm
from .i18n import N_, t, tn
from .ui import e, fmt_hours, fmt_num, layout, page_head

log = logging.getLogger("printlog.ideas")

MAX_TAGS = 8
MAX_IMAGE = 12 * 1024 * 1024
STATES = ("open", "order", "gone")
SOURCES = [("makerworld.com", "MakerWorld"), ("printables.com", "Printables"), ("thingiverse.com", "Thingiverse"),
           ("cults3d.com", "Cults"), ("thangs.com", "Thangs"), ("myminifactory.com", "MyMiniFactory")]
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_OG_IMAGE = [re.compile(r'<meta[^>]+property=["\']og:image(?::url)?["\'][^>]+content=["\']([^"\']+)', re.I),
             re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image', re.I),
             re.compile(r'"coverUrl"\s*:\s*"(https?:[^"]+)"')]


# ---- Daten -------------------------------------------------------------------------

def source_of(url: str | None) -> str:
    host = (urlsplit(url or "").hostname or "").lower()
    for dom, label in SOURCES:
        if host == dom or host.endswith("." + dom):
            return label
    return host.removeprefix("www.") if host else ""


def parse_tags(raw: Any) -> list[str]:
    """„Geschenk, Kinder,  geschenk“ → ["Geschenk", "Kinder"] (ohne Doppelte, höchstens 8)."""
    vals = raw if isinstance(raw, list) else re.split(r"[,;\n]", str(raw or ""))
    out: list[str] = []
    for v in vals:
        s = re.sub(r"\s+", " ", str(v)).strip().lstrip("#")[:30]
        if s and norm(s) not in {norm(x) for x in out}:
            out.append(s)
    return out[:MAX_TAGS]


def url_in(text: Any) -> str | None:
    """Erster Link aus geteiltem Text („Schau mal: https://makerworld.com/… “)."""
    m = _URL_RE.search(str(text or ""))
    return m.group(0).rstrip(".,;)") if m else None


def by_url(store: Store, url: str | None) -> int | None:
    """Offene Idee mit genau diesem Link (zum Ergänzen statt doppelt anlegen)."""
    if not url:
        return None
    with store._lock:
        r = store._conn.execute("SELECT id FROM ideas WHERE url = ? AND state = 'open' ORDER BY id DESC LIMIT 1", (url,)).fetchone()
    return int(r[0]) if r else None


def data_from_page(url: str, design_json: str | None) -> tuple[str | None, dict[str, Any] | None]:
    """(Titel, Kalkulation) aus dem, was das Lesezeichen direkt aus der geöffneten MakerWorld-Seite mitschickt."""
    if not design_json or not _calc.is_makerworld(url):
        return None, None
    try:
        design = json.loads(design_json)
    except ValueError:
        return None, None
    if not isinstance(design, dict):
        return None, None
    mid = re.search(r"/models/(\d+)", url)
    if design.get("id") is not None and mid and str(design.get("id")) != mid.group(1):
        return None, None  # Daten einer vorher geöffneten Seite (MakerWorld wechselt Seiten ohne Neuladen)
    page = json.dumps({"props": {"pageProps": {"design": design}}}).replace("</", "<\\/")
    mw = _calc.parse_makerworld(f'<script id="__NEXT_DATA__" type="application/json">{page}</script>', url)
    if not mw:
        return None, None
    return mw.get("title") or None, data_from_makerworld(mw)


def add(store: Store, url: str | None, title: str | None, image: str | None = None, data: dict[str, Any] | None = None,
        note: str | None = None, tags: Any = None, customers: list[int] | None = None) -> int:
    now = time.time()
    with store._lock, store._conn:
        cur = store._conn.execute(
            "INSERT INTO ideas (url, title, image, source, note, tags, calc, state, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (url or None, (title or "").strip()[:200] or (url or t("Idee"))[:200], image, source_of(url) or None,
             (note or "").strip()[:2000] or None, json.dumps(parse_tags(tags), ensure_ascii=False),
             json.dumps(data, ensure_ascii=False)[:200_000] if data else None, now, now))
        iid = int(cur.lastrowid)
    if customers:
        set_customers(store, iid, customers)
    return iid


def set_customers(store: Store, idea_id: int, ids: list[int]) -> None:
    ids = list(dict.fromkeys(int(i) for i in ids if str(i).isdigit()))
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM idea_customers WHERE idea_id = ?", (idea_id,))
        store._conn.executemany("INSERT INTO idea_customers (idea_id, customer_id, pos) VALUES (?, ?, ?)",
                                [(idea_id, c, n) for n, c in enumerate(ids)])


def update(store: Store, idea_id: int, **f: Any) -> None:
    allowed = {k: v for k, v in f.items() if k in ("url", "title", "image", "note", "tags", "calc", "state", "order_id")}
    if "tags" in allowed:
        allowed["tags"] = json.dumps(parse_tags(allowed["tags"]), ensure_ascii=False)
    if "calc" in allowed and isinstance(allowed["calc"], dict):
        allowed["calc"] = json.dumps(allowed["calc"], ensure_ascii=False)[:200_000]
    if "url" in allowed:
        allowed["url"] = allowed["url"] or None
        allowed["source"] = source_of(allowed["url"]) or None
    if "title" in allowed:
        allowed["title"] = (allowed["title"] or "").strip()[:200] or t("Idee")
    if "note" in allowed:
        allowed["note"] = (allowed["note"] or "").strip()[:2000] or None
    if "state" in allowed and allowed["state"] not in STATES:
        allowed.pop("state")
    if not allowed:
        return
    allowed["updated_at"] = time.time()
    with store._lock, store._conn:
        store._conn.execute(f"UPDATE ideas SET {', '.join(k + ' = ?' for k in allowed)} WHERE id = ?", [*allowed.values(), idea_id])


def delete(store: Store, idea_id: int, image_dir: Path | None = None) -> None:
    it = get(store, idea_id)
    with store._lock, store._conn:
        store._conn.execute("DELETE FROM idea_customers WHERE idea_id = ?", (idea_id,))
        store._conn.execute("DELETE FROM ideas WHERE id = ?", (idea_id,))
    img = (it or {}).get("image")
    if img and image_dir and not store._conn.execute("SELECT 1 FROM order_items WHERE thumb = ? LIMIT 1", (img,)).fetchone():
        (image_dir / img).unlink(missing_ok=True)


def _row(store: Store, r: Any) -> dict[str, Any]:
    d = dict(r)
    try:
        d["tags"] = [x for x in json.loads(d.get("tags") or "[]") if isinstance(x, str)]
    except ValueError:
        d["tags"] = []
    try:
        c = json.loads(d.get("calc") or "null")
    except ValueError:
        c = None
    d["data"] = c if isinstance(c, dict) and _calc.on_plates(c) else None
    return d


def _with_customers(store: Store, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by: dict[int, list[dict[str, Any]]] = {r["id"]: [] for r in rows}
    if by:
        q = ",".join("?" * len(by))
        for c in store._conn.execute(
                f"SELECT ic.idea_id, c.id, c.name, c.margin_pct, c.work_margin, COALESCE(c.no_billing, 0) AS no_bill FROM idea_customers ic "
                f"JOIN customers c ON c.id = ic.customer_id WHERE ic.idea_id IN ({q}) ORDER BY ic.pos, c.name", list(by)):
            by[c["idea_id"]].append({k: c[k] for k in ("id", "name", "margin_pct", "work_margin", "no_bill")})
    for r in rows:
        r["customers"] = by.get(r["id"], [])
    return rows


def get(store: Store, idea_id: int) -> dict[str, Any] | None:
    r = store._conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone()
    return _with_customers(store, [_row(store, r)])[0] if r else None


def all_ideas(store: Store, states: tuple[str, ...] = ("open",)) -> list[dict[str, Any]]:
    q = ",".join("?" * len(states))
    rows = [_row(store, r) for r in store._conn.execute(
        f"SELECT * FROM ideas WHERE state IN ({q}) ORDER BY created_at DESC, id DESC", states)]
    return _with_customers(store, rows)


def count_open(store: Store) -> int:
    return int(store._conn.execute("SELECT COUNT(*) FROM ideas WHERE state = 'open'").fetchone()[0])


def for_customer(store: Store, customer_id: int) -> list[dict[str, Any]]:
    rows = [_row(store, r) for r in store._conn.execute(
        "SELECT i.* FROM ideas i JOIN idea_customers ic ON ic.idea_id = i.id WHERE ic.customer_id = ? AND i.state = 'open' "
        "ORDER BY i.created_at DESC", (customer_id,))]
    return _with_customers(store, rows)


# ---- Link lesen --------------------------------------------------------------------

def og_image(text: str, base: str = "") -> str | None:
    for pat in _OG_IMAGE:
        m = pat.search(text or "")
        if m:
            u = html.unescape(m.group(1)).replace("\\u002F", "/").strip()
            if u.startswith("//"):
                u = "https:" + u
            if u.startswith("http"):
                return u
    return None


def data_from_makerworld(mw: dict[str, Any]) -> dict[str, Any] | None:
    """Kalkulations-Eingaben (wie im Kalkulieren-Dialog) aus dem gelesenen Standardprofil."""
    profs = mw.get("profiles") or []
    if not profs:
        return None
    p = profs[min(max(int(mw.get("profile") or 0), 0), len(profs) - 1)]
    plates = [{"name": x.get("name") or "", "minutes": x.get("minutes"), "on": True, "thumb": None,
               "fil": [{"key": f.get("type"), "type": f.get("type"), "color": f.get("color"), "grams": f.get("grams")}
                       for f in x.get("fil") or []]} for x in p.get("plates") or []]
    if not plates:
        return None
    return {"title": mw.get("title") or "", "url": mw.get("url") or "", "hint": p.get("printer"), "compatible": p.get("compatible") or [],
            "profile": p.get("title") or "", "plates": plates}


def manual_data(minutes: float | None, grams: float | None, mtype: str = "PLA") -> dict[str, Any] | None:
    """Von Hand: eine Platte mit Druckzeit und Gramm."""
    if not minutes and not grams:
        return None
    return {"plates": [{"name": "", "minutes": minutes, "on": True, "fil": [{"key": mtype, "type": mtype, "grams": grams}]}], "manual": True}


async def read_link(session: Any, url: str, demo: bool = False) -> dict[str, Any]:
    """Titel, Bild-URL und (bei MakerWorld) die Kalkulations-Eingaben einer Modellseite. Fehler → nur Titel aus dem Link."""
    from .media import title_from_url

    out: dict[str, Any] = {"title": None, "image_url": None, "data": None}
    if demo and _calc.is_makerworld(url):
        s = _calc.demo_sample(url)
        out.update(title=s["title"], data=data_from_makerworld(s))
        return out
    text = ""
    if session is not None and url.startswith(("http://", "https://")):
        try:
            async with session.get(url, timeout=_calc._timeout(), headers={
                    "User-Agent": _calc._UA, "Accept-Language": "de,en;q=0.8", "Accept": "text/html,application/xhtml+xml"}) as resp:
                if resp.status == 200:
                    text = (await resp.content.read(_calc.MAX_HTML)).decode("utf-8", "replace")
                else:
                    log.info("Idee: Seite antwortet mit %s", resp.status)
        except Exception as err:  # noqa: BLE001
            log.info("Idee: Seite nicht lesbar (%s)", err)
    if text:
        if "just a moment" in text[:5000].lower() or "cf-chl" in text[:20000]:
            log.info("Idee: Abruf blockiert (Cloudflare)")
            text = ""
    if text:
        if _calc.is_makerworld(url):
            mw = _calc.parse_makerworld(text, url)
            if mw:
                out["title"] = mw.get("title") or None
                out["data"] = data_from_makerworld(mw)
        if not out["title"]:
            from .media import _SUFFIX, _TITLE_PATTERNS

            for pat in _TITLE_PATTERNS:
                m = pat.search(text)
                if m:
                    ttl = _SUFFIX.sub("", html.unescape(m.group(1))).strip()
                    if ttl and ttl.lower() not in ("makerworld", "just a moment...", "attention required!"):
                        out["title"] = ttl[:200]
                        break
        out["image_url"] = og_image(text)
    if not out["title"]:
        out["title"] = title_from_url(url) or source_of(url) or url[:120]
    return out


def image_from_data_url(data_url: Any, image_dir: Path, name: str) -> str | None:
    """Bild, das die App/das Skript schon im Browser geladen hat (``data:image/…;base64,…``). Dateiname oder None."""
    import base64
    import binascii

    m = re.match(r"data:image/[\w.+-]+;base64,(.+)", str(data_url or ""), re.S)
    if not m:
        return None
    try:
        raw = base64.b64decode(m.group(1), validate=False)
    except (binascii.Error, ValueError):
        return None
    if not raw or len(raw) > MAX_IMAGE:
        return None
    return save_image(raw, image_dir, name)


async def fetch_image(session: Any, url: str, image_dir: Path, name: str, referer: str | None = None) -> str | None:
    """Vorschaubild laden und verkleinert als ``name``.jpg/.png ablegen. Dateiname oder None."""
    if session is None or not url:
        return None
    headers = {"User-Agent": _calc._UA, "Accept": "image/webp,image/png,image/jpeg,image/*;q=0.8"}
    if referer:
        headers["Referer"] = referer
    try:
        async with session.get(url, timeout=_calc._timeout(), headers=headers) as resp:
            if resp.status != 200 or not str(resp.headers.get("Content-Type", "")).startswith("image/"):
                log.info("Idee: Bild nicht ladbar (HTTP %s, %s)", resp.status, resp.headers.get("Content-Type", ""))
                return None
            data = await resp.content.read(MAX_IMAGE + 1)
    except Exception as err:  # noqa: BLE001
        log.info("Idee: Bild nicht ladbar (%s)", err)
        return None
    if not data or len(data) > MAX_IMAGE:
        return None
    return save_image(data, image_dir, name)


def save_image(data: bytes, image_dir: Path, name: str) -> str | None:
    """Bild (Bytes) prüfen, nach EXIF drehen, auf 1600 px verkleinern und als JPEG (mit Transparenz PNG) speichern."""
    import io

    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as src:
            img = ImageOps.exif_transpose(src)
            img.load()
    except Exception:  # noqa: BLE001
        return None
    image_dir.mkdir(parents=True, exist_ok=True)
    img.thumbnail((1600, 1600))
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        fn = f"{name}.png"
        img.save(image_dir / fn, optimize=True)
    else:
        fn = f"{name}.jpg"
        img.convert("RGB").save(image_dir / fn, "JPEG", quality=85, optimize=True, progressive=True)
    return fn


# ---- Kosten ------------------------------------------------------------------------

def margin_key(prm: dict[str, Any], idea: dict[str, Any]) -> str | None:
    """Marge für den Preis: Kundenmarge des ersten Kunden mit Marge, sonst die erste allgemeine Marge.
    Kunde mit „Keine Abrechnung“ (Eigenbedarf) → kein Preis."""
    cs = idea.get("customers") or []
    if cs and all(c.get("no_bill") for c in cs):
        return None
    keys = {m["key"] for m in prm["margins"]}
    for c in cs:
        if c.get("margin_pct") is not None and f"c{c['id']}" in keys:
            return f"c{c['id']}"
    return next((m["key"] for m in prm["margins"] if m["key"].startswith("m")), None)


def costs(store: Store, idea: dict[str, Any], prm: dict[str, Any] | None = None) -> dict[str, Any] | None:
    d = idea.get("data")
    if not d:
        return None
    prm = prm or _calc.params(store)
    mk = margin_key(prm, idea)
    q = _calc.quote(store, {**d, "margin": mk}, prm)
    m = next((x for x in prm["margins"] if x["key"] == mk), None)
    return {"minutes": q["minutes"], "grams": q["grams"], "plates": q["n_plates"], "raw": q["raw"], "cost": q["cost"],
            "price": q["price"] if m else None, "margin": m["label"] if m else None, "no_price": q["no_price"],
            "fil": filaments(d)}


def filaments(d: dict[str, Any]) -> list[dict[str, Any]]:
    """Filamente des Profils, über die Platten zusammengezählt nach Material + Farbe, die größten zuerst."""
    acc: dict[tuple[str, str], dict[str, Any]] = {}
    for p in _calc.on_plates(d):
        for f in p.get("fil") or []:
            if not isinstance(f, dict):
                continue
            g = float(f.get("grams") or 0)
            tp = str(f.get("type") or f.get("key") or "").strip()
            col = str(f.get("color") or "").upper()
            if g <= 0 or not (tp or col):
                continue
            x = acc.setdefault((tp, col), {"type": tp, "color": col or None, "grams": 0.0})
            x["grams"] += g
    return sorted(acc.values(), key=lambda x: -x["grams"])


def _swatch(col: str | None) -> str:
    return f'<i class="isw" style="background:{e(col)}"></i>' if col and re.fullmatch(r"#[0-9A-F]{6}", col) else ""


def fil_chips(c: dict[str, Any] | None) -> str:
    fl = (c or {}).get("fil") or []
    if not fl:
        return ""
    return "".join(f'<span class="ifil">{_swatch(x["color"])}{e(x["type"] or "")} <b>{e(fmt_num(x["grams"], 0, "g"))}</b></span>'
                   for x in fl[:12])


# ---- Auftrag -----------------------------------------------------------------------

def to_order(store: Store, idea_id: int) -> int | None:
    """Auftrag aus der Idee: erster Kunde, Titel, Position mit Link, Bild und der Kalkulation (Platten einzeln)."""
    it = get(store, idea_id)
    if not it:
        return None
    cust = (it["customers"] or [None])[0]
    d = it.get("data")
    if d:
        d = {**d, "title": it["title"], "url": it.get("url") or d.get("url"), "margin": margin_key(_calc.params(store), it)}
        q = _calc.quote(store, d)
        f = _calc.item_fields(d, q)
        name, qty = f.pop("name"), f.pop("qty")
        price = round(q["price"], 2) if q.get("price") is not None and not (cust and cust.get("no_bill")) else None
        oid = _od.create_order(store, cust["id"] if cust else None, it["title"], None, price, it.get("note"))
        iid = _od.add_item(store, oid, None, name, qty, **f)
        rows = _calc.plate_rows(store, d, q)
        keep = {k: d.get(k) for k in ("title", "url", "printer", "compatible", "sets", "pieces", "work_min", "extras", "margin", "hint")}
        keep["plates"] = _calc.on_plates(d)
        with store._lock, store._conn:
            store._conn.execute("UPDATE order_items SET calc = ? WHERE id = ?", (json.dumps(keep, ensure_ascii=False), iid))
        _plates.save_estimates(store, iid, rows)
    else:
        oid = _od.create_order(store, cust["id"] if cust else None, it["title"], None, None, it.get("note"))
        iid = _od.add_item(store, oid, None, it["title"], 1, url=it.get("url"))
    if it.get("image"):
        _od.set_item(store, iid, thumb=it["image"])
    update(store, idea_id, state="order", order_id=oid)
    return oid


# ---- Seite -------------------------------------------------------------------------

SEG_CSS = """
.iseg{display:inline-flex;border:1px solid var(--line);border-radius:999px;overflow:hidden;background:var(--card);margin-left:12px;flex:0 0 auto}
.iseg a{padding:6px 14px;font-size:14px;font-weight:600;color:var(--muted);text-decoration:none;white-space:nowrap;display:flex;align-items:center}
.iseg a.on{background:color-mix(in srgb,var(--accent) 20%,var(--card));color:var(--fg)}
.iseg a i{font-style:normal;font-size:12px;background:var(--line);border-radius:999px;padding:1px 7px;margin-left:6px;color:var(--fg)}
@media (max-width:700px){.phead h1.hx{display:none}.iseg{margin-left:0}}
"""

CSS = SEG_CSS + """
.ik{display:inline-flex;gap:5px;align-items:center;font-size:12px;font-weight:600;border-radius:999px;padding:2px 9px 2px 2px;
 background:color-mix(in srgb,var(--c) 16%,var(--card));color:var(--fg);white-space:nowrap;border:1px solid color-mix(in srgb,var(--c) 30%,transparent);text-decoration:none}
.ik i{font-style:normal;width:17px;height:17px;border-radius:50%;background:var(--c);color:#fff;font-size:9px;display:grid;place-items:center}
.ik button{border:0;background:none;color:var(--muted);padding:0 0 0 2px;font:inherit;cursor:pointer;min-height:0}
.it{display:inline-block;font-size:12px;font-weight:600;border-radius:999px;padding:2px 8px;background:var(--line);color:var(--muted);white-space:nowrap;text-decoration:none}
.ichips{display:flex;gap:4px;flex-wrap:wrap}
.isrc{position:absolute;left:8px;bottom:8px;background:rgba(0,0,0,.55);color:#fff;font-size:11px;font-weight:700;border-radius:999px;padding:3px 8px}
.itools{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:4px 0 16px}
.itools input[type=search]{flex:0 1 220px;margin:0;min-width:140px}.itools .sp{flex:1}
.ifilt{display:flex;gap:6px;flex-wrap:wrap}
.ifilt a,.isel{border:1px solid var(--line);border-radius:999px;padding:5px 11px;font-size:13px;font-weight:600;color:var(--muted);text-decoration:none;background:var(--card);white-space:nowrap}
.ifilt a.on{background:color-mix(in srgb,var(--accent) 20%,var(--card));color:var(--fg);border-color:color-mix(in srgb,var(--accent) 55%,var(--line))}
.ifilt a small{opacity:.7;margin-left:3px}
select.isel{min-height:0;height:auto;width:auto!important;max-width:190px;flex:0 0 auto;color:var(--fg);padding-right:26px;margin:0}
.ig{columns:5 210px;column-gap:14px}
.ic{break-inside:avoid;margin:0 0 14px;background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;position:relative;cursor:pointer}
.ic:hover,.ic:focus-visible{border-color:color-mix(in srgb,var(--accent) 60%,var(--line));box-shadow:0 8px 24px rgba(0,0,0,.10)}
.ic .im{position:relative;background:var(--bg)}.ic .im img{display:block;width:100%;max-height:420px;object-fit:cover}
.ic .im .noimg{display:grid;place-items:center;aspect-ratio:4/3;font-size:42px;opacity:.5}
.iov{position:absolute;right:8px;bottom:8px;display:flex;gap:6px;opacity:0;transition:opacity .15s}
.ic:hover .iov{opacity:1}
.iov button{background:var(--accent);color:#fff;border:0;border-radius:9px;padding:6px 10px;font:inherit;font-size:13px;font-weight:700;cursor:pointer;min-height:0;box-shadow:0 2px 8px rgba(0,0,0,.25)}
.ic .bd{padding:10px 12px 12px}.ic b.t{font-size:14.5px;display:block;line-height:1.3}
.imeta{color:var(--muted);font-size:12.5px;margin:2px 0 7px;font-variant-numeric:tabular-nums}
.icost{display:grid;grid-template-columns:repeat(var(--n,3),minmax(0,1fr));gap:2px;margin:0 0 8px;border:1px solid var(--line);border-radius:9px;overflow:hidden;font-variant-numeric:tabular-nums}
.icost span{display:flex;flex-direction:column;padding:4px 7px;background:var(--bg);font-size:11px;color:var(--muted);line-height:1.25}
.icost span b{font-size:13px;color:var(--fg);white-space:nowrap}
.icost span.p{background:color-mix(in srgb,var(--accent) 12%,var(--bg))}
.inote{font-size:12.5px;color:var(--muted);font-style:italic;margin-top:6px;line-height:1.35;overflow-wrap:anywhere}
.igh{display:flex;gap:8px;align-items:center;margin:18px 2px 10px;font-weight:700}.igh:first-of-type{margin-top:0}
.iempty{border:1px dashed var(--line);border-radius:14px;padding:26px;text-align:center}
.iarch{margin:4px 0 0;font-size:13px}
.ibm{margin-top:14px;font-size:13px}.ibm a.bm{display:inline-block;border:1px dashed var(--accent);border-radius:9px;padding:4px 10px;font-weight:700;text-decoration:none;margin:0 4px}
.ifab{display:none}
dialog.idlg{width:min(900px,96vw);max-height:94vh;padding:0;border:1px solid var(--line);border-radius:18px;background:var(--card);color:var(--fg)}
dialog.idlg::backdrop{background:#0008}
.idlg form{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);margin:0}
.idlg [hidden]{display:none!important}
.iurl{display:flex;gap:6px;align-items:center}.iurl input{flex:1;min-width:0}.iurl input[readonly]{opacity:.65;cursor:default}
.iurl .iopen{white-space:nowrap;font-weight:700}
.idlg .pic{position:relative;background:var(--bg);min-height:260px;display:flex;flex-direction:column;justify-content:center}.idlg .pic img{display:block;width:100%;height:auto;max-height:80vh;object-fit:contain}
.idlg .pic .noimg{position:absolute;inset:0;display:grid;place-items:center;font-size:60px;opacity:.4}
.idlg .pic label{position:absolute;right:10px;top:10px}
.idlg .side{padding:16px 18px;display:flex;flex-direction:column;gap:10px;min-width:0}
.idlg .side input:not([type=file]),.idlg .side textarea{width:100%;box-sizing:border-box}.idlg .iman input{width:84px!important}
.idlg .side input[name=title]{font-size:18px;font-weight:700}
.idlg label.l{font-size:11.5px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.04em;display:block;margin-bottom:4px}
.idlg textarea{width:100%;box-sizing:border-box;min-height:58px;resize:vertical}
.ifils{display:flex;flex-wrap:wrap;gap:4px;margin:1px 0 3px}.ifil{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--line);border-radius:7px;padding:1px 7px;font-size:12px;color:var(--fg)}
.ifil b{font-weight:700}.isw{display:inline-block;width:11px;height:11px;border-radius:50%;border:1px solid rgba(127,127,127,.5);vertical-align:-1px}
.idots{display:inline-flex;gap:2px;margin-left:4px;vertical-align:-1px}.idots .isw{width:9px;height:9px}
.ival{display:grid;grid-template-columns:auto 1fr;gap:3px 12px;font-size:13.5px;font-variant-numeric:tabular-nums}.ival span{color:var(--muted)}
.ival .p b{color:var(--accent)}
.iman{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:13px}.iman input{width:90px}
.ibtns{display:flex;gap:8px;flex-wrap:wrap;margin-top:auto;padding-top:6px;align-items:center}.ibtns .sp{flex:1}.ibtns .o1{order:1}.ibtns .o2{order:2}.ibtns .o3{order:3}.ibtns .o4{order:4}.ibtns .o5{order:5;margin-left:auto}.ibtns .o6{order:6}
.ihint{font-size:12px;color:var(--muted)}
.icust{display:flex;gap:6px;flex-wrap:wrap;align-items:center}.icust select{width:auto!important;min-height:0;font-size:13px;padding:3px 26px 3px 8px;margin:0}
.itq{display:flex;gap:4px;flex-wrap:wrap;margin-top:5px}.itq button{border:1px dashed var(--line);background:none;color:var(--muted);border-radius:999px;padding:1px 8px;font:inherit;font-size:12px;cursor:pointer;min-height:0}
dialog.idlg.iadd{width:min(580px,96vw)}.iadd form{grid-template-columns:1fr}
.ilove .row{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:10px}
.ilove .ic{margin:0}.ilove .ic .bd{padding:7px 9px 9px}.ilove .ic b.t{font-size:13px}
@media (max-width:700px){
 .phead h1.hx{display:none}.iseg{margin-left:0}
 .ig{columns:2;column-gap:10px}.ic{margin-bottom:10px;border-radius:12px}.ic .bd{padding:8px 9px 10px}.ic b.t{font-size:13.5px}
 .icost span{padding:3px 5px}.icost span b{font-size:12px}.inote{display:none}.iov{display:none}
 .itools{flex-wrap:nowrap;overflow-x:auto;margin:2px -2px 12px;padding:0 2px}.itools .ifilt{flex-wrap:nowrap}.itools input[type=search]{flex:0 0 150px}
 .phead .btn.primary.iaddb,.phead a.btn[href=calc]{display:none}
 .ifab{display:grid;position:fixed;right:16px;bottom:20px;width:56px;height:56px;border-radius:18px;background:var(--accent);color:#fff;font-size:28px;place-items:center;box-shadow:0 8px 22px rgba(0,0,0,.3);border:0;z-index:20}
 .idlg form{grid-template-columns:1fr}.idlg .pic{min-height:200px;aspect-ratio:4/3}
}
"""

def _ini(name: str) -> str:
    w = [x for x in re.split(r"[\s\-]+", name) if x[:1].isalnum()]
    return "".join(x[0] for x in w[:2]).upper() or "?"


def kchip(c: dict[str, Any], href: bool = True) -> str:
    col = f"var(--s{c['id'] % 8 + 1})"
    inner = f'<i>{e(_ini(c["name"]))}</i>{e(c["name"])}'
    return (f'<a class="ik" style="--c:{col}" href="customer?id={c["id"]}" onclick="event.stopPropagation()">{inner}</a>' if href
            else f'<span class="ik" style="--c:{col}">{inner}</span>')


def _eur(v: float | None) -> str:
    return fmt_num(v, 2, "€") if v is not None else "–"


def cost_box(c: dict[str, Any] | None, show_price: bool = True) -> str:
    if not c:
        return ""
    cells = [(t("Roh"), c["raw"], "", t("Rohkosten: nur Filament + Strom")),
             (t("Kosten"), c["cost"], "", t("Filament, Strom und Drucker (Abschreibung + Wartung)"))]
    if show_price and c.get("price") is not None:
        cells.append((t("Preis"), c["price"], "p", t("Preis mit Marge: {m}", m=c["margin"])))
    return (f'<div class="icost" style="--n:{len(cells)}">'
            + "".join(f'<span class="{cls}" title="{e(tip)}">{e(lab)}<b>≈ {e(_eur(v))}</b></span>' for lab, v, cls, tip in cells) + "</div>")


def meta_line(c: dict[str, Any] | None) -> str:
    if not c:
        return ""
    bits = []
    if c["minutes"]:
        bits.append("≈ " + fmt_hours(c["minutes"] / 60))
    if c["grams"]:
        bits.append(fmt_num(c["grams"], 0, "g"))
    if c["plates"] > 1:
        bits.append(tn(c["plates"], "{n} Platte", "{n} Platten"))
    dots = "".join(_swatch(x["color"]) for x in (c.get("fil") or [])[:10])
    if not bits:
        return ""
    return f'<div class="imeta">{" · ".join(e(b) for b in bits)}{f" <span class=idots>{dots}</span>" if dots else ""}</div>'


def _data_attr(it: dict[str, Any], c: dict[str, Any] | None) -> str:
    d = it.get("data") or {}
    man = d.get("manual")
    pl = (d.get("plates") or [{}])[0] if man else {}
    g = sum(float(f.get("grams") or 0) for f in pl.get("fil") or []) if man else None
    j = {"id": it["id"], "title": it["title"], "url": it.get("url") or "", "note": it.get("note") or "", "tags": it["tags"],
         "img": f'images/{it["image"]}' if it.get("image") else "", "src": it.get("source") or "",
         "cust": [{"id": x["id"], "name": x["name"]} for x in it["customers"]], "state": it["state"], "order": it.get("order_id"),
         "auto": bool(d) and not man, "min": pl.get("minutes") if man else None, "g": g or None,
         "profile": d.get("profile") or "", "added": it["created_at"]}
    return e(json.dumps(j, ensure_ascii=False))


def _mini(c: dict[str, Any] | None) -> str:
    """Kurz für kleine Kacheln: „Roh 2,09 € · Preis 3,35 €“."""
    if not c:
        return ""
    bits = [f'{t("Roh")} {_eur(c["raw"])}'] + ([f'{t("Preis")} {_eur(c["price"])}'] if c.get("price") is not None else [])
    return f'<div class="imeta">{e(" · ".join(bits))}</div>'


def card(it: dict[str, Any], c: dict[str, Any] | None, show_price: bool, small: bool = False,
         st: dict[str, Any] | None = None) -> str:
    """Ideen-Karte. ``st`` (Sammlung): Stand mit ``status`` (idea/order/done), ``real`` (echte Zahlen des Modells),
    ``mid`` (Modell) und ``order`` (offener Auftrag) – dann mit Plakette und, sobald gedruckt, echten Zahlen."""
    from . import collection as _coll

    img = (f'<img src="images/{e(it["image"])}" alt="" loading="lazy">' if it.get("image") else '<div class="noimg">💡</div>')
    src = f'<span class="isrc">{e(it["source"])}</span>' if it.get("source") else ""
    chips = "".join(kchip(x) for x in it["customers"]) + "".join(f'<span class="it">{e(x)}</span>' for x in it["tags"])
    note = f'<div class="inote">„{e(it["note"][:160])}“</div>' if it.get("note") and not small else ""
    r = (st or {}).get("real")
    ov = ""
    if it["state"] == "open" and not small:
        ov = f'<div class="iov"><button type="button" class="ito" title="{e(t("Auftrag aus dieser Idee anlegen"))}">→ {e(t("Auftrag"))}</button></div>'
    elif st and st.get("mid") and r and not small:
        ov = (f'<div class="iov"><button type="button" class="oagain" data-model="{st["mid"]}" title="{e(t("Neuer Auftrag mit diesem Modell"))}">'
              f'↻ {e(t("Nochmal"))}</button></div>')
    bdg = _coll.badge(st["status"], r) if st and not small else ""
    s = norm(" ".join([it["title"], it.get("note") or "", it.get("source") or "", *it["tags"], *(x["name"] for x in it["customers"])]))
    if small:
        body = f'{_mini(c)}'
    elif r:
        body = _coll.real_meta(r) + _coll.real_box(r, c) + _coll.history(store_ref(st), st["mid"], r, st.get("custs") or [])
    else:
        body = meta_line(c) + cost_box(c, show_price)
    links = ""
    if st and not small:
        bits = []
        if st.get("order"):
            o = st["order"]
            bits.append(f'<a class="iord" href="order?id={o["id"]}" onclick="event.stopPropagation()">📋 {e(o.get("title") or t("Auftrag"))}</a>')
        if st.get("mid"):
            bits.append(f'<a class="it" href="model?id={st["mid"]}" onclick="event.stopPropagation()">🧩 {e(t("Details"))}</a>')
        links = f'<div class="ist2">{"".join(bits)}</div>' if bits else ""
    return (f'<div class="ic" tabindex="0" data-j="{_data_attr(it, c)}" data-s="{e(s)}"><div class="im">{img}{src}{bdg}{ov}</div>'
            f'<div class="bd"><b class="t">{e(it["title"])}</b>{body}'
            f'<div class="ichips">{chips if not small else ""}</div>{links}{note}'
            f'<template class="icb">{cost_detail(c, show_price)}</template></div></div>')


def store_ref(st: dict[str, Any] | None) -> Any:
    return (st or {}).get("store")


def cost_detail(c: dict[str, Any] | None, show_price: bool = True) -> str:
    if not c:
        return ""
    rows = [(t("Druckzeit"), ("≈ " + fmt_hours(c["minutes"] / 60) if c["minutes"] else "–")
             + (" · " + tn(c["plates"], "{n} Platte", "{n} Platten") if c["plates"] > 1 else ""), ""),
            (t("Filament"), "≈ " + fmt_num(c["grams"], 0, "g") if c["grams"] else "–", ""),
            ("", "", "fil"),
            (t("Rohkosten"), "≈ " + _eur(c["raw"]), ""),
            (t("Kosten"), "≈ " + _eur(c["cost"]), "")]
    if show_price and c.get("price") is not None:
        rows.append((t("Preis"), f'≈ {_eur(c["price"])}', "p"))
    fc = fil_chips(c) if len(c.get("fil") or []) > 1 or any(x.get("color") for x in c.get("fil") or []) else ""
    out = "".join((f'<span></span><span class="ifils">{fc}</span>' if fc else "") if cls == "fil"
                  else f'<span>{e(a)}</span><b class="{cls}">{e(b)}</b>' for a, b, cls in rows)
    if show_price and c.get("margin"):
        out += f'<span></span><small class="ihint">{e(t("mit Marge {m}", m=c["margin"]))}</small>'
    if c.get("no_price"):
        out += f'<span></span><small class="ihint warn">{e(t("Kein Preis für:"))} {e(", ".join(c["no_price"]))}</small>'
    return f'<div class="ival">{out}</div>'


def seg(store: Store, on: str, n_orders: int | None = None) -> str:
    if n_orders is None:
        n_orders = sum(1 for o in _od.all_orders(store) if o["state"] != "archived")
    return (f'<span class="iseg"><a href="orders" class="{"on" if on == "orders" else ""}">📋 {e(t("Aufträge"))}<i>{n_orders}</i></a>'
            f'<a href="ideas" class="{"on" if on == "ideas" else ""}">📚 {e(t("Sammlung"))}<i>{_coll_count(store)}</i></a></span>')


def _coll_count(store: Store) -> int:
    from . import collection as _coll

    return _coll.count(store)


def _dialogs(store: Store) -> str:
    cust = store.customers()
    opts = "".join(f'<option value="{c["id"]}">{e(c["name"])}</option>' for c in cust)
    csel = f'<select class="icsel" aria-label="{e(t("Kunde hinzufügen"))}"><option value="">＋ {e(t("Kunde"))}</option>{opts}</select>'
    alltags = sorted({x for it in all_ideas(store, STATES) for x in it["tags"]}, key=norm)
    tq = "".join(f'<button type="button" data-t="{e(x)}">{e(x)}</button>' for x in alltags[:12])
    tags = (f'<div><label class="l">{e(t("Tags"))}</label><input name="tags" placeholder="{e(t("z. B. Geschenk, Weihnachten"))}" autocomplete="off">'
            f'<div class="itq">{tq}</div></div>')
    cbox = (f'<div><label class="l">{e(t("Liebäugelt (optional)"))}</label><div class="icust"><span class="icl"></span>{csel}</div></div>')
    note = f'<div><label class="l">{e(t("Notiz"))}</label><textarea name="note" rows="2"></textarea></div>'
    man = (f'<div class="iman"><span class="ihint">{e(t("Werte von Hand:"))}</span><label>{e(t("Druckzeit"))} <input name="minutes" placeholder="h:mm" inputmode="numeric"></label>'
           f'<label>{e(t("Gramm"))} <input name="grams" inputmode="decimal" placeholder="g"></label></div>')
    detail = (f'<dialog class="idlg" id="idlg"><form method="post" enctype="multipart/form-data" class="idf">'
              f'<div class="pic"><img alt="" hidden><div class="noimg">💡</div><span class="isrc" hidden></span>'
              f'<label class="btn sm file" title="{e(t("Eigenes Bild hochladen"))}">📷<input type="file" name="image" accept="image/*"></label></div>'
              f'<div class="side"><input name="title" aria-label="{e(t("Titel"))}" required>'
              f'<div><div class="iurl"><input name="url" type="url" placeholder="https://makerworld.com/…" aria-label="{e(t("Link"))}">'
              f'<button type="button" class="btn sm iedit" title="{e(t("Link ändern"))}" aria-label="{e(t("Link ändern"))}">✎</button>'
              f'<a class="btn sm iopen" target="_blank" rel="noopener"></a></div><div class="ihint iinfo"></div></div>'
              f'<div class="icosts"></div>{man}{cbox}{tags}{note}'
              f'<div class="ibtns"><button class="btn primary o6" name="do" value="save">{e(t("Speichern"))}</button>'
              f'<button class="btn ito2 o5" name="do" value="order">→ {e(t("Auftrag anlegen"))}</button><a class="btn icalc o2">🧮 {e(t("Kalkulieren"))}</a>'
              f'<span class="sp o3"></span><button class="btn danger igone o1" name="do" value="gone">{e(t("Verwerfen"))}</button>'
              f'<button class="btn irest o1" name="do" value="open" hidden>↺ {e(t("Wieder offen"))}</button>'
              f'<button class="btn danger idel o1" name="do" value="delete" hidden>{e(t("Löschen"))}</button>'
              f'<button type="button" class="btn iclose o4">{e(t("Schließen"))}</button></div></div></form></dialog>')
    addd = (f'<dialog class="idlg iadd" id="iadd"><form method="post" action="ideas/add" enctype="multipart/form-data">'
            f'<div class="side"><b style="font-size:18px">💡 {e(t("Idee merken"))}</b>'
            f'<div><label class="l">{e(t("Link"))}</label><input name="url" type="url" placeholder="https://makerworld.com/…" autocomplete="off">'
            f'<div class="ihint">{e(t("printlog liest Titel und Bild, bei MakerWorld auch Druckzeit und Gramm wie beim Kalkulieren."))}</div></div>'
            f'<div><label class="l">{e(t("Titel (ohne Link oder zum Ändern)"))}</label><input name="title" autocomplete="off"></div>'
            f'{cbox}{tags}{note}'
            f'<div class="iman"><label class="btn sm file">📷 {e(t("Bild (optional)"))}<input type="file" name="image" accept="image/*"></label></div>'
            f'<div class="ibtns"><button class="btn primary o6" name="do" value="save">{e(t("Merken"))}</button>'
            f'<button class="btn o5" name="do" value="order">{e(t("Merken + Auftrag"))}</button><span class="sp o3"></span>'
            f'<button type="button" class="btn iclose o1">{e(t("Abbrechen"))}</button></div>'
            f'<p class="ihint ibm">{e(t("Am PC: diesen Knopf in die Lesezeichenleiste ziehen, dann auf einer Modellseite anklicken:"))}'
            f'<a class="bm" href="#">💡 → printlog</a>'
            f'<button type="button" class="btn sm bmcopy">📋 {e(t("Code fürs Handy kopieren"))}</button></p>'
            f'<p class="ihint">{e(t("Handy (Samsung Internet): Code kopieren, ein Lesezeichen anlegen und als Adresse den Code einfügen. Dann auf der Modellseite im Browser das Lesezeichen antippen."))}</p>'
            f'</div></form></dialog>')
    return detail + addd


# Liest eine geöffnete Modellseite aus: {url, t, img, d}. Gemeinsam genutzt vom Lesezeichen (force=true) und von der
# Android-App, die das Skript zur Laufzeit unter /api/share/v1/extract.js holt und wiederholt ausführt, bis es kein
# null mehr liefert (null = Seite noch nicht fertig, z. B. Prüfseite). So muss nur printlog angepasst werden, nie die App.
# Ohne force lädt das Skript das Bild im Browser selbst (imgdata, data:-URL), weil MakerWorlds Bildserver
# Abrufe von printlog oft sperrt; null, bis das Bild da ist (höchstens 8 s). Kein // im Code (wird zu einer Zeile zusammengezogen) und keine einfachen Anführungszeichen (steckt in '…' im JS).
EXTRACT_JS = r"""function(force){var q=function(s){return document.querySelector(s)},m=function(p){return (q("meta[property=\""+p+"\"]")||{}).content||""};
var d="",nd=q("#__NEXT_DATA__"),mw=/(^|\.)makerworld\.com$/.test(location.hostname),t=m("og:title")||document.title||"";
var mid=(location.pathname.match(/models\/(\d+)/)||[])[1],N=window.__plnd||(window.__plnd={});
var fits=function(x){return !!x&&(x.id!=null&&mid?String(x.id)===mid:!(t&&x.title&&t.indexOf(x.title)<0))};
try{var n=JSON.parse(nd.textContent).props.pageProps.design;
if(mw&&!fits(n)){n=null;if(N.u!==location.href){N.u=location.href;N.n=null;N.done=false;N.at=Date.now();
try{fetch(location.href,{credentials:"include"}).then(function(r){return r.text()}).then(function(h){var x=h.match(/<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)<\/script>/);
var y=x?JSON.parse(x[1]).props.pageProps.design:null;N.n=fits(y)?y:null;N.done=true}).catch(function(){N.done=true})}catch(e){N.done=true}}
if(!N.done&&!force&&Date.now()-N.at<8000)return null;n=N.n}
var is=n.instances||[],w=(location.hash.match(/profileId-(\d+)/)||[])[1];
var i=is.find(function(x){return String(x.id)===w})||is.find(function(x){return x.isDefault})||is[0];
var F=function(a){return (a||[]).slice(0,16).map(function(f){return {type:f.type,name:f.name,usedG:f.usedG,grams:f.grams,color:f.color}})};
var P=function(x){return x?{devProductName:x.devProductName}:null};
if(i){var mi=(i.extention||{}).modelInfo||{};d=JSON.stringify({id:n.id,title:n.title,instances:[{id:i.id,title:i.title,isDefault:true,prediction:i.prediction,weight:i.weight,
instanceFilaments:F(i.instanceFilaments),extention:{modelInfo:{compatibility:P(mi.compatibility),otherCompatibility:(mi.otherCompatibility||[]).slice(0,12).map(P),
plates:(mi.plates||[]).slice(0,30).map(function(p){return {name:p.name,prediction:p.prediction,filaments:F(p.filaments)}})}}}]})}}catch(e){}
var img=m("og:image");
if(!img){try{var c=JSON.parse(nd.textContent).props.pageProps.design;if(fits(c))img=c.coverUrl||""}catch(e){}}
if(!force){if(document.readyState==="loading")return null;if(mw&&!d)return null;if(!mw&&!t&&!img)return null}
var S=window.__plimg||(window.__plimg={});
if(!force&&img&&S.u!==img){S.u=img;S.d="";S.e="";S.done=false;S.at=Date.now();
var fin=function(e){if(e)S.e=String(e).slice(0,200);S.done=true};
var raw=function(b){var f=new FileReader();f.onload=function(){S.d=f.result;fin()};f.onerror=function(){fin("FileReader")};f.readAsDataURL(b)};
try{fetch(img).then(function(r){if(!r.ok)throw "HTTP "+r.status;return r.blob()}).then(function(b){if(!b||!/^image\//.test(b.type)){fin("type "+(b&&b.type));return}
if(!window.createImageBitmap){if(b.size>12e6)fin("size "+b.size);else raw(b);return}
window.createImageBitmap(b).then(function(bm){var k=Math.min(1,1200/Math.max(bm.width,bm.height)),c=document.createElement("canvas");
c.width=Math.round(bm.width*k);c.height=Math.round(bm.height*k);c.getContext("2d").drawImage(bm,0,0,c.width,c.height);S.d=c.toDataURL("image/jpeg",0.85);fin()})
.catch(function(e){if(b.size>12e6)fin("bitmap "+e);else raw(b)})}).catch(function(e){fin(e&&e.message||e)})}catch(e){fin(e)}}
if(!force&&img&&!S.done&&Date.now()-S.at<8000)return null;
if(!force&&img&&!S.done)S.e=S.e||"timeout";
return {url:location.href,t:t,img:img,d:d,imgdata:force?"":(S.d||""),imgerr:force?"":(S.e||"")}}"""



def _one_line(code: str) -> str:
    return re.sub(r"\n\s*", "", code)


def extract_script() -> str:
    """Für die Android-App: ein Ausdruck, der {url, t, img, d} liefert oder null, solange die Seite nicht fertig ist."""
    return "(" + _one_line(EXTRACT_JS) + ")(false)"


# Lesezeichen: wartet wie die App, bis die Seite (und das im Browser geladene Bild) fertig ist, höchstens ~9 s,
# und schickt alles per POST-Formular an printlog (das Bild passt nicht in eine Adresse).
_BOOKMARKLET = ("(function(){var X=(" + _one_line(EXTRACT_JS) + "),n=0,go=function(r){var f=document.createElement(\"form\");"
                "f.method=\"post\";f.action=__B__;f.acceptCharset=\"utf-8\";for(var k in r){var i=document.createElement(\"input\");"
                "i.type=\"hidden\";i.name=k;i.value=r[k]||\"\";f.appendChild(i)}document.body.appendChild(f);f.submit()},"
                "tick=function(){var r=X(false);if(r)return go(r);if(++n>45)return go(X(true));setTimeout(tick,200)};tick()})()")


JS = r"""
(()=>{const dlg=document.getElementById('idlg'),add=document.getElementById('iadd');if(!dlg)return;
 const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
 const hm=m=>m?Math.floor(m/60)+':'+String(Math.round(m%60)).padStart(2,'0'):'';
 function custBox(root,list){const box=root.querySelector('.icl'),sel=root.querySelector('.icsel');let cur=[...list];
  const draw=()=>{box.innerHTML=cur.map(c=>`<span class="ik" style="--c:var(--s${(c.id%8)+1})"><i>${esc((c.name.match(/\b\w/g)||['?']).slice(0,2).join('').toUpperCase())}</i>${esc(c.name)}<button type="button" data-id="${c.id}" aria-label="${esc(_t("Entfernen"))}">✕</button><input type="hidden" name="cust" value="${c.id}"></span>`).join('');
   box.querySelectorAll('button').forEach(b=>b.onclick=()=>{cur=cur.filter(c=>String(c.id)!==b.dataset.id);draw()})};
  sel.onchange=()=>{const v=sel.value;if(v&&!cur.some(c=>String(c.id)===v))cur.push({id:+v,name:sel.selectedOptions[0].textContent});sel.value='';draw()};draw()}
 function tagQuick(root){const inp=root.querySelector('input[name=tags]');root.querySelectorAll('.itq button').forEach(b=>b.onclick=()=>{
  const have=inp.value.split(',').map(s=>s.trim()).filter(Boolean);const i=have.findIndex(x=>x.toLowerCase()===b.dataset.t.toLowerCase());
  if(i>=0)have.splice(i,1);else have.push(b.dataset.t);inp.value=have.join(', ')})}
 [dlg,add].forEach(d=>{d.querySelectorAll('.iclose').forEach(b=>b.onclick=()=>d.close());bgClose(d,()=>d.close());tagQuick(d)});
 function open(card){const j=JSON.parse(card.dataset.j),f=dlg.querySelector('form');f.action='ideas/'+j.id;
  f.title.value=j.title;f.url.value=j.url;f.url.readOnly=!!j.url;f.querySelector('.iedit').hidden=!j.url;
  const op=f.querySelector('.iopen');op.hidden=!j.url;op.href=j.url||'#';op.textContent='↗ '+_t("{s} öffnen").replace('{s}',j.src||_t("Seite"));f.note.value=j.note;f.tags.value=j.tags.join(', ');
  f.minutes.value=j.min?hm(j.min):'';f.grams.value=j.g?String(Math.round(j.g)):'';
  f.querySelector('.iman').hidden=j.auto;
  const im=f.querySelector('.pic img');im.hidden=!j.img;im.src=j.img||'';f.querySelector('.pic .noimg').hidden=!!j.img;
  const s=f.querySelector('.pic .isrc');s.hidden=!j.src;s.textContent=j.src;
  f.querySelector('.iinfo').textContent=j.profile?_t("Profil: ")+j.profile:'';
  f.querySelector('.icosts').innerHTML=card.querySelector('.icb').innerHTML;
  f.querySelector('.icalc').href='calc'+(j.url?'?url='+encodeURIComponent(j.url):'');
  const open=j.state==='open';f.querySelector('.ito2').hidden=!open;f.querySelector('.igone').hidden=!open;
  f.querySelector('.irest').hidden=open;f.querySelector('.idel').hidden=open;
  custBox(f,j.cust);dlg.showModal()}
 document.querySelectorAll('.ic[data-href]').forEach(c=>{const go=ev=>{if(ev.target.closest('a,button'))return;location.href=c.dataset.href};
  c.addEventListener('click',go);c.addEventListener('keydown',ev=>{if(ev.key==='Enter')go(ev)})});
 document.querySelectorAll('.ic[data-j]').forEach(c=>{c.addEventListener('click',ev=>{if(ev.target.closest('a,.oagain'))return;
   if(ev.target.closest('.ito')){const j=JSON.parse(c.dataset.j);const f=document.createElement('form');f.method='post';f.action='ideas/'+j.id;
    f.innerHTML='<input name="do" value="order">';document.body.appendChild(f);f.submit();return}open(c)});
  c.addEventListener('keydown',ev=>{if(ev.key==='Enter')open(c)})});
 dlg.querySelector('.idel').onclick=ev=>{if(!confirm(_t("Idee endgültig löschen?")))ev.preventDefault()};
 dlg.querySelector('.iedit').onclick=()=>{const u=dlg.querySelector('form').url;u.readOnly=false;u.focus();u.select()};
 function openAdd(u,ttl){const f=add.querySelector('form');f.reset();f.url.value=u||'';f.title.value=ttl||'';custBox(f,[]);add.showModal();(u?f.querySelector('button.primary'):f.url).focus()}
 document.querySelectorAll('.iaddb').forEach(b=>b.onclick=ev=>{ev.preventDefault();openAdd()});
 const bm=add.querySelector('a.bm');if(bm){const base=new URL('ideas/page',location.href).href;
  // Läuft auf der Modellseite: schickt Link, Titel, Bild und (MakerWorld) das gewählte Druckprofil mit,
  // damit printlog die Seite nicht selbst abrufen muss (MakerWorld blockiert Server-Abrufe oft).
  // Gleiche Auslese wie die Android-App (EXTRACT_JS): Link, Titel, Bild und (MakerWorld) das gewählte Druckprofil,
  // damit printlog die Seite nicht selbst abrufen muss (MakerWorld blockiert Server-Abrufe oft).
  const bmf=__BMF__;
  bm.href='javascript:'+bmf.replace('__B__',JSON.stringify(base));
  bm.title=_t("In die Lesezeichenleiste ziehen, nicht anklicken.");bm.onclick=ev=>ev.preventDefault();
  const bc=add.querySelector('.bmcopy');if(bc)bc.onclick=async()=>{let ok=false;
    try{await navigator.clipboard.writeText(bm.href);ok=true}catch(_){}
    if(!ok){const ta=document.createElement('textarea');ta.value=bm.href;document.body.appendChild(ta);ta.select();try{ok=document.execCommand('copy')}catch(_){}ta.remove()}
    bc.textContent=ok?'✓ '+_t("Kopiert"):_t("Kopieren ging nicht")}}
 const q=new URLSearchParams(location.search);
 if(q.get('add')!==null)openAdd(q.get('add'),q.get('t')||'');
 const oid=q.get('open');if(oid){const c=document.querySelector(`.ic[data-j*='"id": ${+oid},']`);if(c)open(c)}
 const s=document.querySelector('.isrch');if(s){const nn=v=>v.toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g,'').replace(/ß/g,'ss');
  s.oninput=()=>{const w=nn(s.value).split(/\s+/).filter(Boolean);document.querySelectorAll('.ig .ic').forEach(c=>{c.hidden=!w.every(x=>c.dataset.s.includes(x))})}}
})();
"""


STATUS = {"": N_("Alle"), "idea": N_("💡 Ideen"), "order": N_("🖨 Im Auftrag"), "done": N_("✅ Gedruckt"), "fav": N_("★ Favoriten")}


def page(store: Store, tag: str | None = None, customer_id: int | None = None, sort: str = "new", archive: bool = False,
         show_price: bool = True, status: str = "") -> str:
    """Sammlung (Aufträge → 📚 Sammlung): Ideen in jedem Stand + aufgenommene Modelle; Archiv = verworfene Ideen."""
    from . import collection as _coll
    from . import orders as _od2

    prm = _calc.params(store)
    status = status if status in STATUS else ""
    states = ("gone",) if archive else ("open", "order")
    ideas = all_ideas(store, states)
    tag_count: dict[str, int] = {}
    for it in ideas:
        for x in it["tags"]:
            tag_count[x] = tag_count.get(x, 0) + 1
    # Stand jeder Idee: offen = 💡, beauftragt = 🖨, gedruckt (Modell mit guten Drucken) = ✅ mit echten Zahlen
    via = _coll.idea_models(store)
    favs = {r["id"] for r in store._conn.execute("SELECT id FROM models WHERE fav = 1")}
    entries: list[dict[str, Any]] = []
    for it in ideas:
        mid = via.get(it["id"])
        r = _coll.real(store, mid) if mid else None
        o = _od2.order(store, it["order_id"]) if it.get("order_id") and it["state"] == "order" else None
        active = o if o and o.get("state") != "archived" else None
        stat = "idea" if it["state"] == "open" else ("done" if r else "order" if active else "done")
        custs = _coll.customers_of(store, mid) if mid else []
        st = {"status": stat, "real": r, "mid": mid, "order": active if stat != "idea" else None, "custs": custs, "store": store}
        entries.append({"html": None, "it": it, "st": st, "status": stat, "fav": bool(mid and mid in favs),
                        "custs": {c["id"] for c in it["customers"]} | {c["id"] for c in custs},
                        "ts": max(it["created_at"], (r or {}).get("last") or 0), "tags": {norm(x) for x in it["tags"]},
                        "first_cust": it["customers"][0] if it["customers"] else (custs[0] if custs else None)})
    if not archive:
        for m in _coll.collected_models(store, set(via.values())):
            html, d = _coll.model_card(store, m)
            entries.append({"html": html, "it": None, "st": None, "tags": set(), **d, "custs": set(d["custs"])})
        for c in _coll.cards(store):
            html, d = _coll.group_card(store, c)
            entries.append({"html": html, "it": None, "st": None, "tags": set(), **d, "custs": set(d["custs"])})
    counts = {k: sum(1 for x in entries if (x["fav"] if k == "fav" else x["status"] == k)) for k in STATUS if k}
    total = len(entries)
    if status == "fav":
        entries = [x for x in entries if x["fav"]]
    elif status:
        entries = [x for x in entries if x["status"] == status]
    if tag:
        entries = [x for x in entries if norm(tag) in x["tags"]]
    if customer_id:
        entries = [x for x in entries if customer_id in x["custs"]]
    entries.sort(key=lambda x: -x["ts"])

    def link(**kw: Any) -> str:
        p = {"s": status or None, "tag": tag, "c": customer_id, "sort": sort if sort != "new" else None,
             "m": None if show_price else "0", "archiv": "1" if archive else None}
        p.update(kw)
        from urllib.parse import urlencode

        qs = urlencode({k: v for k, v in p.items() if v not in (None, "")})
        return "ideas" + (f"?{qs}" if qs else "")

    schips = "".join(f'<a href="{e(link(s=k or None))}" class="{"on" if status == k else ""}">{e(t(v))}'
                     f'<small>{total if not k else counts[k]}</small></a>' for k, v in STATUS.items() if not k or counts[k])
    chips = "".join(f'<a href="{e(link(tag=None if tag and norm(tag) == norm(x) else x))}" class="{"on" if tag and norm(tag) == norm(x) else ""}">'
                    f'#{e(x)}<small>{n}</small></a>'
                    for x, n in sorted(tag_count.items(), key=lambda kv: (-kv[1], norm(kv[0])))[:12])
    used: dict[int, str] = {}
    for it in ideas:
        for c in it["customers"]:
            used[c["id"]] = c["name"]
    for x in entries:
        if x["first_cust"]:
            used.setdefault(x["first_cust"]["id"], x["first_cust"]["name"])
    copts = "".join(f'<option value="{e(link(c=cid))}"{" selected" if cid == customer_id else ""}>{e(n)}</option>'
                    for cid, n in sorted(used.items(), key=lambda kv: norm(kv[1])))
    csel = (f'<select class="isel" onchange="location.href=this.value" aria-label="{e(t("Für wen"))}">'
            f'<option value="{e(link(c=None))}">{e(t("Für: alle"))}</option>{copts}</select>') if used else ""
    ssel = (f'<select class="isel" onchange="location.href=this.value" aria-label="{e(t("Sortieren"))}">'
            f'<option value="{e(link(sort=None))}">{e(t("Neueste zuerst"))}</option>'
            f'<option value="{e(link(sort="cust"))}"{" selected" if sort == "cust" else ""}>{e(t("Nach Kunde"))}</option></select>')
    mtog = f'<a class="isel" href="{e(link(m=None if not show_price else "0"))}">{e(t("Preis ausblenden") if show_price else t("Preis zeigen"))}</a>'
    tools = (f'<div class="itools"><input type="search" class="isrch" placeholder="{e(t("Suchen in Titel, Notiz, Tags …"))}" '
             f'aria-label="{e(t("Suchen"))}" autocomplete="off"><div class="ifilt">{schips}</div><span class="sp"></span>{csel}{ssel}{mtog}</div>'
             + (f'<div class="itools itags"><div class="ifilt">{chips}</div></div>' if chips else ""))
    cs = {x["it"]["id"]: costs(store, x["it"], prm) for x in entries if x["it"]}

    def render(x: dict[str, Any]) -> str:
        return x["html"] or card(x["it"], cs[x["it"]["id"]], show_price, st=x["st"])

    if sort == "cust" and not archive:
        groups: dict[int | None, list[dict[str, Any]]] = {}
        names: dict[int, dict[str, Any]] = {}
        for x in entries:
            fc = x["first_cust"]
            groups.setdefault(fc["id"] if fc else None, []).append(x)
            if fc:
                names[fc["id"]] = fc
        order = sorted((k for k in groups if k is not None), key=lambda k: norm(names[k]["name"])) + ([None] if None in groups else [])
        grid = "".join(f'<div class="igh">{kchip(names[k]) if k else "🙋 " + e(t("Ohne Kunde"))}'
                       f'<span class="muted" style="font-weight:500">{e(tn(len(groups[k]), "{n} Karte", "{n} Karten"))}</span></div>'
                       f'<div class="ig">{"".join(render(x) for x in groups[k])}</div>' for k in order)
    else:
        grid = f'<div class="ig">{"".join(render(x) for x in entries)}</div>'
    if not entries:
        grid = (f'<div class="iempty muted">{e(t("Noch nichts in der Sammlung.") if not (tag or customer_id or status) else t("Nichts gefunden."))}'
                f'<br>{e(t("Mit ＋ Idee einen MakerWorld- oder Printables-Link merken. Fertige Aufträge nimmst du mit 📚 Aufnehmen auf."))}</div>'
                ) if not archive else f'<p class="muted">{e(t("Noch nichts im Archiv."))}</p>'
    n_arch = int(store._conn.execute("SELECT COUNT(*) FROM ideas WHERE state = 'gone'").fetchone()[0])
    foot = (f'<p class="iarch muted"><a href="ideas">← {e(t("Zur Sammlung"))}</a></p>' if archive else
            f'<p class="iarch muted">{e(t("Verworfene Ideen"))} · <a href="ideas?archiv=1">{e(tn(n_arch, "{n} Idee", "{n} Ideen"))} →</a></p>')
    head = page_head(t("Aufträge"), f'<a class="btn" href="calc">🧮 {e(t("Kalkulieren"))}</a>'
                                    f'<a class="btn primary iaddb" href="ideas?add=">＋ {e(t("Idee"))}</a>',
                     mid=seg(store, "ideas")).replace("<h1>", '<h1 class="hx">', 1)
    if archive:
        tools = f'<h3>{e(t("Verworfene Ideen"))}</h3><div class="itools"><input type="search" class="isrch" placeholder="{e(t("Suchen"))}" autocomplete="off"></div>'
    again = _od2.again_dialog(store) + _od2._custlist(store) if not archive else ""
    body = f'{head}{tools}{grid}{foot}<button type="button" class="ifab iaddb" aria-label="{e(t("Idee merken"))}">＋</button>{_dialogs(store)}{again}'
    from .i18n import js

    return layout(t("Sammlung"), "orders", f'<style>{CSS}{_coll.CSS}{_od2.CSS}</style>{body}',
                  js(JS.replace("__BMF__", json.dumps(_BOOKMARKLET))) + (_od2.AGAIN_JS if not archive else ""))


def customer_box(store: Store, customer_id: int) -> str:
    """Kasten „👀 Liebäugelt mit“ auf der Kundenseite (nur wenn es Ideen gibt)."""
    ideas = for_customer(store, customer_id)
    if not ideas:
        return ""
    prm = _calc.params(store)
    tiles = "".join(card(it, costs(store, it, prm), True, small=True).replace('class="ic"', 'class="ic" onclick="location.href=\'ideas?open=%d\'"' % it["id"], 1)
                    for it in ideas[:12])
    return (f'<div class="card ilove"><h3 class="coh">👀 {e(t("Liebäugelt mit"))}<span class="sp"></span>'
            f'<a class="btn sm" href="ideas?c={customer_id}">{e(t("Alle {n}", n=len(ideas)))} →</a></h3><div class="row">{tiles}</div></div>'
            f'<style>{CSS}</style>')
