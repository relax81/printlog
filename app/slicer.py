"""Slicer-Datei hochladen: Platten, Teile, Druckzeit und Filament für eine Kalkulation vorab.

* **.gcode.3mf** (Bambu Studio / OrcaSlicer, „Plattenschnitt-Datei exportieren“ oder „Alle geslicten Dateien“):
  ``Metadata/slice_info.config`` hat pro geslicter Platte Druckzeit (``prediction``, Sekunden), Gewicht und die
  Filamente (Typ, Farbe, Gramm) sowie die Objekte auf der Platte. Plattennamen stehen in ``model_settings.config``,
  der Drucker in ``project_settings.config``, Vorschaubilder unter ``Metadata/plate_N.png``.
* **.gcode**: eine Platte. Zeit, Gramm, Filamenttypen und -farben aus den Kommentaren im Kopf und am Ende der
  Datei (Bambu Studio, OrcaSlicer, PrusaSlicer, SuperSlicer, Cura grob). Gelesen werden nur Anfang und Ende.
* Ein **ungeslictes** Projekt-3MF hat keine Zeiten: dann eine klare Meldung.

Die Datei wird nur kurz verarbeitet. Standard: sofort löschen. Mit „Datei behalten“ bleibt sie unter
``DATA_DIR/slicer/`` liegen, hängt an der übernommenen Position, ist dort herunterladbar und wird mit der
Position bzw. dem Auftrag gelöscht. Nicht übernommene Dateien räumt ``cleanup`` nach einem Tag weg.
Ergebnis hat dieselbe Form wie die MakerWorld-Daten (``plates`` mit ``fil``), damit der Rechner sie direkt nimmt.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
import secrets
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .i18n import t

log = logging.getLogger("printlog.slicer")

MAX_UPLOAD = 1024 * 1024 * 1024    # 1 GB (alle Platten eines großen Projekts)
MAX_MEMBER = 8 * 1024 * 1024       # Konfigurationsdateien im 3MF
MAX_PNG = 4 * 1024 * 1024
MAX_PLATES = 60
MAX_FIL = 32
THUMB_PX = 200                     # Vorschaubild im Rechner und an der Position
HEAD, TAIL = 512 * 1024, 2 * 1024 * 1024
KEEP_DAYS = 1                      # behaltene, aber nie übernommene Dateien
TOKEN_RE = re.compile(r"[a-f0-9]{16}")
EXTS = (".gcode.3mf", ".3mf", ".gcode")


def slicer_dir(data_dir: Path) -> Path:
    d = data_dir / "slicer"
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_name(name: Any) -> str:
    """Dateiname ohne Pfad, nur harmlose Zeichen, höchstens 120 Zeichen."""
    n = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    n = re.sub(r"[^\w.\- ()+]", "_", n)[:120].strip(" .")
    return n or "datei.gcode.3mf"


def kind_of(name: str) -> str | None:
    n = name.lower()
    if n.endswith(".3mf"):
        return "3mf"
    if n.endswith(".gcode") or n.endswith(".gco") or n.endswith(".g"):
        return "gcode"
    return None


def new_token() -> str:
    return secrets.token_hex(8)


def kept_path(data_dir: Path, token: Any) -> Path | None:
    """Pfad einer behaltenen Datei zum Kennzeichen (``<token>-<name>``), None wenn ungültig/weg."""
    tok = str(token or "")
    if not TOKEN_RE.fullmatch(tok):
        return None
    d = data_dir / "slicer"
    if not d.is_dir():
        return None
    return next((p for p in d.iterdir() if p.is_file() and p.name.startswith(tok + "-")), None)


def delete_kept(data_dir: Path, token: Any) -> None:
    p = kept_path(data_dir, token)
    if p:
        p.unlink(missing_ok=True)


def cleanup(data_dir: Path, used: set[str]) -> int:
    """Liegengebliebene Uploads entfernen: Reste (tmp-) nach einer Stunde, behaltene ohne Position nach einem Tag."""
    d = data_dir / "slicer"
    if not d.is_dir():
        return 0
    now, n = time.time(), 0
    for p in d.iterdir():
        if not p.is_file():
            continue
        age = now - p.stat().st_mtime
        tok = p.name.split("-", 1)[0]
        if (p.name.startswith("tmp-") and age > 3600) or (not p.name.startswith("tmp-") and tok not in used and age > KEEP_DAYS * 86400):
            p.unlink(missing_ok=True)
            n += 1
    return n


# ---- Hilfen ------------------------------------------------------------------------------------------

def _f(v: Any) -> float | None:
    try:
        x = float(str(v).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return x if x == x and 0 <= x < 1e9 else None


def _color(v: Any) -> str | None:
    s = str(v or "").strip()
    if re.fullmatch(r"#?[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", s):
        return "#" + s.lstrip("#")[:6].upper()
    return None


def _thumb(raw: bytes | None) -> str | None:
    """PNG/JPG → kleines PNG als data:-URL (≈ 10–30 KB)."""
    if not raw:
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            im = im.convert("RGBA")
            im.thumbnail((THUMB_PX, THUMB_PX))
            out = io.BytesIO()
            im.save(out, "PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    except Exception:  # noqa: BLE001 – kaputtes Bild: einfach ohne
        return None


def thumb_bytes(data_url: Any) -> bytes | None:
    """data:-URL aus dem Rechner zurück in ein geprüftes, kleines PNG (für das Bild der Position)."""
    s = str(data_url or "")
    if not s.startswith("data:image/png;base64,") or len(s) > 400_000:
        return None
    try:
        raw = base64.b64decode(s.split(",", 1)[1], validate=True)
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            if im.width > 600 or im.height > 600:
                return None
            out = io.BytesIO()
            im.convert("RGBA").save(out, "PNG", optimize=True)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return None


def _objects(names: list[str]) -> list[str]:
    """Objektnamen zusammenfassen: [„Ritter“, „Ritter“, „Schild“] → [„Ritter ×2“, „Schild“]."""
    out: dict[str, int] = {}
    for n in names:
        n = re.sub(r"\.(stl|3mf|obj|step|stp)$", "", n.strip(), flags=re.I)[:60]
        if n:
            out[n] = out.get(n, 0) + 1
    return [f"{n} ×{c}" if c > 1 else n for n, c in out.items()][:40]


# ---- .gcode.3mf -----------------------------------------------------------------------------------------

def _read(z: zipfile.ZipFile, name: str, limit: int = MAX_MEMBER) -> bytes | None:
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > limit:
        return None
    with z.open(info) as fh:
        return fh.read(limit + 1)[:limit]


def _meta(el: ET.Element) -> dict[str, str]:
    return {m.get("key", ""): m.get("value", "") for m in el.findall("metadata")}


def _xml(raw: bytes | None) -> ET.Element | None:
    if not raw or b"<!DOCTYPE" in raw[:2000] or b"<!ENTITY" in raw:  # keine DTD/Entitäten (XML-Bomben)
        return None
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        return None


def _project(z: zipfile.ZipFile) -> dict[str, Any]:
    raw = _read(z, "Metadata/project_settings.config")
    if not raw:
        return {}
    try:
        d = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _plate_names(z: zipfile.ZipFile) -> dict[int, str]:
    root = _xml(_read(z, "Metadata/model_settings.config"))
    out: dict[int, str] = {}
    if root is None:
        return out
    for p in root.findall("plate"):
        m = _meta(p)
        idx = _f(m.get("plater_id"))
        if idx and m.get("plater_name", "").strip():
            out[int(idx)] = m["plater_name"].strip()[:80]
    return out


def parse_3mf(path: Path) -> dict[str, Any]:
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return {"error": t("Die Datei ist kein gültiges 3MF.")}
    with z:
        root = _xml(_read(z, "Metadata/slice_info.config"))
        proj = _project(z)
        names = _plate_names(z)
        gcodes = sorted(n for n in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.gcode", n))
        plates: list[dict[str, Any]] = []
        for el in (root.findall("plate") if root is not None else [])[:MAX_PLATES]:
            m = _meta(el)
            idx = int(_f(m.get("index")) or len(plates) + 1)
            sec = _f(m.get("prediction"))
            fil = []
            for f in el.findall("filament")[:MAX_FIL]:
                g = _f(f.get("used_g"))
                if g is None or g <= 0:
                    continue
                fil.append({"type": (f.get("type") or "").strip()[:20] or None, "name": None,
                            "color": _color(f.get("color")), "grams": round(g, 2)})
            if not fil and _f(m.get("weight")):
                fil = [{"type": None, "name": None, "color": None, "grams": round(_f(m.get("weight")) or 0, 2)}]
            objs = [o.get("name") or "" for o in el.findall("object") if (o.get("skipped") or "false").lower() != "true"]
            if not sec and not fil:
                continue  # Platte nicht geslict
            png = _read(z, f"Metadata/plate_{idx}_small.png", MAX_PNG) or _read(z, f"Metadata/plate_{idx}.png", MAX_PNG)
            plates.append({"index": idx, "name": names.get(idx, ""), "minutes": round(sec / 60, 1) if sec else None,
                           "thumb": _thumb(png), "fil": fil, "objects": _objects(objs), "count": len(objs)})
        if not plates and gcodes:  # ohne slice_info, aber mit G-Code (ältere/fremde Slicer)
            for n in gcodes[:MAX_PLATES]:
                idx = int(re.findall(r"\d+", n)[-1])
                with z.open(n) as fh:
                    head = fh.read(HEAD)
                g = _gcode_text(head, b"")
                if g["minutes"] or g["fil"]:
                    png = _read(z, f"Metadata/plate_{idx}.png", MAX_PNG)
                    plates.append({"index": idx, "name": names.get(idx, ""), "minutes": g["minutes"], "thumb": _thumb(png),
                                   "fil": g["fil"], "objects": [], "count": 0})
    if not plates:
        return {"error": t("In dieser 3MF ist keine geslicte Platte. In Bambu Studio erst slicen und dann über „Datei → Exportieren“ die geslicte Datei (.gcode.3mf) speichern.")}
    printer = str(proj.get("printer_model") or "").strip() or None
    if not printer:
        ps = proj.get("printer_settings_id")
        printer = (ps[0] if isinstance(ps, list) and ps else str(ps or "")).split(" 0.")[0].strip() or None
    return {"plates": plates, "printer": printer}


# ---- .gcode ---------------------------------------------------------------------------------------------

_TIME_KEYS = ("total estimated time", "estimated printing time (normal mode)", "estimated printing time",
              "model printing time", "print.time", "time")


def _duration(s: str) -> float | None:
    """„1d 2h 3m 4s“, „1h 2m“, „01:02:03“ oder Sekunden → Minuten."""
    s = s.strip()
    parts = re.findall(r"(\d+(?:\.\d+)?)\s*([dhms])", s)
    if parts:
        mult = {"d": 1440, "h": 60, "m": 1, "s": 1 / 60}
        return round(sum(float(v) * mult[u] for v, u in parts), 1)
    m = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})", s)
    if m:
        return round(int(m[1]) * 60 + int(m[2]) + int(m[3]) / 60, 1)
    v = _f(s)
    return round(v / 60, 1) if v else None


def _list(v: str) -> list[str]:
    return [x.strip().strip('"') for x in re.split(r"[;,]", v) if x.strip()]


def _gcode_text(head: bytes, tail: bytes) -> dict[str, Any]:
    txt = (head + b"\n" + tail).decode("utf-8", "replace")
    kv: dict[str, str] = {}
    for line in txt.splitlines():
        if not line.startswith(";"):
            continue
        body = line[1:].strip()
        # Bambu: „model printing time: 1h 2m; total estimated time: 1h 5m“ (zwei Werte in einer Zeile)
        for piece in body.split("; ") if "printing time" in body else [body]:
            m = re.match(r"([A-Za-z_ .\[\]^0-9()/]+?)\s*[:=]\s*(.*)$", piece)
            if m:
                kv.setdefault(m[1].strip().lower(), m[2].strip())
    minutes = None
    for k in _TIME_KEYS:
        v = kv.get(k)
        if v:
            minutes = _duration(v)
            if minutes:
                break
    grams = [g for g in (_f(x) for x in _list(kv.get("filament used [g]", ""))) if g is not None]
    if not grams:
        tot = _f(kv.get("total filament weight [g]") or kv.get("total filament used [g]") or "")
        grams = [tot] if tot else []
    if not grams and kv.get("filament used"):  # Cura: Meter → grob 3 g/m (1,75 mm PLA)
        m = _f(re.sub(r"m$", "", kv["filament used"]))
        grams = [round(m * 2.98, 1)] if m else []
    types = _list(kv.get("filament_type", ""))
    colors = _list(kv.get("filament_colour", "") or kv.get("extruder_colour", ""))
    fil = []
    for i, g in enumerate(grams[:MAX_FIL]):
        if g <= 0:
            continue
        fil.append({"type": (types[i] if i < len(types) else (types[0] if len(types) == 1 else None)),
                    "name": None, "color": _color(colors[i]) if i < len(colors) else None, "grams": round(g, 2)})
    printer = (kv.get("printer_model") or "").strip() or None
    if not printer:
        ps = kv.get("printer_settings_id", "").strip('"')
        printer = ps.split(" 0.")[0].strip() or None
    return {"minutes": minutes, "fil": fil, "printer": printer, "thumb": _gcode_thumb(txt)}


def _gcode_thumb(txt: str) -> str | None:
    m = re.search(r"; thumbnail(?:_PNG|_JPG|_QOI)? begin (\d+)x(\d+) \d+\s*\n(.*?); thumbnail(?:_PNG|_JPG|_QOI)? end", txt, re.S)
    if not m:
        return None
    data = "".join(line.lstrip("; ").strip() for line in m[3].splitlines())
    try:
        return _thumb(base64.b64decode(data))
    except (ValueError, TypeError):
        return None


def parse_gcode(path: Path) -> dict[str, Any]:
    size = path.stat().st_size
    with open(path, "rb") as fh:
        head = fh.read(HEAD)
        tail = b""
        if size > HEAD:
            fh.seek(max(HEAD, size - TAIL))
            tail = fh.read(TAIL)
    g = _gcode_text(head, tail)
    if not g["minutes"] and not g["fil"]:
        return {"error": t("In diesem G-Code stehen keine Angaben zu Druckzeit oder Filament.")}
    return {"plates": [{"index": 1, "name": "", "minutes": g["minutes"], "thumb": g["thumb"], "fil": g["fil"],
                        "objects": [], "count": 0}], "printer": g["printer"]}


# ---- Einstieg -------------------------------------------------------------------------------------------

def title_of(name: str) -> str:
    n = re.sub(r"\.(gcode\.3mf|3mf|gcode|gco|g)$", "", name, flags=re.I)
    n = re.sub(r"[_]+", " ", n).strip()
    return n[:160]


def analyse(path: Path, name: str) -> dict[str, Any]:
    """Datei lesen → Daten für den Rechner (wie ``calc.parse_makerworld``, nur ohne Profile) oder ``error``."""
    kind = kind_of(name)
    if kind is None:
        return {"error": t("Bitte eine Slicer-Datei wählen (.gcode.3mf oder .gcode).")}
    try:
        d = parse_3mf(path) if kind == "3mf" else parse_gcode(path)
    except Exception:  # noqa: BLE001 – kaputte Datei soll den Server nicht stören
        log.exception("Slicer-Datei nicht lesbar")
        return {"error": t("Die Datei konnte nicht gelesen werden.")}
    if "error" in d:
        return d
    plates = d["plates"]
    pieces = plates[0]["count"] if len(plates) == 1 and plates[0]["count"] > 1 else None
    return {"source": "slicer", "title": title_of(name), "file": name, "printer": d.get("printer"),
            "plates": plates, "pieces": pieces}
