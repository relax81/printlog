"""Etiketten 40 × 30 mm für Lagerorte und Zubehör (zum Aufkleben, auch direkt auf den Niimbot B1).

Aufbau: schwarze Kopfzeile mit Art (LAGERORT / ZUBEHÖR) und Kennung, darunter links der Name so groß wie
möglich (und die Notiz klein), rechts der QR-Code. ``dpi`` 300 für PNG/PDF, 203 für den B1 (320 × 240 Pixel)."""
from __future__ import annotations

import io
import json
from typing import Any

from PIL import Image, ImageDraw

from . import qr as _qr
from html import escape as e

from .i18n import t

W_MM, H_MM = 40.0, 30.0
B1_W, B1_H = 320, 240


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


def tag_png(kind: str, name: str, code: str, note: str | None, url: str, dpi: int = 300) -> bytes:
    """``kind``: "loc" oder "acc"; ``code`` mit Präfix (L-XXXX / A-XXXX)."""
    from .export import _font

    dpi = 203 if dpi <= 203 else min(dpi, 600)
    W, H = round(W_MM / 25.4 * dpi), round(H_MM / 25.4 * dpi)
    k = H / 240
    ink, white = (0, 0, 0), (255, 255, 255)
    out = Image.new("RGB", (W, H), white)
    d = ImageDraw.Draw(out)
    # Kopfzeile
    bar = round(40 * k)
    d.rectangle((0, 0, W, bar), fill=ink)
    f_kind = _font("sans-b", round(25 * k))
    f_code = _font("mono-b", round(25 * k))
    label = (t("LAGERORT") if kind == "loc" else t("ZUBEHÖR"))
    ty = (bar - sum(f_kind.getmetrics())) // 2
    pad = round(14 * k)
    d.text((pad, ty), label, font=f_kind, fill=white)
    cw = int(d.textlength(code, font=f_code))
    d.text((W - pad - cw, (bar - sum(f_code.getmetrics())) // 2), code, font=f_code, fill=white)
    # QR-Code rechts unter der Kopfzeile
    n = len(_qr.matrix(url, "L"))
    mod = max(2, int((H - bar - 2 * pad) // (n + 2)))
    q = _qr.image(url, module=mod, border=0, fg=ink, bg=white, level="L")
    qx, qy = W - q.width - pad, bar + (H - bar - q.height) // 2
    out.paste(q, (qx, qy))
    # Name links, so groß wie möglich (höchstens 4 Zeilen), darunter die Notiz klein
    room_w = qx - 2 * pad
    note = (note or "").strip()
    f_note = _font("sans", round(22 * k))
    note_lines = _wrap(d, note, f_note, room_w) if note else []
    if len(note_lines) > 2:
        note_lines = note_lines[:2]
        note_lines[1] = note_lines[1].rstrip(" .,-") + " …"
        while d.textlength(note_lines[1], font=f_note) > room_w and len(note_lines[1]) > 3:
            note_lines[1] = note_lines[1][:-3].rstrip() + " …"
    nh = len(note_lines) * (sum(f_note.getmetrics()) + 1) + (round(6 * k) if note_lines else 0)
    room_h = H - bar - 2 * pad + round(4 * k) - nh
    name = (name or "").strip() or "–"
    lines: list[str] = []
    f_name = _font("sans-b", round(22 * k))
    sizes = (60, 54, 48, 42, 37, 33, 30, 27, 24, 22)
    for nohyph in (True, False):  # erst nur ohne Silbentrennung versuchen, dann notfalls mit
        for size in sizes:
            f_name = _font("sans-b", round(size * k))
            lines = _wrap(d, name, f_name, room_w)
            if (len(lines) * (sum(f_name.getmetrics()) + 1) <= room_h and len(lines) <= 4
                    and not (nohyph and any(x.endswith("-") and x not in name for x in lines))):
                break
        else:
            continue
        break
    else:
        lh = sum(f_name.getmetrics()) + 1
        lines = lines[: max(1, room_h // lh)]
        lines[-1] = lines[-1].rstrip(" .,-") + " …"
    lh = sum(f_name.getmetrics()) + 1
    block = len(lines) * lh + nh
    y = bar + max(pad - round(4 * k), (H - bar - block) // 2)
    for ln in lines:
        d.text((pad, y), ln, font=f_name, fill=ink)
        y += lh
    y += round(6 * k) if note_lines else 0
    for ln in note_lines:
        d.text((pad, y), ln, font=f_note, fill=(70, 70, 70))
        y += sum(f_note.getmetrics()) + 1
    d.rectangle((0, 0, W - 1, H - 1), outline=ink, width=max(1, round(2 * k)))  # dünner Rahmen: zeigt die Schnittkante
    buf = io.BytesIO()
    out.save(buf, "PNG", dpi=(dpi, dpi))
    return buf.getvalue()


# ---- Niimbot B1 (Web Bluetooth) ---------------------------------------------------------

def msgs() -> str:
    return json.dumps({
        "na": t("Bluetooth-Druck geht nur in Chrome oder Edge, über HTTPS und nicht eingebettet (z. B. in Home Assistant)."),
        "conn": t("Drucker wählen und verbinden …"), "prep": t("Bereite {n} Etiketten vor …"),
        "print": t("Druckt {i} von {n} …"), "done": t("{n} Etiketten gedruckt."), "err": t("Fehler:")}, ensure_ascii=False)


def b1_button(urls: list[str], label: str | None = None, cls: str = "btn") -> str:
    """Knopf „Auf Niimbot B1 drucken“; ``urls`` sind die PNG-Adressen (203 dpi) der Etiketten."""
    lab = label or t("Auf Niimbot B1 drucken")
    return (f'<span class="b1wrap"><button type="button" class="{e(cls)} b1btn" data-urls="{e(json.dumps(urls))}" '
            f'data-msg="{e(msgs())}">🖨 {e(lab)}</button><span class="muted b1st" style="font-size:13px"></span></span>')


ASSETS = '<script src="static/niimbluelib.min.js"></script>'  # MIT, app/static/niimbluelib.LICENSE.txt

JS = r"""
(function(){
if(window.__plB1)return;window.__plB1=1;
const bs=[...document.querySelectorAll('.b1btn')];if(!bs.length)return;
const n=window.niimbluelib;let cl=null;setInterval(()=>{if(cl&&!cl.isConnected())cl=null;},1000);
async function conn(){
 if(cl&&cl.isConnected())return cl;
 const c=new (window.__swClient||n.NiimbotBluetoothClient)();let dev=null;
 try{if(navigator.bluetooth&&navigator.bluetooth.getDevices){const ds=await navigator.bluetooth.getDevices(),id=localStorage.getItem('pl_b1dev');dev=ds.find(d=>d.id===id)||null;}}catch(x){}
 if(dev){try{await c.connect({authorizedDevice:dev});}catch(x){dev=null;}}
 if(!dev||!c.isConnected())await c.connect();
 try{const d=c.gattServer&&c.gattServer.device;if(d&&d.id)localStorage.setItem('pl_b1dev',d.id);}catch(x){}
 cl=c;return c;}
bs.forEach(b=>{
 const M=JSON.parse(b.dataset.msg),st=b.parentElement.querySelector('.b1st');
 if(!n||!n.NiimbotBluetoothClient.isAvailable()||!window.isSecureContext||window.top!==window.self){b.disabled=true;b.title=M.na;if(!b.closest('.accg,table.acc'))st.textContent=M.na;return;}
 b.addEventListener('click',async()=>{
  const urls=JSON.parse(b.dataset.urls||'[]');if(!urls.length)return;
  let dens=3;try{dens=+(localStorage.getItem('pl_b1dens')||3);}catch(x){}
  document.querySelectorAll('.b1btn').forEach(x=>x.disabled=true);let task=null;
  try{
   st.textContent=M.conn;const c=await conn();
   task=c.protocol.newPrintTask(c.getPrintTaskType()||'B1',{totalPages:urls.length,statusPollIntervalMs:100,statusTimeoutMs:8000,pageColor:n.PageColorType.SingleColor,density:dens});
   st.textContent=M.prep.replace('{n}',urls.length);
   const pages=await Promise.all(urls.map(async u=>{
    const bmp=await createImageBitmap(await (await fetch(u)).blob());
    const cv=document.createElement('canvas');cv.width=bmp.width;cv.height=bmp.height;const x=cv.getContext('2d');x.fillStyle='#fff';x.fillRect(0,0,bmp.width,bmp.height);x.drawImage(bmp,0,0);
    return n.ImageEncoder.encodeCanvas(cv,n.PageColorType.SingleColor,'top');}));
   await task.printInit();
   for(let i=0;i<pages.length;i++){st.textContent=M.print.replace('{i}',i+1).replace('{n}',urls.length);await task.printPage(pages[i],1);await task.waitForPageFinished();}
   await task.waitForFinished();st.textContent=M.done.replace('{n}',urls.length);
  }catch(x){st.textContent=M.err+' '+(x&&x.message||x);}
  finally{try{if(task)await task.printEnd();}catch(x){}document.querySelectorAll('.b1btn').forEach(x=>x.disabled=false);}
 });});
})();
"""
