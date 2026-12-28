"""Swatch-Etiketten: pro Filametrics-Material ein 40 × 30 mm Etikett mit QR-Code auf die Materialseite.

Der QR-Code (und ein NFC-Tag) enthält nur den Link der Materialseite in Filametrics
(``…/materials/<ID>``). Er funktioniert damit auch unterwegs und ohne printlog; am Handy muss man
nur bei Filametrics angemeldet sein. Hersteller, Sorte und Farbe kommen aus dem Rollen-Cache (app/filametrics.py).
Dort wird nichts geschrieben: printlog liest nur.
"""

from __future__ import annotations

import io
import json
import re
import time
import zipfile
from datetime import datetime
from html import escape as e
from typing import Any

from PIL import Image, ImageDraw

from . import filametrics as _fm
from . import qr as _qr
from . import search as _search
from .db import Store
from .i18n import t, tn

W_MM, H_MM = 40, 30  # Etikettengröße
DPI = 300
MID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
EXTRA_KEY, DONE_KEY, TAG_KEY = "swatch_extra", "swatch_done", "swatch_tagged"
MATTAG_KEY = "fm_mat_tags"  # {Material-ID: [Tag, …]} für die Rollen-Zuordnung (Silk, Matte … stehen oft nur als Tag)
TAG_NAME = "swatch"  # Tag am Material in Filametrics (Groß-/Kleinschreibung egal)
TAG_EVERY_S = 24 * 3600
FULL_EVERY_S = 7 * 24 * 3600
FULL_VER = 2  # erhöhen, wenn der große Durchlauf sich ändert → einmal neu (2: ganzer Katalog statt der ersten 50 Seiten)


def mat_url(mid: str) -> str:
    """Adresse der Materialseite in der Filametrics-App; leer bei unbrauchbarer ID."""
    return f"{_fm.APP_URL}/materials/{mid.lower()}" if MID_RE.fullmatch(mid or "") else ""


def mid_from_text(text: str | None) -> str:
    """Material-ID aus einem Link oder Text (z. B. dem Link der Filametrics-Seite)."""
    m = MID_RE.search(text or "")
    return m.group(0).lower() if m else ""


def info(m: dict[str, Any]) -> dict[str, Any] | None:
    """Material aus der API auf das Nötige reduziert."""
    mid = mid_from_text(str(m.get("id") or ""))
    if not mid:
        return None
    brand = (m.get("brand") or {}).get("name") if isinstance(m.get("brand"), dict) else None
    col = _fm.multi_hex(m)  # Verlauf/Mehrfarbig: erste Farbe statt Platzhalter in primary_color
    for c in (m.get("primary_color"), m.get("color_hex"), m.get("hex")):
        col = col or _fm._hex(c)
        if col:
            break
    return {"mid": mid, "brand": str(brand or "").strip(), "type": _fm.mat_type(m), "name": str(m.get("name") or "").strip(),
            "color_name": str(m.get("color_name") or "").strip(), "color": col or _fm.name_hex(m.get("color_name"), m.get("name")),
            "tags": tag_names(m)}


def _load(store: Store, key: str) -> dict[str, Any]:
    try:
        d = json.loads(store.settings().get(key) or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def tag_names(m: dict[str, Any]) -> list[str]:
    out = []
    for tg in m.get("tags") or []:
        if isinstance(tg, dict):
            n = str(tg.get("display_name") or tg.get("name") or "").strip().lower()
            if n:
                out.append(n)
    return out


def mat_tags(store: Store) -> dict[str, list[str]]:
    d = _load(store, MATTAG_KEY)
    return {k: v for k, v in d.items() if isinstance(v, list)}


def tag_names(m: dict[str, Any]) -> list[str]:
    """Namen der Tags eines Materials aus der API."""
    out = []
    for tg in m.get("tags") or []:
        n = (str(tg.get("display_name") or tg.get("name") or "") if isinstance(tg, dict) else str(tg)).strip()
        if n:
            out.append(n)
    return out


def has_tag(m: dict[str, Any]) -> bool:
    return any(n.lower() == TAG_NAME for n in tag_names(m))


def is_gone(m: dict[str, Any]) -> bool:
    """Gelöscht oder im Papierkorb von Filametrics (API: deleted_at / trash). Solche Materialien ohne Rolle gehören nicht in die Liste."""
    return bool(m.get("trash") or m.get("deleted_at"))


def tagged(store: Store) -> dict[str, Any]:
    """Zuletzt gelesene Materialien mit dem Tag „Swatch“: {"ts": …, "items": {mid: Material}}."""
    d = _load(store, TAG_KEY)
    return {"ts": float(d.get("ts") or 0), "items": d.get("items") if isinstance(d.get("items"), dict) else {},
            "mtags": d.get("mtags") if isinstance(d.get("mtags"), dict) else {}}


def tags_due(store: Store, now: float | None = None) -> bool:
    """Neu lesen, wenn der Stand älter als ein Tag ist oder die Rollen seitdem neu abgeglichen wurden (dann höchstens stündlich)."""
    now = now or time.time()
    if "mtags" not in _load(store, TAG_KEY) or not _load(store, TAG_KEY).get("full_ts") or _load(store, TAG_KEY).get("full_v") != FULL_VER:  # Stand von früher ohne Tags der Materialien → einmal neu lesen
        return True
    ts = tagged(store)["ts"]
    rolls_ts = float(store.settings().get("fm_sync_ts") or 0)
    return now - ts > TAG_EVERY_S or (rolls_ts > ts and now - ts > 3600)


async def sync_tags(store: Store, session: Any, data_dir: Any, full: bool = False) -> bool:
    """Materialien mit dem Tag „Swatch“ aus Filametrics lesen (nur lesen).

    Schnell (Standard): nur Materialien „in use“ (die man hat), das sind wenige Seiten; Materialien ohne Bestand
    bleiben aus dem letzten Stand erhalten. ``full``: zusätzlich alle Materialien durchsehen (viele Seiten); passiert auf Knopfdruck,
    beim ersten Abgleich und danach höchstens wöchentlich, damit auch Materialien mit Swatch-Tag, aber ohne Rolle in der Liste stehen."""
    global progress
    key = _fm.get_key(data_dir)
    if not key:
        return False
    old = tagged(store)
    full_ts = float(_load(store, TAG_KEY).get("full_ts") or 0)
    full = full or time.time() - full_ts > FULL_EVERY_S or _load(store, TAG_KEY).get("full_v") != FULL_VER  # Materialien ohne Rolle (Swatch-Tag, Bestand 0) nur beim ersten Mal und dann wöchentlich
    client = _fm.Client(session, key)
    client.on_page = lambda p, n: _set_progress(f"{p}/{n}")
    client.max_pages, client.parallel = 400, 6  # ganzer Katalog (rund 175 Seiten), mehrere Seiten gleichzeitig
    try:
        progress = "…"
        in_use = await client.pages("/api/materials/in-use", {})
        raw = await client.pages("/api/materials/", {}) if full else []
    except Exception:  # noqa: BLE001 – Netz, Limit …: alten Stand behalten, in einer Stunde noch einmal versuchen
        store.set_setting(TAG_KEY, json.dumps({"ts": time.time() - TAG_EVERY_S + 3600, "items": old["items"], "mtags": old["mtags"], "full_ts": full_ts, "full_v": _load(store, TAG_KEY).get("full_v")}, ensure_ascii=False))
        return False
    finally:
        progress = ""
    seen = {mid_from_text(str(m.get("id") or "")) for m in in_use + raw}
    items = {} if full else {k: v for k, v in old["items"].items() if k not in seen}
    stocked = {mid_from_text(str(m.get("id") or "")) for m in in_use}  # „in use“ = Materialien mit Rolle (vor dem Nachprüfen)
    if not full:  # bekannte Swatches ohne Bestand einzeln nachprüfen (Tag evtl. entfernt); Fehler → alter Stand bleibt
        for mid in list(items)[:60]:
            try:
                m = await client.get(f"/api/materials/{mid}")
            except _fm.ApiError as ex:
                if ex.status == 404:
                    items.pop(mid, None)
                continue
            except Exception:  # noqa: BLE001
                continue
            if isinstance(m, dict) and m.get("id"):
                in_use.append(m)
                if not has_tag(m) or is_gone(m):
                    items.pop(mid, None)
    mt = mat_tags(store)
    for m in in_use + raw:
        mid = mid_from_text(str(m.get("id") or ""))
        if mid:
            names = tag_names(m)
            if names:
                mt[mid] = names
            else:
                mt.pop(mid, None)
        x = info(m) if has_tag(m) and (not is_gone(m) or mid in stocked) else None  # Papierkorb: nur mit Rolle im Bestand behalten
        if x:
            items[x["mid"]] = {k: x[k] for k in ("brand", "type", "name", "color_name", "color", "tags")}
    # Tags aller gelesenen Materialien merken: das Etikett nimmt daraus Zusätze wie Matte oder Silk
    mtags = {**old.get("mtags", {}), **{mid_from_text(str(m.get("id") or "")): tag_names(m) for m in in_use + raw if m.get("id")}}
    store.set_setting(TAG_KEY, json.dumps({"ts": time.time(), "items": items, "mtags": mtags,
                                                   "full_ts": time.time() if full else full_ts,
                                                   "full_v": FULL_VER if full else _load(store, TAG_KEY).get("full_v")}, ensure_ascii=False))
    store.set_setting(MATTAG_KEY, json.dumps(mt, ensure_ascii=False))
    return True


progress = ""
_task: Any = None
_full_run = False  # der laufende Abgleich ist der große („Auch ohne Bestand suchen“)


def _set_progress(text: str) -> None:
    global progress
    progress = text


def running() -> bool:
    return _task is not None and not _task.done()


def start_sync(store: Store, session: Any, data_dir: Any, full: bool = False) -> None:
    """Swatch-Tags im Hintergrund lesen: die Seite erscheint sofort, die Liste kann viele Seiten haben."""
    import asyncio

    global _task, _full_run
    if not running():
        _full_run = full
        _task = asyncio.ensure_future(sync_tags(store, session, data_dir, full))


def opened(r: dict[str, Any]) -> bool:
    """Rolle angebrochen: Restgewicht deutlich unter dem Startgewicht (Toleranz 3 %, mind. 10 g)."""
    g, start = r.get("g") or 0, r.get("start") or 0
    return g > 0 and start > 0 and g < start - max(10.0, start * 0.03)


def materials(store: Store) -> list[dict[str, Any]]:
    """Materialien aus dem Rollen-Cache (mit Gramm und Rollenzahl) plus einzeln nachgeladene, nach Hersteller sortiert."""
    out: dict[str, dict[str, Any]] = {}
    for r in _fm.rolls(store):
        mid = mid_from_text(str(r.get("mid") or ""))
        if not mid:
            continue
        x = out.setdefault(mid, {"mid": mid, "brand": r.get("brand") or "", "type": r.get("type") or "", "name": r.get("name") or "",
                                 "color_name": r.get("color_name") or "", "color": r.get("color") or "", "g": 0.0, "rolls": 0, "open": 0})
        if (r.get("g") or 0) > 0:
            x["g"] += r["g"]
            x["rolls"] += 1
            if opened(r):
                x["open"] += 1
    tg = tagged(store)["items"]
    for mid, x in {**_load(store, EXTRA_KEY), **tg}.items():
        if mid not in out and isinstance(x, dict):
            out[mid] = {**x, "mid": mid, "g": 0.0, "rolls": 0, "open": 0}
    mtags = tagged(store)["mtags"]
    for mid, x in out.items():
        x["swatch"] = mid in tg
        x["tags"] = mtags.get(mid) or (tg.get(mid) or {}).get("tags") or x.get("tags") or []
    return sorted(out.values(), key=lambda x: (x["brand"].lower(), x["type"], x["color_name"].lower() or x["name"].lower()))


def remember(store: Store, m: dict[str, Any]) -> None:
    """Ein einzeln nachgeladenes Material (ohne Rolle im Bestand) merken."""
    d = _load(store, EXTRA_KEY)
    d[m["mid"]] = {k: m[k] for k in ("brand", "type", "name", "color_name", "color")}
    store.set_setting(EXTRA_KEY, json.dumps(d, ensure_ascii=False))


def done(store: Store) -> dict[str, str]:
    """Material-ID → Datum (YYYY-MM-DD), an dem das Etikett gedruckt wurde."""
    return {k: str(v) for k, v in _load(store, DONE_KEY).items()}


def mark_done(store: Store, mids: list[str], day: str, undo: bool = False) -> None:
    d = _load(store, DONE_KEY)
    for mid in mids:
        if undo:
            d.pop(mid, None)
        else:
            d[mid] = day
    store.set_setting(DONE_KEY, json.dumps(d))


def clean_day(raw: str | None) -> str:
    """Datum aus ?date=YYYY-MM-DD, sonst heute."""
    try:
        return datetime.strptime(str(raw or ""), "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return datetime.now().strftime("%Y-%m-%d")


def clean_dx(raw: Any) -> float:
    """X-Versatz in mm aus ?dx=, begrenzt auf ±4 mm."""
    try:
        return max(-4.0, min(4.0, round(float(str(raw or 0).replace(",", ".")), 1)))
    except ValueError:
        return 0.0


def _day_text(day: str) -> str:
    from .ui import fmt_date

    return fmt_date(datetime.strptime(day, "%Y-%m-%d"), "date")


# ---- Etikett -------------------------------------------------------------------

def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and draw.textlength(trial, font=font) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    return lines + ([cur] if cur else [])


# Zusätze, die aufs Etikett gehören (Schreibweise → Anzeige). Reihenfolge wie im Namen.
MODIFIERS = {"matte": "Matte", "matt": "Matte", "silk": "Silk", "cf": "CF", "gf": "GF", "hf": "HF", "hs": "HS", "translucent": "Translucent",
             "marble": "Marble", "glow": "Glow", "wood": "Wood", "metal": "Metal", "lite": "Lite", "galaxy": "Galaxy",
             "glitter": "Glitter", "sparkle": "Sparkle", "neon": "Neon", "gradient": "Gradient", "fast-gradient": "Fast Gradient", "transparent": "Transparent"}
# Mehrwort-Schreibweisen → Kurzform (vor dem Zerlegen in Wörter)
PHRASES = [(re.compile(r"\bfast[\s-]+gradient\b", re.I), "Fast-Gradient"), (re.compile(r"\bhigh[\s-]*speed\b", re.I), "HS"), (re.compile(r"\bcarbon[\s-]*fib(?:er|re)s?\b", re.I), "CF"),
           (re.compile(r"\bglass[\s-]*fib(?:er|re)s?\b", re.I), "GF"), (re.compile(r"\bglow[\s-]*in[\s-]*the[\s-]*dark\b", re.I), "Glow")]
# aus Tags (nur wenn der Name keinen Zusatz nennt); alles andere (Bio-based, Abrasive, Swatch …) bleibt weg
TAG_MODIFIERS = {"matte": "Matte", "silk": "Silk", "translucent": "Translucent", "contains carbon fiber": "CF", "contains glass fiber": "GF",
                 "imitates marble": "Marble", "glow in the dark": "Glow", "imitates wood": "Wood", "high speed": "HS", "glitter": "Glitter", "neon": "Neon",
                 "transparent": "Transparent", "contains wood": "Wood"}
DROP_WORDS = {"basic", "panchroma"}  # Produktlinien, die nichts über das Material sagen


def _word(w: str) -> str:
    """Wort als Regex für ganze Wörter (nicht Teil von Wörtern wie PLA+ oder 2.0)."""
    return r"(?<![\w+.])" + re.escape(w) + r"(?![\w+])"


def label_parts(m: dict[str, Any]) -> tuple[str, str]:
    """Texte fürs Etikett: (Sortenzeile, Farbe).

    Aus dem Materialnamen werden Hersteller und Sorte entfernt (nur ganze Wörter, ohne Groß-/Kleinschreibung, „Bambu Lab“ = „BambuLab“),
    Zusätze wie Matte, Silk, CF, GF wandern in die Sortenzeile („PLA Matte“), die Farbe steht allein darunter. Nennt der Name keinen
    Zusatz, kommt er aus den Tags. Alles nur fürs Etikett, in Filametrics ändert sich nichts. Die Farbe wird nie leer."""
    brand, typ = (m.get("brand") or "").strip(), (m.get("type") or "").strip()
    raw = (m.get("name") or m.get("color_name") or "").replace("™", " ").replace("®", " ")
    for pat, short in PHRASES:
        raw = pat.sub(short, raw)
    raw = re.sub(r"\bPLA\s*(\+|plus\b)", "PLA+", raw, flags=re.I)  # „PLA Plus“, „PLA +“ → PLA+
    text = f" {raw} "
    if re.search(_word("PLA+"), text, re.I):
        typ = "PLA+"
    # Hersteller (auch „BambuLab“ für „Bambu Lab“) und Sorte entfernen
    if brand:
        compact = re.sub(r"\s+", "", brand)
        text = re.sub(r"(?<![\w])" + r"\s*".join(re.escape(c) for c in compact) + r"(?![\w])", " ", text, flags=re.I)
    for t_ in {typ, typ.rstrip("+"), re.sub(r"\s+", "", typ)} - {""}:
        text = re.sub(_word(t_), " ", text, flags=re.I)
    version = re.search(r"(?<![\w.])\d+\.\d+(?![\w.])", text)
    if version:
        text = text.replace(version.group(0), " ")
    words = text.split()
    mods: list[str] = []
    rest: list[str] = []
    for w in words:
        key = w.lower().strip("+-–:,")
        if key in MODIFIERS:
            if MODIFIERS[key] not in mods:
                mods.append(MODIFIERS[key])
        elif key in DROP_WORDS:
            continue
        else:
            rest.append(w)
    if not mods:  # Name nennt keinen Zusatz → aus den Tags
        for tg in m.get("tags") or []:
            x = TAG_MODIFIERS.get(str(tg).lower())
            if x and x not in mods and not re.search(_word(x), " ".join(rest), re.I):
                mods.append(x)
    color = " ".join(rest).strip(" -–—:·,/+")
    if not color:  # nie leer: Zusatz bleibt Farbe („PLA Marble“), sonst der Farbname aus Filametrics
        color = mods.pop(0) if mods else (m.get("color_name") or m.get("name") or "").strip()
    line = " ".join([typ] + mods + ([version.group(0)] if version else [])).strip()
    return line, color


def label_png(m: dict[str, Any], day: str, dpi: int = DPI, dx: float = 0.0) -> bytes:
    """40 × 30 mm: links Hersteller, Sorte, Farbe und Druckdatum, rechts der QR-Code.

    ``dpi`` 300 für PDF/PNG; 203 für den Niimbot B1 (320 × 240 Pixel, QR-Module auf ganzen Pixeln).
    ``dx`` verschiebt das ganze Etikett in mm nach rechts (negativ: nach links), falls der Drucker versetzt druckt."""
    from .export import _font

    k = dpi / DPI

    def px(v: float) -> int:
        return max(1, round(v * k))

    W, H = round(W_MM / 25.4 * dpi), round(H_MM / 25.4 * dpi)
    ink, white = (0, 0, 0), (255, 255, 255)
    out = Image.new("RGB", (W, H), white)
    url = mat_url(m["mid"])
    n = len(_qr.matrix(url, "L"))
    mod = max(2, int(W * 0.42) // n)  # ganze Pixel pro Modul, QR-Code etwa 42 % der Breite
    q = _qr.image(url, module=mod, border=0, fg=ink, bg=white, level="L")
    qr_x = W - q.width - 4 * mod  # rechts mindestens 4 Module Ruhezone
    d = ImageDraw.Draw(out)
    pad = px(14)
    f_day = _font("sans-b", px(32))
    day_h = sum(f_day.getmetrics())

    def block(text: str, kinds: str, sizes: tuple[int, ...], max_lines: int, max_h: int, room: int) -> tuple[Any, list[str]]:
        """Größte Schrift, bei der der Text in höchstens ``max_lines`` Zeilen und ``max_h`` Höhe passt."""
        for size in sizes:
            f = _font(kinds, px(size))
            lines = _wrap(d, text, f, room)
            if (len(lines) <= max_lines and all(d.textlength(x, font=f) <= room for x in lines)
                    and len(lines) * (sum(f.getmetrics()) + 1) <= max_h):
                return f, lines
        f = _font(kinds, px(sizes[-1]))
        lines = _wrap(d, text, f, room)[:max_lines]
        while lines and d.textlength(lines[-1], font=f) > room:  # zu lang: hinten kürzen
            lines[-1] = lines[-1][:-2].rstrip() + "…" if len(lines[-1]) > 2 else ""
            if not lines[-1]:
                lines.pop()
        return f, lines

    # oben über die ganze Breite: Hersteller (fett, groß)
    y = pad - px(6)
    f_brand, lines = block(m.get("brand") or "", "sans-b", (46, 42, 38, 34, 30, 26), 1, px(70), W - 2 * pad)
    if not lines:
        f_brand, lines = block(m.get("brand") or "", "sans-b", (26, 22), 2, px(70), W - 2 * pad)
    for line in lines:
        d.text((pad, y), line, font=f_brand, fill=ink)
        y += sum(f_brand.getmetrics()) + 1
    top = y + px(2)
    # QR-Code rechts unter dem Hersteller, mittig im restlichen Platz
    qy = top + max(0, (H - top - q.height - 2 * mod) // 2)
    out.paste(q, (qr_x, min(qy, H - q.height - 3 * mod)))
    # links: Sorte (mittel, fett), darunter die Farbe so groß wie möglich (fett), unten das Datum
    room = qr_x - 3 * mod - pad
    type_line, color_text = label_parts(m)
    f_typ, lines = block(type_line, "sans-b", (40, 36, 32, 28), 1, px(60), room)
    if not lines or " ".join(lines) != type_line:  # passt nicht in eine Zeile → zwei Zeilen, nicht winzig
        f_typ, lines = block(type_line, "sans-b", (32, 28, 25, 22), 2, px(80), room)
    for line in lines:
        d.text((pad, y), line, font=f_typ, fill=(60, 60, 60))
        y += sum(f_typ.getmetrics()) + 1
    avail = H - pad - day_h - px(4) - y
    f_col, lines = block(color_text, "sans-b", (50, 46, 42, 38, 34, 31, 28, 25, 22, 20), 4, avail, room)
    for line in lines:
        d.text((pad, y), line, font=f_col, fill=ink)
        y += sum(f_col.getmetrics()) + 1
    d.text((pad, H - pad - day_h + px(4)), _day_text(day), font=f_day, fill=(50, 50, 50))
    shift = round(clean_dx(dx) / 25.4 * dpi)
    if shift:
        moved = Image.new("RGB", (W, H), white)
        moved.paste(out, (shift, 0))
        out = moved
    buf = io.BytesIO()
    out.save(buf, "PNG", dpi=(dpi, dpi))
    return buf.getvalue()


def file_name(m: dict[str, Any]) -> str:
    base = " ".join(x for x in (m.get("brand"), m.get("type"), m.get("color_name") or m.get("name")) if x)
    return "swatch_" + (re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_") or m["mid"][:8])


def zip_bytes(mats: list[dict[str, Any]], day: str, dx: float = 0.0) -> bytes:
    buf = io.BytesIO()
    seen: dict[str, int] = {}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for m in mats:
            n = file_name(m)
            seen[n] = seen.get(n, 0) + 1
            z.writestr(f"{n}{'' if seen[n] == 1 else '_' + str(seen[n])}.png", label_png(m, day, DPI, dx))
    return buf.getvalue()


def labels_pdf(mats: list[dict[str, Any]], day: str, dx: float = 0.0) -> bytes:
    """PDF zum Drucken auf dem Etikettendrucker: Seitengröße genau 40 × 30 mm, ein Etikett pro Seite."""
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    size = (W_MM * mm, H_MM * mm)
    c = canvas.Canvas(buf, pagesize=size)
    c.setTitle(t("Swatch-Etiketten"))
    for m in mats or [{"mid": "", "brand": t("Keine Materialien gewählt."), "type": "", "color_name": ""}]:
        c.drawImage(ImageReader(io.BytesIO(label_png(m, day, DPI, dx))), 0, 0, *size)
        c.showPage()
    c.save()
    return buf.getvalue()


# ---- Seite ---------------------------------------------------------------------

CSS = """
.swbar{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:4px 0 14px}
.swbar input[type=search],.swbar input[type=date],.swbar input[type=number]{height:34px;border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--fg);padding:0 10px;font:inherit}
.swbar input[type=search]{flex:1;min-width:160px;max-width:320px}
.swbar label{font-size:14px;color:var(--muted);display:inline-flex;gap:6px;align-items:center}
.swgo{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 14px;position:sticky;top:0;z-index:2;background:var(--bg);padding:6px 0}
.swgo .n{color:var(--muted);font-size:14px;align-self:center}
.swl{display:flex;flex-direction:column;gap:6px}
.swr{display:grid;grid-template-columns:24px 28px minmax(120px,1fr) auto auto;gap:6px 12px;align-items:center;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px 12px}
.swr.hl{border-color:var(--accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--accent) 30%,transparent)}
.swr[hidden]{display:none}
.swr .dot{width:22px;height:22px;border-radius:50%;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--fg) 22%,transparent)}
.swr .nm b{display:block;line-height:1.25}.swr .nm small{color:var(--muted)}
.swr .st{font-size:13px;color:var(--muted);text-align:right;white-space:nowrap}
.swr .st.ok{color:var(--ok,#2a9d5c)}
.swr .ac{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.swbar .chips{display:flex;gap:6px;flex-wrap:wrap}
.swbar .chips button{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 12px;border:1px solid var(--line);border-radius:999px;background:var(--card);color:var(--fg);font:inherit;font-size:14px;font-weight:600;cursor:pointer}
.swbar .chips button.on{background:var(--accent);border-color:var(--accent);color:var(--bg)}
.swbar .chips i{font-style:normal;opacity:.7;font-weight:500}
.swnote{color:var(--muted);font-size:13.5px;margin:14px 2px}
@media(max-width:640px){.swr{grid-template-columns:24px 28px 1fr}.swr .st,.swr .ac{grid-column:3;justify-content:flex-start;text-align:left}}
"""

JS = _search.JS + r"""
(function(){
let flt='';const fb=[...document.querySelectorAll('#swf [data-f]')];
function fok(r,f){if(f.includes('sw1')&&r.dataset.sw!=='1')return false;if(f.includes('sw0')&&r.dataset.sw!=='0')return false;if(f.includes('pr0')&&r.dataset.pr!=='0')return false;if(f.includes('op1')&&r.dataset.op!=='1')return false;return true;}
function vis(r){return plMatch(r.dataset.q,(q&&q.value||''))&&fok(r,flt);}
function recount(){fb.forEach(b=>{const i=b.querySelector('i');if(i)i.textContent=rows.filter(r=>fok(r,b.dataset.f)).length;});}
function apply(){rows.forEach(r=>{r.hidden=!vis(r);});}
fb.forEach(b=>b.addEventListener('click',()=>{flt=b.dataset.f;fb.forEach(x=>x.classList.toggle('on',x===b));apply();try{sessionStorage.setItem('pl_swf',flt);}catch(x){}}));
const q=document.getElementById('swq'),rows=[...document.querySelectorAll('.swr')],all=document.getElementById('swall'),cnt=document.getElementById('swn');
function upd(){const n=rows.filter(r=>r.querySelector('input[name=ids]').checked).length;if(cnt)cnt.textContent=n;}
if(q)q.addEventListener('input',()=>{apply();try{sessionStorage.setItem('pl_swq',q.value);}catch(x){}});
try{ // Suche und Filter bleiben beim Neuladen (z. B. während des Abgleichs) erhalten
 const sq=sessionStorage.getItem('pl_swq'),sf=sessionStorage.getItem('pl_swf');
 if(q&&sq)q.value=sq;if(sf){const b=fb.find(x=>x.dataset.f===sf);if(b){flt=sf;fb.forEach(x=>x.classList.toggle('on',x===b));}}apply();}catch(x){}
// Abgleich-Knöpfe ohne Seitenwechsel auslösen, dann neu laden (Suche bleibt, siehe oben)
document.querySelectorAll('button[formaction^="filament/labels/tags"]').forEach(b=>b.addEventListener('click',async ev=>{ev.preventDefault();b.disabled=true;
 try{await fetch(b.getAttribute('formaction'),{method:'POST'});}catch(x){}location.reload();}));
if(all)all.addEventListener('change',()=>{rows.forEach(r=>{if(!r.hidden)r.querySelector('input[name=ids]').checked=all.checked;});upd();});
rows.forEach(r=>r.querySelector('input[name=ids]').addEventListener('change',upd));upd();
// „Als gedruckt markieren“ ohne Neuladen der Seite: so bleibt die Bluetooth-Verbindung zum Drucker bestehen
const mk=document.querySelector('button[formaction="filament/labels/done"]');
if(mk)mk.addEventListener('click',async ev=>{ev.preventDefault();
 const f=new FormData(mk.form),day=String(f.get('date')||''),ids=f.getAll('ids');if(!ids.length)return;
 let ok=false;try{ok=(await fetch('filament/labels/done',{method:'POST',body:f})).ok;}catch(x){}
 if(!ok){mk.form.submit();return;}
 const lbl=mk.dataset.pd||'',d=new Date(day+'T12:00:00').toLocaleDateString(undefined,{day:'2-digit',month:'2-digit',year:'numeric'});
 rows.forEach(r=>{const c=r.querySelector('input[name=ids]');if(!c.checked)return;r.dataset.pr='1';c.checked=false;
  const st=r.querySelector('.st');if(st&&!st.querySelector('small')){st.className='st ok';st.innerHTML='✓ '+lbl.replace('{d}',d)+'<br><small style="color:var(--muted)">'+st.textContent+'</small>';}});
 upd();recount();apply();});
document.querySelectorAll('[data-copy]').forEach(b=>b.addEventListener('click',()=>{
 const u=b.dataset.copy,ok=()=>{const o=b.textContent;b.textContent='✓';setTimeout(()=>{b.textContent=o;},1200);};
 if(navigator.clipboard&&window.isSecureContext)navigator.clipboard.writeText(u).then(ok);
 else{const a=document.createElement('textarea');a.value=u;document.body.appendChild(a);a.select();try{document.execCommand('copy');ok();}catch(x){}a.remove();}}));
const h=document.querySelector('.swr.hl');if(h)h.scrollIntoView({block:'center'});
// Niimbot B1: das Bild (203 dpi, 320 × 240 px) holt der Browser vom Server und schickt es per Web Bluetooth an den Drucker
const bb=document.getElementById('swb1'),bs=document.getElementById('swb1s'),chk=document.getElementById('swchk'),rd=document.getElementById('swrd'),raw=document.getElementById('swraw');
if(chk){try{chk.checked=localStorage.getItem('pl_b1chk')==='1';}catch(x){}chk.addEventListener('change',()=>{try{localStorage.setItem('pl_b1chk',chk.checked?'1':'0');}catch(x){}});}
const dxi=document.getElementById('swdx');
if(dxi){try{const v=localStorage.getItem('pl_swdx');if(v!==null)dxi.value=v;}catch(x){}dxi.addEventListener('change',()=>{try{localStorage.setItem('pl_swdx',dxi.value);}catch(x){}});}
const TOL=2;
async function rollInfo(c){try{return await c.fetchRfidInfo();}catch(x){return {};}}
function rollCheck(r,count,M,noask){
 const out={info:'',warn:[]},li=r&&r.labelRfidInfo,pi=r&&r.paperInfo&&r.paperInfo.valid?r.paperInfo:null;
 let w=pi&&pi.paperWidth,h=pi&&pi.totalHeight,g=(pi&&pi.gapHeight)||0,txt='';
 if(!(w>0&&h>0)&&li&&li.tagPresent&&li.barCode&&!noask){ // Größe nicht lesbar: nach dem Barcode der Rolle gemerkt?
  let m={};try{m=JSON.parse(localStorage.getItem('pl_b1rolls')||'{}');}catch(x){}
  const k=m[li.barCode];if(k){w=k[0];h=k[1];g=0;}
  else{const a=prompt(M.size.replace('{c}',li.barCode),'40x30');const q=/^\s*(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*$/i.exec(a||'');
   if(q){w=+q[1].replace(',','.');h=+q[2].replace(',','.');m[li.barCode]=[w,h];try{localStorage.setItem('pl_b1rolls',JSON.stringify(m));}catch(x){}}}
 }
 if(w>0&&h>0){
  txt=M.roll.replace('{w}',+w.toFixed(1)).replace('{h}',+(h-g).toFixed(1));
  const okW=Math.abs(w-40)<=TOL,okH=Math.abs(h-30)<=TOL||Math.abs(h-g-30)<=TOL;
  if(!okW||!okH)out.warn.push(M.wrong.replace('{w}',+w.toFixed(1)).replace('{h}',+(h-g).toFixed(1)));
 }else txt=M.unknown;
 if(li&&li.tagPresent&&li.allPaper>0){const left=li.allPaper-li.usedPaper;txt+=' · '+M.left.replace('{n}',left).replace('{all}',li.allPaper);
  if(left<count)out.warn.push(M.short.replace('{n}',left).replace('{c}',count));}
 out.info=txt;return out;}
// Verbindung: den Drucker nach Neuladen/Zurück ohne neues Pairing wiederfinden (Chrome merkt sich die Erlaubnis, getDevices)
async function b1conn(n,cur){
 if(cur&&cur.isConnected())return cur;
 const c=new (window.__swClient||n.NiimbotBluetoothClient)();
 let dev=null;
 try{if(navigator.bluetooth&&navigator.bluetooth.getDevices){const ds=await navigator.bluetooth.getDevices(),id=localStorage.getItem('pl_b1dev');dev=ds.find(d=>d.id===id)||null;}}catch(x){}
 if(dev){try{await c.connect({authorizedDevice:dev});}catch(x){dev=null;}}
 if(!dev||!c.isConnected())await c.connect();
 try{const d=c.gattServer&&c.gattServer.device;if(d&&d.id)localStorage.setItem('pl_b1dev',d.id);}catch(x){}
 return c;}
if(bb){const M=JSON.parse(bb.dataset.msg),n=window.niimbluelib;let cl=null;setInterval(()=>{if(cl&&!cl.isConnected())cl=null;},1000);try{const v=localStorage.getItem('pl_b1dens');if(v)document.getElementById('swdens').value=v;}catch(x){}
 if(!n||!n.NiimbotBluetoothClient.isAvailable()||!window.isSecureContext||window.top!==window.self){bb.disabled=true;bs.textContent=M.na;}
 else{if(rd)rd.addEventListener('click',async()=>{rd.disabled=true;try{bs.textContent=M.conn;if(!cl||!cl.isConnected()){cl=await b1conn(n,cl);}const c=cl;const ri=await rollInfo(c);raw.textContent=JSON.stringify(ri,null,1);raw.hidden=false;
   const rc=rollCheck(ri,1,M,true);bs.textContent=rc.info;}catch(x){bs.textContent=M.err+' '+(x&&x.message||x);}rd.disabled=false;});
 bb.addEventListener('click',async()=>{
  const ids=[...document.querySelectorAll('input[name=ids]:checked')].map(i=>i.value),day=document.querySelector('input[name=date]').value;
  if(!ids.length){bs.textContent=M.none;return;}
  const dens=document.getElementById('swdens');try{localStorage.setItem('pl_b1dens',dens.value);}catch(x){}
  bb.disabled=true;let task=null;
  try{
   if(!cl||!cl.isConnected()){bs.textContent=M.conn;cl=await b1conn(n,cl);}
   // eingelegte Rolle prüfen (RFID/Kalibrierung des Druckers): Größe und Restmenge; ohne lesbaren Chip wird trotzdem gedruckt
   if(chk.checked){const ri=await rollInfo(cl);console.log('B1 roll',JSON.stringify(ri));const rc=rollCheck(ri,ids.length,M);bs.textContent=rc.info||'';
    if(rc.warn.length&&!confirm(rc.warn.join('\n')+'\n\n'+M.ask)){bs.textContent=rc.warn[0];bb.disabled=false;return;}}
   task=cl.protocol.newPrintTask(cl.getPrintTaskType()||'B1',{totalPages:ids.length,statusPollIntervalMs:100,statusTimeoutMs:8000,pageColor:n.PageColorType.SingleColor,density:+dens.value});
   // alle Bilder vorab (parallel) holen und umwandeln, damit zwischen den Etiketten keine Wartezeit für den Server entsteht
   const dxv=encodeURIComponent((document.getElementById('swdx')||{}).value||0);
   bs.textContent=M.prep.replace('{n}',ids.length);
   const pages=await Promise.all(ids.map(async id=>{
    const bmp=await createImageBitmap(await (await fetch('export/swatch/'+id+'.png?dpi=203&date='+day+'&dx='+dxv)).blob());
    const c=document.createElement('canvas');c.width=320;c.height=240;const x=c.getContext('2d');x.fillStyle='#fff';x.fillRect(0,0,320,240);x.drawImage(bmp,0,0,320,240);
    return n.ImageEncoder.encodeCanvas(c,n.PageColorType.SingleColor,'top');}));
   await task.printInit();
   for(let i=0;i<pages.length;i++){
    bs.textContent=M.print.replace('{i}',i+1).replace('{n}',ids.length);
    await task.printPage(pages[i],1);
    await task.waitForPageFinished();
   }
   await task.waitForFinished();bs.textContent=M.done.replace('{n}',ids.length);
  }catch(x){bs.textContent=M.err+' '+(x&&x.message||x);}
  finally{try{if(task)await task.printEnd();}catch(x){}bb.disabled=false;}
 });}}
})();
"""


def page(store: Store, base: str, hl: str = "", note: str = "") -> str:
    """Tab „Etiketten“ im Filament-Menü."""
    from . import ideas as _ideas
    from .filneed import CSS as FN_CSS
    from .filneed import head
    from .ui import fmt_ts, layout

    mats = materials(store)
    printed = done(store)
    today = datetime.now().strftime("%Y-%m-%d")
    rows = []
    for m in mats:
        mid = m["mid"]
        url = mat_url(mid)
        title = " ".join(x for x in label_parts(m) if x)  # wie aufs Etikett: Sorte + Zusätze (Matte, Translucent …), dann Farbe
        q = e(_search.haystack(m["brand"], m["type"], m["name"], m["color_name"], title, " ".join(m.get("tags") or [])))
        stock = (f'{m["g"]:.0f} g · ' + tn(m["rolls"], "{n} Rolle", "{n} Rollen")) if m["rolls"] else t("kein Bestand")
        pd = printed.get(mid)
        state = (f'<span class="st ok">✓ {e(t("gedruckt am {d}", d=_day_text(pd)))}</span>' if pd
                 else f'<span class="st">{e(stock)}</span>')
        if pd:
            state = f'<span class="st ok">✓ {e(t("gedruckt am {d}", d=_day_text(pd)))}<br><small style="color:var(--muted)">{e(stock)}</small></span>'
        dot = f'<span class="dot" style="background:{e(m["color"])}"></span>' if m["color"] else '<span class="dot"></span>'
        rows.append(
            f'<div class="swr{" hl" if mid == hl else ""}" data-q="{q}" data-sw="{1 if m.get("swatch") else 0}" data-pr="{1 if pd else 0}" data-op="{1 if m.get("open") else 0}"><input type="checkbox" name="ids" value="{e(mid)}"{" checked" if mid == hl else ""}>{dot}'
            f'<span class="nm"><b>{e(title or t("Material"))}</b><small>{e(m["brand"])}{" · 🏷 " + e(t("Swatch vorhanden")) if m.get("swatch") else ""}{" · 📂 " + e(tn(m["open"], "{n} Rolle angebrochen", "{n} Rollen angebrochen")) if m.get("open") else ""}</small></span>{state}'
            f'<span class="ac"><a class="btn sm" href="export/swatch/{e(mid)}.png" target="_blank" rel="noopener">🖼 PNG</a>'
            f'<button type="button" class="btn sm" data-copy="{e(url)}" title="{e(t("Link für NFC-Tag kopieren"))}">🔗 {e(t("Link"))}</button>'
            f'<a class="btn sm" href="{e(url)}" target="_blank" rel="noopener" title="{e(t("In Filametrics öffnen"))}">↗</a></span></div>')
    n_sw = sum(1 for m in mats if m.get("swatch"))
    n_miss = sum(1 for m in mats if m.get("swatch") and m["mid"] not in printed)
    n_op = sum(1 for m in mats if not m.get("swatch") and m.get("open"))
    n_pr0 = sum(1 for m in mats if m["mid"] not in printed)
    ts = tagged(store)["ts"]
    busy = running()
    hi = ' style="border-color:var(--accent);color:var(--accent)"' if busy and _full_run else ""
    dis = f' disabled title="{e(t("Läuft gerade, die Seite aktualisiert sich von selbst."))}"' if busy else ""
    full_ts = float(_load(store, TAG_KEY).get("full_ts") or 0)
    tagbar = (f'<span class="muted" style="font-size:13px">{e((t("Swatch-Tag wird gelesen …") + (f" ({progress})" if progress and progress != "…" else "")) if busy else t("Swatch-Tag gelesen {when}", when=fmt_ts(ts)) if ts else t("Swatch-Tag noch nicht gelesen"))}</span>'
              f'<button type="submit" class="btn sm" formaction="filament/labels/tags" formmethod="post"{dis}>↻ {e(t("Swatch-Tags abgleichen"))}</button>'
              f'<button type="submit" class="btn sm" formaction="filament/labels/tags?all=1" formmethod="post"{dis}{hi} title="{e(t("Sieht alle Materialien durch, auch ohne Bestand. Dauert länger."))}">🔎 {e(t("Auch ohne Bestand suchen"))}</button>'
              + (f'<span class="muted" style="font-size:13px">{e(t("Alle Materialien zuletzt durchgesehen {when}", when=fmt_ts(full_ts)))}</span>' if full_ts and not busy else ""))
    msg = json.dumps({"na": t("Bluetooth-Druck geht nur in Chrome oder Edge, über HTTPS und nicht eingebettet (z. B. in Home Assistant)."),
                      "none": t("Erst Materialien auswählen."), "conn": t("Drucker wählen und verbinden …"),
                      "print": t("Druckt {i} von {n} …"),
                      "prep": t("Bereite {n} Etiketten vor …"),
                      "roll": t("Rolle: {w} × {h} mm"), "unknown": t("Rolle nicht erkannt, es wird ohne Prüfung gedruckt."),
                      "left": t("noch {n} von {all}"), "ask": t("Trotzdem drucken?"),
                      "wrong": t("Eingelegt sind Etiketten mit {w} × {h} mm, gedruckt wird auf 40 × 30 mm. Das Bild würde abgeschnitten."),
                      "short": t("Auf der Rolle sind noch {n} Etiketten, du willst {c} drucken."),
                      "size": t("Unbekannte Rolle (Barcode {c}). Größe in mm, z. B. 40x30:"), "done": t("{n} Etiketten gedruckt."), "err": t("Fehler:")}, ensure_ascii=False)
    dens = "".join(f'<option{" selected" if i == 3 else ""}>{i}</option>' for i in range(1, 6))
    b1 = (f'<div class="swbar"><button type="button" class="btn" id="swb1" data-msg="{e(msg)}">🖨 {e(t("Auf Niimbot B1 drucken"))}</button>'
          f'<label>{e(t("Dichte"))} <select id="swdens">{dens}</select></label>'
          f'<label><input type="checkbox" id="swchk"> {e(t("Rolle vor dem Druck prüfen"))}</label>'
          f'<button type="button" class="btn sm" id="swrd">{e(t("Rolle auslesen"))}</button>'
          f'<span class="muted" id="swb1s" style="font-size:13.5px"></span></div><pre id="swraw" hidden class="muted" style="font-size:12px;white-space:pre-wrap"></pre>')
    bm = ("javascript:(function(){location.href='" + base.replace("'", "") + "filament?tab=labels&u='+encodeURIComponent(location.href)})()")
    body = (
        f'{head(store, "labels")}'
        f'<form method="get" action="export/swatches.pdf"><div class="swbar">'
        f'<input type="search" id="swq" placeholder="{e(t("Suchen: Hersteller, Sorte, Farbe …"))}" autocomplete="off">'
        f'<label>{e(t("Druckdatum"))} <input type="date" name="date" value="{today}"></label>'
        f'<label title="{e(t("Verschiebt das ganze Etikett nach rechts (positiv) oder links (negativ), falls der Drucker versetzt druckt."))}">{e(t("Versatz X (mm)"))} <input type="number" name="dx" id="swdx" value="0" min="-4" max="4" step="0.5" style="width:78px"></label>'
        f'<label><input type="checkbox" id="swall"> {e(t("Alle auswählen"))}</label></div>'
        f'<div class="swbar" id="swf"><span class="chips"><button type="button" class="on" data-f="">{e(t("Alle"))} <i>{len(mats)}</i></button>'
        f'<button type="button" data-f="sw1">🏷 {e(t("Swatch vorhanden"))} <i>{n_sw}</i></button>'
        f'<button type="button" data-f="sw1pr0">{e(t("Swatch da, neues Etikett fehlt"))} <i>{n_miss}</i></button>'
        f'<button type="button" data-f="pr0">{e(t("Etikett noch nicht gedruckt"))} <i>{n_pr0}</i></button>'
        f'<button type="button" data-f="sw0">{e(t("ohne Swatch"))} <i>{len(mats) - n_sw}</i></button>'
        f'<button type="button" data-f="sw0op1" title="{e(t("Kein Swatch, aber eine Rolle ist schon angebrochen"))}">📂 {e(t("ohne Swatch, angebrochen"))} <i>{n_op}</i></button></span>{tagbar}</div>'
        f'<div class="swgo"><button class="btn" type="submit" formtarget="_blank">📄 {e(t("PDF (eine Seite pro Etikett)"))}</button>'
        f'<button class="btn" type="submit" formaction="export/swatches.zip">📦 {e(t("PNGs als ZIP"))}</button>'
        f'<button class="btn" type="submit" formaction="filament/labels/done" formmethod="post" data-pd="{e(t("gedruckt am {d}", d="{d}"))}">✓ {e(t("Als gedruckt markieren"))}</button>'
        f'<span class="n"><b id="swn">0</b> {e(t("gewählt"))}</span></div>'
        f'{b1}{note}'
        f'<div class="swl">{"".join(rows) or "<p class=muted>" + e(t("Noch keine Materialien. Erst in Einstellungen → Filametrics verbinden und abgleichen.")) + "</p>"}</div></form>'
        f'<p class="swnote">{e(t("Etikett 40 × 30 mm. Der QR-Code und ein NFC-Tag enthalten nur den Link zur Materialseite in Filametrics, sie funktionieren also auch unterwegs, solange du dort angemeldet bist."))}</p>'
        f'<p class="swnote">🔖 <a href="{e(bm)}">{e(t("Filametrics → printlog"))}</a> – '
        f'{e(t("Auf der Materialseite in Filametrics anklicken, dann öffnet sich das Etikett hier. Zum Einrichten in die Lesezeichenleiste ziehen."))}</p>')
    lib = '<script src="static/niimbluelib.min.js"></script>'  # MIT, app/static/niimbluelib.LICENSE.txt
    reload = "setTimeout(()=>location.reload(),5000);" if busy else ""  # Seite aktualisiert sich, sobald der Abgleich fertig ist
    return layout(t("Filament"), "filament", f"<style>{_ideas.CSS}{FN_CSS}{CSS}</style>{body}{lib}", JS + reload)
