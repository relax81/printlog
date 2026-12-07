"""Zeitraum der Statistik: Schnellwahl, eigener Zeitraum (von–bis), Blättern und Vorjahresvergleich.

Alles steht in der Adresse, damit der Zeitraum beim Neuladen bleibt:

* ``r``: Schnellwahl (30d, m, lm, y, 12m, all), bleibt relativ zum heutigen Tag
* ``from`` / ``to``: eigener Zeitraum (JJJJ-MM-TT, beide Tage inklusive)
* ``period``: Säulen pro Tag/Woche/Monat (sonst automatisch nach Länge)
* ``vj=1``: Vergleich mit dem Vorjahr unter den Kennzahlen

Alte Links mit nur ``period=day|week|month`` zeigen wie früher 30 Tage, 12 Wochen bzw. 12 Monate.
"""

from __future__ import annotations

import calendar as cal
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from typing import Any, Callable, Mapping
from urllib.parse import urlencode

from .i18n import N_, t
from .ui import fmt_date

PRESETS = {
    "30d": N_("30 Tage"),
    "m": N_("Dieser Monat"),
    "lm": N_("Letzter Monat"),
    "y": N_("Dieses Jahr"),
    "12m": N_("12 Monate"),
    "all": N_("Alles"),
}
GRANS = {"day": N_("Tag"), "week": N_("Woche"), "month": N_("Monat")}
MAX_DAYS = {"day": 92, "week": 730}  # mehr Säulen werden zu schmal


def _month_end(d: date) -> date:
    return d.replace(day=cal.monthrange(d.year, d.month)[1])


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    return date(y, m + 1, min(d.day, cal.monthrange(y, m + 1)[1]))


def _minus_year(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 29. Februar
        return d.replace(year=d.year - 1, day=28)


def _parse(v: str | None) -> date | None:
    try:
        return date.fromisoformat((v or "").strip()[:10])
    except ValueError:
        return None


def preset_range(key: str, today: date, first: date | None = None) -> tuple[date, date]:
    if key == "30d":
        return today - timedelta(days=29), today
    if key == "m":
        return today.replace(day=1), _month_end(today)
    if key == "lm":
        last = today.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last
    if key == "y":
        return date(today.year, 1, 1), date(today.year, 12, 31)
    if key == "all":
        return min(first or today, today), today
    # 12m: dieser Monat und die elf davor
    return _add_months(today.replace(day=1), -11), _month_end(today)


def whole_months(start: date, end: date) -> int:
    """Anzahl ganzer Monate, wenn der Zeitraum genau am Monatsersten beginnt und am Monatsende endet, sonst 0."""
    if start.day != 1 or end != _month_end(end) or end < start:
        return 0
    return (end.year - start.year) * 12 + end.month - start.month + 1


def auto_gran(start: date, end: date) -> str:
    days = (end - start).days + 1
    return "day" if days <= 62 else "week" if days <= 190 else "month"


def allowed(gran: str, start: date, end: date) -> bool:
    return (end - start).days + 1 <= MAX_DAYS.get(gran, 10 ** 6)


@dataclass
class Range:
    start: date
    end: date            # inklusive
    gran: str            # day | week | month
    preset: str = ""     # Schlüssel aus PRESETS oder "" (eigener Zeitraum)
    gran_set: bool = False
    compare: bool = False
    extra: dict[str, str] = field(default_factory=dict)  # z. B. power=plate

    @property
    def since(self) -> datetime:
        return datetime.combine(self.start, datetime.min.time())

    @property
    def until(self) -> datetime:
        return datetime.combine(self.end + timedelta(days=1), datetime.min.time())

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def prev_year(self, today: date) -> tuple[datetime, datetime]:
        """Gleicher Zeitraum ein Jahr früher; reicht der Zeitraum in die Zukunft, nur bis zum gleichen Tag."""
        end = min(self.end, max(today, self.start))
        s, e = _minus_year(self.start), _minus_year(end)
        return datetime.combine(s, datetime.min.time()), datetime.combine(e + timedelta(days=1), datetime.min.time())

    def query(self, **over: Any) -> str:
        """Adresse (ohne „stats?“) für diesen Zeitraum, mit Änderungen."""
        preset = over.pop("preset", self.preset)
        q: dict[str, str] = {}
        if preset:
            q["r"] = preset
        else:
            q["from"] = over.pop("start", self.start).isoformat()
            q["to"] = over.pop("end", self.end).isoformat()
        over.pop("start", None)
        over.pop("end", None)
        gran = over.pop("gran", self.gran if self.gran_set else "")
        if gran:
            q["period"] = gran
        if over.pop("compare", self.compare):
            q["vj"] = "1"
        q.update({k: v for k, v in {**self.extra, **over}.items() if v})
        return urlencode(q)

    def shifted(self, step: int) -> tuple[date, date]:
        n = whole_months(self.start, self.end)
        if n:
            s = _add_months(self.start, step * n)
            return s, _month_end(_add_months(s, n - 1))
        d = timedelta(days=step * self.days)
        return self.start + d, self.end + d

    def label(self) -> str:
        from .stats import MONTHS

        n = whole_months(self.start, self.end)
        if n == 12 and self.start.month == 1:
            return str(self.start.year)
        if n == 1:
            return f"{t(MONTHS[self.start.month - 1])} {self.start.year}"
        if n:
            return f"{t(MONTHS[self.start.month - 1])[:3]} {self.start.year} – {t(MONTHS[self.end.month - 1])[:3]} {self.end.year}"
        return f"{fmt_date(self.since, 'date')} – {fmt_date(datetime.combine(self.end, datetime.min.time()), 'date')}"


def resolve(q: Mapping[str, str], today: date, first: date | None = None) -> Range:
    """Zeitraum aus der Adresse lesen (siehe Moduldoku)."""
    gran_q = q.get("period") or ""
    start, end = _parse(q.get("from")), _parse(q.get("to"))
    preset = q.get("r") or ""
    legacy = ""
    if start or end:
        start, end = start or end, end or start
        if start > end:  # type: ignore[operator]
            start, end = end, start
        preset = ""
    elif preset in PRESETS:
        start, end = preset_range(preset, today, first)
    elif gran_q == "day":
        preset, legacy = "30d", "day"
    elif gran_q == "week":  # früher: letzte 12 Wochen
        monday = today - timedelta(days=today.weekday())
        start, end, preset, legacy = monday - timedelta(weeks=11), monday + timedelta(days=6), "", "week"
    else:
        preset, legacy = "12m", "month" if gran_q == "month" else ""
    if preset:
        start, end = preset_range(preset, today, first)
    assert start and end
    end = min(end, date(9999, 12, 30))
    gran_set = gran_q in GRANS and allowed(gran_q, start, end) and not legacy
    gran = gran_q if gran_set else (legacy or auto_gran(start, end))
    if not allowed(gran, start, end):
        gran = auto_gran(start, end)
    extra = {"power": "plate"} if q.get("power") == "plate" else {}
    return Range(start, end, gran, preset, gran_set, q.get("vj") == "1", extra)


def delta_html(cur: float, prev: float, fmt: Callable[[float], str]) -> str:
    """Kleine Zeile unter einer Kennzahl: Vorjahreswert und Veränderung in Prozent."""
    if prev <= 0.0001:
        return f'<small class="vj">{escape(t("Vorjahr {v}", v=fmt(prev) if prev else "–"))}</small>'
    pct = (cur - prev) / prev * 100
    arrow = "▲" if pct > 0.5 else "▼" if pct < -0.5 else "＝"
    return (f'<small class="vj">{escape(t("Vorjahr {v}", v=fmt(prev)))} · '
            f'<span class="{"up" if pct > 0.5 else "dn" if pct < -0.5 else ""}">{arrow} {abs(pct):.0f} %</span></small>')


RANGE_CSS = """
.stper{display:flex;flex-direction:column;flex-wrap:nowrap;align-items:stretch;gap:8px;width:100%;min-width:0}.stper>*{min-width:0}
.rgrow{display:flex;gap:8px 12px;align-items:center;flex-wrap:wrap}
.rgchips{display:flex;gap:6px;flex-wrap:wrap}
.rgchips a,.rgchips button{display:inline-flex;align-items:center;height:32px;min-height:0;padding:0 12px;border:1px solid var(--line);border-radius:999px;
 background:var(--card);color:var(--fg);font-size:14px;font-weight:600;text-decoration:none;white-space:nowrap;cursor:pointer}
.rgchips a.on,.rgchips button.on{background:var(--accent);border-color:var(--accent);color:var(--bg)}
.rgnav{display:inline-flex;align-items:center;gap:2px}
.rgnav a,.rgnav span.x{display:inline-grid;place-items:center;width:32px;height:32px;border-radius:8px;text-decoration:none;color:var(--fg);font-size:20px;line-height:1}
.rgnav a:hover{background:color-mix(in srgb,var(--fg) 8%,transparent)}.rgnav span.x{color:var(--muted);opacity:.35}
.rgnav b{padding:0 4px;font-variant-numeric:tabular-nums;white-space:nowrap}
.rgopt{display:flex;gap:8px 12px;align-items:center;flex-wrap:wrap;margin-left:auto}
.seg span.off{padding:6px 12px;color:var(--muted);opacity:.4;font-weight:600}
.rgvj{display:inline-flex;align-items:center;gap:6px;font-size:14px;color:var(--muted);text-decoration:none;white-space:nowrap}
.rgvj i{width:30px;height:18px;border-radius:9px;background:var(--line);position:relative;transition:.15s}
.rgvj i::after{content:"";position:absolute;left:2px;top:2px;width:14px;height:14px;border-radius:50%;background:var(--card);transition:.15s}
.rgvj.on i{background:var(--accent)}.rgvj.on i::after{left:14px}.rgvj.on{color:var(--fg)}
.rgform{display:flex;gap:8px;align-items:end;flex-wrap:wrap}.rgform[hidden]{display:none}
.rgform label{display:flex;flex-direction:column;gap:3px;font-size:13px;color:var(--muted)}
.rgform input[type=date]{height:36px;min-width:150px}
.rgform button{height:36px}
.kpi small.vj,.rvk small.vj{display:block;font-size:12px;color:var(--muted);margin-top:2px}
small.vj .up{color:var(--ok)}small.vj .dn{color:var(--bad)}
.rvk small.vj .up{color:var(--ok)}
@media (max-width:700px){
 .rgchips{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;margin:0 -12px;padding:0 12px 2px}.rgchips::-webkit-scrollbar{display:none}
 .rgopt{margin-left:0}
 .rgform label{flex:1 1 130px}.rgform input[type=date]{min-width:0;width:100%}
}
"""

RANGE_JS = """
(function(){const b=document.querySelector('.rgcust'),f=document.querySelector('.rgform');if(!b||!f)return;
b.onclick=()=>{f.hidden=!f.hidden;b.classList.toggle('on',!f.hidden||b.dataset.cur==='1');if(!f.hidden)f.querySelector('input').focus()};
f.onsubmit=()=>{const a=f.querySelector('[name=from]'),z=f.querySelector('[name=to]');if(a.value&&!z.value)z.value=a.value;
  f.action='stats'+location.hash}})();
"""


def header(rg: Range, today: date) -> str:
    """Zeitraum-Leiste über den Tabs: Schnellwahl, eigener Zeitraum, Pfeile, Säulen pro …, Vorjahr."""
    e = escape
    chips = "".join(
        f'<a href="stats?{e(rg.query(preset=k, gran=""))}" class="{"on" if k == rg.preset else ""}">{e(t(lbl))}</a>'
        for k, lbl in PRESETS.items())
    custom = not rg.preset
    chips += (f'<button type="button" class="rgcust{" on" if custom else ""}" data-cur="{1 if custom else 0}" '
              f'aria-expanded="false">📅 {e(t("Eigener Zeitraum"))}</button>')

    (ps, pe), (ns, ne) = rg.shifted(-1), rg.shifted(1)
    prev = f'<a href="stats?{e(rg.query(preset="", start=ps, end=pe))}" title="{e(t("Zeitraum davor"))}" aria-label="{e(t("Zeitraum davor"))}">‹</a>'
    nxt = (f'<a href="stats?{e(rg.query(preset="", start=ns, end=ne))}" title="{e(t("Zeitraum danach"))}" aria-label="{e(t("Zeitraum danach"))}">›</a>'
           if ns <= today else '<span class="x">›</span>')
    nav = f'<span class="rgnav">{prev}<b>{e(rg.label())}</b>{nxt}</span>'

    seg = "".join(
        (f'<a href="stats?{e(rg.query(gran=k))}" class="{"on" if k == rg.gran else ""}">{e(t(lbl))}</a>'
         if allowed(k, rg.start, rg.end) else f'<span class="off" title="{e(t("Zu viele Säulen für diesen Zeitraum"))}">{e(t(lbl))}</span>')
        for k, lbl in GRANS.items())
    vj = (f'<a class="rgvj{" on" if rg.compare else ""}" href="stats?{e(rg.query(compare=not rg.compare))}" role="switch" '
          f'aria-checked="{"true" if rg.compare else "false"}"><i></i>{e(t("Vorjahr"))}</a>')
    opts = f'<span class="rgopt"><span class="muted">{e(t("pro"))}</span><span class="seg">{seg}</span>{vj}</span>'

    hidden = "".join(f'<input type="hidden" name="{k}" value="{e(v)}">' for k, v in
                     (("period", rg.gran if rg.gran_set else ""), ("vj", "1" if rg.compare else ""), *rg.extra.items()) if v)
    form = (f'<form class="rgform" method="get" action="stats"{"" if custom else " hidden"}>'
            f'<label>{e(t("Erster Tag"))}<input type="date" name="from" value="{rg.start.isoformat()}" required></label>'
            f'<label>{e(t("Letzter Tag"))}<input type="date" name="to" value="{rg.end.isoformat()}"></label>'
            f'{hidden}<button type="submit">{e(t("Anzeigen"))}</button></form>')
    return (f'<div class="stper"><div class="rgchips">{chips}</div>'
            f'<div class="rgrow">{nav}{opts}</div>{form}</div>')
