"""Gemeinsame HTML-Bausteine: Layout, Styles, Formatierung."""

from __future__ import annotations

import contextvars
import html
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .db import Store
from .i18n import N_, is_en, js, lang, t
from . import version

e = html.escape

# True, solange eine Anfrage im Demo-Modus (/demo/) läuft: Banner, Links und Abschalter richten sich danach.
DEMO: contextvars.ContextVar[bool] = contextvars.ContextVar("printlog_demo", default=False)
# Farbschema dieser Anfrage aus den Einstellungen: "auto" (System), "light" oder "dark"
THEMES = {"auto": N_("Automatisch (wie das Gerät)"), "light": N_("Hell"), "dark": N_("Dunkel")}
THEME: contextvars.ContextVar[str] = contextvars.ContextVar("printlog_theme", default="auto")
# Einstellung „Rohkosten anzeigen“ (Filament + Strom klein unter den Kosten); aus = Klasse „noraw“ am <html>
SHOW_RAW: contextvars.ContextVar[bool] = contextvars.ContextVar("printlog_show_raw", default=True)
SHOW_TIPS: contextvars.ContextVar[bool] = contextvars.ContextVar("printlog_show_tips", default=True)
# Diskret-Modus (Auge) aus dem Cookie pl_priv: Klasse „priv“ gleich vom Server, damit er Neuladen sicher übersteht
PRIV: contextvars.ContextVar[bool] = contextvars.ContextVar("printlog_priv", default=False)
# Offene Hinweise (Glocke im Kopf); None = Glocke nicht zeigen
HINTS: contextvars.ContextVar[int | None] = contextvars.ContextVar("printlog_hints", default=None)

NAV = [
    ("./", N_("Drucke"), "jobs"),
    ("orders", N_("Aufträge"), "orders"),
    ("stats", N_("Statistik"), "stats"),
    ("customers", N_("Kunden"), "customers"),
    ("storage", N_("Lager"), "storage"),
    ("filament", N_("Filament"), "filament"),
]
# Kalender ist eine Ansicht der Druckliste, Einstellungen ein Zahnrad neben Glocke und Auge
NAV_ALIAS = {"calendar": "jobs", "models": "orders"}  # Modellseiten gehören zur Sammlung (Aufträge)
# Am Handy passen nur diese Punkte in die Zeile, der Rest liegt hinter „Mehr“.
NAV_PHONE = ("jobs", "orders", "customers", "storage")


def printer_names(store: Store) -> dict[str, str]:
    """Kurzname → Anzeigename. Erst die eingerichteten Drucker (feste Farbreihenfolge),
    dann solche, die nur noch in alten Drucken vorkommen."""
    from . import printers as pcfg

    names = {c["key"]: c["name"] or c["key"] for c in pcfg.load(store)}
    for p in store.printers():
        names.setdefault(p["printer"], p["printer_name"] or p["printer"])
    return names


def printer_colors(store: Store) -> dict[str, str]:
    """Kurzname → feste Farbe (CSS-Variable), gleiche Reihenfolge wie in der Statistik."""
    return {k: f"var(--s{i % 8 + 1})" for i, k in enumerate(printer_names(store))}


# ---- Formatierung ---------------------------------------------------------

# Datumsformate je Sprache: Deutsch mit Punkten, Englisch mit Monatsnamen (eindeutig).
DATE_FORMATS = {
    "de": {"ts": "%d.%m.%y %H:%M", "date": "%d.%m.%Y", "date_s": "%d.%m.%y", "dm": "{d}.{m}.", "dm_hm": "{d}.{m}. %H:%M",
           "ts_long": "%d.%m.%Y %H:%M"},
    "en": {"ts": "%d %b %Y %H:%M", "date": "%d %b %Y", "date_s": "%d %b %Y", "dm": "{d} %b", "dm_hm": "{d} %b %H:%M",
           "ts_long": "%d %b %Y %H:%M"},
}


def fmt_date(value: datetime | float | None, kind: str = "date") -> str:
    """Datum/Zeit in der aktuellen Sprache. kind: ts, ts_long, date, date_s, dm, dm_hm."""
    if value is None or value == 0:
        return "–"
    d = value if isinstance(value, datetime) else datetime.fromtimestamp(value)
    fmt = DATE_FORMATS["en" if is_en() else "de"][kind]
    return d.strftime(fmt.replace("{d}", str(d.day)).replace("{m}", str(d.month)))


def fmt_ts(ts: float | None) -> str:
    return fmt_date(ts, "ts") if ts else "–"


def fmt_dur(start: float | None, end: float | None) -> str:
    if not start or not end or end < start:
        return "–"
    return fmt_hours((end - start) / 3600)


def fmt_hours(h: float | None) -> str:
    if h is None:
        return "–"
    mins = int(round(h * 60))
    return f"{mins // 60}:{mins % 60:02d} h"


def fmt_num(v: float | None, digits: int, unit: str = "") -> str:
    if v is None:
        return "–"
    s = f"{v:,.{digits}f}"
    if not is_en():
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} {unit}".strip()


def fmt_input(v: float | None) -> str:
    if v is None:
        return ""
    return f"{v:g}" if is_en() else f"{v:g}".replace(".", ",")


def parse_num(v: Any) -> float | None:
    if v is None:
        return None
    v = str(v).strip().replace("€", "").replace(" ", "")
    if not v:
        return None
    if is_en():
        # Englisch: Komma trennt Tausender (1,299.50), ein einzelnes Komma gilt als Dezimalzeichen
        if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d*)?", v):
            v = v.replace(",", "")
        elif "," in v and "." not in v:
            v = v.replace(",", ".")
    elif "," in v:
        v = v.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", v):
        v = v.replace(".", "")  # deutsches Tausenderformat, z. B. 1.299
    try:
        f = float(v)
    except ValueError:
        return None
    return f if f >= 0 else None


def opt(value: str, label: str, current: str | None) -> str:
    sel = " selected" if value == (current or "") else ""
    return f'<option value="{e(value)}"{sel}>{e(label)}</option>'


def bon_tagline() -> str:
    """Gesperrte Zeile unter dem Logo auf Bon und Logo-Vorschau, z. B. „3 D - D R U C K“."""
    return " ".join(t("3D-DRUCK"))


# ---- Layout -----------------------------------------------------------------

# Farben: Kategorien in fester Reihenfolge (Referenzpalette, validiert für hell und dunkel).
STATIC_DIR = Path(__file__).resolve().parent / "static"
# Schriftzug inline, damit er per currentColor dem Hell/Dunkel-Theme folgt
LOGO_SVG = (STATIC_DIR / "logo.svg").read_text(encoding="utf-8").strip()

EYE_SVG = ('<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
           '<path class="o" d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle class="o" cx="12" cy="12" r="3"/>'
           '<path class="c" d="M3 3l18 18M10.6 5.1A10 10 0 0 1 12 5c6.4 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.6 6.6C3.7 8.4 2 12 2 12s3.6 7 10 7a9.7 9.7 0 0 0 5.4-1.6M9.9 9.9a3 3 0 0 0 4.2 4.2"/></svg>')

CSS = """
:root{--bg:#f6f7f9;--card:#fcfcfb;--fg:#1c1f24;--muted:#6b7280;--line:#e5e7eb;--grid:#eceef1;
--ok:#15803d;--bad:#b91c1c;--warn:#b45309;--run:#1d4ed8;--accent:#0f766e;
--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s4:#eda100;--s5:#e87ba4;--s6:#008300;--s7:#6250d6;--s8:#e34948;
/* Design-System: eine Feldhöhe, eine Schriftgröße für Eingaben, feste Seitenbreiten und Abstände */
--ctl-h:38px;--ctl-sm:32px;--ctl-fs:14px;--ctl-r:9px;--ctl-px:11px;
--w-page:1440px;--w-form:960px;--w-text:80ch;--gap:12px;--gap-l:16px;--radius:12px}
/* Touch (Handy, Tablet): größere Ziele, 16px verhindert das automatische Zoomen von iOS beim Tippen ins Feld */
@media (pointer:coarse){:root{--ctl-h:44px;--ctl-sm:36px;--ctl-fs:16px}}
/* Farbschema: Einstellung „theme“ (auto/light/dark) steht als data-theme am <html>; „auto“ folgt dem System */
:root{color-scheme:light dark}:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#111315;--card:#1a1a19;--fg:#f0efec;--muted:#a3a29b;
--line:#2c3036;--grid:#26292d;--ok:#4ade80;--bad:#f87171;--warn:#fbbf24;--run:#60a5fa;--accent:#2dd4bf;
--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s4:#c98500;--s5:#d55181;--s6:#0ca30c;--s7:#9085e9;--s8:#e66767}}
:root[data-theme=dark]{--bg:#111315;--card:#1a1a19;--fg:#f0efec;--muted:#a3a29b;
--line:#2c3036;--grid:#26292d;--ok:#4ade80;--bad:#f87171;--warn:#fbbf24;--run:#60a5fa;--accent:#2dd4bf;
--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s4:#c98500;--s5:#d55181;--s6:#0ca30c;--s7:#9085e9;--s8:#e66767}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:16px}
a{color:var(--accent)}h1{font-size:18px;margin:0}
/* Eine Titelzeile für alle Listen-Seiten: Titel links, Hauptknopf rechts */
.phead{display:flex;align-items:center;gap:10px 12px;flex-wrap:wrap;margin:4px 0 12px}.phead h1{margin:0;font-size:24px;letter-spacing:-.01em}.phead .sp{flex:1}
/* Kopf der Detailseiten: „← zurück“ links, kleine Knöpfe rechts */
a.back{display:inline-flex;font-weight:600;padding:4px 0 10px;text-decoration:none}
.dtop{display:flex;justify-content:space-between;align-items:center;gap:8px 10px;flex-wrap:wrap}.dtop .back{padding-bottom:4px}
.dact{display:flex;gap:6px;flex-wrap:wrap;align-items:center}.dact form{margin:0;display:contents}
@media (max-width:700px){.phead h1{font-size:21px}}
.logo a{display:block;color:var(--fg);line-height:0}.logo svg{height:28px;width:auto}h2{font-size:15px;margin:20px 0 8px}
.muted{color:var(--muted)}
.logo{display:flex;align-items:center;gap:8px}
.demo-pill{font:700 11px/1 system-ui,sans-serif;letter-spacing:.08em;text-transform:uppercase;text-decoration:none;
 color:var(--bg);background:var(--warn);border-radius:6px;padding:5px 7px}
.demo-bar{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;margin:0 0 12px;padding:8px 12px;border-radius:var(--radius);
 border:1px solid color-mix(in srgb,var(--warn) 55%,transparent);background:color-mix(in srgb,var(--warn) 13%,var(--card));font-size:13px}
.demo-bar b{color:var(--warn)}.demo-bar span{flex:1 1 260px;min-width:0}.demo-bar form{margin:0}
.demo-bar a,.demo-bar button.lnk{border:0;background:none;padding:0;min-height:0;color:var(--accent);font:inherit;font-weight:600;
 text-decoration:underline;cursor:pointer}.demo-bar button.x{color:var(--muted);text-decoration:none;font-size:15px}
.pid{display:inline-block;font:600 11px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;letter-spacing:.04em;
color:var(--muted);border:1px solid var(--line);border-radius:5px;padding:0 5px;margin-left:6px;vertical-align:2px;white-space:nowrap}
.meta .pid,.badge .pid{margin-left:0;vertical-align:0}
button.pidb{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;letter-spacing:.04em;cursor:copy}
.top{display:flex;gap:8px 14px;align-items:center;margin-bottom:12px}.top .logo{margin-right:auto}
.tact{display:flex;align-items:center;gap:6px}
.bell{position:relative;display:grid;place-items:center;width:34px;height:34px;margin:-6px 0;color:var(--muted);border-radius:10px}
.bell.on{color:var(--fg)}.gear.cur{color:var(--accent);background:var(--card)}.bell i{position:absolute;top:0;right:-2px;background:var(--bad);color:#fff;font-style:normal;font-size:10.5px;
 font-weight:700;border-radius:999px;padding:0 5px;line-height:16px;min-width:16px;text-align:center;box-sizing:border-box}
nav{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:center}
nav a{text-decoration:none;font-weight:600;color:var(--muted)}nav a.on{color:var(--fg)}
nav .more{display:none;position:relative}
nav .more summary{list-style:none;cursor:pointer;font-weight:600;color:var(--muted);white-space:nowrap;padding:6px 0}
nav .more summary::-webkit-details-marker{display:none}nav .more summary .car{font-size:11px;margin-left:3px}
nav .more.on summary{color:var(--fg);box-shadow:inset 0 -2px var(--accent)}
nav .more .menu{position:absolute;right:0;top:calc(100% + 6px);z-index:30;display:flex;flex-direction:column;min-width:170px;padding:6px;
 background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:0 8px 24px rgb(0 0 0/.18)}
nav .more .menu a{padding:10px 12px;border-radius:8px;box-shadow:none}nav .more .menu a.on{background:color-mix(in srgb,var(--accent) 14%,transparent)}
@media (max-width:700px){.top{display:grid;grid-template-columns:1fr auto;gap:6px 8px}
 .top nav{grid-column:1/-1;grid-row:2;flex-wrap:nowrap;gap:0 16px;margin:0 -12px;padding:2px 12px 4px}
 .top nav>a{white-space:nowrap;padding:6px 0}.top nav>a.on{box-shadow:inset 0 -2px var(--accent)}
 .top nav>a.xm{display:none}nav .more{display:block;margin-left:auto}}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-bottom:10px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.kpi b{display:block;font-size:20px;font-variant-numeric:tabular-nums}.noraw :is(.rk,.rkr){display:none!important}td .rk{display:block;font-size:11px;color:var(--muted);font-weight:400}.kpi .rk{display:block;font-size:12px;color:var(--muted);font-weight:400}.kpi.main b{color:var(--accent)}
.mini{display:flex;flex-wrap:wrap;gap:6px 16px;margin:0 0 12px;font-size:13px}
form.f{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px;align-items:center}
select,button,input,textarea{background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:var(--ctl-r);padding:6px var(--ctl-px);font:inherit}
:is(input:not([type=checkbox],[type=radio],[type=file],[type=color],[type=range],[type=hidden]),select){height:var(--ctl-h);padding-top:0;padding-bottom:0;font-size:var(--ctl-fs)}
textarea{font-size:var(--ctl-fs);padding:9px var(--ctl-px)}
input[type=checkbox],input[type=radio]{width:18px;height:18px;margin:0;accent-color:var(--accent);flex:none}
.btn,button.primary,form button:not(.del,.lnk,.eye,.ico-i){min-height:var(--ctl-h)}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:var(--ctl-h);padding:0 14px;border:1px solid var(--line);
 border-radius:var(--ctl-r);background:var(--card);color:var(--fg);font-weight:600;font-size:14px;text-decoration:none;white-space:nowrap;cursor:pointer;position:relative}
.btn.sm{min-height:var(--ctl-sm);padding:0 10px;font-size:13px;font-weight:500}
.btn.primary{background:var(--accent);border-color:var(--accent);color:var(--bg)}
.btn.danger{color:var(--bad);background:transparent}
.btn:disabled{opacity:.45;cursor:not-allowed}
.btn.file{overflow:hidden}.btn.file input{position:absolute;inset:0;opacity:0;cursor:pointer}
input:focus-visible,select:focus-visible,textarea:focus-visible{outline:2px solid color-mix(in srgb,var(--accent) 55%,transparent);outline-offset:0;border-color:var(--accent)}
/* Beschriftetes Feld: kleine Überschrift über dem Feld */
.lf{display:grid;gap:4px;font-size:12px;font-weight:600;color:var(--muted);min-width:0}
.lf>:is(input,select,textarea){width:100%;color:var(--fg);font-weight:400}
.help{max-width:var(--w-text);font-size:13px}.help p{margin:0 0 8px}
.page{max-width:var(--w-page);margin:0 auto}
.ver{margin:28px 0 6px;text-align:center;font-size:11px;color:var(--muted);opacity:.75}.ver a{color:inherit;text-decoration:none}.ver a:hover{text-decoration:underline}.narrow{max-width:var(--w-form)}
input.num{width:110px;text-align:right}input.qty{width:56px;text-align:right;padding:4px 6px}
input.search{min-width:220px;flex:1 1 220px;max-width:360px}
button{cursor:pointer}button.primary{background:var(--accent);color:var(--bg);border-color:var(--accent);padding:8px 14px}
.wrap{background:var(--card);border:1px solid var(--line);border-radius:10px;overflow-x:auto}
table{border-collapse:collapse;width:100%}table.jobs{min-width:1180px}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:middle}
th{font-weight:600;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.03em}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
td.sum{font-weight:700}tr:last-child td{border-bottom:0}
img.t{width:56px;height:56px;object-fit:contain;border-radius:6px;background:var(--bg);cursor:zoom-in}
.ph{width:56px;height:56px;border-radius:6px;background:var(--bg)}
.s{font-weight:600;white-space:nowrap}.s-fertig{color:var(--ok)}.s-abgebrochen{color:var(--bad)}
.s-unvollständig{color:var(--warn)}.s-läuft,.s-kühlt{color:var(--run)}
.note{font-size:12px;color:var(--muted)}.del{border:0;background:none;color:var(--muted);font-size:16px}
.chips{display:flex;flex-wrap:wrap;gap:4px 10px;margin-top:3px;font-size:12px;color:var(--muted)}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:4px;vertical-align:-1px;border:1px solid var(--line)}
.sw{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.banner{background:var(--card);border:1px solid var(--accent);border-radius:10px;padding:8px 12px;margin-bottom:12px}
.banner.warn{border-color:var(--warn)}
.edit select{max-width:160px;padding:4px 6px}.edit{display:flex;gap:6px;align-items:center;margin-top:4px;flex-wrap:wrap}
.saved{color:var(--ok);font-size:12px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,520px),1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card h3{font-size:14px;margin:0 0 6px}.card :is(th,td){padding:8px}.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--muted);margin-bottom:6px}
svg text{fill:var(--muted);font-size:11px}svg .val{fill:var(--fg)}
.tip{position:fixed;pointer-events:none;background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:6px 9px;font-size:12px;box-shadow:0 4px 14px rgba(0,0,0,.18);display:none;z-index:20;white-space:nowrap}
.tip.wrap{white-space:normal;width:max-content;max-width:min(280px,calc(100vw - 16px));font-size:13px;line-height:1.4;padding:9px 11px}
/* Designsprache (gemeinsame Bausteine): .dcard = Karte mit farbigem Kopf (--c), .dstep = Schritt mit Handlungsbedarf (todo gelb / done grün), .ico-i = ⓘ-Erklärung */
.dcard{border:1px solid var(--line);border-top:4px solid var(--c,var(--accent));border-radius:12px;padding:12px 14px;background:color-mix(in srgb,var(--c,var(--accent)) 5%,var(--card))}
.dcard>h4{display:flex;align-items:center;gap:4px;margin:0 0 6px;font-size:13px;letter-spacing:.05em;text-transform:uppercase;color:var(--c,var(--accent))}.dcard>h4 .sp{flex:1}.dcard>h4 .calc{color:var(--muted);font-weight:600}
.dstep{display:flex;align-items:center;gap:12px 14px;flex-wrap:wrap;border-radius:14px;padding:14px 16px;border:1px solid var(--line);background:var(--card)}
.dstep .mi{font-size:22px}.dstep .mt{flex:1;min-width:190px}.dstep .mt b{display:block;font-size:16px}.dstep .mt small{display:block;color:var(--muted);font-size:12.5px;margin-top:2px}
.dstep.todo{background:color-mix(in srgb,var(--warn) 14%,var(--card));border:2px solid var(--warn)}
.dstep.done{background:color-mix(in srgb,var(--ok) 10%,var(--card));border-color:color-mix(in srgb,var(--ok) 50%,var(--line))}.dstep.done .mi{color:var(--ok);font-weight:800}
.dstep .big{min-height:46px;padding:0 20px;font-size:16px;font-weight:800;border-radius:12px;border:0;background:var(--warn);color:#201500;cursor:pointer}
.dsteps{display:flex;flex-direction:column;gap:10px;margin:0 0 12px}.dstep form,form.dstep{margin:0}.dstep a.big{display:inline-flex;align-items:center;text-decoration:none}
.dstep .pill{border-radius:999px;padding:2px 10px;font-size:12px;font-weight:800;background:var(--ok);color:#06200f}
.dstep .lnk{border:0;background:none;color:var(--muted);text-decoration:underline;cursor:pointer;font-size:12.5px;padding:4px;min-height:0}
.ico-i{display:inline-grid;place-items:center;flex:none;box-sizing:border-box;width:18px;height:18px;min-width:18px;min-height:0;aspect-ratio:1;border-radius:50%;border:0;background:color-mix(in srgb,var(--muted) 22%,transparent);color:var(--muted);font:700 12px/1 Georgia,'Times New Roman',serif;font-style:italic;padding:0;margin-left:6px;cursor:help;vertical-align:-3px;align-self:center;transition:background .12s,color .12s}
.ico-i:hover,.ico-i:focus-visible{background:var(--accent);color:var(--bg);outline:0}
.notips .ico-i{display:none}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.seg a{padding:6px 12px;text-decoration:none;color:var(--muted);font-weight:600}.seg a.on{background:var(--accent);color:var(--bg)}
.cal{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:6px}
.cal .h{font-size:12px;color:var(--muted);text-align:center}
.cal .d{background:var(--card);border:1px solid var(--line);border-radius:8px;min-height:92px;padding:6px;font-size:12px;text-decoration:none;color:var(--fg);display:block;overflow:hidden}
.cal .d.out{opacity:.35}.cal .d.today{border-color:var(--accent)}
.cal .d b{font-size:13px;display:block;margin-bottom:2px}.cal .d .cl{line-height:1.35}.cal .d .cc{display:none}
.cal .d .thumbs{display:flex;flex-wrap:wrap;gap:3px;margin-top:5px}
.cal .d .thumbs img{width:28px;height:28px;object-fit:contain;border-radius:5px;background:var(--bg)}
@media (min-width:1100px){.cal .d{min-height:104px;padding:8px 10px;font-size:13px}.cal .d b{font-size:14px}}
.heat{display:grid;grid-auto-flow:column;grid-template-rows:repeat(7,12px);gap:3px;overflow-x:auto;padding-bottom:4px}
.heat i{width:12px;height:12px;border-radius:3px;background:var(--grid);display:block}
.eye{border:0;background:none;color:var(--muted);padding:6px;margin:-6px -6px -6px 0;line-height:0;cursor:pointer;border-radius:8px}
.eye .c{display:none}.priv .eye{color:var(--accent)}.priv .eye .o{display:none}.priv .eye .c{display:inline}
.priv .calc{filter:blur(7px);pointer-events:none;user-select:none;-webkit-user-select:none}
.priv .pop{display:none!important}
.priv .hidepriv{display:none!important}
#zoom{position:fixed;inset:0;background:rgba(0,0,0,.75);display:none;align-items:center;justify-content:center;z-index:9}
#zoom img{max-width:92vw;max-height:92vh;border-radius:10px;background:#fff}
@media (max-width:640px){body{padding:12px}.cal{gap:4px}.cal .d{min-height:56px;padding:5px;text-align:center}
 .cal .d .thumbs,.cal .d .cl{display:none}
 .cal .d .cc{display:inline-flex;align-items:center;justify-content:center;min-width:22px;height:22px;margin-top:4px;padding:0 6px;border-radius:999px;
  background:color-mix(in srgb,var(--accent) 16%,transparent);color:var(--accent);font-weight:700;font-size:12px}
 svg text{font-size:16px}}
@media (max-width:700px){
.kpis{grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}.kpi{padding:7px 9px}.kpi span{font-size:11px}.kpi b{font-size:15px}
table.stack thead{display:none}
table.stack tr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px 10px;padding:10px 12px;border-bottom:1px solid var(--line)}
table.stack tr:last-child{border-bottom:0}
table.stack td{border:0;padding:0;text-align:left;white-space:normal}
table.stack td:first-child,table.stack td[colspan]{grid-column:1/-1;font-weight:600}
table.stack td[data-l]:before{content:attr(data-l);display:block;font-size:11px;color:var(--muted)}
table.stack input.num{width:100%;text-align:left}
table.stack .edit input{flex:1 1 140px;width:auto!important}
}
"""

BASE_JS = """// Menü „Mehr“ (Handy) schließt bei Tipp daneben
document.addEventListener('click',ev=>{document.querySelectorAll('nav details.more[open]').forEach(d=>{if(!d.contains(ev.target))d.open=false})});
// Hintergrund eines Dialogs schließt nur, wenn der Klick dort auch begonnen hat
// (Text markieren und außerhalb loslassen darf den Dialog nicht schließen).
function bgClose(bg,fn){let down=null;bg.addEventListener('pointerdown',ev=>{down=ev.target});
  bg.addEventListener('click',ev=>{if(ev.target===bg&&down===bg)fn();down=null})}

// Diskret-Modus (Auge): gemerkt in localStorage und Cookie (Server setzt die Klasse beim nächsten Laden gleich mit),
// andere offene Tabs und per Zurück wiederhergestellte Seiten ziehen nach.
function plPriv(on){document.documentElement.classList.toggle('priv',on)}
document.getElementById('eye').onclick=()=>{const on=document.documentElement.classList.toggle('priv');
 try{localStorage.setItem('pl_priv',on?'1':'0')}catch(_){}
 document.cookie='pl_priv='+(on?'1':'0')+';path=/;max-age=31536000;SameSite=Lax'};
addEventListener('storage',ev=>{if(ev.key==='pl_priv')plPriv(ev.newValue==='1')});
addEventListener('pageshow',ev=>{if(ev.persisted)try{const v=localStorage.getItem('pl_priv');if(v)plPriv(v==='1')}catch(_){}});
const zd=document.getElementById('zoom');
if(zd){zd.onclick=()=>zd.style.display='none'}
function z(src){zd.querySelector('img').src=src;zd.style.display='flex'}
const tip=document.getElementById('tip');
let pinned=null;
document.addEventListener('mousemove',ev=>{if(pinned)return;const t=ev.target.closest('[data-tip]');
 if(!t){tip.style.display='none';return}
 tip.innerHTML=t.dataset.tip;tip.classList.toggle('wrap',t.classList.contains('ico-i'));tip.style.display='block';
 const x=Math.min(ev.clientX+14,innerWidth-tip.offsetWidth-8);tip.style.left=x+'px';tip.style.top=(ev.clientY+14)+'px'});
document.addEventListener('click',ev=>{const i=ev.target.closest('.ico-i');
 if(!i){if(pinned){pinned=null;tip.style.display='none'}return}
 ev.preventDefault();if(pinned===i){pinned=null;tip.style.display='none';return}
 pinned=i;tip.innerHTML=i.dataset.tip;tip.classList.add('wrap');tip.style.display='block';
 const r=i.getBoundingClientRect();tip.style.left=Math.max(8,Math.min(r.left-8,innerWidth-tip.offsetWidth-8))+'px';tip.style.top=(r.bottom+8)+'px'});
"""

# Eigene Auswahlliste für Eingabefelder mit <datalist>: Die Liste des Browsers zeigt nur wenige Einträge und lässt
# sich nicht vergrößern. Diese nutzt den Platz bis zum Fensterrand (öffnet nach oben, wenn unten zu wenig ist),
# filtert beim Tippen und geht mit Pfeiltasten, Enter und Esc. Freitext bleibt möglich.
COMBO_JS = """
(()=>{let box=null,cur=null,act=-1;
const hide=()=>{if(box){box.remove();box=null}cur=null;act=-1};
const opts=inp=>{const dl=document.getElementById(inp.dataset.list);return dl?[...dl.options].map(o=>({v:o.value,h:(o.label&&o.label!==o.value?o.label:o.textContent||'').trim()})):[]};
const mark=()=>{if(!box)return;[...box.children].forEach((li,i)=>li.classList.toggle('on',i===act));const li=box.children[act];if(li)li.scrollIntoView({block:'nearest'})};
const pick=v=>{const i=cur;hide();i.value=v;i.dispatchEvent(new Event('input',{bubbles:true}));i.dispatchEvent(new Event('change',{bubbles:true}));i.dataset.cbxSkip='1';i.focus()};
const place=()=>{if(!box||!cur)return;const r=cur.getBoundingClientRect(),below=innerHeight-r.bottom-12,above=r.top-12;
 const up=below<200&&above>below,room=Math.max(120,up?above:below);box.style.maxHeight=Math.min(room,520)+'px';
 box.style.left=Math.max(8,Math.min(r.left,innerWidth-Math.max(r.width,220)-8))+'px';box.style.minWidth=r.width+'px';
 box.style.top=up?'':(r.bottom+4)+'px';box.style.bottom=up?(innerHeight-r.top+4)+'px':''};
const show=(inp,all)=>{const q=all?'':inp.value.trim().toLowerCase();
 const list=opts(inp).filter(o=>!q||o.v.toLowerCase().includes(q));
 if(!list.length||(list.length===1&&list[0].v===inp.value)){hide();return}
 if(!box||cur!==inp){hide();box=document.createElement('ul');box.className='cbx';box.setAttribute('role','listbox');
  (inp.closest('dialog')||document.body).appendChild(box);cur=inp;
  box.addEventListener('mousedown',ev=>{ev.preventDefault();const li=ev.target.closest('li');if(li)pick(li.dataset.v)})}
 box.innerHTML='';act=-1;
 for(const o of list){const li=document.createElement('li');li.dataset.v=o.v;li.setAttribute('role','option');li.textContent=o.v;
  if(o.h){const s=document.createElement('small');s.textContent=o.h;li.appendChild(s)}box.appendChild(li)}
 place()};
const init=inp=>{if(inp.dataset.list)return;inp.dataset.list=inp.getAttribute('list');inp.removeAttribute('list');inp.classList.add('cbxi');
 inp.setAttribute('autocomplete','off');inp.setAttribute('role','combobox');
 inp.addEventListener('focus',()=>{if(inp.dataset.cbxSkip){delete inp.dataset.cbxSkip;return}show(inp,true)});
 inp.addEventListener('click',()=>{if(!box||cur!==inp)show(inp,true)});
 inp.addEventListener('input',()=>{if(cur===inp||document.activeElement===inp)show(inp,false)});
 inp.addEventListener('blur',()=>setTimeout(()=>{if(cur===inp&&document.activeElement!==inp)hide()},120));
 inp.addEventListener('keydown',ev=>{if(ev.key==='ArrowDown'&&!box){show(inp,true);ev.preventDefault();return}
  if(!box||cur!==inp)return;const n=box.children.length;
  if(ev.key==='ArrowDown'){act=(act+1)%n;mark();ev.preventDefault()}
  else if(ev.key==='ArrowUp'){act=(act-1+n)%n;mark();ev.preventDefault()}
  else if(ev.key==='Enter'&&act>=0){pick(box.children[act].dataset.v);ev.preventDefault()}
  else if(ev.key==='Escape'){hide();ev.preventDefault();ev.stopPropagation()}})};
document.querySelectorAll('input[list]').forEach(init);
new MutationObserver(()=>document.querySelectorAll('input[list]').forEach(init)).observe(document.body,{childList:true,subtree:true});
addEventListener('resize',place);addEventListener('scroll',ev=>{if(box&&!box.contains(ev.target))place()},true);})();
"""
BASE_JS += COMBO_JS
# Fotos per Strg+V einfügen: ein Bild aus der Zwischenablage geht an das sichtbare Foto-Formular
# (Kachel „Foto aufnehmen / Aus Galerie“ am Auftrag bzw. „Eigene Fotos“ am Druck/Projekt).
# Läuft in der Capture-Phase, damit die Screenshot-Kalkulation das Bild dann nicht zusätzlich bekommt.
PASTE_PHOTO_JS = r"""
document.addEventListener('paste',ev=>{
 const fs=[...((ev.clipboardData||{}).items||[])].filter(i=>i.kind==='file'&&i.type.startsWith('image/')).map(i=>i.getAsFile()).filter(Boolean);
 if(!fs.length||document.querySelector('dialog[open]'))return;
 const forms=[...document.querySelectorAll('form.gadd,form.up')].filter(f=>f.offsetParent);if(forms.length!==1)return;
 const f=forms[0],inp=f.querySelector('input[type=file][multiple]')||f.querySelector('input[type=file]');if(!inp)return;
 ev.preventDefault();ev.stopImmediatePropagation();
 const dt=new DataTransfer(),ts=Date.now();
 fs.forEach((x,i)=>dt.items.add(new File([x],'paste-'+ts+'-'+i+'.'+((x.type.split('/')[1]||'png').replace('jpeg','jpg')),{type:x.type})));
 inp.files=dt.files;f.querySelectorAll('input[type=file]').forEach(o=>{if(o!==inp)o.disabled=true});
 f.querySelectorAll('label').forEach(l=>l.style.opacity=.5);const st=f.querySelector('.up-status');if(st)st.textContent='⏳ …';
 f.submit()},true);
"""
BASE_JS += PASTE_PHOTO_JS
CSS += """
.cbx{position:fixed;z-index:60;margin:0;padding:4px;list-style:none;overflow-y:auto;background:var(--card);color:var(--fg);
border:1px solid var(--line);border-radius:12px;box-shadow:0 10px 30px rgba(0,0,0,.25);max-width:min(480px,calc(100vw - 16px))}
.cbx li{padding:8px 12px;border-radius:8px;cursor:pointer;display:flex;gap:8px;justify-content:space-between;align-items:center;font-size:14px}
.cbx li small{color:var(--muted);font-size:12px}.cbx li:hover,.cbx li.on{background:color-mix(in srgb,var(--accent) 16%,transparent)}
input.cbxi{padding-right:30px;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M0 0h10L5 6z' fill='%23888'/%3E%3C/svg%3E");
background-repeat:no-repeat;background-position:right 12px center}
input.ico.cbxi{padding-right:6px;background-image:none}
/* Auswahl als Filter-Chip (wie die Filter der Druckliste) */
select.fsel{width:auto;min-height:34px;height:auto;padding:4px 30px 4px 14px;border-radius:999px;font-size:14px;font-weight:600;
 background-color:var(--card);border:1px solid var(--line);-webkit-appearance:none;appearance:none;cursor:pointer;
 background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M0 0h10L5 6z' fill='%23888'/%3E%3C/svg%3E");
 background-repeat:no-repeat;background-position:right 12px center}
select.fsel:hover{border-color:var(--accent)}
"""


def demo_bar() -> tuple[str, str]:
    """Im Demo-Modus: kleines „Demo“-Schild am Logo und ein Hinweisbalken (ausblendbar, für Screenshots)."""
    if not DEMO.get():
        return "", ""
    pill = f'<a class="demo-pill" href="settings#ansicht" title="{e(t("Demo-Modus: erfundene Beispieldaten"))}">{e(t("Demo"))}</a>'
    bar = (f'<div class="demo-bar" id="demobar"><b>{e(t("Demo-Modus"))}</b>'
           f'<span>{e(t("Erfundene Beispieldaten. Deine echten Drucke und Home Assistant bleiben unberührt."))}</span>'
           f'<form method="post" action="demo-neu"><button type="submit" class="lnk">{e(t("Neu erzeugen"))}</button></form>'
           f'<a href="../">{e(t("Demo beenden"))}</a>'
           f'<button type="button" class="lnk x" id="demox" title="{e(t("Ausblenden (das Schild am Logo bleibt)"))}" aria-label="{e(t("Ausblenden"))}">✕</button></div>')
    return pill, bar


DEMO_JS = """
const db=document.getElementById('demobar');
if(db){try{if(sessionStorage.getItem('pl_demobar')==='0')db.remove()}catch(_){}
 const x=document.getElementById('demox');if(x)x.onclick=()=>{db.remove();try{sessionStorage.setItem('pl_demobar','0')}catch(_){}}}
"""


def theme_attr() -> str:
    th = THEME.get()
    attr = f' data-theme="{th}"' if th in ("light", "dark") else ""
    cls = " ".join(c for c, on in (("noraw", not SHOW_RAW.get()), ("notips", not SHOW_TIPS.get()), ("priv", PRIV.get())) if on)
    return attr + (f' class="{cls}"' if cls else "")


def bell() -> str:
    """Glocke mit Zähler: neue Drucke + offene Fragen (Seite „Zu erledigen“)."""
    count = HINTS.get()
    if count is None:
        return ""
    badge = f'<i>{count if count < 100 else "99+"}</i>' if count else ""
    return (f'<a class="bell{" on" if count else ""}" href="hints" title="{e(t("Zu erledigen"))}" aria-label="{e(t("Zu erledigen"))}">'
            '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>'
            f'{badge}</a>')


def version_footer() -> str:
    """Kleine Versionszeile unten auf jeder Seite: zeigt, welcher Stand gerade läuft."""
    v = version.info()
    name = f"printlog {version.label(v)}"
    if v.get("commit"):
        name = (f'<a href="{version.REPO_URL}/commit/{e(v["commit"])}" target="_blank" rel="noopener" '
                f'title="{e(v.get("subject") or "")}">{e(name)}</a>')
    parts = [name]
    if v.get("number") and v.get("commit"):
        parts.append(e(v["commit"]))
    if v.get("built"):
        parts.append(e(t("Build {zeit}", zeit=fmt_date(v["built"], "ts"))))
    return f'<footer class="ver">{" · ".join(parts)}</footer>'


def page_head(title: str, right: str = "", mid: str = "") -> str:
    """Titelzeile einer Listen-Seite: Titel links (``mid`` gleich daneben), Knöpfe/Filter rechts (überall gleich)."""
    return f'<div class="phead"><h1>{e(title)}</h1>{mid}<span class="sp"></span>{right}</div>'


def gear(active: str) -> str:
    """Zahnrad im Kopf: Einstellungen (selten gebraucht, braucht kein Wort)."""
    return (f'<a class="bell gear{" on cur" if active == "settings" else ""}" href="settings" title="{e(t("Einstellungen"))}" aria-label="{e(t("Einstellungen"))}">'
            '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06'
            'a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83'
            'l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83'
            'l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83'
            'l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg></a>')


def layout(title: str, active: str, body: str, script: str = "") -> str:
    page = active
    active = NAV_ALIAS.get(active, active)

    def link(href: str, label: str, key: str, cls: str = "") -> str:
        c = " ".join(x for x in (cls, "on" if key == active else "") if x)
        return f'<a href="{href}" class="{c}">{e(t(label))}</a>'

    links = "".join(link(href, label, key, "" if key in NAV_PHONE else "xm") for href, label, key in NAV)
    extra = [(href, label, key) for href, label, key in NAV if key not in NAV_PHONE]
    cur = next((label for _, label, key in extra if key == active), None)
    links += (f'<details class="more{" on" if cur else ""}"><summary>{e(t(cur) if cur else t("Mehr"))}<span class="car">▾</span></summary>'
              f'<div class="menu">{"".join(link(h, l, k) for h, l, k in extra)}</div></details>')
    demo_pill, demo_bar_html = demo_bar()
    if demo_pill:
        title = f"{t('Demo')} · {title}"
    return f"""<!doctype html><html lang="{lang()}"{theme_attr()}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title>
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/static/icon.svg" type="image/svg+xml">
<link rel="icon" href="/static/favicon-32.png" sizes="32x32" type="image/png">
<link rel="apple-touch-icon" href="/static/apple-touch-icon.png">
<meta name="theme-color" content="#16181f"><meta name="apple-mobile-web-app-title" content="Printlog">
<script>if('serviceWorker' in navigator&&window.isSecureContext)navigator.serviceWorker.register('/sw.js').catch(()=>{{}})</script>
<script>try{{const v=localStorage.getItem('pl_priv');if(v)document.documentElement.classList.toggle('priv',v==='1')}}catch(_){{}}</script>
<style>{CSS}</style></head><body><div class="page">
<div class="top"><h1 class="logo"><a href="./" title="Printlog">{LOGO_SVG}</a>{demo_pill}</h1><nav>{links}</nav>
<span class="tact">{bell()}{gear(page)}<button type="button" class="eye" id="eye" title="{e(t("Kalkulation aus-/einblenden (Diskret-Modus)"))}" aria-label="{e(t("Kalkulation aus- oder einblenden"))}">{EYE_SVG}</button></span></div>
{demo_bar_html}{body}
{"" if demo_pill else version_footer()}</div><div id="zoom"><img alt=""></div><div id="tip" class="tip"></div>
<script>{BASE_JS}{DEMO_JS if demo_pill else ""}{js(script)}</script></body></html>"""
