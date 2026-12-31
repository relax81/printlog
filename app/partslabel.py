"""Etiketten für PartsBox-Teile und -Lagerorte (optional, kommt aus der Browser-Erweiterung in ``extensions/partsbox``).

Stateless: alles steht in der Adresse (Name, Beschreibung, Bauform, Lagerort, ID). Der QR-Code zeigt auf die
ID-Anything-Adresse von PartsBox (``https://partsbox.com/I<26 Zeichen>``). Zwei Größen für den Niimbot B1:
groß 40 × 30 mm (320 × 240 px) und klein 30 × 20 mm (240 × 160 px), jeweils bei 203 dpi."""
from __future__ import annotations

import io
import json
import re
from html import escape as e
from typing import Any
from urllib.parse import urlencode

from PIL import Image, ImageDraw

from . import qr as _qr
from .i18n import N_, t
from .tag import ASSETS, JS, b1_button

SIZES: dict[str, tuple[float, float]] = {"l": (40.0, 30.0), "s": (30.0, 20.0), "m": (57.0, 32.0),
                                         "q": (24.0, 24.0),  # quadratisch für QR-Etiketten, z. B. Dymo 25 × 25 mm
                                         "b": (18.0, 20.0)}  # Brother PT-P700 auf 24-mm-Band: bedruckbar 18,1 mm Breite; Länge ca. 20 mm (Seite 24 mm, abzüglich Bandvorschub)
QR_SIZES = ("q", "b")  # bei diesen Größen ist „QR-Code mit Text“ voreingestellt
PAGE_MM = {"b": (24.0, 24.0)}  # Seite im Druckdialog = Bandbreite × Länge; das Etikett (18 mm) sitzt mittig auf dem Band
PM_DEFAULT = {"q": 0.3, "b": 0.3}  # Druckrand (mm) für den Druckdialog, sonst 2
SIZE_LABELS = {"b": N_("24-mm-Band (Brother)")}
B1_MAX_MM = 48.0  # der B1 druckt höchstens 48 mm breit, größere Etiketten gehen über den Druckdialog (z. B. Vevor per USB)
ID_RE = re.compile(r"[0-9a-z]{26}")


def clean_id(raw: str | None) -> str:
    """26-stellige PartsBox-ID (auch aus einer ID-Anything-Adresse), sonst leer."""
    s = (raw or "").strip().lower()
    if s.startswith("http"):
        s = s.rsplit("/", 1)[-1]
        s = s[1:] if s.startswith("i") and len(s) == 27 else s
    return s if ID_RE.fullmatch(s) else ""


def url_for(pid: str) -> str:
    return f"https://partsbox.com/I{pid}"


def clean_size(raw: str | None) -> str:
    return raw if raw in SIZES or raw == "c" else "l"  # "c" = eigene Größe (w × h in mm)


def clean_kind(raw: str | None, size: str) -> str:
    """"" = ganzes Teile-Etikett, "t" = nur QR-Code mit kurzem Text, "o" = nur QR-Code."""
    if raw in ("", "t", "o"):
        return raw or ""
    return "t" if size in QR_SIZES else ""


def clean_mm(raw: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(str(raw).replace(",", "."))
    except (TypeError, ValueError):
        return default
    return round(min(hi, max(lo, v)), 1)


def dims(size: str, w: Any = None, h: Any = None) -> tuple[float, float]:
    """Etikettengröße in mm; bei „c“ (eigene Größe) aus ``w`` und ``h``."""
    size = clean_size(size)
    if size == "c":
        return clean_mm(w, 15, 120, 50.0), clean_mm(h, 10, 100, 30.0)
    return SIZES[size]


def clean_text(raw: str | None, n: int = 120) -> str:
    return " ".join((raw or "").split())[:n]


def size_px(size: str, dpi: int = 203, wh: tuple[float, float] | None = None) -> tuple[int, int]:
    w, h = wh or dims(size)
    return round(w / 25.4 * dpi), round(h / 25.4 * dpi)


def _wrap(d: ImageDraw.ImageDraw, text: str, font: Any, width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for w in text.split():
        trial = f"{cur} {w}".strip()
        if d.textlength(trial, font=font) <= width:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        cur = w
        while d.textlength(cur, font=font) > width and len(cur) > 1:  # Wort länger als die Zeile: trennen
            k = len(cur)
            while k > 1 and d.textlength(cur[:k] + "-", font=font) > width:
                k -= 1
            lines.append(cur[:k] + "-")
            cur = cur[k:]
    if cur:
        lines.append(cur)
    return lines


def _fit(d: ImageDraw.ImageDraw, text: str, kind: str, sizes: tuple[int, ...], room: int, max_lines: int, max_h: int) -> tuple[Any, list[str]]:
    """Größte Schrift, bei der der Text in ``max_lines`` Zeilen und ``max_h`` Höhe passt (sonst kleinste, hinten gekürzt)."""
    from .export import _font

    f = _font(kind, sizes[-1])
    for s in sizes:
        f = _font(kind, s)
        lines = _wrap(d, text, f, room)
        if len(lines) <= max_lines and len(lines) * (sum(f.getmetrics()) + 1) <= max_h:
            return f, lines
    lines = _wrap(d, text, f, room)[:max_lines]
    if lines and len(_wrap(d, text, f, room)) > max_lines:
        while len(lines[-1]) > 1 and d.textlength(lines[-1] + " …", font=f) > room:
            lines[-1] = lines[-1][:-1]
        lines[-1] = lines[-1].rstrip(" .,-") + " …"
    return f, lines


def label_png(pid: str, name: str, desc: str, foot: str, loc: str, size: str = "l", dpi: int = 203, em: str = "n",
              wh: tuple[float, float] | None = None, frame: bool = True, kind: str = "", text: str = "") -> bytes:
    """Etikett. ``em`` = "d": Beschreibung groß (z. B. „M3 × 8 Senkkopf“), sonst der Name."""
    from .export import _font

    size = clean_size(size)
    dpi = 203 if dpi <= 203 else min(dpi, 600)
    W, H = size_px(size, dpi, wh)
    if kind in ("t", "o"):
        return qr_png(pid, text or name, kind, W, H, dpi, frame)
    k = H / 240  # Schriftmaß relativ zur Höhe des großen Etiketts (320 × 240 px bei 203 dpi)
    s = lambda v: max(1, round(v * k))  # noqa: E731
    ink, white = (0, 0, 0), (255, 255, 255)
    out = Image.new("RGB", (W, H), white)
    d = ImageDraw.Draw(out)
    pad = s(9 if H >= 230 else 7)
    url = url_for(pid) if pid else ""
    name, desc, foot, loc = clean_text(name), clean_text(desc, 160), clean_text(foot, 40), clean_text(loc, 40)
    big_desc = em == "d" and bool(desc)

    # unten: Bauform links, Lagerort rechts, darüber eine Linie
    f_bot = _font("sans-b", s(24 if H >= 230 else 21))
    bot_h = sum(f_bot.getmetrics())
    by = H - pad - bot_h
    d.line((pad, by - s(5), W - pad, by - s(5)), fill=ink, width=max(1, s(3)))
    lw = int(d.textlength(loc, font=f_bot)) if loc else 0
    fw_room = W - 2 * pad - lw - (s(10) if loc else 0)
    f_txt, fl = _fit(d, foot, "sans-b", tuple(range(f_bot.size, 13, -2)), max(10, fw_room), 1, bot_h + s(4))
    if fl:
        d.text((pad, by), fl[0], font=f_txt, fill=ink)
    if loc:
        d.text((W - pad - lw, by), loc, font=f_bot, fill=ink)
    bottom = by - s(10)

    # oben: Name (oder bei „Beschreibung groß“ klein), Linie darunter
    y = pad - s(4)
    name_sizes = tuple(s(v) for v in ((30, 26, 23, 20, 18, 16) if big_desc else (46, 40, 35, 31, 27, 24, 21, 19, 17)))
    name_h = s(36 if big_desc else 100 if H >= 230 else 84)
    f_name, nl = _fit(d, name or "–", "sans-b", name_sizes[:7] if not big_desc else name_sizes, W - 2 * pad, 1, name_h)
    if not big_desc and (len(nl) != 1 or nl[0].endswith("…") or nl[0].endswith("-")):  # lieber zwei Zeilen als winzig oder abgeschnitten
        f_name, nl = _fit(d, name or "–", "sans-b", name_sizes, W - 2 * pad, 2, name_h)
    for ln in nl:
        d.text((pad, y), ln, font=f_name, fill=ink)
        y += sum(f_name.getmetrics()) + 1
    top = y + s(4)
    d.line((pad, top, W - pad, top), fill=ink, width=max(1, s(3)))
    top += s(8)

    # Mitte: QR rechts, Beschreibung links
    room_r = W - pad
    if url:
        n = len(_qr.matrix(url, "L"))
        mod = max(2, min((bottom - top) // (n + 2), int(W * 0.34) // n))
        q = _qr.image(url, module=mod, border=0, fg=ink, bg=white, level="L")
        qy = top + max(0, (bottom - top - q.height) // 2)
        out.paste(q, (W - pad - q.width, qy))
        room_r = W - pad - q.width - s(12)
    room = max(20, room_r - pad)
    if desc:
        sizes = tuple(s(v) for v in ((50, 44, 38, 33, 29, 26, 23, 20, 18) if big_desc else (26, 23, 21, 19, 17, 15)))
        f_d, dl = _fit(d, desc, "sans-b" if big_desc else "sans", sizes, room, 3 if H < 200 else 4, bottom - top)
        lh = sum(f_d.getmetrics()) + 1
        y = top + max(0, (bottom - top - len(dl) * lh) // 2)
        for ln in dl:
            d.text((pad, y), ln, font=f_d, fill=ink if big_desc else (50, 50, 50))
            y += lh
    if frame:
        d.rectangle((0, 0, W - 1, H - 1), outline=ink, width=max(1, s(2)))  # dünner Rahmen: zeigt die Schnittkante
    buf = io.BytesIO()
    out.save(buf, "PNG", dpi=(dpi, dpi))
    return buf.getvalue()


QUIET = 2  # Module weißer Rand um den QR-Code (die Spezifikation verlangt 4, Handy-Scanner kommen mit 2 gut zurecht; der Druckrand kommt dazu)


def qr_geometry(W: int, H: int, kind: str, dpi: int, url: str) -> tuple[int, int, int]:
    """(Modulgröße in Pixeln, Textzeilenhöhe in Pixeln, Anzahl Module) für ein reines QR-Etikett."""
    n = len(_qr.matrix(url, "L")) if url else 21
    pad = max(1, round(0.5 / 25.4 * dpi))
    th = round(H * 0.2) if kind == "t" else 0
    mod = max(1, min((W - 2 * pad) // (n + 2 * QUIET), (H - th - 2 * pad) // (n + 2 * QUIET)))
    return mod, th, n


def module_mm(wh: tuple[float, float], kind: str, dpi: int = 600) -> float:
    """Kantenlänge eines QR-Moduls in mm, so wie es gedruckt wird (zum Beurteilen, ob der Code noch lesbar ist)."""
    W, H = size_px("c", dpi, wh)
    mod, _, _ = qr_geometry(W, H, kind, dpi, url_for("0" * 26))
    return mod / dpi * 25.4


def qr_png(pid: str, text: str, kind: str, W: int, H: int, dpi: int, frame: bool = True) -> bytes:
    """Nur der QR-Code (``kind`` "o") oder QR-Code mit einer kurzen Textzeile darunter ("t"), die Module auf ganzen Pixeln."""
    from .export import _font

    ink, white = (0, 0, 0), (255, 255, 255)
    out = Image.new("RGB", (W, H), white)
    d = ImageDraw.Draw(out)
    url = url_for(pid) if pid else ""
    mod, th, n = qr_geometry(W, H, kind, dpi, url)
    pad = max(1, round(0.5 / 25.4 * dpi))
    top = pad
    if url:
        q = _qr.image(url, module=mod, border=0, fg=ink, bg=white, level="L")
        out.paste(q, ((W - q.width) // 2, top + max(0, (H - th - 2 * pad - q.height) // 2)))
    text = clean_text(text, 40)
    tpad = max(pad, round(1.2 / 25.4 * dpi))  # Text nie ganz bis an den Rand
    if kind == "t" and text:
        floor = max(6, round(1.5 / 25.4 * dpi))  # kleiner als etwa 1,5 mm Schrifthöhe wird unleserlich
        sizes = tuple(range(th, floor - 1, -1)) or (floor,)
        f = _font("sans-b", sizes[-1])
        for sz in sizes:
            f = _font("sans-b", sz)
            if d.textlength(text, font=f) <= W - 2 * tpad:
                break
        else:
            while len(text) > 1 and d.textlength(text + "…", font=f) > W - 2 * tpad:
                text = text[:-1]
            text = text.rstrip() + "…"
        tw = int(d.textlength(text, font=f))
        d.text(((W - tw) // 2, H - pad - th + max(0, (th - sum(f.getmetrics())) // 2)), text, font=f, fill=ink)
    if frame:
        d.rectangle((0, 0, W - 1, H - 1), outline=ink, width=max(1, round(dpi / 100)))
    buf = io.BytesIO()
    out.save(buf, "PNG", dpi=(dpi, dpi))
    return buf.getvalue()


def adjust(args: dict[str, str]) -> tuple[float, float, float]:
    """Rand rundum und Versatz (mm) für den Druck über den Druckdialog: Rand 0–8 (Standard 2), Versatz -6…6."""
    return (clean_mm(args.get("pm"), 0, 8, PM_DEFAULT.get(clean_size(args.get("s")), 2.0)), clean_mm(args.get("px"), -6, 6, 0.0), clean_mm(args.get("py"), -6, 6, 0.0))


def query(pid: str, name: str, desc: str, foot: str, loc: str, size: str, em: str, wh: tuple[float, float] | None = None, **extra: Any) -> str:
    q = {"id": pid, "n": name, "d": desc, "f": foot, "l": loc, "s": size, "em": em, **extra}
    if size == "c" and wh:
        q.update(w=f"{wh[0]:g}", h=f"{wh[1]:g}")
    return urlencode({a: b for a, b in q.items() if b not in ("", None)})


def resolve_size(args: Any) -> dict[str, str]:
    """Aktuelle Größe `cs` (verstecktes Feld) und gedrückter Größenknopf `s`: bei einem Wechsel
    gelten Etikettenart und Druckrand der neuen Größe (Standardwerte), nicht die der alten."""
    a = dict(args.items()) if hasattr(args, "items") else dict(args)
    cs, s = a.pop("cs", None), a.get("s")
    if not s:
        a["s"] = cs or ""
    elif cs and s != cs:
        for k in ("k", "pm", "px", "py"):
            a.pop(k, None)
    return a


def page(args: dict[str, str]) -> str:
    """Seite „Etikett drucken“: Felder bearbeiten, Größe wählen, Vorschau, Druck auf den B1."""
    from .ui import layout

    args = resolve_size(args)

    pid = clean_id(args.get("id"))
    name, desc = clean_text(args.get("n")), clean_text(args.get("d"), 160)
    foot, loc = clean_text(args.get("f"), 40), clean_text(args.get("l"), 40)
    size = clean_size(args.get("s"))
    em = "d" if args.get("em") == "d" else "n"
    try:
        copies = max(1, min(30, int(args.get("c") or 1)))
    except ValueError:
        copies = 1
    wh = dims(size, args.get("w"), args.get("h"))
    pm, px, py = adjust(args)
    kind = clean_kind(args.get("k"), size)
    tx = clean_text(args.get("tx"), 40)
    qx = {"k": kind, "tx": tx}
    img = "export/partsbox.png?" + query(pid, name, desc, foot, loc, size, em, wh, **qx, **({"dpi": 600} if kind else {}))
    b1 = "export/partsbox.png?" + query(pid, name, desc, foot, loc, size, em, wh, dpi=203, **qx)
    sz = "".join(
        f'<button type="submit" name="s" value="{k}" class="btn{" primary" if k == size else ""}"'
        f'{" title=" + chr(34) + e(f"{w:g} × {h:g} mm") + chr(34) if k in SIZE_LABELS else ""}>'
        f'{e(t(SIZE_LABELS[k])) if k in SIZE_LABELS else f"{w:g} × {h:g} mm"}</button>'
        for k, (w, h) in SIZES.items())
    custom = (f'<span class="pbcust">{e(t("Eigene Größe"))} <input type="number" name="w" id="pbw" value="{wh[0]:g}" min="15" max="120" step="0.5" style="width:74px"> × '
              f'<input type="number" name="h" id="pbh" value="{wh[1]:g}" min="10" max="100" step="0.5" style="width:74px"> mm '
              f'<button type="submit" name="s" value="c" class="btn{" primary" if size == "c" else ""}">{e(t("Übernehmen"))}</button></span>')
    fld = lambda lab, nm, val, ph="": (  # noqa: E731
        f'<label class="fld"><span>{e(lab)}</span><input name="{nm}" value="{e(val)}" placeholder="{e(ph)}" maxlength="160" autocomplete="off"></label>')
    b1_ok = wh[0] <= B1_MAX_MM
    b1_btn = b1_button([b1] * copies, t("Auf Niimbot B1 drucken"), "btn primary") if b1_ok else ""
    note = "" if pid else f'<p class="muted">{e(t("Ohne PartsBox-ID kommt kein QR-Code aufs Etikett."))}</p>'
    body = (
        f'<h1>{e(t("PartsBox-Etikett"))}</h1>'
        f'<form method="get" class="pbl"><input type="hidden" name="id" value="{e(pid)}"><input type="hidden" name="cs" value="{e(size)}">'
        f'<div class="pblf">{fld(t("Name"), "n", name)}{fld(t("Beschreibung"), "d", desc)}{fld(t("Bauform"), "f", foot)}{fld(t("Lagerort"), "l", loc)}</div>'
        f'<div class="pbrow"><label><input type="checkbox" name="em" value="d"{" checked" if em == "d" else ""}> {e(t("Beschreibung groß (z. B. Schrauben)"))}</label>'
        f'<label>{e(t("Anzahl"))} <input type="number" name="c" value="{copies}" min="1" max="30" style="width:70px"></label></div>'
        f'<div class="pbrow">{sz}{custom}<button type="submit" class="btn">↻ {e(t("Vorschau aktualisieren"))}</button></div></form>'
        f'{note}<div class="pbp"><img src="{e(img)}" alt="" style="image-rendering:pixelated"></div>'
        f'<div class="pbrow">{b1_btn}'
        f'<a class="btn{"" if b1_ok else " primary"}" id="pbprint" href="{e("partsbox-print?" + query(pid, name, desc, foot, loc, size, em, wh, c=copies, **qx))}" target="_blank" rel="noopener">🖨 {e(t("Drucken (Druckdialog)"))}</a>'
        f'<a class="btn" href="{e(img + "&dl=1")}">⬇ PNG</a></div>'
        f'<p class="muted" style="font-size:13px">{e(t("Etikettenrolle im B1 muss zur gewählten Größe passen."))} '
        f'{e(t("Der Druckdialog öffnet sich im Format {w} × {h} mm ohne Rand; im Druckertreiber dieselbe Papiergröße einstellen.", w=f"{wh[0]:g}", h=f"{wh[1]:g}"))}</p>'
        '<style>.pblf{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin:10px 0}'
        '.fld{display:flex;flex-direction:column;gap:3px;font-size:13px;color:var(--muted)}.fld input{font-size:15px}'
        '.pbrow{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:10px 0}'
        '.pbp{margin:14px 0;padding:14px;background:#fff;border:1px solid var(--border,#ccc);border-radius:10px;display:inline-block}'
        '.pbp img{display:block;height:auto;max-width:100%;width:' + str(size_px(size, 203, wh)[0] * 1.6) + 'px}</style>')
    kinds = "".join(f'<label><input type="radio" name="k" value="{v}"{" checked" if kind == v else ""}> {e(lab)}</label>'
                    for v, lab in (("", t("Teile-Etikett")), ("t", t("Nur QR-Code mit kurzem Text")), ("o", t("Nur QR-Code"))))
    kindrow = (f'<div class="pbrow">{kinds}<label>{e(t("Text unter dem QR-Code"))} <input name="tx" value="{e(tx)}" placeholder="{e(name)}" maxlength="40" style="width:200px"></label></div>')
    modnote = ""
    if kind:
        mm = module_mm(wh, kind)
        modnote = (f'<p class="muted" style="font-size:13px">{e(t("Ein QR-Modul (Punkt) ist gedruckt {mm} mm groß. Ab etwa 0,3 mm wird es bei Thermodruckern knapp, ab 0,5 mm lesen es die meisten Handys problemlos.", mm=f"{mm:.2f}"))}</p>')
    adj = (f'<div class="pbrow pbadj"><span class="muted">{e(t("Beim Druck über den Druckdialog:"))}</span>'
           f'<label>{e(t("Rand"))} <input type="number" id="pbm" value="{pm:g}" min="0" max="8" step="0.5" style="width:70px"> mm</label>'
           f'<label>{e(t("Versatz rechts"))} <input type="number" id="pbx" value="{px:g}" min="-6" max="6" step="0.5" style="width:70px"> mm</label>'
           f'<label>{e(t("Versatz unten"))} <input type="number" id="pby" value="{py:g}" min="-6" max="6" step="0.5" style="width:70px"> mm</label></div>')
    body = body.replace('<div class="pbrow"><button type="submit" name="s"', kindrow + '<div class="pbrow"><button type="submit" name="s"', 1)  # in das Formular
    body = body.replace('<div class="pbp">', adj + '<div class="pbp">', 1).replace(
        '<p class="muted" style="font-size:13px">', modnote + '<p class="muted" style="font-size:13px">', 1)
    mem = ("<script>(function(){const w=document.getElementById('pbw'),h=document.getElementById('pbh');if(!w)return;"
           "try{if(!/[?&]w=/.test(location.search)){const a=localStorage.getItem('pl_pbw'),b=localStorage.getItem('pl_pbh');if(a)w.value=a;if(b)h.value=b;}"
           "w.form.addEventListener('submit',()=>{localStorage.setItem('pl_pbw',w.value);localStorage.setItem('pl_pbh',h.value);});}catch(x){}})();</script>")
    mem2 = ("(function(){const a=document.getElementById('pbprint'),m=document.getElementById('pbm'),x=document.getElementById('pbx'),y=document.getElementById('pby');if(!a||!m)return;"
            "const K='pl_pbadj_'+" + json.dumps(size) + "+(" + json.dumps(size) + "==='c'?'_'+" + json.dumps(f"{wh[0]:g}x{wh[1]:g}") + ":'');"
            "try{const v=JSON.parse(localStorage.getItem(K)||'null');if(v){m.value=v[0];x.value=v[1];y.value=v[2];}}catch(e){}"
            "a.addEventListener('click',ev=>{try{localStorage.setItem(K,JSON.stringify([m.value,x.value,y.value]));}catch(e){}"
            "const u=new URL(a.getAttribute('href'),location.href);u.searchParams.set('pm',m.value);u.searchParams.set('px',x.value);u.searchParams.set('py',y.value);"
            "ev.preventDefault();const o=document.getElementById('pbfr');if(o)o.remove();"  # Druckseite in unsichtbarem Rahmen: kein neues Fenster, sie öffnet den Druckdialog selbst
            "const f=document.createElement('iframe');f.id='pbfr';f.setAttribute('aria-hidden','true');f.style.cssText='position:fixed;left:-9999px;top:0;width:300px;height:200px;border:0';f.src=u.pathname.split('/').pop()+u.search;document.body.appendChild(f);});})();")
    return layout(t("PartsBox-Etikett"), "storage", body + ASSETS, JS + mem.replace("<script>", "").replace("</script>", "") + mem2)


def print_page(args: dict[str, str]) -> str:
    """Nur die Etiketten in Originalgröße (mm), öffnet gleich den Druckdialog des Browsers (für Drucker, die Windows/macOS kennt)."""
    pid = clean_id(args.get("id"))
    size = clean_size(args.get("s"))
    em = "d" if args.get("em") == "d" else "n"
    try:
        copies = max(1, min(30, int(args.get("c") or 1)))
    except ValueError:
        copies = 1
    w, h = wh = dims(size, args.get("w"), args.get("h"))
    m, dx, dy = adjust(args)
    kind = clean_kind(args.get("k"), size)
    src = "export/partsbox.png?" + query(pid, clean_text(args.get("n")), clean_text(args.get("d"), 160), clean_text(args.get("f"), 40),
                                         clean_text(args.get("l"), 40), size, em, wh, dpi=600 if kind else 300, nf=1, k=kind,
                                         tx=clean_text(args.get("tx"), 40))
    pw, ph = PAGE_MM.get(size, (w, h))  # Seite im Druckdialog (bei Bandgeräten breiter als das Etikett)
    k = max(0.2, min((w - 2 * m) / w, (h - 2 * m) / h))  # gleichmäßig verkleinern, damit rundum weißer Rand bleibt
    iw, ih = w * k, h * k
    il, it = (pw - iw) / 2 + dx, (ph - ih) / 2 + dy
    imgs = "".join(f'<div class="p"><img src="{e(src)}" alt=""></div>' for _ in range(copies))
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{e(t("PartsBox-Etikett"))}</title><style>'
            f'@page{{size:{pw:g}mm {ph:g}mm;margin:0}}html,body{{margin:0;padding:0;background:#fff}}'
            f'.p{{width:{pw:g}mm;height:{ph:g}mm;overflow:hidden;position:relative;page-break-after:always;break-after:page}}'
            f'.p:last-of-type{{page-break-after:auto;break-after:auto}}img{{position:relative;display:block;left:{il:.2f}mm;top:{it:.2f}mm;width:{iw:.2f}mm;height:{ih:.2f}mm}}'
            f'</style></head><body>{imgs}<script>window.addEventListener("load",()=>setTimeout(()=>window.print(),300));</script></body></html>')
