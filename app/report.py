"""Bericht als PDF zum Archivieren – für einen Auftrag oder ein Modell, mit derselben Vorlage.

Inhalt: Kopf (Titel, Kunde, Datum), bis zu drei Fotos (dieselben wie auf Auftrags- und Modellseite, siehe
app/gallery.py), QR-Codes zum Projektlink (MakerWorld, Printables …) und zu printlog, Kennzahlen, eine Tabelle der
Platten/Teile mit echten Werten (Ø pro Druck) und darunter klein den Drucken je Platte (Datum, PL-Nummer, Fehldrucke rot),
Notiz. Preise und Kosten lassen sich weglassen (``prices=False``). Der printlog-QR öffnet nur dort, wo printlog
erreichbar ist (Einstellung „Adresse für QR-Codes“).
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from PIL import Image, ImageOps

from . import gallery as _gallery
from . import qr as _qr
from .db import Store, code_label
from .defects import fail_parts, partial
from .i18n import t, tn
from .ui import fmt_date, fmt_hours, fmt_num, printer_names

ACCENT = "#e86a12"
MAX_PRINTS = 24  # so viele Drucke je Platte stehen klein unter dem Teil, der Rest als „+n weitere“


# ---- Daten: Auftrag ---------------------------------------------------------------------

def _dur_min(j: dict[str, Any]) -> float | None:
    if j.get("start_ts") and j.get("end_ts") and j["end_ts"] > j["start_ts"]:
        return (j["end_ts"] - j["start_ts"]) / 60
    return None


def _grams(j: dict[str, Any]) -> float | None:
    return j.get("filament_g") if j.get("filament_g") is not None else j.get("weight_g")


def _full_cost(j: dict[str, Any]) -> float | None:
    return None if j.get("cost_total") is None else (j.get("cost_total") or 0) + (j.get("cost_work") or 0)


def _avg(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _raw_cost(j: dict[str, Any]) -> float | None:
    """Rohkosten eines Drucks: nur Filament + Strom (ohne Drucker, Zubehör, Arbeit)."""
    return None if j.get("cost_total") is None else (j.get("cost") or 0) + (j.get("cost_filament") or 0)


def _stat(jobs: list[tuple[dict[str, Any], int]], raw: bool = False) -> dict[str, Any]:
    """Ø Zeit, Gramm, Kosten (bzw. Rohkosten) pro Druck; ein Druck für k Platten zählt anteilig (÷ k)."""
    fn = _raw_cost if raw else _full_cost
    return {"min": _avg([m / k for j, k in jobs for m in [_dur_min(j)] if m]),
            "g": _avg([g / k for j, k in jobs for g in [_grams(j)] if g]),
            "cost": _avg([c / k for j, k in jobs for c in [fn(j)] if c is not None])}


def _job_ref(j: dict[str, Any], plate: int | None = None) -> dict[str, Any]:
    """Datum + PL-Nummer eines Drucks; rot, wenn er (für diese Platte) misslungen ist."""
    scrap = bool(j.get("is_scrap"))
    part = partial(j) and (plate is None or plate in fail_parts(j))
    return {"date": fmt_date(j.get("start_ts"), "dm"), "code": code_label(j.get("code")) or "",
            "bad": scrap or part, "label": t("Fehldruck") if scrap else (t("misslungen") if part else "")}


def _colors(j: dict[str, Any] | None) -> list[str]:
    from .plates import _colors as pc

    return pc(j.get("materials")) if j else []


def order_data(store: Store, o: dict[str, Any], image_dir: Path, base: str, prices: bool = True,
               raw: bool = False, both: bool = False) -> dict[str, Any]:
    """``raw``: Kosten als Rohkosten (Filament + Strom) statt Selbstkosten inkl. Drucker (wie der Umschalter an den Platten);
    ``both``: beide Beträge nebeneinander."""
    from . import calc as _calc
    from . import orders as od
    from .pages import amount_due

    rates = {pr["key"]: pr.get("rate") or 0 for pr in _calc.params(store)["printers"]}

    money = ["raw", "cost"] if both else ["raw"] if raw else ["cost"]

    def est_cost(p: dict[str, Any], raw: bool = False) -> float | None:
        """Geschätzte Kosten einer Platte; als Rohkosten aus früheren Drucken, sonst Kalkulation minus Druckerkosten."""
        if not raw:
            return p.get("cost")
        if p.get("raw") is not None:
            return p["raw"]
        if p.get("cost") is None or not p.get("est_printer") or p["est_printer"] not in rates:
            return None
        return max(p["cost"] - rates[p["est_printer"]] * (p.get("min") or 0) / 60, 0)

    names = printer_names(store)
    est = od.estimate(o)
    rows: list[dict[str, Any]] = []
    for i in o["items"]:
        sm = i.get("pl")
        if sm:
            qty = int(i["qty"])
            g = sm["grid"]["cells"]
            share: dict[int, int] = {}
            for c in g.values():
                if c["state"] == "done" and c.get("job"):
                    share[c["job"]["id"]] = share.get(c["job"]["id"], 0) + 1
            for p in sm["plates"]:
                cells = [g[(s, p["plate"])] for s in range(1, qty + 1)]
                done = [c["job"] for c in cells if c["state"] == "done" and c.get("job")]
                miss = [c["miss"] for c in cells if c.get("miss")]
                need = sum(c["state"] in ("done", "running", "open") for c in cells)
                st = _stat([(j, share.get(j["id"], 1) or 1) for j in done])
                sr = _stat([(j, share.get(j["id"], 1) or 1) for j in done], True)
                real = bool(done)
                prs = list(dict.fromkeys(names.get(j["printer"], j.get("printer_name") or j["printer"]) for j in done))
                seen: set[int] = set()
                refs = []
                for j in sorted(done + miss, key=lambda j: j.get("start_ts") or 0):
                    if j["id"] not in seen:
                        seen.add(j["id"])
                        refs.append(_job_ref(j, p["plate"]))
                rows.append({"nr": str(p["plate"]), "name": p["name"], "group": i["label"] if len(o["items"]) > 1 else "",
                             "printers": prs, "colors": _colors(done[-1] if done else None) or p.get("want") or p.get("colors") or [],
                             "min": st["min"] if real else p.get("min"), "g": st["g"] if real else p.get("g"),
                             "cost": st["cost"] if real else est_cost(p), "raw": sr["cost"] if real else est_cost(p, True), "est": not real,
                             "state": f"{sum(c['state'] == 'done' for c in cells)} / {need}" if need else "–",
                             "ok": need > 0 and all(c["state"] != "open" for c in cells if c["state"] in ("done", "running", "open")),
                             "prints": refs, "thumb": image_dir / p["thumb"] if p.get("thumb") else None})
        else:
            js = sorted(i.get("jobs") or [], key=lambda j: j.get("start_ts") or 0)
            good = [j for j in js if j.get("state") == "done" and not j.get("is_scrap")]
            st = _stat([(j, 1) for j in good])
            sr = _stat([(j, 1) for j in good], True)
            s = i.get("stats") or {}
            rows.append({"nr": "", "name": i["label"], "group": "",
                         "printers": list(dict.fromkeys(names.get(j["printer"], j.get("printer_name") or j["printer"]) for j in good)),
                         "colors": _colors(good[-1] if good else None),
                         "min": st["min"] or s.get("min") or i.get("est_min"), "g": st["g"] or s.get("g") or i.get("est_g"),
                         "cost": st["cost"] if good else i.get("est_cost"), "raw": sr["cost"] if good else None, "est": not good,
                         "state": f"{i['done']} / {i['qty']}", "ok": i["done"] >= i["qty"],
                         "prints": [_job_ref(j) for j in js], "thumb": image_dir / i["image"] if i.get("image") else None})
    od.attach_billed(store, o)
    a = od.actual_costs(o)
    all_jobs = [j for i in o["items"] for j in i.get("jobs") or []]
    n_fail = sum(1 for j in all_jobs if j.get("is_scrap") or partial(j))
    price = o.get("agreed_price")
    if price is None:
        price = est.get("price")
    if o.get("state") in ("billed", "archived") and o.get("billed"):
        price = amount_due(o["billed"])
    if o.get("gift"):
        price = None
    meta = [o.get("customer_name") or t("ohne Kunde")]
    if any(i.get("pl") for i in o["items"]):
        meta.append(tn(est["qty"], "{n} Satz", "{n} Sätze"))
    meta.append(t("angelegt {d}", d=fmt_date(o["created_at"], "date")))
    if o.get("done_at"):
        meta.append(t("fertig {d}", d=fmt_date(o["done_at"], "date")))
    ref = ""
    if o.get("billed"):
        ref = code_label(o["billed"].get("code")) or ""
    tiles = [(t("Drucke"), str(len(all_jobs)) + (" · " + tn(n_fail, "{n} Fehldruck", "{n} Fehldrucke") if n_fail else "")),
             (t("Druckzeit"), fmt_hours(est["hours"]) if est.get("hours") else "–"),
             (t("Filament"), fmt_num(a["grams"], 0, "g") if a["grams"] else "–")]
    if prices:
        pv = "🎁" if o.get("gift") else fmt_num(price, 2, "€") if price is not None else "–"
        tot = {"raw": fmt_num(a["raw"], 2, "€") if a["n"] else "–", "cost": fmt_num(a["total"], 2, "€") if a["n"] else "–"}
        if both:
            tiles += [(t("Rohkosten · Kosten"), f'{tot["raw"]} · {tot["cost"]}'), (t("Preis"), pv)]
        else:
            tiles.append((t("Rohkosten · Preis") if raw else t("Kosten · Preis"), f'{tot["raw" if raw else "cost"]} · {pv}'))
    sums = None
    if a["n"]:
        sums = {"label": tn(a["n"], "Gesamt ({n} Druck)", "Gesamt ({n} Drucke)"), "min": (est.get("hours") or 0) * 60,
                "g": a["grams"] or None, "cost": a["total"], "raw": a["raw"]}
    return {"kind": t("Auftragsbericht"), "ref": ref or t("Auftrag {n}", n=o["id"]), "date": fmt_date(o["created_at"], "date"),
            "title": o.get("title") or t("Auftrag"), "meta": " · ".join(meta),
            "photos": _photo_paths(store, _gallery.order_jobs(store, o), image_dir, [i.get("image") for i in o["items"]]),
            "links": _links([i.get("url") for i in o["items"]] + [j.get("project_url") for j in all_jobs],
                            [i["label"] for i in o["items"]], f"{base}order?id={o['id']}", t("Auftrag mit allen Drucken und Fotos")),
            "tiles": tiles, "rows": rows, "sums": sums, "prices": prices, "money": money if prices else [], "note": o.get("note") or "",
            "file": f"printlog_{_slug(o.get('title') or 'auftrag')}.pdf"}


# ---- Daten: Modell ----------------------------------------------------------------------

def model_data(store: Store, model_id: int, image_dir: Path, base: str, prices: bool = True) -> dict[str, Any] | None:
    from . import plates as _plates
    from . import parts as _parts
    from .models import order_links

    m = store._conn.execute("SELECT * FROM models WHERE id = ?", (model_id,)).fetchone()
    if not m:
        return None
    from .db import Store as _S

    names = printer_names(store)
    jobs = [dict(r) for r in store._conn.execute(
        f"SELECT jobs.*, {_S.SCRAP_SQL} AS is_scrap FROM jobs WHERE model_id = ? AND kind IS NULL ORDER BY start_ts", (model_id,))]
    done = [j for j in jobs if j.get("state") == "done"]
    good = [j for j in done if not j.get("is_scrap")]
    rows: list[dict[str, Any]] = []
    if _plates.has_plates(store, model_id):
        ctx = _parts.context(store, model_id)
        by_plate: dict[int, list[tuple[dict[str, Any], int]]] = {}
        refs: dict[int, list[dict[str, Any]]] = {}
        for j in done:
            cols, _src = _parts.job_cols(j, ctx)
            for c in cols:
                refs.setdefault(c, []).append(j)
                if not j.get("is_scrap") and c not in fail_parts(j):
                    by_plate.setdefault(c, []).append((j, len(cols)))
        for p in _plates.plates_of(store, {"model_id": model_id, "id": None}):
            js = by_plate.get(p["plate"], [])
            st = _stat(js)
            rows.append({"nr": str(p["plate"]), "name": p["name"], "group": "",
                         "printers": list(dict.fromkeys(names.get(j["printer"], j.get("printer_name") or j["printer"]) for j, _k in js)),
                         "colors": p.get("colors") or [], "min": st["min"] or p.get("min"), "g": st["g"] or p.get("g"),
                         "cost": st["cost"] if js else p.get("cost"), "est": not js,
                         "state": f"{len(js)}×", "ok": bool(js),
                         "prints": [_job_ref(j, p["plate"]) for j in refs.get(p["plate"], [])], "thumb": image_dir / p["thumb"] if p.get("thumb") else None})
    else:
        st = _stat([(j, 1) for j in good])
        rows.append({"nr": "", "name": m["name"], "group": "",
                     "printers": list(dict.fromkeys(names.get(j["printer"], j.get("printer_name") or j["printer"]) for j in good)),
                     "colors": _colors(good[-1] if good else None), "min": st["min"], "g": st["g"], "cost": st["cost"], "est": False,
                     "state": f"{len(good)}×", "ok": bool(good),
                     "prints": [_job_ref(j) for j in done], "thumb": None})
    n_fail = sum(1 for j in done if j.get("is_scrap") or partial(j))
    pieces = sum(int(j.get("quantity") or 1) for j in good)
    hours = sum((_dur_min(j) or 0) for j in done) / 60
    grams = sum((_grams(j) or 0) for j in done)
    meta = [tn(len(done), "{n} Druck", "{n} Drucke")]
    if done:
        meta.append(t("{a} bis {b}", a=fmt_date(done[0].get("start_ts"), "date"), b=fmt_date(done[-1].get("start_ts"), "date")))
    custs: dict[str, int] = {}
    for j in done:
        if j.get("customer_id"):
            c = store.customer(j["customer_id"])
            if c:
                custs[c["name"]] = custs.get(c["name"], 0) + 1
    if custs:
        meta.append(t("für {c}", c=", ".join(f"{k} ({v}×)" for k, v in sorted(custs.items(), key=lambda x: -x[1])[:3])))
    ords = order_links(store).get(model_id) or []
    if ords:
        meta.append(t("Aufträge:") + " " + ", ".join(o["title"] for o in ords[:3]) + (f" +{len(ords) - 3}" if len(ords) > 3 else ""))
    tiles = [(t("Drucke"), str(len(done)) + (" · " + tn(n_fail, "{n} Fehldruck", "{n} Fehldrucke") if n_fail else "")),
             (t("Stück"), str(pieces)), (t("Druckzeit"), fmt_hours(hours) if hours else "–"),
             (t("Filament"), fmt_num(grams, 0, "g") if grams else "–")]
    if prices:
        c = _avg([x for j in good for x in [_full_cost(j)] if x is not None])
        tiles[1] = (t("Stück · Ø pro Druck"), f'{pieces} · {fmt_num(c, 2, "€") if c is not None else "–"}')
    return {"kind": t("Modellbericht"), "ref": t("Modell"), "date": fmt_date(datetime.now(), "date"), "title": m["name"],
            "meta": " · ".join(meta),
            "photos": _photo_paths(store, _gallery.model_jobs(store, model_id), image_dir, [j.get("image") for j in reversed(good)]),
            "links": _links([j.get("project_url") for j in reversed(jobs)], [m["name"]],
                            f"{base}models?q={quote(m['name'])}#m{model_id}", t("Modell mit allen Drucken und Fotos")),
            "tiles": tiles, "rows": rows, "sums": None, "prices": prices, "money": ["cost"] if prices else [], "note": m["note"] or "",
            "file": f"printlog_{_slug(m['name'])}.pdf"}


# ---- gemeinsame Bausteine ---------------------------------------------------------------

def _slug(s: str) -> str:
    import re
    import unicodedata

    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:60] or "bericht"


def _photo_paths(store: Store, job_ids: list[int], image_dir: Path, fallback: list[Any]) -> list[Path]:
    out = [image_dir / p["file"] for p in _gallery.photos(store, job_ids, limit=6)]
    out = [p for p in out if p.is_file()][:3]
    if not out:  # noch keine eigenen Fotos: Vorschaubild vom Drucker
        for f in fallback:
            if f and (image_dir / f).is_file():
                out.append(image_dir / f)
                break
    return out


def _links(urls: list[Any], titles: list[str], app_url: str, app_sub: str) -> list[dict[str, str]]:
    out = []
    url = next((u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://"))), None)
    if url:
        host = url.split("://", 1)[1].split("/", 1)[0].removeprefix("www.")
        name = "MakerWorld" if "makerworld" in host else "Printables" if "printables" in host else host
        out.append({"title": name, "sub": (titles[0] if titles else "") + "\n" + url, "url": url})
    out.append({"title": t("In printlog öffnen"), "sub": app_sub, "url": app_url})
    return out


def render(d: dict[str, Any], logo: Path | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    from .export import _pdf_fonts

    font, bold = _pdf_fonts()
    ink, muted, line, soft = (colors.HexColor(x) for x in ("#24211d", "#7a7266", "#ddd5c6", "#f6f2ea"))
    accent = colors.HexColor(ACCENT)
    W = A4[0] - 36 * mm
    body = ParagraphStyle("b", fontName=font, fontSize=9, leading=12, textColor=ink)
    small = ParagraphStyle("s", parent=body, fontSize=7.5, leading=9.5, textColor=muted)
    mut = ParagraphStyle("m", parent=body, textColor=muted, fontSize=9, leading=12)
    title = ParagraphStyle("t", parent=body, fontName=bold, fontSize=19, leading=23)
    h = ParagraphStyle("h", parent=body, fontName=bold, fontSize=10, leading=13, textColor=accent, spaceBefore=10, spaceAfter=4)
    right = ParagraphStyle("r", parent=body, alignment=2)
    head_st = ParagraphStyle("hh", parent=small, fontName=bold)
    head_r = ParagraphStyle("hr", parent=head_st, alignment=2)

    def P(x: Any, st: ParagraphStyle = body) -> Paragraph:
        return Paragraph(escape(str(x)).replace("\n", "<br/>"), st)

    def img(path: Path, w: float, h_: float, crop: bool = True) -> Any:
        try:
            with Image.open(path) as src:
                im = ImageOps.exif_transpose(src).convert("RGBA")
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            bg.alpha_composite(im)
            im = bg.convert("RGB")
            if crop:
                im = ImageOps.fit(im, (int(w / mm * 12), int(h_ / mm * 12)))
            else:
                im.thumbnail((int(w / mm * 12), int(h_ / mm * 12)))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
            buf.seek(0)
            if crop:
                return RLImage(buf, width=w, height=h_)
            s = min(w / im.width, h_ / im.height)
            return RLImage(buf, width=im.width * s, height=im.height * s)
        except OSError:
            return ""

    def qr_img(url: str, size: float) -> Any:
        buf = io.BytesIO()
        _qr.image(url, module=8, border=1).save(buf, "PNG")
        buf.seek(0)
        return RLImage(buf, width=size, height=size)

    story: list[Any] = []
    # Kopf
    left: Any = P("printl€g", ParagraphStyle("lg", parent=title, fontSize=17))
    if logo and logo.is_file():
        try:
            with Image.open(logo) as src:
                iw, ih = src.size
            s = min(40 * mm / iw, 13 * mm / ih)
            left = RLImage(str(logo), width=iw * s, height=ih * s, hAlign="LEFT")
        except OSError:
            pass
    rt = Paragraph(f'<font color="#7a7266" size="7.5">{escape(d["kind"].upper())}</font><br/><b>{escape(d["ref"])} · {escape(d["date"])}</b>',
                   ParagraphStyle("rt", parent=body, alignment=2, leading=12))
    top = Table([[left, rt]], colWidths=[W * 0.55, W * 0.45])
    top.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                             ("LINEBELOW", (0, 0), (-1, 0), 1.4, accent), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story += [top, Spacer(1, 5 * mm), P(d["title"], title), Spacer(1, 1 * mm), P(d["meta"], mut), Spacer(1, 4 * mm)]

    # Fotos + QR-Codes
    ph = d["photos"]
    pw, phh = 98 * mm, 62 * mm
    if len(ph) >= 3:
        big = img(ph[0], pw * 0.64, phh)
        side = Table([[img(ph[1], pw * 0.34, phh / 2 - 1 * mm)], [img(ph[2], pw * 0.34, phh / 2 - 1 * mm)]],
                     colWidths=[pw * 0.34], rowHeights=[phh / 2, phh / 2])
        side.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                  ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        photos: Any = Table([[big, side]], colWidths=[pw * 0.66, pw * 0.34])
    elif len(ph) == 2:
        photos = Table([[img(ph[0], pw * 0.49, phh), img(ph[1], pw * 0.49, phh)]], colWidths=[pw * 0.5, pw * 0.5])
    elif ph:
        photos = img(ph[0], pw, phh, crop=False)
    else:
        photos = ""
    if isinstance(photos, Table):
        photos.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                                    ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    qrs = []
    qw = (W - pw - 4 * mm) if photos else W
    for ln in d["links"]:
        sub, _, url = ln["sub"].partition("\n")
        txt = [Paragraph(f"<b>{escape(ln['title'])}</b>", body), P(sub, small)]
        if url:
            short = url.split("://", 1)[-1].removeprefix("www.")
            short = short if len(short) <= 28 else short[:27] + "…"
            txt.append(Paragraph(f'<a href="{escape(url)}" color="{ACCENT}">{escape(short)}</a>', small))
        box = Table([[qr_img(ln["url"], 24 * mm), txt]], colWidths=[27 * mm, qw - 27 * mm - 2])
        box.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (0, 0), (-1, -1), 0.6, line),
                                 ("LEFTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        qrs.append([box])
    qt = Table(qrs, colWidths=[qw])
    qt.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    if photos:
        row = Table([[photos, qt]], colWidths=[pw + 4 * mm, qw])
        row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
        story.append(row)
    else:
        story.append(qt)
    story.append(Spacer(1, 4 * mm))

    # Kennzahlen
    tl = d["tiles"]
    cells = [[Paragraph(f'<font color="#7a7266" size="7.5">{escape(a)}</font><br/><b>{escape(b)}</b>',
                        ParagraphStyle("tl", parent=body, fontSize=11 if len(tl) <= 4 else 9.5, leading=14 if len(tl) <= 4 else 12.5))
              for a, b in tl]]
    tt = Table(cells, colWidths=[W / len(tl)] * len(tl))
    tt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), soft), ("LINEAFTER", (0, 0), (-2, -1), 3, colors.white),
                            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (-1, -1), 7)]))
    story.append(tt)

    # Platten / Teile mit den Drucken darunter
    money = d.get("money") or []  # Spalten: Rohkosten und/oder Kosten inkl. Drucker
    story.append(P(t("Platten / Teile"), h))
    thumbs = any(r.get("thumb") and Path(r["thumb"]).is_file() for r in d["rows"])
    mlab = {"raw": t("Ø Rohkosten"), "cost": t("Ø Kosten")}
    hdr = ["", t("Teil"), t("Drucker"), t("Ø Zeit"), t("Ø Gramm")] + [mlab[k] for k in money] + [t("Stand")]
    widths = ([12 * mm, None, 26 * mm if len(money) < 2 else 22 * mm, 17 * mm, 17 * mm]
              + [(24 if k == "raw" else 19) * mm for k in money] + [20 * mm if len(money) < 2 else 17 * mm])
    fixed = sum(w for w in widths if w)
    widths = [w or (W - fixed) for w in widths]
    nv = 2 + len(money)
    data = [[P(x, head_r if 3 <= k < 3 + nv else head_st) for k, x in enumerate(hdr)]]
    styles = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 0.8, muted),
              ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("LEFTPADDING", (0, 0), (-1, -1), 3),
              ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
    for r in d["rows"]:
        name = (f'<font color="#7a7266">{escape(r["nr"])} · </font>' if r["nr"] else "") + f"<b>{escape(r['name'])}</b>"
        if r.get("group"):
            name += f' <font color="#7a7266" size="7.5">({escape(r["group"])})</font>'
        if r["colors"]:
            name += " " + "".join(f'<font color="{c}">●</font>' for c in r["colors"][:4])
        sub = []
        for pr in r["prints"][:MAX_PRINTS]:
            s = escape(f'{pr["date"]} {pr["code"]}'.strip())
            sub.append(f'<font color="#c0392b">{s} ✕ {escape(pr["label"])}</font>' if pr["bad"] else s)
        if len(r["prints"]) > MAX_PRINTS:
            sub.append(escape(t("+{n} weitere", n=len(r["prints"]) - MAX_PRINTS)))
        cell = [Paragraph(name, body)]
        if sub:
            cell.append(Paragraph(" · ".join(sub), small))
        elif r["est"]:
            cell.append(P(t("noch nicht gedruckt, Werte geschätzt"), small))
        th = img(r["thumb"], 10 * mm, 10 * mm, crop=False) if r.get("thumb") and Path(r["thumb"]).is_file() else ""
        pre = "~" if r["est"] else ""
        vals = [pre + fmt_hours(r["min"] / 60) if r["min"] else "–", pre + fmt_num(r["g"], 0, "g") if r["g"] else "–"]
        for k in money:
            vals.append(pre + fmt_num(r.get(k), 2, "€") if r.get(k) is not None else "–")
        state = Paragraph(f'<font color="{"#2c7a4b" if r["ok"] else "#24211d"}"><b>{escape(r["state"])}{" ✓" if r["ok"] else ""}</b></font>', body)
        data.append([th, cell, P(", ".join(r["printers"]) or "–")] + [P(v, right) for v in vals] + [state])
        styles.append(("LINEBELOW", (0, len(data) - 1), (-1, len(data) - 1), 0.4, line))
    if d.get("sums"):
        s = d["sums"]
        vals = [fmt_hours(s["min"] / 60) if s["min"] else "–", fmt_num(s["g"], 0, "g") if s["g"] else "–"]
        for k in money:
            vals.append(fmt_num(s.get(k), 2, "€") if s.get(k) is not None else "–")
        bold_r = ParagraphStyle("br", parent=right, fontName=bold)
        data.append(["", P(s["label"], ParagraphStyle("bb", parent=body, fontName=bold)), ""] + [P(v, bold_r) for v in vals] + [""])
        styles.append(("LINEABOVE", (0, len(data) - 1), (-1, len(data) - 1), 1, ink))
    if not thumbs:  # keine Plattenbilder: Spalte weglassen, Platz für den Namen
        data = [r[1:] for r in data]
        widths = widths[1:]
        widths[0] += 12 * mm
    tbl = Table(data, colWidths=widths, repeatRows=1)
    tbl.setStyle(TableStyle(styles))
    story.append(tbl)
    if d.get("sums"):
        story.append(P(t("Ø = Durchschnitt pro Druck dieser Platte. Gesamt = alle Drucke zusammen, auch Fehldrucke."), small))
    if "raw" in money:
        story.append(P(t("Rohkosten = nur Filament und Strom, ohne Druckerkosten, Zubehör und Arbeit."), small))

    if d.get("note"):
        story.append(P(t("Notiz"), h))
        nt = Table([[P(d["note"])]], colWidths=[W])
        nt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), soft), ("LEFTPADDING", (0, 0), (-1, -1), 7),
                                ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story.append(nt)

    foot = t("printlog · Bericht erstellt am {when}", when=fmt_date(datetime.now(), "ts_long"))
    page = t("Seite")

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(muted)
        canvas.drawString(18 * mm, 10 * mm, foot)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"{page} {doc.page}")
        canvas.setStrokeColor(line)
        canvas.setLineWidth(0.4)
        canvas.line(18 * mm, 13.5 * mm, A4[0] - 18 * mm, 13.5 * mm)
        canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm, bottomMargin=20 * mm,
                            title=f'{d["title"]} – {d["kind"]}', author="printlog", creator="printlog")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
