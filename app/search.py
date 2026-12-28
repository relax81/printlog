"""Gemeinsame Filament-Suche (Etiketten und Bestand): jedes Wort muss vorkommen, Reihenfolge egal, Farben auf Deutsch und Englisch."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# Farbwörter englisch ↔ deutsch: steht eins im Text, wird das andere mitgesucht
_PAIRS = [("silver", "silber"), ("gray", "grau"), ("grey", "grau"), ("red", "rot"), ("blue", "blau"), ("green", "gruen"),
          ("yellow", "gelb"), ("black", "schwarz"), ("white", "weiss"), ("pink", "rosa"), ("purple", "lila"), ("violet", "lila"),
          ("brown", "braun"), ("clear", "transparent"), ("translucent", "durchscheinend"), ("gold", "gold"), ("beige", "beige"),
          ("orange", "orange"), ("turquoise", "tuerkis"), ("cyan", "tuerkis"), ("copper", "kupfer"), ("bronze", "bronze"),
          ("rainbow", "regenbogen"), ("natural", "natur"), ("matte", "matt"), ("glow", "nachleuchtend")]
_SYN: dict[str, set[str]] = {}
for _a, _b in _PAIRS:
    _SYN.setdefault(_a, set()).add(_b)
    _SYN.setdefault(_b, set()).add(_a)


def norm(s: Any) -> str:
    """Klein, ohne Akzente, ä→ae ö→oe ü→ue ß→ss."""
    s = str(s or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))


def haystack(*parts: Any) -> str:
    """Suchtext: alle Angaben, dazu die Übersetzung der Farbwörter."""
    text = norm(" ".join(str(p) for p in parts if p))
    words = set(re.findall(r"[a-z0-9+]+", text))
    extra = {y for w in words for y in _SYN.get(w, ())}
    return text + " " + " ".join(sorted(extra - words))


JS = r"""
function plMatch(hay,query){const toks=String(query||'').toLowerCase().replace(/ä/g,'ae').replace(/ö/g,'oe').replace(/ü/g,'ue').replace(/ß/g,'ss')
 .normalize('NFD').replace(/[\u0300-\u036f]/g,'').split(/\s+/).filter(Boolean);return toks.every(x=>hay.includes(x));}
"""
