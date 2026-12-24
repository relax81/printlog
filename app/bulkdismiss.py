"""Seite „Zu erledigen“: mehrere Fragen auf einmal wegklicken (✕ für alle markierten Karten).

Modell-Fragen (id ``mh``) sind ausgenommen: deren ✕ legt ein eigenes Modell an und merkt sich die Ablehnung,
es würde also etwas Falsches gelernt. Nachdruck-✕ und Ursache-✕ lernen nichts.
"""
from __future__ import annotations

from .i18n import t
from .ui import e

CSS = """
.bdbar{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:0 0 10px}
.bdbar .bdon{display:none}.bdsel .bdbar .bdon{display:inline-flex}.bdsel .bdbar .bdoff{display:none}
.bdbar .btn[disabled]{opacity:.45;cursor:default}
.bdsel .mhint.bdok{cursor:pointer;position:relative;padding-left:40px}
.bdsel .mhint.bdok.bdon1{outline:2px solid var(--accent)}
.bdck{display:none;position:absolute;left:12px;top:14px;width:20px;height:20px;accent-color:var(--accent)}
.bdsel .bdok>.bdck{display:block}
"""

JS = """
(()=>{const root=document.getElementById('bdroot');if(!root)return;
 const cards=()=>[...root.querySelectorAll('.mhint')].filter(c=>c.querySelector('form.mhx')&&c.id!=='mh');
 const bar=document.getElementById('bdbar'),go=bar.querySelector('.bdgo'),st=bar.querySelector('.bdst');
 cards().forEach(c=>{c.classList.add('bdok');const k=document.createElement('input');k.type='checkbox';k.className='bdck';
  k.setAttribute('aria-label',_t("Auswählen"));c.prepend(k);
  k.addEventListener('change',upd);
  c.addEventListener('click',ev=>{if(!root.classList.contains('bdsel')||ev.target===k)return;
   if(ev.target.closest('a,button,select,textarea,input,label,summary'))return;ev.preventDefault();k.checked=!k.checked;upd()});});
 function sel(){return cards().filter(c=>c.querySelector('.bdck').checked)}
 function upd(){const s=sel();cards().forEach(c=>c.classList.toggle('bdon1',c.querySelector('.bdck').checked));
  go.disabled=!s.length;go.textContent='✕ '+_t("Markierte wegklicken")+' ('+s.length+')'}
 bar.querySelector('.bdstart').onclick=()=>{root.classList.add('bdsel');upd()};
 bar.querySelector('.bdstop').onclick=()=>{root.classList.remove('bdsel');cards().forEach(c=>c.querySelector('.bdck').checked=false);upd()};
 bar.querySelector('.bdall').onclick=()=>{const cs=cards(),all=cs.every(c=>c.querySelector('.bdck').checked);
  cs.forEach(c=>c.querySelector('.bdck').checked=!all);upd()};
 go.onclick=async()=>{const s=sel();if(!s.length)return;
  if(!confirm(_t("Diese Fragen wegklicken?")+' ('+s.length+')'))return;
  bar.querySelectorAll('button').forEach(b=>b.disabled=true);let i=0;
  for(const c of s){st.textContent=(++i)+' / '+s.length;const f=c.querySelector('form.mhx');
   try{await fetch(f.getAttribute('action'),{method:'POST',body:new URLSearchParams(new FormData(f)),redirect:'manual'})}catch(_){}}
  location.reload()};
 upd();
})();
"""


def toolbar() -> str:
    return (f'<div class="bdbar" id="bdbar"><button type="button" class="btn sm bdoff bdstart" title="{e(t("Mehrere Fragen markieren und mit einem Klick wegklicken"))}">'
            f'☑ {e(t("Mehrere wegklicken"))}</button>'
            f'<button type="button" class="btn sm bdon bdall">{e(t("Alle / keine"))}</button>'
            f'<button type="button" class="btn sm primary bdon bdgo" disabled>✕ {e(t("Markierte wegklicken"))} (0)</button>'
            f'<button type="button" class="btn sm bdon bdstop">{e(t("Abbrechen"))}</button><span class="muted bdst"></span></div>')
