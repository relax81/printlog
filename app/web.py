"""HTTP-Routen. Das HTML kommt aus pages.py und stats.py."""

from __future__ import annotations

import asyncio
import contextvars
import csv
import io
import json
import logging
import re
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import aiohttp
from aiohttp import web

from . import alloc as _alloc
from . import archive
from . import gdrive as _gdrive
from . import bulkpay as bp
from . import scan as sc
from . import calc
from . import ocr
from . import slicer as _slicer
from . import version
from . import extras as zk
from . import models as mdl
from . import modelpage as _modelpage
from . import migrate as _migrate
from . import ideas as _ideas
from . import orders as od
from . import parts as _parts
from . import plates as pl
from . import buy as _buy
from . import projhints as _projhints
from . import fresh as _fresh
from . import defhints as _defhints
from . import partfail as _partfail
from . import qr as _qr
from . import gallery as _gallery
from . import report as _report
from . import storage as lg
from . import ship as _ship
from .costing import compute, guess_type, parse_materials, recompute_all
from .db import Store, code_label
from .defects import DEFECTS, partial
from .export import bon_logo, bon_png, collect, file_name, label_png, receipt_png
from .i18n import LANG, LANGS, is_en, resolve, t
from .media import save_logo, clean_local_path, fetch_title, shrink_photo, title_from_url
from .pages import (
    FILTER_KEYS,
    SORT_OPTIONS,
    VIEW_KEYS,
    DETAIL_TABS,
    _per_piece,
    TODO_OPTIONS,
    amount_due,
    db_filters,
    csv_rows,
    page_customers,
    page_job,
    page_jobs,
    page_import,
    page_reset,
    page_settings,
    page_trash,
    results,
)
from .customer import page_customer
from .stats import page_calendar, page_stats
from . import energy as _energy
from .ui import HINTS, PRIV, SHOW_RAW, SHOW_TIPS, STATIC_DIR, THEME, THEMES, fmt_num, parse_num, printer_names

log = logging.getLogger("printlog.web")

IMAGE_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    "image/heif": ".heif",
}
MAX_PHOTO_BYTES = 20 * 1024 * 1024
TOOLS_DIR = Path(__file__).parent / "tools"
TOOLS = ("printlog-open.ps1", "printlog-open-entfernen.reg", "printlog-einrichten.cmd")

# Einrichtung per Doppelklick: Die .cmd trägt das PowerShell-Skript hinter einer Marke in sich,
# schreibt es nach %LOCALAPPDATA%\printlog und startet es dort mit ExecutionPolicy Bypass.
SETUP_CMD = r"""@echo off
setlocal
rem PrintLog: Ordner-Links einrichten (Link-Protokoll printlog-open, nur fuer deinen Benutzer).
set "PL_SELF=%~f0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:PL_SELF,[Text.Encoding]::UTF8); $i=$t.IndexOf('#PRINTLOG'+'-PS1#'); if($i -lt 0){exit 1}; $d=Join-Path $env:LOCALAPPDATA 'printlog'; New-Item -ItemType Directory -Force -Path $d | Out-Null; $f=Join-Path $d 'printlog-open.ps1'; [IO.File]::WriteAllText($f,$t.Substring($i),(New-Object Text.UTF8Encoding $true)); & $f"
if errorlevel 1 pause
exit /b
#PRINTLOG-PS1#
"""


def _filters(request: web.Request) -> dict[str, str | None]:
    f: dict[str, str | None] = {k: (request.query.get(k) or None) for k in FILTER_KEYS}
    if f["customer"] and f["customer"] != "none" and not f["customer"].isdigit():
        f["customer"] = None
    if f["model"] and not f["model"].isdigit():
        f["model"] = None
    if f["loc"] and f["loc"] != "none" and not f["loc"].isdigit():
        f["loc"] = None
    if f["day"] and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f["day"]):
        f["day"] = None
    if f["todo"] not in TODO_OPTIONS:
        f["todo"] = None
    if "sort" not in request.query:
        # Reihenfolge der Druckliste merkt sich der Browser (Cookie von der Auswahl unter den Kacheln)
        f["sort"] = request.cookies.get("pl_sort")
    if f["sort"] not in SORT_OPTIONS or f["sort"] == "new":
        f["sort"] = None
    if "group" not in request.query:
        # Gruppierung nach Tagen merkt sich der Browser (Cookie vom Schalter auf der Seite)
        f["group"] = "day" if request.cookies.get("pl_group") == "day" else None
    elif f["group"] != "day":
        f["group"] = None
    return f


def _db_filters(f: dict[str, str | None]) -> dict[str, str | None]:
    return db_filters(f)


def _day_ts(day: str) -> float | None:
    """Datum aus einem Formular (JJJJ-MM-TT) als Zeitpunkt; heute = jetzt, sonst 12 Uhr.
    Mit Uhrzeit (JJJJ-MM-TTTHH:MM aus datetime-local) genau dieser Zeitpunkt."""
    day = day.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?", day):
        return datetime.fromisoformat(day.replace(" ", "T")).timestamp()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return None
    d = datetime.strptime(day, "%Y-%m-%d")
    now = datetime.now()
    return (now if d.date() == now.date() else d.replace(hour=12)).timestamp()


def trash_days(store: Store) -> int:
    v = store.settings().get("trash_days")
    return int(v) if v and v.isdigit() else 30


def purge_expired(store: Store, image_dir: Path) -> int:
    """Drucke, die länger als die eingestellten Tage im Papierkorb liegen, endgültig löschen."""
    ids = store.expired_trash(time.time() - trash_days(store) * 86400)
    for job_id in ids:
        for name in store.purge_job(job_id):
            (image_dir / name).unlink(missing_ok=True)
    return len(ids)


def _html(text: str) -> web.Response:
    return web.Response(text=text, content_type="text/html")


def _back(request: web.Request, depth: int, fallback: str, anchor: str = "ab") -> str:
    """Rücksprung nach einem Formular: ?back=order?id=N führt zur Auftragsseite (Tab ``anchor``), sonst ``fallback``.
    ``depth`` = Anzahl „../“ vom aufgerufenen Pfad zur Wurzel."""
    b = request.query.get("back") or ""
    if re.fullmatch(r"order\?id=\d+", b):
        return "../" * depth + b + "#" + anchor
    if re.fullmatch(r"item\?c=[A-Za-z0-9_-]+", b):
        return "../" * depth + b + "#uses"
    return fallback


def _job_id(request: web.Request) -> int:
    try:
        return int(request.match_info.get("job_id") or request.query.get("id") or "")
    except ValueError:
        raise web.HTTPNotFound() from None


async def _live_states(ha: Any, store: Store) -> dict[str, Any] | None:
    """Aktuelle Zustände der eingerichteten Entitäten, None ohne HA-Verbindung."""
    from . import printers as pcfg

    if not getattr(ha, "connected", False):
        return None
    ids = sorted({x for c in pcfg.load(store) for x in pcfg.entities(c)})

    async def one(entity: str) -> tuple[str, Any]:
        try:
            st = await ha.get_state(entity)
        except Exception:  # noqa: BLE001
            return entity, None
        return entity, (st or {}).get("state") if st else None

    try:
        return dict(await asyncio.wait_for(asyncio.gather(*(one(i) for i in ids)), 5))
    except asyncio.TimeoutError:
        return None


def _save_track(store: Store, form: Any) -> None:
    """Einstellungen → Drucker → „Abschreibung verfolgen“."""
    import time

    from .costing import deprec_stop

    rates = store.printer_rates()
    for printer in printer_names(store):
        r = rates.get(printer, {})
        hours_before = r.get("hours_before")
        raw = str(form.get(f"ptotal__{printer}") or "").strip()
        if raw != str(form.get(f"ptotal_shown__{printer}") or "").strip():  # nur geändert neu rechnen
            total = parse_num(raw)
            hours_before = None if total is None else round(max(total - store.printer_hours(printer), 0.0), 2)
        store.set_printer_track(printer, hours_before=hours_before, paid_before=parse_num(form.get(f"paid_before__{printer}")),
                                abs_hide=None if form.get(f"abs_show__{printer}") else 1)
    if form.get("deprec_stop"):
        if deprec_stop(store) is None:
            store.set_setting("deprec_stop", f"{time.time():.0f}")
    else:
        store.set_setting("deprec_stop", None)
    if form.get("deprec_share") in ("equal", "rest", "off"):
        store.set_setting("deprec_share", form.get("deprec_share"))


def _save_printers(store: Store, form: Any) -> str | None:
    """Einstellungen → Drucker speichern. Gibt einen Hinweis zurück oder None."""
    from . import printers as pcfg

    if not any(k.startswith(("pr__", "prnew__")) for k in form):
        return None
    fields = ("name", "status", "energy", "fixed_w", "ams", "ext", "prefix")
    out, msgs = [], []
    for c in pcfg.load(store):
        f = f"pr__{c['key']}"
        if f"{f}__name" not in form:
            out.append(c)  # nicht im Formular (z. B. gerade aus einem Event gelernt)
            continue
        if form.get(f"{f}__remove"):
            msgs.append(t("Drucker {key} entfernt (seine Drucke bleiben).", key=c["key"]))
            continue
        item = {"key": c["key"], **{k: str(form.get(f"{f}__{k}") or "").strip() for k in fields}}
        item["fixed_w"] = parse_num(item["fixed_w"])
        out.append(pcfg.normalize(item) or c)
    key = str(form.get("prnew__key") or "").strip().lower()
    if key:
        if not pcfg.KEY_RE.fullmatch(key):
            msgs.append(t("Kurzname „{key}“ geht nicht: nur a–z, 0–9 und _, höchstens 20 Zeichen.", key=key))
        elif any(c["key"] == key for c in out):
            msgs.append(t("Den Drucker „{key}“ gibt es schon.", key=key))
        else:
            item = {"key": key, **{k: str(form.get(f"prnew__{k}") or "").strip() for k in fields}}
            item["fixed_w"] = parse_num(item["fixed_w"])
            out.append(pcfg.normalize(item))
            msgs.append(t("Drucker {key} angelegt.", key=key))
    pcfg.save(store, out)
    return " ".join(msgs) or None


def _delta(v: Any) -> float | None:
    """Schritt der −/+-Knöpfe mit Vorzeichen (parse_num lässt nur Werte ≥ 0 zu)."""
    v = str(v or "").strip()
    neg = v.startswith(("-", "−"))
    n = parse_num(v[1:] if neg else v)
    return None if n is None else (-n if neg else n)


def setup_routes(app: web.Application, store: Store, image_dir: Path, ha_state: Any, demo: bool = False) -> None:
    """Alle Routen. Mit ``demo`` (Demo-Modus unter /demo/) bleibt das Backup ins Netzwerkziel aus."""
    routes = web.RouteTableDef()

    @web.middleware
    async def language(request: web.Request, handler: Any) -> web.StreamResponse:
        """Sprache pro Anfrage: Einstellung (de/en) oder bei „auto“ die Sprache des Browsers."""
        cfg = store.settings()
        token = LANG.set(resolve(cfg.get("language"), request.headers.get("Accept-Language")))
        theme = THEME.set(cfg.get("theme") if cfg.get("theme") in THEMES else "auto")
        hints = HINTS.set(mdl.hint_count(store) if request.method == "GET" else None)
        raw = SHOW_RAW.set(cfg.get("show_raw") != "0")
        tips = SHOW_TIPS.set(cfg.get("show_tips") != "0")
        priv = PRIV.set(request.cookies.get("pl_priv") == "1")
        try:
            return await handler(request)
        finally:
            if request.method == "POST" and not request.path.endswith(("/photos", "/logo", "/restore")):
                # Kunde, Geschenk, Projekt … geändert: Designkosten der Modelle neu verteilen
                try:
                    mdl.apply_all(store)
                except Exception:  # noqa: BLE001
                    log.exception("Designkosten neu verteilen fehlgeschlagen")
            HINTS.reset(hints)
            PRIV.reset(priv)
            SHOW_RAW.reset(raw)
            SHOW_TIPS.reset(tips)
            THEME.reset(theme)
            LANG.reset(token)

    app.middlewares.append(language)

    async def in_thread(func: Any, *args: Any) -> Any:
        """Im Thread ausführen, mit der Sprache dieser Anfrage."""
        ctx = contextvars.copy_context()
        return await asyncio.get_running_loop().run_in_executor(None, ctx.run, func, *args)

    # ---- Seiten ---------------------------------------------------------------

    @routes.get("/")
    async def index(request: web.Request) -> web.Response:
        f = _filters(request)
        if f.get("view") == "stock":  # alte Ansicht „Vorrat“ → Lager
            raise web.HTTPSeeOther("storage?tab=drucke&f=free")
        if request.query.get("partial"):
            return _html(results(store, f))
        from . import printplan

        return _html(page_jobs(store, f, ha_state.connected, printplan.strip(store, await printplan.live(ha_state, store))))

    @routes.get("/job")
    async def job_page(request: web.Request) -> web.Response:
        job = store.get(_job_id(request))
        if not job:
            raise web.HTTPNotFound(text=t("Druck nicht gefunden"))
        saved = request.query.get("saved")
        if request.query.get("split") == "0":
            saved = "nosplit"
        if job.get("kind") == "project" and not request.query.get("raw"):
            po = od.order_of_project(store, job["id"])  # Projekt gehört zu einem Auftrag: dort ist alles beisammen
            if po:
                raise web.HTTPSeeOther(f"order?id={po['id']}")
        return _html(page_job(store, job, saved))

    @routes.get("/go")
    async def go(request: web.Request) -> web.Response:
        """Projekt-ID (z. B. PL-7K3Q, auch ohne Präfix, Groß/klein egal) → Detailseite des Drucks."""
        q = request.query.get("q") or ""
        item = lg.parse_item_code(q)
        if item and not request.query.get("json"):
            scan = "&scan=1" if request.query.get("s") else ""  # QR-Etikett: Lagerort → Entnahme, Zubehör → Entnehmen-Karte
            raise web.HTTPSeeOther(f"{'loc' if item[0] == 'L' else 'item'}?c={item[1]}{scan}")
        job_id = store.find_code(q)
        if request.query.get("json"):
            return web.json_response({"id": job_id})
        if job_id and request.query.get("s"):  # Etikett eines eingelagerten Drucks → Entnahme-Seite seines Lagerorts
            row = store._conn.execute("SELECT l.code FROM jobs j JOIN locations l ON l.id = j.location_id WHERE j.id = ?", (job_id,)).fetchone()
            if row:
                raise web.HTTPSeeOther(f"loc?c={row['code']}&scan=1")
        if job_id:
            raise web.HTTPSeeOther(f"job?id={job_id}")
        oid = store.find_order_code(q)  # PL-Nummer eines noch nicht abgerechneten Auftrags
        if oid:
            raise web.HTTPSeeOther(f"order?id={oid}")
        raise web.HTTPSeeOther("./?" + urlencode({"q": q}) if q else "./")

    @routes.get("/export/quittung.png")
    async def export_receipt(request: web.Request) -> web.Response:
        """Quittung über alle Posten einer Zahlung (Zahlung für alle), ?ids=Zahlungs-IDs."""
        ids = _id_list(request.query.get("ids"))
        pays = store.payment_history(ids=ids[:200]) if ids else []
        if not pays:
            raise web.HTTPNotFound(text=t("Zahlung nicht gefunden"))
        body = await in_thread(receipt_png, store, pays, image_dir)
        disp = "attachment" if request.query.get("dl") else "inline"
        day = datetime.fromtimestamp(min(p["ts"] for p in pays)).strftime("%Y-%m-%d")
        return web.Response(body=body, content_type="image/png", headers={
            "Content-Disposition": f'{disp}; filename="printlog_{t("quittung")}_{day}.png"', "Cache-Control": "no-store"})

    @routes.get("/export/order/{oid:\\d+}.pdf")
    async def export_order_report(request: web.Request) -> web.Response:
        """Bericht eines Auftrags als PDF (Fotos, Platten mit Drucken, Links, QR-Codes); ?prices=0 ohne Preise,
        ?costs=raw Kosten als Rohkosten (Filament + Strom), ?costs=both beide nebeneinander."""
        o = od.order(store, int(request.match_info["oid"]))
        if not o:
            raise web.HTTPNotFound(text=t("Auftrag nicht gefunden"))
        base = _qr.base_url(store.settings(), request)
        d = _report.order_data(store, o, image_dir, base, prices=request.query.get("prices") != "0",
                               raw=request.query.get("costs") == "raw", both=request.query.get("costs") == "both",
                               status=request.query.get("status") != "0")
        body = await in_thread(_report.render, d, bon_logo(store, image_dir))
        return _pdf_response(request, body, d["file"])

    @routes.get("/export/job/{jid:\\d+}.pdf")
    async def export_job_report(request: web.Request) -> web.Response:
        """Bericht eines Drucks oder Projekts als PDF (gleiche Vorlage wie beim Auftrag, mit Kosten, Preisen, Zahlungen);
        ?prices=0 ohne Preise, ?costs=raw|both, ?status=0 ohne Zahlungen und Übergaben."""
        job = store.get(int(request.match_info["jid"]))
        if not job:
            raise web.HTTPNotFound(text=t("Druck nicht gefunden"))
        base = _qr.base_url(store.settings(), request)
        d = _report.job_data(store, job, image_dir, base, prices=request.query.get("prices") != "0",
                             raw=request.query.get("costs") == "raw", both=request.query.get("costs") == "both",
                             status=request.query.get("status") != "0")
        body = await in_thread(_report.render, d, bon_logo(store, image_dir))
        return _pdf_response(request, body, file_name(job, "bericht", "pdf"))

    @routes.get("/export/model/{mid:\\d+}.pdf")
    async def export_model_report(request: web.Request) -> web.Response:
        """Bericht eines Modells als PDF; ?prices=0 ohne Kosten."""
        base = _qr.base_url(store.settings(), request)
        d = _report.model_data(store, int(request.match_info["mid"]), image_dir, base, prices=request.query.get("prices") != "0")
        if not d:
            raise web.HTTPNotFound(text=t("Modell nicht gefunden"))
        body = await in_thread(_report.render, d, bon_logo(store, image_dir))
        return _pdf_response(request, body, d["file"])

    def _pdf_response(request: web.Request, body: bytes, name: str) -> web.Response:
        disp = "attachment" if request.query.get("dl") else "inline"
        return web.Response(body=body, content_type="application/pdf", headers={
            "Content-Disposition": f'{disp}; filename="{name}"', "Cache-Control": "no-store"})

    @routes.get("/export/{job_id:\\d+}/{kind}")
    async def export(request: web.Request) -> web.Response:
        """Bon-Bild (für Kunden / intern) oder PDF eines Drucks; ?dl=1 als Download, ?status=0 ohne Zahlung/Übergabe."""
        job = store.get(_job_id(request))
        if not job:
            raise web.HTTPNotFound(text=t("Druck nicht gefunden"))
        kind = request.match_info["kind"]
        cfg = store.settings()
        code = code_label(job.get("code"))
        url = _qr.link(_qr.base_url(cfg, request), code) if code else f"{_qr.base_url(cfg, request)}job?id={job['id']}"
        if kind == "etikett.png":
            body = await in_thread(label_png, job, url + "&s=1" if code else url)  # &s=1: eingelagert → Entnahme am Lagerort
            disp = "attachment" if request.query.get("dl") else "inline"
            return web.Response(body=body, content_type="image/png", headers={
                "Content-Disposition": f'{disp}; filename="{file_name(job, "etikett", "png")}"', "Cache-Control": "no-store"})
        asof = request.query.get("asof", "")
        data = collect(store, job, image_dir, status=request.query.get("status") != "0",
                       positions=request.query.get("pos") == "1", asof=float(asof) if asof.isdigit() else None)
        if kind in ("bon-kunde.png", "bon-intern.png"):
            variant = kind[4:-4]
            if _qr.on_bon(cfg, variant):
                data["qr_url"] = url
            body = await in_thread(bon_png, data, variant)
            ctype, name = "image/png", file_name(job, variant, "png")
        elif kind == "kosten.pdf":  # früheres Kosten-PDF: steckt jetzt im Bericht
            q = "&".join(f"{k}={v}" for k, v in request.query.items() if k in ("status", "dl"))
            raise web.HTTPFound(f"../job/{job['id']}.pdf" + (f"?{q}" if q else ""))
        else:
            raise web.HTTPNotFound()
        disp = "attachment" if request.query.get("dl") else "inline"
        return web.Response(body=body, content_type=ctype, headers={
            "Content-Disposition": f'{disp}; filename="{name}"', "Cache-Control": "no-store"})

    @routes.get("/customers")
    async def customers(request: web.Request) -> web.Response:
        q = request.query
        return _html(page_customers(store, q.get("saved"), q.get("show"), q.get("period"), q.get("von"), q.get("bis")))

    @routes.get("/customer")
    async def customer(request: web.Request) -> web.Response:
        cid = request.query.get("id", "")
        html = page_customer(store, int(cid), request.query.get("period")) if cid.isdigit() else None
        if html is None:
            raise web.HTTPSeeOther("customers")
        return _html(html)

    @routes.post("/customers")
    async def save_customer(request: web.Request) -> web.Response:
        form = await request.post()
        name = str(form.get("name") or "").strip()
        if not name:
            raise web.HTTPSeeOther("customers")
        cid = str(form.get("id") or "")
        saved_id = store.save_customer(
            int(cid) if cid.isdigit() else None,
            name,
            str(form.get("contact") or "").strip() or None,
            str(form.get("note") or "").strip() or None,
            parse_num(form.get("margin_pct")),
            str(form.get("no_billing") or "") == "1",
            {"1": 1, "0": 0}.get(str(form.get("work_margin") or "")),
        )
        if "address" in form or "phone" in form or "email" in form:
            store.set_customer_details(saved_id, str(form.get("address") or "").replace("\r\n", "\n"),
                                       str(form.get("phone") or ""), str(form.get("email") or ""))
        back = str(form.get("back") or "")
        if re.fullmatch(r"(customer\?id=\d+|ship\?(customer|job|into)=\d+)", back):
            raise web.HTTPSeeOther(back + ("&" if "?" in back else "?") + "saved=1")
        raise web.HTTPSeeOther("customers?saved=1")

    @routes.post("/customers/{cid:\\d+}/delete")
    async def delete_customer(request: web.Request) -> web.Response:
        store.delete_customer(int(request.match_info["cid"]))
        raise web.HTTPSeeOther("../../customers?saved=1")

    @routes.get("/settings")
    async def settings(request: web.Request) -> web.Response:
        live = await _live_states(ha_state, store)
        q = request.query
        data_msg = {k: q[k] for k in ("restored", "reset", "migrated") if archive.safety_path(data_dir, q.get(k, ""))}
        if q.get("unmigrated", "").isdigit():
            data_msg["unmigrated"] = q["unmigrated"]
        fm = {"data_dir": None if demo else data_dir, "msg": q.get("fm"), "n": q.get("fmn"),
              "sc": None if demo else request.config_dict.get("scanner"), "gd": q.get("gd")}
        return _html(page_settings(store, q.get("saved"), q.get("logo"), live, q.get("pmsg"),
                                   archive.safety_files(data_dir), data_msg, fm))

    # Einstellungen ohne Einfluss auf Kosten: Speichern rechnet dann nichts neu
    no_cost = re.compile(r"(sc_|gd_|qr_|backup_|bon_logo|fm_(sync_ts|poll_ts|seen|usage|error|mode|lead_days|min_g|hold|write))"
                         r"|(language|theme|detail_tab|show_raw|show_tips|trash_days|hint_notify|bell_\w+|order_auto|stock_price)$")

    def _cost_state() -> tuple[Any, ...]:
        c = store._conn
        return (tuple(tuple(r) for r in c.execute("SELECT * FROM printer_rates ORDER BY 1")),
                tuple(tuple(r) for r in c.execute("SELECT * FROM material_prices ORDER BY 1, 2")),
                tuple(sorted((k, v) for k, v in store.settings().items() if not no_cost.match(k))))

    @routes.post("/settings")
    async def save_settings(request: web.Request) -> web.Response:
        form = await request.post()
        cost_before = _cost_state()
        pmsg = _save_printers(store, form)
        for printer in printer_names(store):
            store.set_printer_rate(
                printer, **{fld: parse_num(form.get(f"{fld}__{printer}")) for fld in Store.RATE_FIELDS}
            )
        if form.get("deprec_form"):
            _save_track(store, form)
        if form.get("fdel"):
            store.delete_filament(str(form["fdel"]))
        if str(form.get("fnew_name") or "").strip():
            store.save_filament(str(form.get("fnew_vendor") or ""), str(form["fnew_name"]),
                                str(form.get("fnew_type") or "").strip().upper() or guess_type(str(form["fnew_name"])),
                                parse_num(form.get("fnew_price")))
        for key, value in form.items():
            if key.startswith("name__") and key[6:] == form.get("fdel"):
                continue  # gerade entfernt
            if key.startswith("type__"):
                store.set_material_price(key[6:], "type", parse_num(value))
            elif key.startswith("name__"):
                store.set_material_price(key[6:], "name", parse_num(value))
        if "margin1_name" in form:
            store.set_setting("work_margin_default", "1" if form.get("work_margin_default") else "0")
        wdflt = "0" if store.settings().get("work_margin_default") == "0" else "1"
        for i in (1, 2):
            store.set_setting(f"margin{i}_name", str(form.get(f"margin{i}_name") or "").strip() or None)
            pct = parse_num(form.get(f"margin{i}_pct"))
            store.set_setting(f"margin{i}_pct", None if pct is None else f"{pct:g}")
            if f"margin{i}_name" in form:
                store.set_setting(f"margin{i}_on", None if form.get(f"margin{i}_on") else "0")  # ohne Wert = aktiv
                w = "1" if form.get(f"margin{i}_work") else "0"
                store.set_setting(f"margin{i}_work", None if w == wdflt else w)  # wie Standard: folgt ihm
        zk.save_settings(store, form)
        _energy.save(store, form)
        days = str(form.get("trash_days") or "").strip()
        if days.isdigit() and 1 <= int(days) <= 3650:
            store.set_setting("trash_days", days)
        if "stock_price" in form:
            store.set_setting("stock_price", str(form["stock_price"]) if form.get("stock_price") in ("cost", "first", "ask") else "cost")
        if form.get("detail_tab") in DETAIL_TABS:
            store.set_setting("detail_tab", str(form["detail_tab"]))
            # Häkchen im selben Tab (Ansicht): fehlt es im Formular, ist es aus
            store.set_setting("show_raw", None if form.get("show_raw") else "0")
            store.set_setting("show_tips", None if form.get("show_tips") else "0")
        if "language" in form:
            choice = str(form.get("language") or "")
            store.set_setting("language", choice if choice in LANGS else "auto")
        if "hint_notify" in form:
            hn = str(form.get("hint_notify") or "").strip()
            store.set_setting("hint_notify", hn if re.fullmatch(r"[a-z_]+(\.[a-z0-9_]+)?", hn) else None)
        if form.get("order_auto") in od.AUTO_MODES:
            store.set_setting("order_auto", str(form["order_auto"]))
        if form.get("bell_reset"):
            for k, _d in mdl.BELL_KINDS:
                store.set_setting(f"bell_{k}", None)
        elif form.get("bell_form"):
            for k, d in mdl.BELL_KINDS:
                on = bool(form.get(f"bell_{k}"))
                store.set_setting(f"bell_{k}", None if on == d else ("1" if on else "0"))
        if form.get("model_ask") in ("orders", "always"):
            store.set_setting("model_ask", str(form["model_ask"]))
        if "qr_base" in form:
            store.set_setting("qr_base", _qr.clean_base(str(form.get("qr_base") or "")))
        if form.get("qr_bon") in _qr.BON_MODES:
            store.set_setting("qr_bon", str(form["qr_bon"]))
        if "theme" in form:
            store.set_setting("theme", str(form["theme"]) if form.get("theme") in THEMES else "auto")
        for key in ("backup_interval", "backup_weekday", "backup_hour"):
            if key in form:
                store.set_setting(key, str(form.get(key) or "").strip() or None)
        logo_msg = ""
        old_logo = store.settings().get("bon_logo")
        upload = form.get("bon_logo")
        if form.get("bon_logo_reset"):
            store.set_setting("bon_logo", None)
            logo_msg = "&logo=reset"
        elif upload is not None and getattr(upload, "filename", None):
            raw = upload.file.read(MAX_PHOTO_BYTES + 1)
            name = None
            if 0 < len(raw) <= MAX_PHOTO_BYTES:
                name = await asyncio.get_running_loop().run_in_executor(
                    None, save_logo, raw, image_dir, bool(form.get("bon_logo_white")))
            if name:
                store.set_setting("bon_logo", name)
                logo_msg = "&logo=ok"
            else:
                logo_msg = "&logo=bad"
        new_logo = store.settings().get("bon_logo")
        if old_logo and old_logo != new_logo:
            (image_dir / old_logo).unlink(missing_ok=True)
        fm_q = ""
        if form.get("fm_form") and not demo:
            from . import filametrics as _fmx

            fm_msg = await _fmx.save_form(store, data_dir, form, request.app.get("session"))
            fm_q = f"&fm={fm_msg}" if fm_msg else ""
        if form.get("sc_form") and not demo:
            from . import scanner as _scn

            sc_obj = request.config_dict.get("scanner")
            if _scn.save_form(store, data_dir, form) and sc_obj:
                sc_obj.reload()
                await sc_obj.wait_settled(4)  # meist schon verbunden oder abgelehnt, wenn die Seite neu lädt
        gd_q = ""
        if form.get("gd_form") and not demo:
            from . import gdrive as _gd

            gd_err = _gd.save_form(store, data_dir, form)
            gd_q = f"&gd={gd_err}" if gd_err else ""
        n = recompute_all(store) if _cost_state() != cost_before else 0
        tab = str(form.get("tab") or "")
        anchor = f"#{tab}" if re.fullmatch(r"[a-z]{1,12}", tab) else ""
        pmsg_q = f"&pmsg={quote(pmsg)}" if pmsg else ""
        raise web.HTTPSeeOther(f"settings?saved={n or 'ok'}{logo_msg}{pmsg_q}{fm_q}{gd_q}{anchor}")

    # ---- Scanner (MQTT): Protokoll, Testscan, Rückgängig --------------------------

    local_scanner: list[Any] = []

    def _scanner(request: web.Request) -> Any:
        from . import scanner as _scn

        if demo:
            raise web.HTTPNotFound()
        sc = request.config_dict.get("scanner")
        if sc is None:  # ohne Hintergrund (z. B. Tests): nur Testscan und Protokoll
            if not local_scanner:
                local_scanner.append(_scn.Scanner(store, data_dir))
            sc = local_scanner[0]
        return sc

    @routes.get("/scanner")
    async def scanner_log(request: web.Request) -> web.Response:
        from . import scanner as _scn

        sc = _scanner(request)
        return _html(_scn.log_page(store, sc, request.query.get("msg")))

    @routes.get("/api/scanner/status")
    async def scanner_status(request: web.Request) -> web.Response:
        from . import scanner as _scn

        return web.json_response(_scn.status_json(_scanner(request), store), headers={"Cache-Control": "no-store"})

    @routes.get("/api/scanner/log")
    async def scanner_log_since(request: web.Request) -> web.Response:
        from . import scanner as _scn

        try:
            after = int(request.query.get("after", "0"))
        except ValueError:
            after = 0
        return web.json_response(_scn.log_since(store, after), headers={"Cache-Control": "no-store"})

    @routes.post("/scanner/test")
    async def scanner_test(request: web.Request) -> web.Response:
        from . import scanner as _scn

        sc = _scanner(request)
        form = await request.post()
        code = str(form.get("code") or "").strip()
        if code:
            await sc.handle(_scn.WEB_DEVICE, code)
        raise web.HTTPSeeOther("../scanner")

    @routes.post("/scanner/undo/{lid:\\d+}")
    async def scanner_undo(request: web.Request) -> web.Response:
        sc = _scanner(request)
        err = await sc.undo(int(request.match_info["lid"]))
        raise web.HTTPSeeOther("../../scanner?msg=" + (err or "undone"))

    @routes.post("/backup")
    async def backup(request: web.Request) -> web.Response:
        from . import gdrive as _gd
        from .backup import backup_now, enabled

        if (enabled() or _gd.connected(image_dir.parent)) and not demo:
            await backup_now(store, image_dir)
        raise web.HTTPSeeOther("settings#backup")

    # ---- Google Drive: verbinden (Code am Handy eingeben), trennen, Meldung quittieren ----

    def _gd_session(request: web.Request) -> Any:
        return request.app.get("session")

    async def _gd_with_session(request: web.Request, fn: Any) -> Any:
        sess = _gd_session(request)
        if sess is not None:
            return await fn(sess)
        async with aiohttp.ClientSession() as own:
            return await fn(own)

    @routes.post("/gdrive/connect")
    async def gdrive_connect(request: web.Request) -> web.Response:
        from . import gdrive as _gd

        if demo:
            raise web.HTTPNotFound()
        form = await request.post()
        _gd.save_form(store, data_dir, form)
        try:
            await _gd_with_session(request, lambda s: _gd.start_login(s, store, data_dir))
        except _gd.GDriveError as exc:
            raise web.HTTPSeeOther(f"../settings?gd={exc.key}#backup")
        raise web.HTTPSeeOther("../settings#backup")

    @routes.post("/gdrive/poll")
    async def gdrive_poll(request: web.Request) -> web.Response:
        from . import gdrive as _gd

        if demo:
            raise web.HTTPNotFound()
        try:
            state = await _gd_with_session(request, lambda s: _gd.poll_login(s, store, data_dir))
        except _gd.GDriveError:
            state = "pending"  # Netz kurz weg: weiter versuchen
        msg = {"denied": _gd.explain("denied"), "expired": t("Der Code ist abgelaufen. Bitte noch einmal auf „Mit Google verbinden“ klicken."),
               "none": t("Der Code ist abgelaufen. Bitte noch einmal auf „Mit Google verbinden“ klicken.")}.get(state, "")
        return web.json_response({"state": state, "msg": msg})

    @routes.post("/gdrive/disconnect")
    async def gdrive_disconnect(request: web.Request) -> web.Response:
        from . import gdrive as _gd

        if not demo:
            await _gd_with_session(request, lambda s: _gd.disconnect(s, store, data_dir))
        raise web.HTTPSeeOther("../settings#backup")

    @routes.post("/gdrive/ack")
    async def gdrive_ack(request: web.Request) -> web.Response:
        from . import gdrive as _gd

        form = await request.post()
        if demo:
            raise web.HTTPNotFound()
        if form.get("act") == "retry":
            await _gd.backup(store, image_dir, _gd_session(request))
        else:
            store.set_setting("gd_ack", f"{time.time():.0f}")
        back = str(form.get("back") or "")
        raise web.HTTPSeeOther("../" + (back if re.fullmatch(r"hints(\?n=\d+)?", back) else "hints"))

    # ---- Daten & Backup: ZIP herunterladen, einspielen, zurücksetzen ------------

    data_dir = image_dir.parent
    reset_codes: dict[str, tuple[str, float]] = {}
    busy = asyncio.Lock()  # nie zwei Einspiel-/Zurücksetz-Vorgänge gleichzeitig

    def _err(exc: Exception) -> str:
        if isinstance(exc, archive.ArchiveError):
            return t(exc.key, **exc.values)
        return t("Unerwarteter Fehler: {msg}", msg=str(exc)[:200])

    async def _send_file(request: web.Request, path: Path, name: str, delete: bool = False) -> web.StreamResponse:
        resp = web.StreamResponse(headers={
            "Content-Type": "application/zip",
            "Content-Disposition": f'attachment; filename="{name}"',
            "Content-Length": str(path.stat().st_size),
            "Cache-Control": "no-store",
        })
        await resp.prepare(request)
        try:
            with open(path, "rb") as fh:
                while chunk := fh.read(1024 * 1024):
                    await resp.write(chunk)
            await resp.write_eof()
        finally:
            if delete:
                path.unlink(missing_ok=True)
        return resp

    @routes.get("/backup.zip")
    async def backup_zip(request: web.Request) -> web.StreamResponse:
        archive.cleanup_stage(data_dir)
        name = f"printlog-{time.strftime('%Y-%m-%d_%H%M')}.zip"
        tmp = archive.stage_dir(data_dir) / f"export-{archive.new_token()}.zip"
        await in_thread(archive.build_zip, store, image_dir, tmp)
        return await _send_file(request, tmp, name, delete=True)

    @routes.get("/safety/{name}")
    async def safety_download(request: web.Request) -> web.StreamResponse:
        path = archive.safety_path(data_dir, request.match_info["name"])
        if path is None:
            raise web.HTTPNotFound()
        return await _send_file(request, path, path.name)

    def _current() -> dict[str, Any]:
        cur = store.counts()
        cur["images"] = sum(1 for p in image_dir.iterdir() if p.is_file()) if image_dir.is_dir() else 0
        return cur

    async def _preview(zip_path: Path, source: str | None) -> web.Response:
        token = archive.new_token()
        try:
            info = await in_thread(archive.unpack, zip_path, archive.stage_dir(data_dir) / token)
        except Exception as exc:  # noqa: BLE001
            import shutil
            shutil.rmtree(archive.stage_dir(data_dir) / token, ignore_errors=True)
            return _html(page_import(_current(), None, None, _err(exc)))
        return _html(page_import(_current(), info, token, None, source))

    @routes.post("/import")
    async def import_upload(request: web.Request) -> web.Response:
        """ZIP hochladen (gestreamt, ohne Größenlimit von aiohttp), prüfen, Vorschau zeigen."""
        archive.cleanup_stage(data_dir)
        tmp = archive.stage_dir(data_dir) / f"upload-{archive.new_token()}.zip"
        try:
            reader = await request.multipart()
            field = await reader.next()
            enc_pw = ""
            while field is not None and getattr(field, "name", None) != "file":
                if getattr(field, "name", None) == "enc_pw":  # steht im Formular vor der Datei
                    enc_pw = (await field.text())[:200]
                field = await reader.next()
            if field is None or not getattr(field, "filename", None):
                return _html(page_import(_current(), None, None, t("Bitte eine ZIP-Datei auswählen.")))
            size = 0
            with open(tmp, "wb") as fh:
                while chunk := await field.read_chunk(1024 * 1024):  # type: ignore[union-attr]
                    size += len(chunk)
                    if size > archive.MAX_UPLOAD:
                        return _html(page_import(_current(), None, None, t("Die Datei ist zu groß.")))
                    fh.write(chunk)
            if _gdrive.is_encrypted(tmp):  # verschlüsselte Sicherung aus Google Drive (.zip.enc)
                plain = tmp.with_name(tmp.name + ".dec")
                try:
                    pw = enc_pw or _gdrive.creds(data_dir).get("enc_pw", "")
                    try:
                        await in_thread(_gdrive.decrypt_file, tmp, plain, pw)
                    except _gdrive.GDriveError as exc:
                        msg = (t("Das Passwort stimmt nicht.") if exc.key == "badpw" else t("Die Datei ist keine gültige verschlüsselte Sicherung."))
                        return _html(page_import(_current(), None, None, msg))
                    return await _preview(plain, None)
                finally:
                    plain.unlink(missing_ok=True)
            return await _preview(tmp, None)
        finally:
            tmp.unlink(missing_ok=True)

    @routes.post("/import-safety")
    async def import_safety(request: web.Request) -> web.Response:
        form = await request.post()
        path = archive.safety_path(data_dir, str(form.get("name") or ""))
        if path is None:
            raise web.HTTPNotFound()
        return await _preview(path, path.name)

    @routes.post("/import/apply")
    async def import_apply(request: web.Request) -> web.Response:
        form = await request.post()
        if not form.get("confirm"):
            return _html(page_import(_current(), None, None, t("Bitte das Einspielen bestätigen.")))
        async with busy:
            try:
                res = await in_thread(archive.apply, store, image_dir, data_dir, str(form.get("token") or ""))
            except Exception as exc:  # noqa: BLE001
                log.exception("Einspielen fehlgeschlagen")
                return _html(page_import(_current(), None, None, _err(exc)))
        raise web.HTTPSeeOther(f"../settings?restored={quote(res['safety'])}#backup")

    def _new_reset_code() -> tuple[str, str]:
        import secrets

        from .db import CODE_ALPHABET
        now = time.time()
        for k in [k for k, (_, ts) in reset_codes.items() if now - ts > 1800]:
            reset_codes.pop(k, None)
        token = archive.new_token()
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(5))
        reset_codes[token] = (code, now)
        return token, code

    @routes.get("/reset")
    async def reset_page(request: web.Request) -> web.Response:
        token, code = _new_reset_code()
        return _html(page_reset(store.counts(), token, code))

    @routes.post("/reset")
    async def reset_do(request: web.Request) -> web.Response:
        form = await request.post()
        entry = reset_codes.pop(str(form.get("token") or ""), None)
        scope = form.get("scope")
        typed = re.sub(r"\s", "", str(form.get("code") or "")).upper()
        error = None
        if entry is None or time.time() - entry[1] > 1800:
            error = t("Der Code ist abgelaufen. Bitte den neuen Code eintippen.")
        elif scope not in ("history", "all"):
            error = t("Bitte auswählen, was gelöscht werden soll.")
        elif typed != entry[0]:
            error = t("Der Code stimmt nicht. Es wurde nichts gelöscht.")
        if error:
            token, code = _new_reset_code()
            return _html(page_reset(store.counts(), token, code, error))
        async with busy:
            safety = await in_thread(archive.reset, store, image_dir, data_dir, scope == "all")
        raise web.HTTPSeeOther(f"settings?reset={quote(safety)}#backup")

    @routes.post("/orders-migrate")
    async def orders_migrate(request: web.Request) -> web.Response:
        """Umstellung „Projekte → Aufträge“: do=apply (vorher automatische Sicherung) oder do=undo."""
        form = await request.post()
        if form.get("do") not in ("apply", "undo"):
            raise web.HTTPSeeOther("settings#backup")
        async with busy:
            if form.get("do") == "undo":
                n = await in_thread(_migrate.undo, store)
                raise web.HTTPSeeOther(f"settings?unmigrated={n}#backup")
            safety = await in_thread(archive.safety_backup, store, image_dir, data_dir, "vor-umstellung")
            await in_thread(_migrate.apply, store)
        raise web.HTTPSeeOther(f"settings?migrated={quote(safety.name)}#backup")

    @routes.get("/stats")
    async def stats(request: web.Request) -> web.Response:
        return _html(page_stats(store, query=dict(request.query)))

    @routes.get("/calendar")
    async def calendar(request: web.Request) -> web.Response:
        q = request.query
        if q.get("view") == "printers":
            from . import printplan

            return _html(page_calendar(store, None, "printers", q.get("r"), q.get("d"), await printplan.live(ha_state, store)))
        return _html(page_calendar(store, q.get("month")))

    @routes.get("/export.csv")
    async def export_csv(request: web.Request) -> web.Response:
        # Deutsch: Semikolon und Dezimalkomma (Excel mit deutscher Einstellung), Englisch: Komma und Punkt.
        en = is_en()
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter="," if en else ";")
        for row in csv_rows(store, _filters(request)):
            writer.writerow(
                [(str(v) if en else str(v).replace(".", ",")) if isinstance(v, float) else ("" if v is None else v)
                 for v in row]
            )
        return web.Response(
            body=("﻿" + buf.getvalue()).encode("utf-8"),
            content_type="text/csv",
            charset="utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{t("druckkosten")}_{time.strftime("%Y-%m-%d")}.csv"'
            },
        )

    # ---- API ------------------------------------------------------------------

    @routes.get("/api/jobs")
    async def api_jobs(request: web.Request) -> web.Response:
        f = _db_filters(_filters(request))
        limit = min(int(request.query.get("limit", 500)), 5000)
        offset = int(request.query.get("offset", 0))
        jobs = store.list_jobs(limit=limit, offset=offset, **f)
        photos = store.photo_counts([j["id"] for j in jobs])
        for j in jobs:
            j["materials"] = parse_materials(j.get("materials"))
            j["photos"] = photos.get(j["id"], 0)
        return web.json_response(jobs)

    @routes.get("/api/version")
    async def api_version(request: web.Request) -> web.Response:
        return web.json_response({"version": version.label(), **version.info()})

    @routes.get("/api/summary")
    async def api_summary(request: web.Request) -> web.Response:
        return web.json_response(store.summary(**_db_filters(_filters(request))))

    @routes.post("/api/jobs/{job_id:\\d+}")
    async def api_update(request: web.Request) -> web.Response:
        job_id = _job_id(request)
        job = store.get(job_id)
        if not job:
            raise web.HTTPNotFound()
        form = await request.post()
        fields: dict[str, Any] = {}
        if "task_name" in form:
            fields["task_name"] = str(form["task_name"]).strip() or job["task_name"]
        if "customer_id" in form:
            cid = str(form["customer_id"])
            fields["customer_id"] = int(cid) if cid.isdigit() else None
        if "quantity" in form:
            q = str(form["quantity"]).strip()
            fields["quantity"] = int(q) if q.isdigit() and int(q) > 0 else None
        if "job_note" in form:
            fields["job_note"] = str(form["job_note"]).strip() or None
        if "scrap" in form:
            sv = str(form["scrap"])
            fields["scrap"] = int(sv) if sv in ("0", "1") else None
            if sv == "1" or form.get("fail_clear"):  # ganzer Fehldruck bzw. „Kein Fehldruck“: kein Teil-Fehldruck mehr
                fields.update(fail_parts=None, fail_share=None, fail_src=None)
        if "project_url" in form:
            url = str(form["project_url"]).strip() or None
            title = str(form.get("project_title") or "").strip() or None
            if url and not title:
                title = await fetch_title(app.get("session"), url) or title_from_url(url)
            fields["project_url"] = url
            fields["project_title"] = title
            fields["links_inherited"] = None
        elif "project_title" in form:
            fields["project_title"] = str(form["project_title"]).strip() or None
        if "local_path" in form:
            fields["local_path"] = clean_local_path(str(form["local_path"]))
            fields["links_inherited"] = None
        if "final_price" in form:
            fields["final_price"] = parse_num(form["final_price"])
        if "discount" in form:  # Rabatt entfernen (0) oder ändern
            fields["discount"] = parse_num(form["discount"]) or None
        if any(str(k).startswith("mnote__") for k in form):
            notes = {k[7:]: str(v).strip()[:120] for k, v in form.items()
                     if k.startswith("mnote__") and k[7:].isdigit() and str(v).strip()}
            fields["material_notes"] = json.dumps(notes, ensure_ascii=False) if notes else None
        recalc = False
        mat_editable = job.get("state") == "done" and job.get("kind") not in ("project", "share")
        mat_jump = False  # nach Hinzufügen/Entfernen zurück in den Tab „Bearbeiten“
        if mat_editable and any(str(k).startswith(("mgram__", "mname__", "mcolor__", "madd_", "mdel")) for k in form):
            # Filamentmenge pro Material von Hand korrigieren (HA hat z. B. 0 g gemeldet),
            # weitere Filamente hinzufügen (z. B. mehrfarbig, aber nur „aktiv“ gemeldet) und wieder entfernen.
            try:
                raw = json.loads(job.get("materials") or "[]")
            except ValueError:
                raw = []
            if not isinstance(raw, list):
                raw = []
            changed = False
            for k, v in form.items():
                idx = k[7:] if k.startswith("mgram__") else ""
                if not idx.isdigit() or int(idx) >= len(raw) or not isinstance(raw[int(idx)], dict):
                    continue
                g = parse_num(v)
                g = round(max(0.0, g), 2) if g is not None else 0.0
                m = raw[int(idx)]
                try:
                    old_g = round(float(m.get("grams") or 0), 2)
                except (TypeError, ValueError):
                    old_g = 0.0
                if g != old_g:
                    m["grams"], m["manual"] = g, True
                    m.pop("est", None)
                    changed = True
            known = {m["name"]: m["type"] for m in store.material_names()}
            known.update({f["key"]: f.get("mtype") for f in store.custom_filaments()})

            def pick(value: str) -> tuple[str, str | None]:
                """Auswahl aus „+ Filament“/Korrektur: Filamentname oder „type:PLA“ (nur Typ)."""
                if value.startswith("type:"):
                    return value[5:], value[5:]
                return value, known.get(value) or guess_type(value)

            for i, m in enumerate(raw):
                if not isinstance(m, dict):
                    continue
                nv = str(form.get(f"mname__{i}") or "").strip()[:80]
                cur = m.get("name") or (f"type:{m['type']}" if m.get("type") else "")
                if nv and nv != cur:
                    m["name"], m["type"] = pick(nv)
                    m["manual"] = changed = True
                cv = str(form.get(f"mcolor__{i}") or "").strip()
                old_c = str(m.get("color") or "")
                old_c = old_c[:7].upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", old_c) else "#888888"
                if re.fullmatch(r"#[0-9A-Fa-f]{6}", cv) and cv.upper() != old_c:
                    m["color"] = cv.upper()
                    m["manual"] = changed = True
            dv = str(form.get("mdel") or "")
            if dv.isdigit() and int(dv) < len(raw) and isinstance(raw[int(dv)], dict) and raw[int(dv)].get("added"):
                d = int(dv)
                del raw[d]
                # Notizen hängen am Index: dahinterliegende eine Stelle nach vorn
                src = fields["material_notes"] if "material_notes" in fields else job.get("material_notes")
                try:
                    notes = json.loads(src) if src else {}
                except ValueError:
                    notes = {}
                if not isinstance(notes, dict):
                    notes = {}
                notes = {str(int(k) - (int(k) > d)): v for k, v in notes.items() if str(k).isdigit() and int(k) != d}
                fields["material_notes"] = json.dumps(notes, ensure_ascii=False) if notes else None
                changed = mat_jump = True
            name = str(form.get("madd_name") or "").strip()[:80]
            add_g = parse_num(form.get("madd_g"))
            if name and add_g and add_g > 0:
                name, mtype = pick(name)
                color = str(form.get("madd_color") or "").strip()
                note = str(form.get("madd_note") or "").strip()[:120]
                if note:
                    src = fields["material_notes"] if "material_notes" in fields else job.get("material_notes")
                    try:
                        notes = json.loads(src) if src else {}
                    except ValueError:
                        notes = {}
                    if not isinstance(notes, dict):
                        notes = {}
                    notes[str(len(raw))] = note
                    fields["material_notes"] = json.dumps(notes, ensure_ascii=False)
                raw.append({"slot": None, "name": name, "type": mtype,
                            "color": color.upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}", color) else None,
                            "grams": round(add_g, 2), "manual": True, "added": True})
                changed = mat_jump = True
            if changed:
                fields["materials"] = json.dumps(raw, ensure_ascii=False)
                recalc = True
        if "weight_g" in form and job.get("state") == "done" and job.get("kind") not in ("project", "share"):
            g = parse_num(form["weight_g"])
            fields["weight_g"] = round(max(0.0, g), 2) if g is not None else None
            recalc = True
        if "gift" in form:
            fields["gift"] = 1 if str(form["gift"]) == "1" else None
        if "defect" in form:
            # Fehldruck-Ursache; eine Ursache zu wählen macht den Druck zum Fehldruck
            dv = str(form["defect"])
            fields["defect"] = dv if dv in DEFECTS else None
            if fields["defect"] and not job.get("is_scrap") and not partial(job):
                fields["scrap"] = 1
        if "defect_charge" in form:
            mode = str(form["defect_charge"])
            if mode == "full":
                fields["defect_charge"] = "full"
            elif mode == "part":
                unit = str(form.get("defect_unit") or ("eur" if job.get("defect_charge") == "amount" else "pct"))
                val = parse_num(form.get("defect_value")) if "defect_value" in form else job.get("defect_value")
                if job.get("defect_charge") not in ("pct", "amount") and "defect_value" not in form:
                    unit, val = "pct", 50.0  # erster Klick auf „Anteilig“: halber Preis
                if unit == "eur":
                    fields["defect_charge"], fields["defect_value"] = "amount", max(0.0, round(val or 0.0, 2))
                else:
                    fields["defect_charge"], fields["defect_value"] = "pct", min(100.0, max(0.0, val if val is not None else 50.0))
            else:
                fields["defect_charge"] = None
        if "reprint" in form:
            rv = str(form["reprint"])
            store.set_reprint(job_id, int(rv) if rv.isdigit() else None)
        if fields:
            store.update(job_id, **fields)
            if recalc:
                store.update(job_id, **compute(store.get(job_id) or job, store))
                store.refresh_projects()
            if "quantity" in fields:
                # Zubehör pro Stück und Nachbearbeitung hängen an der Stückzahl
                zk.sync_stock(store, job_id)
                zk.refresh(store, job_id)
        if request.query.get("redirect"):
            rd = request.query.get("redirect")
            tab = "#ab" if rd == "ab" else "#fd" if rd == "fd" else ("#ed" if mat_jump else "")
            raise web.HTTPSeeOther(_back(request, 2, f"../../job?id={job_id}&saved=1{tab}"))
        job = store.get(job_id) or job
        return web.json_response({"ok": True, "per_piece": _per_piece(job)})

    @routes.post("/api/jobs/{job_id:\\d+}/spools")
    async def api_filament_split(request: web.Request) -> web.Response:
        """Filamente aus der Fach-Zuordnung des Drucks holen, Gramm aus den Spulen-Restmengen schätzen."""
        from . import printers as pcfg
        from . import spools
        job = store.get(_job_id(request))
        if not job:
            raise web.HTTPNotFound()
        cfg = pcfg.by_key(store).get(job["printer"])
        mats = parse_materials(job.get("materials"))
        total = sum(m["grams"] or 0 for m in mats) or job.get("weight_g") or 0
        new = None
        if cfg and job.get("state") == "done" and job.get("end_ts") and getattr(ha_state, "connected", False):
            try:
                new = await spools.split(ha_state, cfg, job.get("printer_start_ts") or job["start_ts"], job["end_ts"], total)
            except Exception:  # noqa: BLE001
                log.exception("Aufteilung der Filamente für Job %s fehlgeschlagen", job["id"])
        if not new:
            raise web.HTTPSeeOther(f"../../../job?id={job['id']}&split=0#ed")
        upd = {"materials": json.dumps(new, ensure_ascii=False), "material_notes": None}
        store.update(job["id"], **upd)
        store.update(job["id"], **compute(store.get(job["id"]) or job, store))
        _buy.materials_changed(store, job["id"])
        store.refresh_projects()
        raise web.HTTPSeeOther(f"../../../job?id={job['id']}&saved=1#ed")

    @routes.post("/api/jobs/{job_id:\\d+}/handover")
    async def api_handover(request: web.Request) -> web.Response:
        """Übergabe eintragen: qty = Zahl oder "rest"; reset=1 löscht alle Übergaben."""
        job_id = _job_id(request)
        job = store.get(job_id)
        if not job:
            raise web.HTTPNotFound()
        form = await request.post()
        if str(form.get("reset") or "") == "1":
            store.clear_handovers(job_id)
        else:
            rest = max(0, (job.get("quantity") or 1) - (job.get("delivered") or 0))
            raw = str(form.get("qty") or "rest").strip()
            qty = rest if raw == "rest" else (int(raw) if raw.isdigit() else 0)
            ts = _day_ts(str(form.get("date") or ""))
            if qty > 0:
                store.add_handover(job_id, qty, ts, str(form.get("note") or "").strip() or None)
                zk.on_delivered(store, job_id)
        if request.query.get("redirect"):
            raise web.HTTPSeeOther(_back(request, 3, f"../../../job?id={job_id}#ab"))
        job = store.get(job_id) or job
        return web.json_response({"ok": True, "delivered": job.get("delivered"), "quantity": job.get("quantity") or 1})

    @routes.post("/api/jobs/{job_id:\\d+}/pay")
    async def api_pay(request: web.Request) -> web.Response:
        """Zahlung eintragen: rest=1 bucht den offenen Rest, amount=Betrag; reset=1 löscht alle Zahlungen."""
        job_id = _job_id(request)
        job = store.get(job_id)
        if not job:
            raise web.HTTPNotFound()
        form = await request.post()
        if str(form.get("reset") or "") == "1":
            store.clear_payments(job_id)
        else:
            due = amount_due(job)
            amount = (max(0.0, (due or 0) - (job.get("paid") or 0)) if str(form.get("rest") or "") == "1"
                      else parse_num(form.get("amount")))
            if amount and amount > 0:
                store.add_payment(job_id, amount, _day_ts(str(form.get("date") or "")),
                                  str(form.get("note") or "").strip() or None)
        if request.query.get("redirect"):
            raise web.HTTPSeeOther(_back(request, 3, f"../../../job?id={job_id}#ab"))
        return web.json_response({"ok": True})

    @routes.post("/api/jobs/{job_id:\\d+}/work")
    async def api_work(request: web.Request) -> web.Response:
        """Arbeitszeit: field = prep_min | post_min | design_min | post_once, value oder delta (Minuten)."""
        job_id = _job_id(request)
        job = store.get(job_id)
        if not job:
            raise web.HTTPNotFound()
        form = await request.post()
        fld = str(form.get("field") or "")
        if fld == "post_once":
            store.update(job_id, post_once=1 if str(form.get("value")) == "1" else None)
        elif fld == "design_min" and job.get("model_id") and mdl.model(store, job["model_id"]):
            # Designzeit gehört zum Modell, nicht zum einzelnen Druck
            m = mdl.model(store, job["model_id"]) or {}
            delta = _delta(form.get("delta"))
            val = (m.get("design_min") or 0) + delta if delta is not None else parse_num(form.get("value"))
            mdl.save_model(store, m["id"], design_min=None if not val or val <= 0 else round(val, 2))
        elif fld == "design_mode" and job.get("model_id"):
            mdl.save_model(store, job["model_id"], design_mode="spread" if str(form.get("value")) == "spread" else None)
        elif fld in ("prep_min", "post_min", "design_min"):
            delta = _delta(form.get("delta"))
            val = (job.get(fld) or 0) + delta if delta is not None else parse_num(form.get("value"))
            store.update(job_id, **{fld: None if not val or val <= 0 else round(val, 2)})
        zk.refresh(store, job_id)
        raise web.HTTPSeeOther(_back(request, 3, f"../../../job?id={job_id}#zk", "zk"))

    @routes.post("/api/jobs/{job_id:\\d+}/model")
    async def api_model(request: web.Request) -> web.Response:
        """Modell-Hinweis beantworten: model = ID (bestätigen/zuordnen) | do = new (eigenes Modell) | keep."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        mid = str(form.get("model") or "")
        mname = str(form.get("model_name") or "").strip().casefold()
        if not mid and mname:  # „Anderes Modell …“: Suchfeld mit Namen
            mid = next((str(k) for k, v in mdl.names(store).items() if v.casefold() == mname), "")
        do = str(form.get("do") or "")
        if mid.isdigit():
            mdl.assign(store, job_id, int(mid))
        elif do == "new":
            mdl.make_new(store, job_id)
        elif do == "keep":
            mdl.dismiss(store, job_id)
        elif do == "split":
            mdl.split_off(store, job_id)
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints|models|job\?id=\d+)", back):
            back = f"job?id={job_id}"
        raise web.HTTPSeeOther("../../../" + back)

    @routes.post("/api/jobs/{job_id:\\d+}/projhint")
    async def api_projhint(request: web.Request) -> web.Response:
        """Hinweis „Gehört der Druck zu diesem Projekt?“ beantworten: do = add | no."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        _projhints.answer(store, job_id, str(form.get("do") or "") == "add")
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints|job\?id=\d+)", back):
            back = f"job?id={job_id}"
        raise web.HTTPSeeOther("../../../" + back)

    @routes.get("/api/rolls/search")
    async def api_rolls_search(request: web.Request) -> web.Response:
        """Suche in den Filametrics-Rollen (Cache): Text, ID oder eingefügte Adresse. Für „Andere Rolle…“."""
        return web.json_response(_buy.search_rolls(store, request.query.get("q", "")))

    @routes.post("/api/jobs/{job_id:\\d+}/buysplit")
    async def api_buysplit(request: web.Request) -> web.Response:
        """Ein Material aus mehreren Rollen (AMS-Backup): Felder g_<Rollen-ID> = Gramm, i = Material-Nr."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        parts = []
        for k in form.keys():
            if str(k).startswith("g_"):
                try:
                    g = float(str(form.get(k) or "").replace(",", "."))
                except ValueError:
                    continue
                if g > 0:
                    parts.append((str(k)[2:], g))
        i = str(form.get("i") or "")
        if i.isdigit() and parts and _buy.answer_split(store, job_id, int(i), parts):
            _fmbook_kick()
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints|job\?id=\d+)", back):
            back = f"job?id={job_id}"
        raise web.HTTPSeeOther("../../../" + back)

    @routes.post("/api/jobs/{job_id:\\d+}/buypick")
    async def api_buypick(request: web.Request) -> web.Response:
        """Glocke „Welche Rolle war im Drucker?“ beantworten: i = Material-Nr., roll = Rollen-ID oder none."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        i = str(form.get("i") or "")
        if i.isdigit():
            if _buy.answer(store, job_id, int(i), str(form.get("roll") or "none"),
                           remember=bool(form.get("remember"))):
                _fmbook_kick()  # schon abgebucht? Dann gleich umbuchen
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints|job\?id=\d+)", back):
            back = f"job?id={job_id}"
        raise web.HTTPSeeOther("../../../" + back)

    def _fmbook_back(form: Any) -> str:
        back = str(form.get("back") or "")
        return back if re.fullmatch(r"(hints|job\?id=\d+|filament\?tab=book)", back) else "filament?tab=book"

    def _fmbook_kick() -> None:
        """Im Modus „abbuchen“ gleich abschicken statt bis zum nächsten Abgleich zu warten."""
        from . import filametrics as _fmx
        from . import fmbook as _fb

        if not demo and _fb.mode(store) == "book" and _fmx.get_key(image_dir.parent):
            asyncio.get_running_loop().create_task(_fmx.sync_once(store, app.get("session"), image_dir.parent))

    @routes.post("/api/fmbook/{bid:\\d+}")
    async def api_fmbook(request: web.Request) -> web.Response:
        """Abbuchen-Frage beantworten: roll = Rollen-ID oder none, g = Gramm."""
        from . import fmbook as _fb

        form = await request.post()
        try:
            g = float(str(form.get("g") or "").replace(",", "."))
        except ValueError:
            g = None
        empty = str(form.get("empty") or "")
        pick = empty or str(form.get("roll") or "") or ("none" if form.get("none") else str(form.get("sel") or "none"))
        if _fb.answer(store, int(request.match_info["bid"]), pick, g, bool(empty)):
            _fmbook_kick()
        raise web.HTTPSeeOther("../../" + _fmbook_back(form))

    @routes.post("/api/fmbook/{bid:\\d+}/retry")
    async def api_fmbook_retry(request: web.Request) -> web.Response:
        from . import fmbook as _fb

        form = await request.post()
        if _fb.retry(store, int(request.match_info["bid"])):
            _fmbook_kick()
        raise web.HTTPSeeOther("../../../" + _fmbook_back(form))

    @routes.post("/api/jobs/{job_id:\\d+}/reprhint")
    async def api_reprhint(request: web.Request) -> web.Response:
        """Hinweis „Ist das der Nachdruck von …?“ beantworten: do = yes | no, charge = none | pct | full (Fehldruck berechnen)."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        charge = str(form.get("charge") or "")
        value = parse_num(form["value"]) if "value" in form else None
        _defhints.answer_reprint(store, job_id, str(form.get("do") or "") == "yes",
                                 charge if charge in ("none", "pct", "full") else "", value)
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints|job\?id=\d+)", back):
            back = f"job?id={job_id}"
        raise web.HTTPSeeOther("../../../" + back)

    @routes.post("/api/jobs/{job_id:\\d+}/failparts")
    async def api_failparts(request: web.Request) -> web.Response:
        """Teil-Fehldruck: do = parts (misslungene Teile, part=…), whole (ganze Platte), share (src, pct)."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        do = str(form.get("do") or "")
        if do == "parts":
            _partfail.set_failed(store, job_id, [int(x) for x in form.getall("part", []) if str(x).isdigit()])
        elif do == "whole":
            store.update(job_id, scrap=1, fail_parts=None, fail_share=None, fail_src=None)
            store.refresh_projects()
        elif do == "names":
            _partfail.set_names(store, job_id, [str(x) for x in form.getall("name", [])])
        elif do == "share":
            _partfail.set_share(store, job_id, str(form.get("src") or ""), parse_num(form.get("pct")) if "pct" in form else None)
        raise web.HTTPSeeOther(f"../../../job?id={job_id}#fd")

    @routes.post("/api/jobs/{job_id:\\d+}/defhint")
    async def api_defhint(request: web.Request) -> web.Response:
        """Hinweis „Fehldruck: Ursache fehlt“: do = Ursache | ok (kein Fehldruck) | no (nicht mehr fragen)."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        if _defhints.answer_cause(store, job_id, str(form.get("do") or "")) == "note":
            # „Sonstiges“: gleich zur Notiz im Fehldruck-Kasten
            raise web.HTTPSeeOther(f"../../../job?id={job_id}#fd")
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints|job\?id=\d+)", back):
            back = f"job?id={job_id}"
        raise web.HTTPSeeOther("../../../" + back)

    @routes.post("/api/models/{model_id:\\d+}")
    async def api_model_edit(request: web.Request) -> web.Response:
        """Modell bearbeiten: name, design_min, design_mode, spread_n | merge = Ziel-ID | unalias = Alias."""
        mid = int(request.match_info["model_id"])
        if not mdl.model(store, mid):
            raise web.HTTPNotFound()
        form = await request.post()
        target = mid
        if str(form.get("merge") or "").isdigit():
            target = int(str(form["merge"]))
            mdl.merge(store, mid, target)
        elif "unalias" in form:
            mdl.remove_alias(store, mid, str(form["unalias"]))
        else:
            f: dict[str, Any] = {}
            name = str(form.get("name") or "").strip()
            if name:
                f["name"] = name[:120]
            if "design_min" in form:
                dm = parse_num(form.get("design_min"))
                f["design_min"] = None if not dm or dm <= 0 else round(dm, 2)
            if "design_mode" in form:
                f["design_mode"] = "spread" if str(form["design_mode"]) == "spread" else None
            if "spread_n" in form:
                n = parse_num(form.get("spread_n"))
                f["spread_n"] = max(2, min(int(n), 999)) if n else None
            if "fav" in form:
                f["fav"] = 1 if str(form["fav"]) == "1" else None
            if "hidden" in form:
                f["hidden"] = 1 if str(form["hidden"]) == "1" else None
            if "collected" in form:
                f["collected"] = 1 if str(form["collected"]) == "1" else None
            mdl.save_model(store, mid, **f)
        back = str(form.get("back") or "")
        if re.fullmatch(r"models(\?[\w=&%-]*)?", back):
            raise web.HTTPSeeOther(f"../../{back}#m{target}")
        if back == "ideas":
            raise web.HTTPSeeOther("../../ideas")
        if re.fullmatch(r"(customer|model)\?id=\d+", back):
            raise web.HTTPSeeOther(f"../../{back}")
        if re.fullmatch(r"job\?id=\d+", back):
            raise web.HTTPSeeOther(f"../../{back}#zk")
        raise web.HTTPSeeOther(f"../../models#m{target}")

    @routes.get("/models")
    async def models_page(request: web.Request) -> web.Response:
        q = request.query
        cid = q.get("c")
        return _html(mdl.page_models(store, q.get("q"), q.get("f"), int(cid) if cid and cid.isdigit() else None))

    @routes.get("/model")
    async def model_page(request: web.Request) -> web.Response:
        mid = request.query.get("id", "")
        html = _modelpage.page_model(store, int(mid), image_dir) if mid.isdigit() else None
        if html is None:
            raise web.HTTPNotFound(text=t("Modell nicht gefunden"))
        return _html(html)

    # ---- Aufträge -------------------------------------------------------------

    def _customer(form: Any) -> int | None:
        name = str(form.get("customer") or "").strip()
        return store.customer_by_name(name) if name else None

    def _item(form: Any) -> tuple[int | None, str]:
        name = str(form.get("item") or "").strip()
        return (od.model_by_name(store, name) if name else None), name

    def _item_extra(form: Any) -> dict[str, Any]:
        """Zusatzfelder einer Position aus dem Formular (nur was im Formular steht)."""
        f: dict[str, Any] = {}
        if "url" in form:
            f["url"] = od.clean_url(form.get("url"))
        if "local_path" in form:
            f["local_path"] = clean_local_path(str(form.get("local_path") or ""))
        for k in ("n_plates", "per_plate"):
            if k in form:
                n = parse_num(form.get(k))
                f[k] = int(n) if n and n >= 1 else None
        if "est" in form:
            f["est_min"] = od.parse_minutes(form.get("est"))
        if "est_g" in form:
            f["est_g"] = calc._num(form.get("est_g")) or None
        if "est_cost" in form:
            f["est_cost"] = calc._num(form.get("est_cost"))
            if f["est_cost"] is None and f.get("est_min") and f.get("est_g"):
                # Kosten je Platte leer: aus Zeit, Gramm und Drucker rechnen
                f["est_cost"] = calc.plate_cost(store, f["est_min"], f["est_g"], form.get("est_printer"))
        d = _calc_data(form.get("calc"))
        if d:  # übernommene Kalkulation: Werte daraus statt der Felder „je Platte“
            cf = calc.item_fields(d, calc.quote(store, d))
            for k in ("n_plates", "per_plate", "est_min", "est_g", "est_cost"):
                f[k] = cf[k]
            if not f.get("url") and cf.get("url"):
                f["url"] = cf["url"]
        return f

    def _form_calc(item_id: int, form: Any) -> None:
        """Kalkulation aus dem Positionsformular übernehmen bzw. entfernen (Feld calc leer)."""
        if "calc" not in form:
            return
        d = _calc_data(form.get("calc"))
        if d:
            _apply_calc(item_id, d)
        else:
            _clear_calc(item_id)

    async def _title_for(url: str | None) -> str | None:
        if not url:
            return None
        return await fetch_title(app.get("session"), url) or title_from_url(url)

    # ---- Kosten vorab kalkulieren ------------------------------------------------

    @routes.get("/calc")
    async def calc_page(request: web.Request) -> web.Response:
        oid = request.query.get("order")
        return _html(calc.page_calc(store, int(oid) if oid and oid.isdigit() else None))

    @routes.post("/api/calc/link")
    async def calc_link(request: web.Request) -> web.Response:
        try:
            url = od.clean_url((await request.json()).get("url")) or ""
        except (ValueError, AttributeError):
            raise web.HTTPBadRequest()
        data, err = await calc.fetch_makerworld(request.config_dict.get("session"), url)
        if not data and demo and calc.is_makerworld(url):
            data, err = calc.demo_sample(url), None  # Demo: Beispieldaten, wenn MakerWorld nicht erreichbar ist
        return web.json_response(data or {"error": err})

    @routes.post("/api/calc/ocr")
    async def calc_ocr(request: web.Request) -> web.Response:
        """Screenshot (Bambu Studio „Slicing Result“ oder MakerWorld) als Bild im Body lesen."""
        data = await request.read()
        return web.json_response(await in_thread(ocr.analyse, data))

    @routes.post("/api/calc/slicer")
    async def calc_slicer(request: web.Request) -> web.Response:
        """Slicer-Datei (.gcode.3mf/.gcode) als Body: einlesen, Werte zurück, Datei sofort löschen (außer keep=1)."""
        name = _slicer.safe_name(request.query.get("name"))
        if not _slicer.kind_of(name):
            return web.json_response({"error": t("Bitte eine Slicer-Datei wählen (.gcode.3mf oder .gcode).")})
        sdir = _slicer.slicer_dir(data_dir)
        _slicer.cleanup(data_dir, od.used_slicer_tokens(store))
        token = _slicer.new_token()
        tmp = sdir / f"tmp-{token}"
        keep = request.query.get("keep") == "1"
        try:
            size = 0
            with open(tmp, "wb") as fh:
                async for chunk in request.content.iter_chunked(1024 * 1024):
                    size += len(chunk)
                    if size > _slicer.MAX_UPLOAD:
                        return web.json_response({"error": t("Die Datei ist zu groß.")})
                    fh.write(chunk)
            if not size:
                return web.json_response({"error": t("Die Datei ist leer.")})
            d = await in_thread(_slicer.analyse, tmp, name)
            if keep and "error" not in d:
                tmp.rename(sdir / f"{token}-{name}")
                d["keep"] = token
            return web.json_response(d)
        finally:
            tmp.unlink(missing_ok=True)

    @routes.get("/slicer/{token}")
    async def slicer_download(request: web.Request) -> web.StreamResponse:
        tok = request.match_info["token"]
        if tok not in od.used_slicer_tokens(store):
            raise web.HTTPNotFound()
        p = _slicer.kept_path(data_dir, tok)
        if not p:
            raise web.HTTPNotFound()
        name = p.name.split("-", 1)[1]
        return web.FileResponse(p, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})

    def _attach_slicer(item_id: int, raw: Any) -> None:
        """Daten einer hochgeladenen Slicer-Datei an eine Position hängen: Dateiname, behaltene Datei, Bild, Plattennamen."""
        if isinstance(raw, str):
            try:
                raw = json.loads(raw or "null")
            except ValueError:
                return
        if not isinstance(raw, dict) or not raw.get("file"):
            return
        f: dict[str, Any] = {"slicer_file": _slicer.safe_name(raw.get("file"))}
        tok = str(raw.get("keep") or "")
        old = od.slicer_tokens(store, [item_id])
        if tok and _slicer.kept_path(data_dir, tok):
            f["slicer_keep"] = tok
            for o in old:
                if o != tok:
                    _slicer.delete_kept(data_dir, o)
        png = _slicer.thumb_bytes(raw.get("image"))
        if png:
            fn = f"slicer-{_slicer.new_token()}.png"
            (image_dir / fn).write_bytes(png)
            f["thumb"] = fn
        od.set_item(store, item_id, **f)

    def _plate_image(v: Any) -> str | None:
        """Vorschaubild einer Platte: data:-URL speichern, vorhandenes Bild (images/…) weiterverwenden."""
        v = str(v or "")
        if v.startswith("images/") and archive.IMAGE_RE.fullmatch(v[7:]) and (image_dir / v[7:]).is_file():
            return v[7:]
        png = _slicer.thumb_bytes(v)
        if not png:
            return None
        fn = f"plate-{_slicer.new_token()}.png"
        (image_dir / fn).write_bytes(png)
        return fn

    def _calc_data(raw: Any) -> dict[str, Any] | None:
        if isinstance(raw, dict):
            d = raw
        else:
            try:
                d = json.loads(str(raw or "") or "null")
            except ValueError:
                return None
        return d if isinstance(d, dict) and calc.on_plates(d) else None

    def _apply_calc(item_id: int, d: dict[str, Any]) -> None:
        """Übernommene Kalkulation an die Position: Platten einzeln (Zeit, Gramm, Kosten, Drucker, Teile, Bild),
        die ganze Kalkulation für „Ändern“, Slicer-Datei."""
        it = store._conn.execute("SELECT model_id FROM order_items WHERE id = ?", (item_id,)).fetchone()
        if not it:
            return
        q = calc.quote(store, d)
        rows = calc.plate_rows(store, d, q)
        on = calc.on_plates(d)
        for r, p in zip(rows, on):
            img = _plate_image(r.get("thumb"))
            r["thumb"] = img
            p["thumb"] = f"images/{img}" if img else None
        keep = {k: d.get(k) for k in ("title", "url", "printer", "compatible", "sets", "pieces", "work_min", "extras", "margin", "hint", "slicer")}
        keep["plates"] = on
        f: dict[str, Any] = {"calc": json.dumps(keep, ensure_ascii=False)[:400_000]}
        if rows and rows[0].get("thumb"):
            f["thumb"] = rows[0]["thumb"]
        with store._lock, store._conn:
            store._conn.execute(f"UPDATE order_items SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", [*f.values(), item_id])
        if not it["model_id"]:
            pl.save_estimates(store, item_id, rows)
        sl = d.get("slicer")
        if isinstance(sl, dict) and sl.get("file"):
            _attach_slicer(item_id, {"file": sl.get("file"), "keep": sl.get("keep")})

    def _clear_calc(item_id: int) -> None:
        with store._lock, store._conn:
            store._conn.execute("UPDATE order_items SET calc = NULL WHERE id = ?", (item_id,))
        pl.clear_estimates(store, item_id)

    @routes.post("/api/calc/table")
    async def calc_table(request: web.Request) -> web.Response:
        """Übernommene Kalkulation als Tabelle für das Positionsformular (gleiche Darstellung wie gespeichert)."""
        try:
            d = _calc_data(await request.json())
        except ValueError:
            d = None
        if not d:
            raise web.HTTPBadRequest()
        return web.json_response({"html": calc.table_html(store, d)})

    @routes.post("/api/calc/quote")
    async def calc_quote(request: web.Request) -> web.Response:
        try:
            d = await request.json()
        except ValueError:
            raise web.HTTPBadRequest()
        if not isinstance(d, dict):
            raise web.HTTPBadRequest()
        return web.json_response(calc.quote(store, d))

    @routes.post("/calc/order")
    async def calc_order(request: web.Request) -> web.Response:
        """Kalkulation als Freitext-Position in einen neuen oder bestehenden Auftrag übernehmen."""
        form = await request.post()
        try:
            d = json.loads(str(form.get("data") or "{}"))
        except ValueError:
            d = {}
        if not isinstance(d, dict) or not d.get("plates"):
            raise web.HTTPSeeOther("../calc")
        q = calc.quote(store, d)
        f = calc.item_fields(d, q)
        name, qty = f.pop("name"), f.pop("qty")
        oid = str(form.get("order") or "")
        if str(form.get("do")) == "into" and oid.isdigit() and od.order(store, int(oid)):
            iid = od.add_item(store, int(oid), None, name, qty, **f)
            _apply_calc(iid, d)
            raise web.HTTPSeeOther(f"../order?id={oid}&saved=1")
        cust = next((m.get("customer") for m in calc.params(store)["margins"] if m["key"] == d.get("margin") and m.get("customer")), None)
        new = od.create_order(store, store.customer_by_name(cust) if cust else None, name,
                              None, round(q["price"], 2) if q.get("price") is not None else None, None)
        iid = od.add_item(store, new, None, name, qty, **f)
        _apply_calc(iid, d)
        raise web.HTTPSeeOther(f"../order?id={new}")

    # ---- Ideen (Merkliste) -------------------------------------------------------

    def _upload(form: Any) -> bytes | None:
        up = form.get("image")
        if up is None or not hasattr(up, "file"):
            return None
        raw = up.file.read(_ideas.MAX_IMAGE + 1)
        return raw if raw and len(raw) <= _ideas.MAX_IMAGE else None

    async def _idea_link(request: web.Request, url: str) -> dict[str, Any]:
        """Link lesen und Bild holen (im Demo-Modus ohne Netz: Beispielwerte, kein Bild)."""
        session = request.config_dict.get("session")
        info = await _ideas.read_link(session, url, demo=demo)
        info["image"] = None
        if info.get("image_url") and not demo:
            info["image"] = await _ideas.fetch_image(session, info["image_url"], image_dir, f"idea-{secrets.token_hex(6)}")
        return info

    def _idea_fields(form: Any) -> dict[str, Any]:
        return {"title": str(form.get("title") or ""), "note": str(form.get("note") or ""), "tags": str(form.get("tags") or ""),
                "cust": [int(c) for c in form.getall("cust", []) if str(c).isdigit()]}

    @routes.get("/ideas")
    async def ideas_page(request: web.Request) -> web.Response:
        q = request.query
        cid = q.get("c")
        return _html(_ideas.page(store, q.get("tag") or None, int(cid) if cid and cid.isdigit() else None,
                                 "cust" if q.get("sort") == "cust" else "new", bool(q.get("archiv")), q.get("m") != "0",
                                 q.get("s") or ""))

    @routes.post("/collection/add")
    async def collection_add(request: web.Request) -> web.Response:
        """„📚 Aufnehmen“: Modelle der angehakten Positionen in die Sammlung."""
        from . import collection as _coll

        form = await request.post()
        mids = [int(str(v)) for v in form.getall("mid", []) if str(v).isdigit()]
        if str(form.get("one") or "") == "1" and len(mids) >= 2:
            _coll.make_card(store, mids, str(form.get("card_name") or ""))
        else:
            _coll.set_collected(store, mids)
        back = str(form.get("back") or "")
        if re.fullmatch(r"(order\?id=\d+|orders\?archiv=1(&c=\d+)?|ideas)", back):
            raise web.HTTPSeeOther(f"../{back}")
        raise web.HTTPSeeOther("../ideas")

    @routes.post("/collection/card/{cid:\\d+}")
    async def collection_card(request: web.Request) -> web.Response:
        """Gebündelte Karte: do=again (neuer Auftrag mit allen Teilen) | split (auflösen)."""
        from . import collection as _coll

        cid = int(request.match_info["cid"])
        form = await request.post()
        do = str(form.get("do") or "")
        if do == "again":
            oid = _coll.card_again(store, cid)
            if oid:
                raise web.HTTPSeeOther(f"../../order?id={oid}&saved=1")
        elif do == "split":
            _coll.split_card(store, cid)
        raise web.HTTPSeeOther("../../ideas")

    @routes.get("/filament")
    async def filament_page(request: web.Request) -> web.Response:
        from . import filametrics as _fmx
        from . import filneed as _fn

        q = request.query
        d = q.get("d")
        check = not demo and bool(_fmx.get_key(image_dir.parent)) and _fmx.page_due(store)
        tab = q.get("tab") or ("stock" if _fmx.connected(store) or check else "need")
        if tab == "stock":
            return _html(_fn.stock_page(store, q.get("fm"), check))
        if tab == "book":
            return _html(_fn.book_page(store))
        if tab == "labels":
            from . import swatch as _sw

            if not demo and _sw.tags_due(store) and _fmx.get_key(image_dir.parent):  # Swatch-Tag höchstens einmal am Tag, im Hintergrund
                _sw.start_sync(store, request.app.get("session"), image_dir.parent)
            hl, note = _sw.mid_from_text(q.get("u") or q.get("m")), ""
            if hl and not any(x["mid"] == hl for x in _sw.materials(store)):
                m = None
                key = _fmx.get_key(image_dir.parent)
                if key and not demo:
                    try:
                        m = _sw.info(await asyncio.wait_for(_fmx.Client(request.app.get("session"), key).get(f"/api/materials/{hl}"), 8))
                    except Exception:  # noqa: BLE001
                        m = None
                if m:
                    _sw.remember(store, m)
                else:
                    note = f'<p class="swnote">⚠ {t("Dieses Material konnte nicht aus Filametrics geladen werden.")}</p>'
            return _html(_sw.page(store, _qr.base_url(store.settings(), request), hl, note))
        if tab == "shop":
            from . import shoplist as _sl

            return _html(_sl.page(store))
        return _html(_fn.page(store, int(d) if d and d.isdigit() else _fn.DEFAULT_DAYS, q.get("par") != "0", q.get("ideas") != "0",
                                q.get("sim") != "0", fm_msg=q.get("fm"), fm_check=check))

    def _swatch_mats(request: web.Request) -> list[dict[str, Any]]:
        from . import swatch as _sw

        want = {_sw.mid_from_text(x) for x in request.query.getall("ids", [])}
        return [m for m in _sw.materials(store) if m["mid"] in want]

    @routes.get("/export/swatch/{mid}.png")
    async def export_swatch(request: web.Request) -> web.Response:
        """Swatch-Etikett 40 × 30 mm eines Materials (?date=YYYY-MM-DD, ?dl=1 als Download)."""
        from . import swatch as _sw

        mid = _sw.mid_from_text(request.match_info["mid"])
        m = next((x for x in _sw.materials(store) if x["mid"] == mid), None)
        if not m:
            raise web.HTTPNotFound()
        dpi = 203 if request.query.get("dpi") == "203" else 300  # 203 = Niimbot B1 (320 × 240 px)
        body = await in_thread(_sw.label_png, m, _sw.clean_day(request.query.get("date")), dpi, _sw.clean_dx(request.query.get("dx")))
        disp = "attachment" if request.query.get("dl") else "inline"
        return web.Response(body=body, content_type="image/png", headers={
            "Content-Disposition": f'{disp}; filename="{_sw.file_name(m)}.png"', "Cache-Control": "no-store"})

    @routes.get("/export/swatches.pdf")
    async def export_swatches_pdf(request: web.Request) -> web.Response:
        from . import swatch as _sw

        body = await in_thread(_sw.labels_pdf, _swatch_mats(request), _sw.clean_day(request.query.get("date")), _sw.clean_dx(request.query.get("dx")))
        return web.Response(body=body, content_type="application/pdf", headers={
            "Content-Disposition": 'inline; filename="swatch_labels.pdf"', "Cache-Control": "no-store"})

    @routes.get("/export/swatches.zip")
    async def export_swatches_zip(request: web.Request) -> web.Response:
        from . import swatch as _sw

        body = await in_thread(_sw.zip_bytes, _swatch_mats(request), _sw.clean_day(request.query.get("date")), _sw.clean_dx(request.query.get("dx")))
        return web.Response(body=body, content_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="swatch_labels.zip"', "Cache-Control": "no-store"})

    @routes.post("/filament/labels/tags")
    async def filament_labels_tags(request: web.Request) -> web.Response:
        """Materialien mit dem Tag „Swatch“ jetzt aus Filametrics lesen (nur lesen)."""
        from . import swatch as _sw

        if not demo:
            _sw.start_sync(store, request.app.get("session"), image_dir.parent, request.query.get("all") == "1")
        raise web.HTTPSeeOther("../../filament?tab=labels")  # Route liegt unter /filament/labels/

    @routes.post("/filament/labels/done")
    async def filament_labels_done(request: web.Request) -> web.Response:
        """Etiketten als gedruckt markieren (Häkchen pro Material, mit dem Druckdatum)."""
        from . import swatch as _sw

        form = await request.post()
        mids = [_sw.mid_from_text(str(x)) for x in form.getall("ids", [])]
        _sw.mark_done(store, [m for m in mids if m], _sw.clean_day(str(form.get("date") or "")))
        raise web.HTTPSeeOther("../../filament?tab=labels")  # Route liegt unter /filament/labels/

    @routes.post("/filametrics/check")
    async def filametrics_check(request: web.Request) -> web.Response:
        """Filament-Seite geöffnet: im Hintergrund nachfragen. changed = Seite neu laden."""
        from . import filametrics as _fmx

        if demo or not _fmx.get_key(image_dir.parent):
            return web.json_response({"ok": False, "changed": False})
        before = store.settings().get("fm_sync_ts")
        try:
            res = await asyncio.wait_for(_fmx.sync_once(store, request.app.get("session"), image_dir.parent), 25)
        except Exception:  # noqa: BLE001
            res = {"ok": False}
        return web.json_response({"ok": bool(res.get("ok")), "changed": store.settings().get("fm_sync_ts") != before,
                                  "text": t("Aktuell · gerade geprüft") if res.get("ok") else _fmx.error_text(str(res.get("error") or "net"))})

    @routes.post("/filametrics/sync")
    async def filametrics_sync(request: web.Request) -> web.Response:
        from . import filametrics as _fmx

        form = await request.post()
        res = {"ok": False, "error": "nokey"}
        if not demo:
            res = await _fmx.sync_once(store, request.app.get("session"), image_dir.parent, force=True)
        back = str(form.get("back") or "")
        back = back if re.fullmatch(r"filament(\?[a-z0-9=&]*)?", back) else "filament"
        flag = "fm=ok" if res.get("ok") else f"fm={res.get('error') or 'net'}"
        raise web.HTTPSeeOther(f"../{back}{'&' if '?' in back else '?'}{flag}")  # Route liegt unter /filametrics/

    @routes.post("/filament/shop")
    async def filament_shop(request: web.Request) -> web.Response:
        """Einkaufsliste: vormerken (von Hand oder aus Empfehlung), Rollen ändern, bestellt, entfernen."""
        from . import shoplist as _sl

        form = await request.post()
        do = str(form.get("do") or "")
        if not demo:
            iid = int(str(form.get("id") or 0)) if str(form.get("id") or "").isdigit() else 0
            if do == "new":
                qty = str(form.get("qty") or "1")
                _sl.add(store, str(form.get("type") or ""), str(form.get("word") or ""), str(form.get("brand") or ""),
                        int(qty) if qty.isdigit() else 1, str(form.get("note") or ""))
            elif do == "auto":
                _sl.add_suggestion(store, str(form.get("key") or ""))
            elif do == "auto_all":
                for w in _sl.suggestions(store):
                    _sl.add_suggestion(store, f'{w["type"]}|{w["word"]}')
            elif iid and do in ("inc", "dec", "order", "unorder", "del", "brand", "note"):
                _sl.update(store, iid, do, str(form.get("val") or ""))
        back = str(form.get("back") or "")
        raise web.HTTPSeeOther("../" + (back if re.fullmatch(r"filament(\?[a-z0-9=&]*)?", back) else "filament?tab=shop"))  # Route liegt unter /filament/

    @routes.post("/filament/hold")
    async def filament_hold(request: web.Request) -> web.Response:
        """Nachbestell-Warnung zurückstellen („Später“, „nur bei Bedarf“) oder wieder einschalten."""
        from . import filneed as _fn

        form = await request.post()
        mode = str(form.get("mode") or "")
        if mode in ("later", "demand", "clear") and not demo:
            def num(k: str) -> float:
                try:
                    return float(str(form.get(k) or 0))
                except ValueError:
                    return 0.0
            days = int(num("days"))
            _fn.set_hold(store, str(form.get("key") or "")[:60], mode, num("stock"), num("planned"), days if 0 <= days <= 365 else 0)
        back = str(form.get("back") or "")
        raise web.HTTPSeeOther("../" + (back if re.fullmatch(r"filament(\?[a-z0-9=&]*)?", back) else "filament"))  # Route liegt unter /filament/

    @routes.get("/ideas/share")
    async def ideas_share(request: web.Request) -> web.Response:
        """Ziel von „Teilen → printlog“ (Android, installierte App): Link aus url/text holen, Merken-Dialog öffnen."""
        q = request.query
        url = od.clean_url(q.get("url")) or _ideas.url_in(q.get("text")) or _ideas.url_in(q.get("title")) or ""
        title = str(q.get("title") or "").strip()
        if title and _ideas.url_in(title):
            title = ""
        raise web.HTTPSeeOther("../ideas?" + urlencode({"add": url, "t": title[:200]}))

    share_diag: dict[str, Any] = {}  # letzter Teilen-Vorgang, zur Fehlersuche unter /api/share/v1/last

    async def _idea_from_page(request: web.Request, url: str, t_in: Any, img_url: Any, d: Any, img_data: Any = None,
                              img_err: Any = None) -> int:
        """Idee aus Daten der geöffneten Modellseite (Lesezeichen/App). Gleicher Link → offene Idee ergänzen."""
        title, data = _ideas.data_from_page(url, d)
        if not title:
            from .media import _SUFFIX

            title = _SUFFIX.sub("", str(t_in or "")).strip()[:200] or None
        img_url = str(img_url or "")
        img = None
        if img_data and not demo:  # vom Browser schon geladen (App): Bildserver sperrt printlog oft
            img = await in_thread(_ideas.image_from_data_url, img_data, image_dir, f"idea-{secrets.token_hex(6)}")
        session = request.config_dict.get("session")
        if not img and img_url.startswith(("http://", "https://")) and not demo:
            img = await _ideas.fetch_image(session, img_url, image_dir, f"idea-{secrets.token_hex(6)}", url)
        share_diag.clear()
        share_diag.update({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "url": url, "img": img_url[:300],
                           "imgdata_bytes": len(str(img_data or "")), "imgerr": str(img_err or "")[:200],
                           "profile": bool(data), "image_saved": bool(img)})
        if not data and not img:  # nichts mitgeschickt (andere Seite): wie bisher selbst lesen
            info = await _idea_link(request, url)
            title, data, img = title or info.get("title"), info.get("data"), info.get("image")
        share_diag["image_saved"] = bool(img)
        iid = _ideas.by_url(store, url)
        if iid:
            it = _ideas.get(store, iid) or {}
            upd: dict[str, Any] = {}
            if img and not it.get("image"):
                upd["image"] = img
            if data and not it.get("data"):
                upd["calc"] = data
            _ideas.update(store, iid, **upd)
        else:
            iid = _ideas.add(store, url, title or url, img, data)
        return iid

    @routes.get("/ideas/page")
    async def ideas_from_page(request: web.Request) -> web.Response:
        """Ziel des Lesezeichens: Daten kommen aus der geöffneten Modellseite."""
        q = request.query
        url = od.clean_url(q.get("url")) or ""
        if not url:
            raise web.HTTPSeeOther("../ideas?add=")
        iid = await _idea_from_page(request, url, q.get("t"), q.get("img"), q.get("d"))
        raise web.HTTPSeeOther(f"../ideas?open={iid}")

    @routes.post("/ideas/page")
    async def ideas_from_page_post(request: web.Request) -> web.Response:
        """Ziel des Lesezeichens (neu, per Formular): wie GET, zusätzlich das im Browser geladene Bild (imgdata)."""
        form = await request.post()
        url = od.clean_url(form.get("url")) or ""
        if not url:
            raise web.HTTPSeeOther("../ideas?add=")
        iid = await _idea_from_page(request, url, form.get("t"), form.get("img"), form.get("d"), form.get("imgdata"))
        raise web.HTTPSeeOther(f"../ideas?open={iid}")

    # Stabile Schnittstelle für die Android-App (android/). Die App bleibt dumm: Sie holt das Ausleseskript von hier,
    # schickt das Ergebnis zurück und öffnet die Seite, die printlog nennt. Änderungen passieren nur hier, nicht in der App.
    @routes.get("/api/share/v1")
    async def share_info(request: web.Request) -> web.Response:
        return web.json_response({"app": "printlog", "share": 1, "version": version.label()})

    @routes.get("/api/share/v1/last")
    async def share_last(request: web.Request) -> web.Response:
        """Was beim letzten Teilen ankam (Bildgröße, Fehler aus dem Browser), ohne Bilddaten."""
        return web.json_response(share_diag or {"none": True})

    @routes.get("/api/share/v1/extract.js")
    async def share_extract(request: web.Request) -> web.Response:
        return web.Response(text=_ideas.extract_script(), content_type="application/javascript",
                            headers={"Cache-Control": "no-store"})

    @routes.post("/api/share/v1")
    async def share_post(request: web.Request) -> web.Response:
        """Felder: url (Seite nach dem Laden), text (geteilter Text), t, img, d (wie das Lesezeichen), imgdata (Bild als data:-URL).
        Antwort: {"open": "<Pfad relativ zur printlog-Adresse>"}."""
        form = await request.post()
        text = str(form.get("text") or "")
        url = od.clean_url(form.get("url")) or _ideas.url_in(text) or ""
        if not url:
            title = text.strip()[:200]
            return web.json_response({"open": "ideas?" + urlencode({"add": "", "t": title})})
        iid = await _idea_from_page(request, url, form.get("t"), form.get("img"), form.get("d"), form.get("imgdata"),
                                    form.get("imgerr"))
        return web.json_response({"id": iid, "open": f"ideas?open={iid}"})

    @routes.post("/ideas/add")
    async def ideas_add(request: web.Request) -> web.Response:
        form = await request.post()
        f = _idea_fields(form)
        url = od.clean_url(form.get("url")) or ""
        info = await _idea_link(request, url) if url else {"title": None, "data": None, "image": None}
        img = info.get("image")
        raw = _upload(form)
        if raw:
            img = await in_thread(_ideas.save_image, raw, image_dir, f"idea-{secrets.token_hex(6)}") or img
        title = f["title"].strip() or info.get("title") or url or t("Idee")
        iid = _ideas.add(store, url or None, title, img, info.get("data"), f["note"], f["tags"], f["cust"])
        if str(form.get("do")) == "order":
            oid = _ideas.to_order(store, iid)
            raise web.HTTPSeeOther(f"../order?id={oid}")
        raise web.HTTPSeeOther(f"../ideas?open={iid}")

    @routes.post("/ideas/{iid:\\d+}")
    async def ideas_edit(request: web.Request) -> web.Response:
        iid = int(request.match_info["iid"])
        it = _ideas.get(store, iid)
        if not it:
            raise web.HTTPNotFound(text=t("Idee nicht gefunden"))
        form = await request.post()
        do = str(form.get("do") or "save")
        if do == "delete":
            _ideas.delete(store, iid, image_dir)
            raise web.HTTPSeeOther("../ideas?archiv=1")
        if "title" in form:
            f = _idea_fields(form)
            upd: dict[str, Any] = {"title": f["title"], "note": f["note"], "tags": f["tags"]}
            url = od.clean_url(form.get("url")) or ""
            if url != (it.get("url") or ""):
                upd["url"] = url or None
                if url:
                    info = await _idea_link(request, url)
                    upd["calc"] = info.get("data") or (it.get("data") if (it.get("data") or {}).get("manual") else None)
                    if info.get("image") and not it.get("image"):
                        upd["image"] = info["image"]
            if not (it.get("data") and not it["data"].get("manual")) and "calc" not in upd:
                mins, grams = od.parse_minutes(form.get("minutes")), parse_num(form.get("grams"))
                man = _ideas.manual_data(mins, grams)
                upd["calc"] = man if man else None
            raw = _upload(form)
            if raw:
                img = await in_thread(_ideas.save_image, raw, image_dir, f"idea-{secrets.token_hex(6)}")
                if img:
                    upd["image"] = img
            _ideas.update(store, iid, **{k: v for k, v in upd.items() if k != "calc"})
            if "calc" in upd:
                with store._lock, store._conn:
                    store._conn.execute("UPDATE ideas SET calc = ? WHERE id = ?",
                                        (json.dumps(upd["calc"], ensure_ascii=False) if upd["calc"] else None, iid))
            _ideas.set_customers(store, iid, f["cust"])
        if do == "order" and it["state"] == "open":
            oid = _ideas.to_order(store, iid)
            raise web.HTTPSeeOther(f"../order?id={oid}")
        if do in ("gone", "open"):
            _ideas.update(store, iid, state=do)
            raise web.HTTPSeeOther("../ideas")
        back = "../ideas" + ("?archiv=1" if it["state"] == "gone" else "")
        raise web.HTTPSeeOther(back)

    @routes.get("/orders")
    async def orders_page(request: web.Request) -> web.Response:
        cid = request.query.get("c")
        return _html(od.page_orders(store, int(cid) if cid and cid.isdigit() else None, bool(request.query.get("archiv"))))

    @routes.get("/order")
    async def order_page(request: web.Request) -> web.Response:
        q = request.query
        if q.get("new"):
            cid = q.get("c")
            return _html(od.page_new(store, int(cid) if cid and cid.isdigit() else None))
        o = od.order(store, int(q["id"])) if str(q.get("id") or "").isdigit() else None
        if not o:
            raise web.HTTPNotFound(text=t("Auftrag nicht gefunden"))
        return _html(od.page_order(store, o, q.get("saved"), bool(q.get("link")), q.get("q"),
                                   q.get("plate") if re.fullmatch(r"\d+(:\d+)?", q.get("plate") or "") else None,
                                   bool(q.get("again"))))

    @routes.post("/orders")
    async def order_create(request: web.Request) -> web.Response:
        form = await request.post()
        mid, name = _item(form)
        extra = _item_extra(form)
        title = str(form.get("title") or "").strip()
        if not name and extra.get("url"):
            name = await _title_for(extra["url"]) or ""
        oid = od.create_order(store, _customer(form), title or name, form.get("due"),
                              parse_num(form.get("agreed")), str(form.get("note") or ""), gift=bool(form.get("gift")))
        if mid or name or extra.get("url"):
            iid = od.add_item(store, oid, mid, name, int(parse_num(form.get("qty")) or 1), **extra)
            _form_calc(iid, form)
        od.stamp_agreed(store, oid)  # vereinbarter Preis gilt für die Stückzahl beim Anlegen
        raise web.HTTPSeeOther(f"order?id={oid}")

    @routes.post("/orders/from_job")
    async def order_from_job(request: web.Request) -> web.Response:
        """„📋 Neuer Auftrag aus diesem Druck“ (Druckseite): Auftrag anlegen, Druck zuordnen, Auftrag öffnen."""
        form = await request.post()
        job = str(form.get("job") or "")
        if not job.isdigit() or not store.get(int(job)):
            raise web.HTTPBadRequest()
        oid = od.from_job(store, int(job))
        raise web.HTTPSeeOther(f"../order?id={oid}" if oid else f"../job?id={job}")

    @routes.post("/orders/answer")
    async def order_answer(request: web.Request) -> web.Response:
        """Antwort auf „Für welchen Auftrag?“ (Glocke): item = Position, leer = kein Auftrag."""
        form = await request.post()
        job = str(form.get("job") or "")
        if not job.isdigit() or not store.get(int(job)):
            raise web.HTTPBadRequest()
        item = str(form.get("item") or "")
        if item and not (item.isdigit() and od.item_exists(store, int(item))):
            raise web.HTTPBadRequest()
        ti, tp = od.parse_target(form.get("target")) if form.get("target") else (int(item) if item else None, None)
        if form.get("target") and not (ti and od.item_exists(store, ti)):
            raise web.HTTPBadRequest()
        if ti and tp:
            od.link_to(store, int(job), ti, tp)
        else:
            od.answer(store, int(job), ti)
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints|job\?id=\d+)", back):
            back = "hints"
        raise web.HTTPSeeOther("../" + back)

    @routes.post("/orders/parts")
    async def order_parts(request: web.Request) -> web.Response:
        """„Was ist auf dieser Platte?“ (Glocke und Auftrag): Teile festlegen, neues Teil, Teil aufteilen."""
        form = await request.post()
        job = str(form.get("job") or "")
        j = store.get(int(job)) if job.isdigit() else None
        if not j or not j.get("order_item_id"):
            raise web.HTTPBadRequest()
        it = store._conn.execute("SELECT id, model_id FROM order_items WHERE id = ?", (j["order_item_id"],)).fetchone()
        if not it:
            raise web.HTTPBadRequest()
        mid = it["model_id"]
        do = str(form.get("do") or "")
        part = str(form.get("part") or "")
        if do == "split":
            if mid and part.isdigit():
                _parts.split(store, mid, int(part), str(form.get("name_a") or ""), str(form.get("name_b") or ""))
        elif do == "auto":
            _parts.set_job(store, j["id"], None)
        else:
            cols = [int(x) for x in form.getall("part", []) if str(x).isdigit()]
            new = str(form.get("new_part") or "").strip()
            if new and mid:
                cols.append(_parts.add_part(store, mid, new))
            if cols:
                _parts.set_job(store, j["id"], cols, remember=str(form.get("remember") or "") == "1", model_id=mid)
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints|job\?id=\d+|order\?id=\d+(#\w+)?)", back):
            back = "hints"
        raise web.HTTPSeeOther("../" + back)

    @routes.post("/orders/from_project")
    async def order_from_project(request: web.Request) -> web.Response:
        """Projektseite: „Als Auftrag wieder drucken“ → neuer Auftrag mit einer Position pro Teil."""
        form = await request.post()
        pid = str(form.get("project") or "")
        oid = od.from_project(store, int(pid)) if pid.isdigit() else None
        if not oid:
            raise web.HTTPSeeOther(f"../job?id={pid}" if pid.isdigit() else "../")
        raise web.HTTPSeeOther(f"../order?id={oid}")

    @routes.post("/orders/again")
    async def order_again(request: web.Request) -> web.Response:
        form = await request.post()
        mid = str(form.get("model") or "")
        if not mid.isdigit() or not mdl.model(store, int(mid)):
            raise web.HTTPSeeOther("../orders")
        into = str(form.get("into") or "")
        oid = od.again(store, int(mid), _customer(form), int(parse_num(form.get("qty")) or 1),
                       int(into) if into.isdigit() else None, form.get("due"))
        raise web.HTTPSeeOther(f"../order?id={oid}&saved=1")

    @routes.post("/orders/{oid:\\d+}/work")
    async def order_work(request: web.Request) -> web.Response:
        """⏱ Arbeit am Auftrag: field = prep_min | post_min | post_once, value oder delta (Minuten)."""
        oid = int(request.match_info["oid"])
        o = od.order(store, oid)
        if not o:
            raise web.HTTPNotFound()
        form = await request.post()
        fld = str(form.get("field") or "")
        if not o.get("work_moved"):
            if fld == "post_once":
                od.set_work(store, oid, post_once=str(form.get("value")) == "1")
            elif fld in ("prep_min", "post_min"):
                delta = _delta(form.get("delta"))
                val = (o.get(fld) or 0) + delta if delta is not None else parse_num(form.get("value"))
                od.set_work(store, oid, **{fld: val})
        raise web.HTTPSeeOther(f"../../order?id={oid}#owk")

    @routes.post("/orders/{oid:\\d+}/flag")
    async def order_flag(request: web.Request) -> web.Response:
        """Priorität (🔥/normal/💤) und ⏸ Wartet (Grund, ab Datum) bzw. ▶ Weiter – von Board-Karte oder Auftragsseite."""
        oid = int(request.match_info["oid"])
        if not od.order(store, oid):
            raise web.HTTPNotFound()
        form = await request.post()
        do = str(form.get("do") or "")
        if do == "prio":
            p = str(form.get("prio") or "0")
            od.set_priority(store, oid, int(p) if re.fullmatch(r"-?1|0", p) else 0)
        elif do == "pause":
            od.set_pause(store, oid, form.get("reason"), form.get("until"))
        elif do == "resume":
            od.resume(store, oid)
        elif do == "plan":
            od.set_planned(store, oid, str(form.get("on") or "") == "1")
        back = str(form.get("back") or "")
        target = back if back == "orders" or re.fullmatch(rf"order\?id={oid}", back) else "orders"
        raise web.HTTPSeeOther(f"../../{target}")

    @routes.post("/orders/{oid:\\d+}")
    async def order_edit(request: web.Request) -> web.Response:
        oid = int(request.match_info["oid"])
        o = od.order(store, oid)
        if not o:
            raise web.HTTPNotFound()
        form = await request.post()
        do = str(form.get("do") or "")
        item = int(str(form["item"])) if str(form.get("item") or "").isdigit() else None
        if item is not None and not any(i["id"] == item for i in o["items"]):
            raise web.HTTPBadRequest()
        job = int(str(form["job"])) if str(form.get("job") or "").isdigit() else None
        saved, extra = "1", ""
        if do == "again":
            new = od.copy_order(store, oid, _customer(form), str(form.get("title") or "").strip())
            raise web.HTTPSeeOther(f"../order?id={new}&saved={quote(t('Neuer Auftrag aus „{a}“ angelegt.', a=o.get('title') or t('Auftrag')))}")
        if do == "field":  # ein Feld direkt auf der Auftragsseite ändern (ohne Bearbeiten-Formular)
            fld = str(form.get("f") or "")
            v = form.get("v")
            if fld == "customer":
                nn = str(form.get("new_name") or "").strip()
                cid = store.customer_by_name(nn) if nn else (int(str(form["customer_id"])) if str(form.get("customer_id") or "").isdigit() else None)
                od.save_order(store, oid, customer_id=cid)
            elif fld == "title":
                od.save_order(store, oid, title=str(v or "") or o.get("title") or "")
            elif fld == "note":
                od.save_order(store, oid, note=str(v or "").strip() or None)
            elif fld == "due":
                od.save_order(store, oid, due=v)
            elif fld == "agreed":
                od.save_order(store, oid, agreed_price=parse_num(v))
            elif fld == "gift":
                od.save_order(store, oid, gift=str(v) == "1")
            else:
                raise web.HTTPBadRequest()
            if request.headers.get("X-Fetch"):
                return web.json_response({"ok": True})
        elif do == "save":
            od.save_order(store, oid, customer_id=_customer(form), title=str(form.get("title") or ""), due=form.get("due"),
                          agreed_price=parse_num(form.get("agreed")), note=str(form.get("note") or "").strip() or None,
                          gift=bool(form.get("gift")))
        elif do == "add":
            mid, name = _item(form)
            ex = _item_extra(form)
            if not name and ex.get("url"):
                name = await _title_for(ex["url"]) or ""
            if mid or name or ex.get("url"):
                iid = od.add_item(store, oid, mid, name, int(parse_num(form.get("qty")) or 1), **ex)
                _form_calc(iid, form)
        elif do == "item" and item:
            it = next(i for i in o["items"] if i["id"] == item)
            f = _item_extra(form)
            if "name" in form and not it["model_id"]:
                f["name"] = str(form.get("name") or "").strip()[:120] or it["name"]
            if not it["model_id"] and "n_plates" in f:
                f["by_plate"] = 1 if (f["n_plates"] or 0) > 1 else (None if not f["n_plates"] else it.get("by_plate"))
            od.set_item(store, item, **f)
            _form_calc(item, form)
            extra = f"#pb{item}" if f.get("by_plate") else ''
        elif do == "qty" and item:
            it = next(i for i in o["items"] if i["id"] == item)
            od.set_item(store, item, qty=it["qty"] + (1 if str(form.get("d")) == "1" else -1))
        elif do == "del_item" and item:
            for tok in od.slicer_tokens(store, [item]):
                _slicer.delete_kept(data_dir, tok)
            od.delete_item(store, item)
        elif do == "link" and job and (item or form.get("target")):
            ti, tp = od.parse_target(form.get("target")) if form.get("target") else (item, None)
            if ti is not None and any(i["id"] == ti for i in o["items"]):
                od.link_to(store, job, ti, tp)
            extra = "&link=1#od"
        elif do in ("dist", "unalloc") and job and item:  # ✂ Stück eines Drucks verteilen (app/alloc.py)
            if any(j["id"] == job for i in o["items"] if i["id"] == item for j in i["jobs"]):
                err = od.save_dist(store, job, item, form) if do == "dist" else _alloc.drop_item(store, job, item)
                saved = err or "1"
            extra = "#od"
        elif do == "unlink" and job:
            if any(j["id"] == job for i in o["items"] for j in i["jobs"]):
                od.link(store, job, None)
            extra = "#od"
        elif do == "unextra" and job:  # Druck, der nur im abgerechneten Projekt steckt, wieder lösen
            if any(j["id"] == job for j in o.get("extra_jobs") or []):
                store.remove_from_project(job)
            extra = "#od"
        elif do == "cell" and item:
            it = next(i for i in o["items"] if i["id"] == item)
            m = re.fullmatch(r"(\d+):(\d+)(?::(print|stock|skip))?", str(form.get("cell") or ""))
            pk = re.fullmatch(r"(\d+):(\d+)", str(form.get("pick") or ""))
            xt = re.fullmatch(r"p(\d+)([+-])", str(form.get("xtra") or ""))
            mv = re.fullmatch(r"(\d+):(\d+)", str(form.get("move") or ""))
            if xt:  # Platte öfter drucken (Ersatzteile) bzw. Extra wieder weg
                pl.set_extra(store, it, int(xt.group(1)), 1 if xt.group(2) == "+" else -1)
            elif mv:  # Druck dieser Position einer anderen Platte zuordnen
                jid = int(mv.group(1))
                nums = {pp["plate"] for pp in (it.get("pl") or {}).get("plates", [])}
                if int(mv.group(2)) in nums and any(j["id"] == jid for j in it["jobs"]):
                    _parts.set_job(store, jid, [int(mv.group(2))])
            elif pk:  # passender Druck direkt aus dem Plattenmenü
                jid = int(pk.group(1))
                free = store._conn.execute("SELECT 1 FROM jobs WHERE id = ? AND order_item_id IS NULL AND kind IS NULL", (jid,)).fetchone()
                if free:
                    od.link_to(store, jid, item, int(pk.group(2)))
            elif m:
                pl.set_cell(store, it, int(m.group(1)), int(m.group(2)), m.group(3))
            extra = f"#pb{item}"
        elif do == "by_plate" and item:
            od.set_item(store, item, by_plate=1 if str(form.get("on")) == "1" else None)
            extra = f"#pb{item}"
        elif do == "plates" and item:
            it = next(i for i in o["items"] if i["id"] == item)
            n = parse_num(form.get("n_plates")) if "n_plates" in form else None
            rows = []
            for p in form.getall("plate", []):
                if str(p).isdigit():
                    part = None
                    pname = str(form.get(f"ppart_{p}") or "").strip()
                    if pname:
                        part = od.model_by_name(store, pname) or mdl.create_model(store, pname[:120])
                    row = {"plate": int(p), "name": form.get(f"pname_{p}"), "grp": form.get(f"pgrp_{p}"), "part_model_id": part}
                    if f"pcol_{p}" in form:
                        row["colors"] = form.get(f"pcol_{p}")
                    rows.append(row)
            pl.save_plates(store, it, rows, int(n) if n else (0 if "n_plates" in form else None))
            if str(form.get("on")) == "1" or rows:
                od.set_item(store, item, by_plate=1)
            extra = f"#pb{item}"
        elif do == "split_part" and item:
            it = next(i for i in o["items"] if i["id"] == item)
            if it["model_id"] and str(form.get("part") or "").isdigit():
                _parts.split(store, it["model_id"], int(str(form["part"])), str(form.get("name_a") or ""), str(form.get("name_b") or ""))
            extra = f"#pb{item}"
        elif do == "merge_part" and item:
            it = next(i for i in o["items"] if i["id"] == item)
            k, d = str(form.get("keep") or ""), str(form.get("drop") or "")
            if it["model_id"] and k.isdigit() and d.isdigit():
                _parts.merge(store, it["model_id"], int(k), int(d), str(form.get("name") or ""))
            extra = f"#pb{item}"
        elif do == "use_stock" and item:
            it = next(i for i in o["items"] if i["id"] == item)
            if str(form.get("plate") or "").isdigit():
                n = parse_num(form.get("n"))
                pl.use_stock(store, it, int(str(form["plate"])), int(n) if n else None)
            extra = f"#pb{item}"
        elif do == "bill":
            target, err = od.bill(store, oid, stock=str(form.get("stock") or "") == "1")
            if err:
                saved = err
        elif do == "dep":
            amount = parse_num(form.get("amount"))
            if amount and amount > 0:
                ts = None
                try:
                    ts = datetime.strptime(str(form.get("date") or ""), "%Y-%m-%d").replace(hour=12).timestamp()
                except ValueError:
                    pass
                od.add_deposit(store, oid, amount, ts, str(form.get("note") or "").strip()[:120] or None)
                saved = t("Anzahlung eingetragen.")
            extra = "#dep"
        elif do == "del_dep" and str(form.get("pay") or "").isdigit():
            od.delete_deposit(store, oid, int(str(form["pay"])))
            extra = "#dep"
        elif do == "agreed":  # Stückzahl geändert: Preis mitwachsen lassen oder als Gesamtpreis behalten
            od.fix_agreed(store, oid, str(form.get("mode")) == "scale")
        elif do == "close":
            od.save_order(store, oid, closed=1)
        elif do == "reopen":
            od.reopen(store, oid)
        elif do == "delete":
            for tok in od.slicer_tokens(store, order_id=oid):
                _slicer.delete_kept(data_dir, tok)
            od.delete_order(store, oid)
            raise web.HTTPSeeOther("../orders")
        if do in ("qty", "add", "del_item", "item") and o.get("agreed_price") is not None:
            ai = od.agreed_info(od.order(store, oid) or {})
            if ai and ai["scaled"] is not None:
                saved = t("Stückzahl geändert: Der vereinbarte Preis {p} galt für {n} Stk. Oben in der Kachel Preis anpassen.",
                          p=fmt_num(ai["price"], 2, "€"), n=ai["then"])
        raise web.HTTPSeeOther(f"../order?id={oid}&saved={quote(saved)}{extra}")

    @routes.get("/fresh")
    async def fresh_page(request: web.Request) -> web.Response:
        q = request.query
        n = q.get("n") or "0"
        jid = q.get("id") or ""
        if not jid.isdigit():  # die Liste aller neuen Drucke steht auf „Zu erledigen“ (Glocke)
            raise web.HTTPFound(f"hints?n={int(n) if n.isdigit() else 0}#neu")
        return _html(_fresh.page(store, int(jid)))

    @routes.post("/api/jobs/{job_id:\\d+}/fresh")
    async def api_fresh(request: web.Request) -> web.Response:
        """Karte „Neu gedruckt“: do = ok (alles übernehmen) | skip (nicht nötig)."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        if str(form.get("do") or "") == "ok":
            _fresh.apply(store, job_id, form)
        else:
            _fresh.dismiss(store, job_id)
        back = str(form.get("back") or "")
        if not re.fullmatch(r"(hints(\?n=\d+)?|job\?id=\d+)", back):
            back = "hints"
        raise web.HTTPSeeOther("../../../" + back + ("#neu" if back.startswith("hints") else ""))

    @routes.get("/hints")
    async def hints_page(request: web.Request) -> web.Response:
        n = request.query.get("n") or "0"
        return _html(mdl.page_hints(store, int(n) if n.isdigit() else 0))

    @routes.post("/api/jobs/{job_id:\\d+}/extras")
    async def api_extras(request: web.Request) -> web.Response:
        """Zubehör: add = JSON [[Inventar-ID, Menge pro Stück], …] | name + amount (einmaliger Posten)
        | extra + qty (Menge ändern, 0 = entfernen) | copy = Druck-ID (Arbeit und Zubehör übernehmen)."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        if str(form.get("add") or "").startswith("["):
            try:
                items = json.loads(str(form["add"]))
            except ValueError:
                items = []
            for it in items[:50]:
                if isinstance(it, list) and len(it) == 2 and str(it[0]).isdigit():
                    qty = parse_num(it[1]) or 0
                    if qty > 0:
                        zk.add_extra(store, job_id, int(it[0]), qty, True)
        elif str(form.get("name") or "").strip():
            amount = parse_num(form.get("amount"))
            if amount is not None and amount >= 0:
                zk.add_extra(store, job_id, None, 1, False, str(form["name"]), round(amount, 2))
        elif str(form.get("extra") or "").isdigit():
            qty = parse_num(form.get("qty")) or 0
            zk.set_extra_qty(store, int(str(form["extra"])), qty)
        elif str(form.get("copy") or "").isdigit():
            zk.copy_from(store, job_id, int(str(form["copy"])))
        raise web.HTTPSeeOther(_back(request, 3, f"../../../job?id={job_id}#zk", "zk"))

    @routes.post("/api/jobs/{job_id:\\d+}/mounted")
    async def api_mounted(request: web.Request) -> web.Response:
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        raw = str(form.get("mounted") or "0")
        zk.set_mounted(store, job_id, int(raw) if raw.isdigit() else 0)
        raise web.HTTPSeeOther(_back(request, 3, f"../../../job?id={job_id}#zk", "zk"))

    @routes.post("/api/payments/{pid:\\d+}/delete")
    async def api_payment_delete(request: web.Request) -> web.Response:
        job_id = store.delete_payment(int(request.match_info["pid"]))
        raise web.HTTPSeeOther(_back(request, 3, f"../../../job?id={job_id}#ab" if job_id else "../../../"))

    def _dpi(request: web.Request) -> int:
        try:
            return int(request.query.get("dpi") or 300)
        except ValueError:
            return 300

    def _id_list(raw: Any) -> list[int]:
        return [int(x) for x in str(raw or "").split(",") if x.strip().isdigit()]

    @routes.get("/api/bulkpay")
    async def api_bulkpay_data(request: web.Request) -> web.Response:
        """Dialog „Zahlung für mehrere Posten“: Kunde (customer=ID) oder Mehrfachauswahl (ids=1,2,3)."""
        q = request.query
        picked = _id_list(q.get("ids")) if "ids" in q else None
        cid = q.get("customer", "")
        return web.json_response(bp.dialog_data(store, int(cid) if cid.isdigit() else None, picked))

    @routes.post("/api/bulkpay")
    async def api_bulkpay(request: web.Request) -> web.Response:
        form = await request.post()
        cid = str(form.get("customer") or "")
        if not cid.isdigit():
            return web.json_response({"error": t("Kunde nicht gefunden.")})
        return web.json_response(bp.book(
            store, int(cid), _id_list(form.get("ids")), parse_num(form.get("amount")) or 0.0, str(form.get("mode") or ""),
            str(form.get("surplus") or ""), str(form.get("use_credit") or "") == "1", _day_ts(str(form.get("date") or "")),
            str(form.get("note") or "").strip() or None, str(form.get("shortfall") or "open")))

    @routes.post("/api/bulkpay/undo")
    async def api_bulkpay_undo(request: web.Request) -> web.Response:
        form = await request.post()
        disc = [tuple(int(v) for v in x.split(":")) for x in str(form.get("discounts") or "").split(",")
                if re.fullmatch(r"\d+:\d+", x.strip())]
        bp.undo(store, _id_list(form.get("payments")), _id_list(form.get("credits")), disc)
        return web.json_response({"ok": True})

    @routes.post("/api/credits/{cid:\\d+}/delete")
    async def api_credit_delete(request: web.Request) -> web.Response:
        customer_id = store.delete_credit(int(request.match_info["cid"]))
        raise web.HTTPSeeOther(f"../../../customer?id={customer_id}#guthaben" if customer_id else "../../../customers")

    @routes.post("/api/handovers/{hid:\\d+}/edit")
    async def api_handover_edit(request: web.Request) -> web.Response:
        """Übergabe nachträglich ändern: when (Datum + Uhrzeit), note."""
        form = await request.post()
        job_id = store.update_handover(int(request.match_info["hid"]), _day_ts(str(form.get("when") or "")),
                                       str(form.get("note") or "").strip() or None)
        if job_id is None:
            raise web.HTTPNotFound()
        raise web.HTTPSeeOther(_back(request, 3, f"../../../job?id={job_id}#ab"))

    @routes.post("/api/handovers/{hid:\\d+}/delete")
    async def api_handover_delete(request: web.Request) -> web.Response:
        job_id = store.delete_handover(int(request.match_info["hid"]))
        raise web.HTTPSeeOther(_back(request, 3, f"../../../job?id={job_id}#ab" if job_id else "../../../"))

    # ---- Versand (Pakete mit Sendungsnummer, app/ship.py) --------------------

    def _int(v: Any) -> int | None:
        v = str(v or "").strip()
        return int(v) if v.isdigit() else None

    @routes.get("/ship")
    async def ship_new(request: web.Request) -> web.Response:
        q = request.query
        html = _ship.page_new(store, _int(q.get("customer")), _int(q.get("job")), _int(q.get("into")), q.get("error"))
        if html is None:
            raise web.HTTPSeeOther("shipments")
        return _html(html)

    @routes.get("/shipments")
    async def ship_list(request: web.Request) -> web.Response:
        return _html(_ship.page_list(store, request.query.get("show")))

    @routes.get("/shipment")
    async def ship_one(request: web.Request) -> web.Response:
        sid = _int(request.query.get("id"))
        html = _ship.page_one(store, sid, request.query.get("saved")) if sid else None
        if html is None:
            raise web.HTTPSeeOther("shipments")
        return _html(html)

    @routes.get("/api/shipments")
    async def api_ship_list(request: web.Request) -> web.Response:
        """Pakete als JSON (für eine Sendungsverfolgung von außen, z. B. HA): ?show=offen|zugestellt."""
        return web.json_response([_ship.as_json(s) for s in _ship.listing(store, request.query.get("show")) if s["n_items"]])

    @routes.post("/api/shipments")
    async def api_ship_create(request: web.Request) -> web.Response:
        form = await request.post()
        cid = _int(form.get("customer"))
        picks = _ship.parse_picks(form)
        oids = [int(str(v)) for v in form.getall("order", []) if str(v).isdigit()]
        errors: list[str] = []
        if cid and oids:
            more, errors = _ship.bill_orders(store, cid, oids)  # fertige Aufträge erst abrechnen, dann mit ins Paket
            picks += more
        if not cid or not picks:
            if errors:
                raise web.HTTPSeeOther(f"../ship?customer={cid or ''}&error={quote(' · '.join(errors))}")
            raise web.HTTPSeeOther(f"../ship?customer={cid or ''}&error={quote(t('Bitte mindestens einen Posten ankreuzen.'))}")
        into = _int(form.get("into"))
        target = _ship.get(store, into) if into else None
        if target and target.get("customer_id") == cid:
            sid = target["id"]
        else:
            sid = _ship.create(store, cid, str(form.get("carrier") or ""), str(form.get("tracking") or ""),
                               _ship.parse_cost(form.get("cost")), _day_ts(str(form.get("when") or "")),
                               str(form.get("note") or "").strip() or None, str(form.get("address") or ""),
                               str(form.get("remember") or "") == "1")
        added = _ship.add_items(store, sid, picks)
        if not added and not target:
            _ship.dissolve(store, sid)
            raise web.HTTPSeeOther(f"../ship?customer={cid}&error={quote(t('Nichts davon ist noch offen.'))}")
        for jid, _ in picks:
            zk.on_delivered(store, jid)
        raise web.HTTPSeeOther(f"../shipment?id={sid}&saved=1")

    @routes.post("/api/shipments/{sid:\\d+}/edit")
    async def api_ship_edit(request: web.Request) -> web.Response:
        sid = int(request.match_info["sid"])
        if not _ship.get(store, sid):
            raise web.HTTPNotFound()
        form = await request.post()
        _ship.update(store, sid, str(form.get("carrier") or ""), str(form.get("tracking") or ""), _ship.parse_cost(form.get("cost")),
                     _day_ts(str(form.get("when") or "")), str(form.get("note") or "").strip() or None,
                     str(form.get("address") or ""))
        raise web.HTTPSeeOther(f"../../../shipment?id={sid}&saved=1")

    @routes.post("/api/shipments/{sid:\\d+}/status")
    async def api_ship_status(request: web.Request) -> web.Response:
        """Zustellstatus: status = sent|transit|out|delivered|problem, optional detail (letzte Meldung der Verfolgung).
        Auch als JSON-Körper nutzbar (z. B. rest_command aus Home Assistant)."""
        sid = int(request.match_info["sid"])
        if request.content_type == "application/json":
            try:
                data = await request.json()
            except ValueError:
                data = {}
        else:
            data = dict(await request.post())
        detail = data.get("detail")
        ok = _ship.set_status(store, sid, str(data.get("status") or ""), str(detail) if detail is not None else None)
        if request.query.get("redirect"):
            raise web.HTTPSeeOther(f"../../../shipment?id={sid}")
        if not ok:
            return web.json_response({"ok": False, "error": "unknown shipment or status"}, status=400)
        s = _ship.get(store, sid)
        return web.json_response({"ok": True, "shipment": _ship.as_json(s) if s else None})

    @routes.post("/api/shipments/{sid:\\d+}/delete")
    async def api_ship_delete(request: web.Request) -> web.Response:
        sid = int(request.match_info["sid"])
        s = _ship.get(store, sid)
        _ship.dissolve(store, sid)
        raise web.HTTPSeeOther(f"../../../customer?id={s['customer_id']}" if s and s.get("customer_id") else "../../../shipments")

    @routes.post("/api/shipments/item/{hid:\\d+}/delete")
    async def api_ship_item_delete(request: web.Request) -> web.Response:
        sid = _ship.remove_item(store, int(request.match_info["hid"]))
        if sid and not _ship.items(store, sid):
            _ship.dissolve(store, sid)
            raise web.HTTPSeeOther("../../../../shipments")
        raise web.HTTPSeeOther(f"../../../../shipment?id={sid}" if sid else "../../../../shipments")

    @routes.post("/api/jobs/{job_id:\\d+}/recompute")
    async def api_recompute(request: web.Request) -> web.Response:
        job = store.get(_job_id(request))
        if not job:
            raise web.HTTPNotFound()
        store.update(job["id"], **compute(job, store))
        return web.json_response(store.get(job["id"]))

    @routes.post("/api/jobs/{job_id:\\d+}/photos")
    async def api_photos(request: web.Request) -> web.Response:
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        reader = await request.multipart()
        n = 0
        while (part := await reader.next()) is not None:
            if getattr(part, "name", None) != "photo" or not getattr(part, "filename", None):
                continue
            name = await _receive_photo(part, f"photo_{job_id}_{int(time.time())}_{secrets.token_hex(3)}_{n}")
            if not name:
                continue
            store.add_photo(job_id, name)
            n += 1
        back = _gallery.safe_back(request.query.get("back"))  # vom Auftrag bzw. Modell aus: dorthin zurück
        raise web.HTTPSeeOther(f"../../../{back}" if back else f"../../../job?id={job_id}&saved=photo{n}")

    async def _receive_photo(part: Any, base: str) -> str | None:
        """Ein hochgeladenes Foto speichern und verkleinern. Gibt den Dateinamen zurück, bei Fehlern None."""
        ctype = (part.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        ext = IMAGE_TYPES.get(ctype)
        if not ext:
            suffix = Path(part.filename).suffix.lower()
            ext = ".jpg" if suffix == ".jpeg" else (suffix if suffix in IMAGE_TYPES.values() else None)
        if not ext:
            return None
        target = image_dir / f"{base}{ext}"
        size = 0
        with target.open("wb") as fh:
            while chunk := await part.read_chunk(256 * 1024):
                size += len(chunk)
                if size > MAX_PHOTO_BYTES:
                    break
                fh.write(chunk)
        if size == 0 or size > MAX_PHOTO_BYTES:
            target.unlink(missing_ok=True)
            return None
        target = await asyncio.get_running_loop().run_in_executor(None, shrink_photo, target)
        return target.name

    @routes.post("/api/photos/{pid:\\d+}/delete")
    async def api_photo_delete(request: web.Request) -> web.Response:
        photo = store.delete_photo(int(request.match_info["pid"]))
        if not photo:
            raise web.HTTPSeeOther("../../../")
        (image_dir / photo["file"]).unlink(missing_ok=True)
        back = _gallery.safe_back(request.query.get("back"))
        raise web.HTTPSeeOther(f"../../../{back}" if back else f"../../../job?id={photo['job_id']}")

    @routes.post("/api/jobs/{job_id:\\d+}/delete")
    async def api_delete(request: web.Request) -> web.Response:
        """In den Papierkorb (wiederherstellbar)."""
        store.trash_job(_job_id(request))
        ref = request.headers.get("Referer") or ""
        raise web.HTTPSeeOther("../../../" if (not ref or "/job" in ref) else ref)

    def _ids(form: Any) -> list[int]:
        return [int(x) for x in re.split(r"[,\s]+", str(form.get("ids") or "")) if x.isdigit()]

    @routes.post("/api/jobs/delete")
    async def api_delete_many(request: web.Request) -> web.Response:
        ids = [i for i in _ids(await request.post()) if store.trash_job(i)]
        return web.json_response({"ok": True, "ids": ids})

    @routes.get("/storage")
    async def storage_page(request: web.Request) -> web.Response:
        return _html(lg.page_storage(store, request.query.get("tab"), request.query.get("saved"), request.query.get("view")))

    @routes.post("/storage")
    async def storage_save(request: web.Request) -> web.Response:
        form = await request.post()
        gone = [zk.accessory(store, int(str(k).split("__", 1)[1])) for k in form
                if str(k).startswith("acc_del__") and str(k).split("__", 1)[1].isdigit()]
        zk.save_inventory(store, form)
        for a in gone:  # Foto gelöschter Artikel mit entfernen
            if a and a.get("image") and not zk.accessory(store, a["id"]):
                (image_dir / a["image"]).unlink(missing_ok=True)
        recompute_all(store)
        raise web.HTTPSeeOther("storage?saved=1")

    @routes.post("/storage/locations")
    async def storage_locations(request: web.Request) -> web.Response:
        """Lagerort anlegen (ohne id), ändern oder löschen (delete=1)."""
        form = await request.post()
        lid = str(form.get("id") or "")
        name = str(form.get("name") or "").strip()
        note = str(form.get("note") or "").strip()[:200] or None
        if lid.isdigit():
            loc = lg.location(store, int(lid))
            if not loc:
                raise web.HTTPSeeOther("../storage?tab=orte")
            if form.get("delete"):
                lg.delete_location(store, loc["id"])
                raise web.HTTPSeeOther("../storage?tab=orte&saved=1")
            if name:
                lg.save_location(store, loc["id"], name, note)
            raise web.HTTPSeeOther(f"../loc?c={loc['code']}&saved=1")
        if name:
            new = lg.location(store, lg.create_location(store, name, note))
            if new:
                raise web.HTTPSeeOther(f"../loc?c={new['code']}&saved=1")
        raise web.HTTPSeeOther("../storage?tab=orte")

    @routes.post("/storage/item")
    async def storage_item(request: web.Request) -> web.Response:
        form = await request.post()
        aid = str(form.get("id") or "")
        a = zk.accessory(store, int(aid)) if aid.isdigit() else None
        if not a:
            raise web.HTTPSeeOther("../storage")
        if form.get("notesave"):
            zk.save_accessory(store, a["id"], note=str(form.get("note") or "").strip()[:300] or None)
        take = parse_num(form.get("take"))
        lg.item_booking(store, a["id"], parse_num(form.get("aq")), parse_num(form.get("ap")), take)
        took = "took" if take and take > 0 else "1"
        raise web.HTTPSeeOther(f"../item?c={a['code']}&saved={took}")

    @routes.post("/storage/item/photos")
    async def storage_item_photo(request: web.Request) -> web.Response:
        """Foto eines Zubehörs hochladen (ersetzt das alte) oder mit remove=1 entfernen."""
        fields: dict[str, str] = {}
        new_name: str | None = None
        tried = False
        if not request.content_type.startswith("multipart/"):  # nur „Entfernen“ ohne Datei
            form = await request.post()
            fields = {k: str(form.get(k) or "")[:20] for k in ("id", "remove")}
        reader = await request.multipart() if not fields else None
        while reader and (part := await reader.next()) is not None:
            pname = getattr(part, "name", None)
            if pname == "photo" and getattr(part, "filename", None):
                aid = fields.get("id", "")
                a = zk.accessory(store, int(aid)) if aid.isdigit() else None
                if not a:
                    raise web.HTTPSeeOther("../../storage")
                tried = True
                new_name = await _receive_photo(part, f"acc_{a['id']}_{int(time.time())}")
            elif pname in ("id", "remove"):
                fields[pname] = (await part.text())[:20]
        aid = fields.get("id", "")
        a = zk.accessory(store, int(aid)) if aid.isdigit() else None
        if not a:
            if new_name:
                (image_dir / new_name).unlink(missing_ok=True)
            raise web.HTTPSeeOther("../../storage")
        if new_name or fields.get("remove"):
            zk.save_accessory(store, a["id"], image=new_name)
            if a.get("image") and a["image"] != new_name:
                (image_dir / a["image"]).unlink(missing_ok=True)
        saved = "nophoto" if tried and not new_name else "1"
        raise web.HTTPSeeOther(f"../../item?c={a['code']}&saved={saved}")

    @routes.get("/loc")
    async def loc_page(request: web.Request) -> web.Response:
        """Feste Adresse eines Lagerorts (L-XXXX), z. B. für einen QR-Code."""
        lid = request.query.get("id") or ""
        if lid.isdigit():  # Link aus einem Lagerort-Chip → feste Adresse
            loc = lg.location(store, int(lid))
            raise web.HTTPSeeOther(f"loc?c={loc['code']}" if loc else "storage?tab=orte")
        item = lg.parse_item_code("L" + (request.query.get("c") or "")[-4:])
        loc = lg.by_code(store, "locations", item[1]) if item else None
        if not loc:
            raise web.HTTPSeeOther("storage?tab=orte")
        if request.query.get("scan"):
            return _html(sc.scan_page(store, loc))
        return _html(lg.page_location(store, loc, request.query.get("saved")))

    async def _json_body(request: web.Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest() from None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest()
        return data

    def _loc_or_404(request: web.Request) -> dict[str, Any]:
        loc = lg.location(store, int(request.match_info["lid"]))
        if not loc:
            raise web.HTTPNotFound()
        return loc

    @routes.post("/api/locations/{lid:\\d+}/take")
    async def api_loc_take(request: web.Request) -> web.Response:
        """Am Lagerort entnehmen: Vorrat abgeben/ausbuchen, Zubehör aus dem Bestand buchen (QR-Scan)."""
        loc = _loc_or_404(request)
        return web.json_response(sc.take(store, loc["id"], await _json_body(request)))

    @routes.post("/api/locations/{lid:\\d+}/pickup")
    async def api_loc_pickup(request: web.Request) -> web.Response:
        """Abholung am Lagerort: Übergabe + Zahlung/offen/verschenkt."""
        loc = _loc_or_404(request)
        return web.json_response(sc.pickup(store, loc["id"], await _json_body(request)))

    @routes.get("/api/locations/{lid:\\d+}/elsewhere")
    async def api_loc_elsewhere(request: web.Request) -> web.Response:
        loc = _loc_or_404(request)
        cid = request.query.get("customer_id") or ""
        return web.json_response({"items": sc._elsewhere(store, int(cid), loc["id"]) if cid.isdigit() else []})

    @routes.post("/api/locations/undo")
    async def api_loc_undo(request: web.Request) -> web.Response:
        sc.undo_all(store, await _json_body(request))
        return web.json_response({"ok": True})

    @routes.get("/export/loc/{code}.png")
    async def export_loc_label(request: web.Request) -> web.Response:
        """Etikett eines Lagerorts (QR öffnet den Entnahme-Modus); ?size=s schmal, ?dl=1 als Download."""
        item = lg.parse_item_code("L" + request.match_info["code"][-4:])
        loc = lg.by_code(store, "locations", item[1]) if item else None
        if not loc:
            raise web.HTTPNotFound()
        url = sc.scan_link(_qr.base_url(store.settings(), request), loc["code"])
        size = request.query.get("size")
        size = size if size in ("s", "t") else "l"
        body = await in_thread(sc.loc_label_png, loc, url, size, _dpi(request))
        disp = "attachment" if request.query.get("dl") else "inline"
        return web.Response(body=body, content_type="image/png", headers={
            "Content-Disposition": f'{disp}; filename="printlog_{t("etikett")}_L-{loc["code"]}.png"', "Cache-Control": "no-store"})

    @routes.get("/export/lagerorte.pdf")
    async def export_loc_labels(request: web.Request) -> web.Response:
        """Alle Lagerort-Etiketten (oder ?ids=…) als A4-PDF zum Ausschneiden."""
        locs = lg.locations(store)
        ids = _id_list(request.query.get("ids"))
        if ids:
            locs = [x for x in locs if x["id"] in ids]
        body = await in_thread(sc.labels_pdf, locs, _qr.base_url(store.settings(), request))
        disp = "attachment" if request.query.get("dl") else "inline"
        return web.Response(body=body, content_type="application/pdf", headers={
            "Content-Disposition": f'{disp}; filename="printlog_{t("etiketten")}_{t("lagerorte")}.pdf"', "Cache-Control": "no-store"})

    @routes.get("/partsbox-label")
    async def partsbox_label_page(request: web.Request) -> web.Response:
        """Optional: Etikett für ein PartsBox-Teil oder einen Lagerort (kommt aus der Browser-Erweiterung extensions/partsbox)."""
        from . import partslabel as _pl

        return web.Response(text=_pl.page(dict(request.query)), content_type="text/html")

    @routes.get("/partsbox-print")
    async def partsbox_print_page(request: web.Request) -> web.Response:
        from . import partslabel as _pl

        return web.Response(text=_pl.print_page(dict(request.query)), content_type="text/html")

    @routes.get("/partsbox/label")
    async def partsbox_label_redirect(request: web.Request) -> web.Response:
        """Adresse der Erweiterung bis v1.0.2. Die Seite liegt auf oberster Ebene, damit die relativen Links (Bilder, Skripte, Menü) stimmen."""
        raise web.HTTPFound("../partsbox-label" + (f"?{request.query_string}" if request.query_string else ""))

    @routes.get("/export/partsbox.png")
    async def export_partsbox_png(request: web.Request) -> web.Response:
        from . import partslabel as _pl

        q = request.query
        size = _pl.clean_size(q.get("s"))
        try:
            dpi = int(q.get("dpi") or 203)
        except ValueError:
            dpi = 203
        body = await in_thread(_pl.label_png, _pl.clean_id(q.get("id")), q.get("n", ""), q.get("d", ""), q.get("f", ""), q.get("l", ""),
                               size, dpi, "d" if q.get("em") == "d" else "n", _pl.dims(size, q.get("w"), q.get("h")), not q.get("nf"),
                               _pl.clean_kind(q.get("k"), size), _pl.clean_text(q.get("tx"), 40))
        disp = "attachment" if q.get("dl") else "inline"
        return web.Response(body=body, content_type="image/png", headers={
            "Content-Disposition": f'{disp}; filename="partsbox_label_{size}.png"', "Cache-Control": "no-store"})

    @routes.get("/export/item/{code}.png")
    async def export_item_label(request: web.Request) -> web.Response:
        """Etikett eines Zubehör-Artikels: QR-Code (öffnet die Entnehmen-Karte), Name, A-Kennung, Notiz."""
        a = lg.by_code(store, "accessories", request.match_info["code"].upper())
        if not a:
            raise web.HTTPNotFound(text=t("Artikel nicht gefunden"))
        url = sc.item_scan_link(_qr.base_url(store.settings(), request), a["code"])
        size = request.query.get("size")
        body = await in_thread(sc.item_label_png, a, url, size if size in ("s", "t") else "l", _dpi(request))
        disp = "attachment" if request.query.get("dl") else "inline"
        return web.Response(body=body, content_type="image/png", headers={
            "Content-Disposition": f'{disp}; filename="printlog_{t("etikett")}_A-{a["code"]}.png"', "Cache-Control": "no-store"})

    @routes.get("/export/zubehoer.pdf")
    async def export_item_labels(request: web.Request) -> web.Response:
        """Alle Zubehör-Etiketten (oder ?ids=…) als A4-PDF."""
        items = zk.accessories(store)
        ids = _id_list(request.query.get("ids"))
        if ids:
            items = [x for x in items if x["id"] in ids]
        body = await in_thread(sc.item_labels_pdf, items, _qr.base_url(store.settings(), request))
        disp = "attachment" if request.query.get("dl") else "inline"
        return web.Response(body=body, content_type="application/pdf", headers={
            "Content-Disposition": f'{disp}; filename="printlog_{t("etiketten")}_{t("zubehoer")}.pdf"', "Cache-Control": "no-store"})

    @routes.get("/item")
    async def item_page(request: web.Request) -> web.Response:
        """Feste Adresse eines Zubehör-Artikels (A-XXXX)."""
        item = lg.parse_item_code("A" + (request.query.get("c") or "")[-4:])
        a = lg.by_code(store, "accessories", item[1]) if item else None
        if not a:
            raise web.HTTPSeeOther("storage")
        return _html(lg.page_item(store, a, request.query.get("saved"), scan=bool(request.query.get("scan"))))

    @routes.post("/api/locations/assign")
    async def api_assign_location(request: web.Request) -> web.Response:
        """Lagerort für Drucke (ids) oder ein Zubehör (acc) setzen. new_name legt den Lagerort vorher an."""
        form = await request.post()
        new_name = str(form.get("new_name") or "").strip()
        raw = str(form.get("location_id") or "")
        lid = lg.location_by_name(store, new_name) if new_name else int(raw) if raw.isdigit() else None
        acc = str(form.get("acc") or "")
        if acc.isdigit():
            prev = lg.assign_accessories(store, [int(acc)], lid)
        else:
            prev = lg.assign_jobs(store, _ids(form), lid)
        if not prev:
            raise web.HTTPBadRequest()
        loc = lg.location(store, lid) if lid else None
        return web.json_response({"ok": True, "location_id": lid, "name": loc["name"] if loc else None,
                                  "prev": [[i, v] for i, v in prev.items()]})

    @routes.post("/api/customers/assign")
    async def api_assign_customer(request: web.Request) -> web.Response:
        """Kunde für einen oder mehrere Drucke setzen (Schnellauswahl). new_name legt den Kunden vorher an."""
        form = await request.post()
        ids = _ids(form)
        new_name = str(form.get("new_name") or "").strip()
        cid = str(form.get("customer_id") or "")
        customer_id = store.customer_by_name(new_name) if new_name else int(cid) if cid.isdigit() else None
        prev = store.assign_customer(ids, customer_id)
        if not prev:
            raise web.HTTPBadRequest()
        name = next((c["name"] for c in store.customers() if c["id"] == customer_id), None) if customer_id else None
        return web.json_response({"ok": True, "customer_id": customer_id, "name": name,
                                  "prev": [[i, c] for i, c in prev.items()]})

    @routes.post("/api/jobs/{job_id:\\d+}/split")
    async def api_split(request: web.Request) -> web.Response:
        """Stückzahl aufteilen: rows = JSON [{sid, customer_id, new_name, qty}]; off=1 hebt die Aufteilung auf."""
        job_id = _job_id(request)
        if not store.get(job_id):
            raise web.HTTPNotFound()
        form = await request.post()
        if str(form.get("off") or "") == "1":
            store.unsplit(job_id)
            return web.json_response({"ok": True})
        try:
            raw = json.loads(str(form.get("rows") or "[]"))
            rows = []
            for r in raw:
                if r.get("project_id") or r.get("new_project"):
                    rows.append({"sid": int(r["sid"]) if r.get("sid") else None, "qty": int(r.get("qty") or 0),
                                 "project_id": int(r["project_id"]) if r.get("project_id") else None,
                                 "new_project": str(r.get("new_project") or "").strip()[:120] or None})
                    continue
                name = str(r.get("new_name") or "").strip()
                cid = store.customer_by_name(name) if name else int(r["customer_id"]) if r.get("customer_id") else None
                if cid is None:
                    continue
                rows.append({"sid": int(r["sid"]) if r.get("sid") else None, "customer_id": cid, "qty": int(r.get("qty") or 0)})
        except (ValueError, TypeError, KeyError, AttributeError):
            raise web.HTTPBadRequest() from None
        try:
            force = [int(x) for x in json.loads(str(form.get("force") or "[]"))]
        except (ValueError, TypeError):
            force = []
        err = store.set_split(job_id, rows, force)
        return web.json_response({"ok": not err, "error": t(err) if err else None})

    @routes.post("/api/jobs/{job_id:\\d+}/give")
    async def api_give(request: web.Request) -> web.Response:
        """Aus dem Vorrat abgeben (customer_id oder new_name), in ein Projekt geben (project_id) oder ohne Kunde ausbuchen (note = Grund)."""
        job_id = _job_id(request)
        form = await request.post()
        name = str(form.get("new_name") or "").strip()
        cid = str(form.get("customer_id") or "")
        customer_id = store.customer_by_name(name) if name else int(cid) if cid.isdigit() else None
        q, part, pj = str(form.get("qty") or ""), str(form.get("part") or ""), str(form.get("project_id") or "")
        if pj.isdigit():
            customer_id = None
        res = store.give(job_id, customer_id, int(q) if q.isdigit() else 0, part=int(part) if part.isdigit() else None,
                         project_id=int(pj) if pj.isdigit() else None,
                         final_price=parse_num(form.get("price")) if customer_id else None,
                         handed=bool(form.get("handed")), gift=bool(form.get("gift")), note=None if customer_id else str(form.get("note") or "").strip() or None)
        if isinstance(res, str):
            return web.json_response({"ok": False, "error": t(res)})
        return web.json_response({"ok": True, "id": res})

    @routes.post("/api/shares/{sid:\\d+}/delete")
    async def api_share_delete(request: web.Request) -> web.Response:
        """Ausbuchung oder leeren Anteil zurücknehmen (Stück gehen zurück in den Vorrat)."""
        sid = int(request.match_info["sid"])
        share = store.get(sid)
        if not share or share.get("kind") != "share":
            raise web.HTTPNotFound()
        store.remove_share(sid)
        raise web.HTTPSeeOther(f"../../../job?id={share['share_of']}#split")

    @routes.post("/api/projects")
    async def api_project_create(request: web.Request) -> web.Response:
        """Ausgewählte Drucke zu einem Projekt zusammenfassen (mode=new) oder einem Projekt hinzufügen (mode=add)."""
        form = await request.post()
        ids = _ids(form)
        into = None
        if str(form.get("mode") or "") == "add":
            iv = str(form.get("into") or "")
            if not iv.isdigit():
                raise web.HTTPBadRequest()
            into = int(iv)
        cid = str(form.get("customer_id") or "")
        cname = str(form.get("customer_name") or "").strip()
        customer_id = store.customer_by_name(cname) if cname else int(cid) if cid.isdigit() else None
        q = str(form.get("quantity") or "").strip()
        pid = store.create_project(ids, name=str(form.get("name") or "").strip() or None,
                                   customer_id=customer_id,
                                   quantity=int(q) if q.isdigit() and int(q) > 0 else None, into=into)
        if pid is None:
            raise web.HTTPBadRequest()
        if into is None and _migrate.active(store):  # nach der Umstellung wird ein neues Projekt gleich ein Auftrag
            oid = _migrate.to_order(store, pid, mark=False)
            if oid:
                return web.json_response({"ok": True, "id": pid, "order": oid})
        return web.json_response({"ok": True, "id": pid})

    @routes.post("/api/projects/{job_id:\\d+}/add")
    async def api_project_add(request: web.Request) -> web.Response:
        pid = _job_id(request)
        store.create_project(_ids(await request.post()), into=pid)
        if request.query.get("json"):
            return web.json_response({"ok": True})
        raise web.HTTPSeeOther(f"../../../job?id={pid}&saved=1")

    @routes.post("/api/projects/{job_id:\\d+}/dissolve")
    async def api_project_dissolve(request: web.Request) -> web.Response:
        store.dissolve_project(_job_id(request))
        raise web.HTTPSeeOther("../../../")

    @routes.post("/api/jobs/{job_id:\\d+}/unproject")
    async def api_unproject(request: web.Request) -> web.Response:
        job_id = _job_id(request)
        pid = store.remove_from_project(job_id)
        back = request.query.get("back")
        raise web.HTTPSeeOther(f"../../../job?id={pid if back == 'project' and pid and store.get(pid) else job_id}&saved=1")

    @routes.get("/trash")
    async def trash_page(request: web.Request) -> web.Response:
        purge_expired(store, image_dir)
        return _html(page_trash(store, trash_days(store), request.query.get("done")))

    @routes.post("/trash/restore")
    async def trash_restore(request: web.Request) -> web.Response:
        form = await request.post()
        n = sum(store.restore_job(i) for i in _ids(form))
        if form.get("json"):
            return web.json_response({"ok": True, "n": n})
        raise web.HTTPSeeOther(f"../trash?done=r{n}")

    @routes.post("/trash/purge")
    async def trash_purge(request: web.Request) -> web.Response:
        form = await request.post()
        ids = [j["id"] for j in store.trashed()] if form.get("all") else _ids(form)
        for job_id in ids:
            for name in store.purge_job(job_id):
                (image_dir / name).unlink(missing_ok=True)
        raise web.HTTPSeeOther(f"../trash?done=p{len(ids)}")

    @routes.get("/tools/{name}")
    async def tool_download(request: web.Request) -> web.Response:
        # Hilfsdateien für Ordner-Links unter Windows (Einstellungen).
        name = request.match_info["name"]
        if name not in TOOLS:
            raise web.HTTPNotFound()
        if name.endswith(".cmd"):
            text = SETUP_CMD + (TOOLS_DIR / "printlog-open.ps1").read_text(encoding="utf-8")
        else:
            text = (TOOLS_DIR / name).read_text(encoding="utf-8")
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        # PowerShell 5 liest Skripte ohne BOM als ANSI, regedit erwartet UTF-16,
        # cmd verträgt keine BOM (das Skript darin schreibt die .ps1 selbst mit BOM).
        if name.endswith(".reg"):
            body = text.encode("utf-16")
        elif name.endswith(".cmd"):
            body = text.encode("utf-8")
        else:
            body = text.encode("utf-8-sig")
        return web.Response(body=body, content_type="application/octet-stream",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @routes.get("/manifest.webmanifest")
    async def manifest(_req: web.Request) -> web.StreamResponse:
        return web.FileResponse(
            STATIC_DIR / "manifest.webmanifest",
            headers={"Content-Type": "application/manifest+json"},
        )

    @routes.get("/sw.js")
    async def service_worker(_req: web.Request) -> web.Response:
        # Minimaler Service Worker: macht printlog in Chrome/Android als echte App installierbar
        # (Voraussetzung für „Teilen → printlog“). Kein Cache, alles geht wie bisher ans Netz.
        js = ("self.addEventListener('install',()=>self.skipWaiting());\n"
              "self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));\n"
              "self.addEventListener('fetch',()=>{});\n")
        return web.Response(text=js, content_type="application/javascript",
                            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    @routes.get("/favicon.ico")
    async def favicon(_req: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC_DIR / "favicon-32.png", headers={"Content-Type": "image/png"})

    @routes.get("/health")
    async def health(request: web.Request) -> web.Response:
        return web.json_response(
            {"ha_connected": ha_state.connected, "last_event": ha_state.last_event},
            status=200 if ha_state.connected else 503,
        )

    app.add_routes(routes)
    app.router.add_static("/images/", image_dir, show_index=False)
    app.router.add_static("/static/", STATIC_DIR, show_index=False)
