"""Einkaufspreis und Einkaufsvorteil.

Der feste Preis pro Material (Einstellungen → Filamente) bleibt der Kundenpreis. Daneben kennt printlog den echten
Einkaufspreis aus Filametrics (``cost`` ÷ ``starting_weight`` der Rolle, €/kg). Pro Druck ergibt sich:

* ``cost_buy``   was das verbrauchte Filament eingekauft gekostet hat,
* ``buy_gain``   Kundenpreis − Einkauf (der Extra-Gewinn durch guten Einkauf),
* ``buy_detail`` je Material {Hersteller, Gramm, Kunde, Einkauf} für die Statistik „Einkaufsvorteil“.

Welche Rolle gemeint ist, findet printlog so heraus: Rollen, die laut Filametrics im Drucker liegen (Drucker-Name
darf leicht abweichen), mit gleichem Typ und ähnlicher Farbe. Die AMS-Fächer in Filametrics sind nicht die echten,
darum zählt nur Drucker + Typ + Farbe. Gibt es dabei Rollen mit verschiedenen Preisen, fragt die Glocke
„Welche Rolle?“ (``jobs.buy_hint = '1'``). Die Antwort steht in ``jobs.buy_pick`` und wird für Drucker + Typ + Farbe
gemerkt, solange die Rolle noch da ist. Ohne Treffer bleibt der Einkauf leer. Es gibt keine zusätzlichen API-Abrufe:
die Rollen kommen aus dem Abgleich in app/filametrics.py (Tabelle ``fm_buy`` behält auch Rollen, die später
leer oder gelöscht sind).
"""

from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from typing import Any

from .db import Store
from .i18n import t
from .filametrics import roll_link
from .ui import e, fmt_num

COLOR_DIST = 48  # größter Abstand (RGB) für „gleiche Farbe“
PRICE_EPS = 0.5  # €/kg: kleinere Unterschiede zählen als gleicher Preis
MEM_KEY = "fm_buy_mem"


# ---- Rollen merken (aus dem Filametrics-Abgleich) -----------------------------

def eur_per_kg(r: dict[str, Any]) -> float | None:
    """Einkaufspreis €/kg einer Rolle (``cost`` ÷ Startgewicht), sonst None."""
    cost, start = r.get("cost"), r.get("start")
    try:
        if cost is not None and start and float(start) > 0 and float(cost) > 0:
            return round(float(cost) / float(start) * 1000, 2)
    except (TypeError, ValueError):
        pass
    return None


def remember_rolls(store: Store, rolls: list[dict[str, Any]], now: float | None = None) -> int:
    """Alle Rollen in ``fm_buy`` ablegen (auch ohne Preis). Sie bleiben, auch wenn sie später aus Filametrics verschwinden
    (gelöscht), samt Verlauf ihres Lagerorts: so lässt sich später sagen, wo die Rolle zum Druckzeitpunkt lag."""
    now = now or time.time()
    n = 0
    with store._lock, store._conn:
        store._conn.execute("UPDATE fm_buy SET gone = 1")
        old = {r["id"]: r["data"] for r in store._conn.execute("SELECT id, data FROM fm_buy")}
        for r in rolls:
            if not r.get("id"):
                continue
            hist: list[list[Any]] = []
            try:
                hist = json.loads(old.get(str(r["id"])) or "{}").get("locs") or []
            except ValueError:
                pass
            here = [r.get("loc") or "", r.get("printer") or ""]
            if not hist or hist[-1][1:] != here:
                hist.append([now] + here)
            d = {"type": r.get("type") or "", "brand": r.get("brand") or "", "name": r.get("name") or "",
                 "color_name": r.get("color_name") or "", "color": r.get("color") or "", "eur_kg": eur_per_kg(r),
                 "mid": r.get("mid") or "", "cg": bool(r.get("cg")),
                 "printer": here[1], "loc": here[0], "g": r.get("g"), "locs": hist[-20:]}
            store._conn.execute(
                "INSERT INTO fm_buy (id, data, gone, seen) VALUES (?, ?, 0, ?) ON CONFLICT(id) DO UPDATE SET "
                "data = excluded.data, gone = 0, seen = excluded.seen",
                (str(r["id"]), json.dumps(d, ensure_ascii=False), now))
            n += 1
    return n


def at_time(r: dict[str, Any], ts: float | None) -> dict[str, Any]:
    """Die Rolle mit Lagerort/Drucker, wie sie zum Zeitpunkt ``ts`` lag (aus dem gemerkten Verlauf; ohne Verlauf heute)."""
    hist = r.get("locs") or []
    if not ts or not hist:
        return r
    cur = next((h for h in reversed(hist) if h[0] <= ts), hist[0])
    return {**r, "loc": cur[1], "printer": cur[2]}


def _unseen_then(r: dict[str, Any], ts: float) -> bool:
    """Gelöschte Rolle, die printlog erst nach dem Druck zum ersten Mal gesehen hat: kann nicht dabei gewesen sein."""
    locs = r.get("locs") or []
    return bool(r.get("gone") and locs and ts < locs[0][0])


def job_ts(job: dict[str, Any]) -> float | None:
    return job.get("end_ts") or job.get("start_ts")


def all_rolls(store: Store) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in store._conn.execute("SELECT id, data, gone FROM fm_buy"):
        try:
            d = json.loads(r["data"])
        except ValueError:
            continue
        d["id"], d["gone"] = r["id"], bool(r["gone"])
        out[r["id"]] = d
    from . import filametrics  # Rollen ohne Preis kennt nur der Cache: erkennen ja, Einkaufspreis bleibt leer

    for r in filametrics.rolls(store):
        if r.get("id") and r["id"] not in out:
            out[r["id"]] = {"type": r.get("type") or "", "brand": r.get("brand") or "", "name": r.get("name") or "",
                            "color_name": r.get("color_name") or "", "color": r.get("color") or "", "eur_kg": None,
                            "cg": bool(r.get("cg")), "mid": r.get("mid") or "", "printer": r.get("printer") or "", "loc": r.get("loc") or "", "g": r.get("g"),
                            "id": r["id"], "gone": False}
    return out


# ---- Abgleich Material / Drucker ---------------------------------------------

def _rgb(c: Any) -> tuple[int, int, int] | None:
    s = str(c or "").strip().lstrip("#")[:6]
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", s):
        return None
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def color_dist(a: Any, b: Any) -> float | None:
    x, y = _rgb(a), _rgb(b)
    if not x or not y:
        return None
    return sum((p - q) ** 2 for p, q in zip(x, y)) ** 0.5


def color_match(a: Any, b: Any) -> bool:
    """Passt die Farbe der Rolle grob zum Material im Drucker? Nah beieinander oder gleicher Farbton bei ähnlicher
    Helligkeit; ein Grau/Weiß passt nie zu einer bunten Farbe (Silber ist nicht Rosa, Braun nicht Rot)."""
    import colorsys

    x, y = _rgb(a), _rgb(b)
    if not x or not y:
        return False
    d = sum((p - q) ** 2 for p, q in zip(x, y)) ** 0.5
    if d <= COLOR_NEAR:
        return True
    if d > COLOR_FAR:
        return False
    hx, sx, vx = colorsys.rgb_to_hsv(*(c / 255 for c in x))
    hy, sy, vy = colorsys.rgb_to_hsv(*(c / 255 for c in y))
    if sx < 0.2 or sy < 0.2:
        return False
    dh = min(abs(hx - hy), 1 - abs(hx - hy)) * 360
    return dh <= HUE_MAX and abs(vx - vy) <= VAL_MAX


def color_match_loose(a: Any, b: Any) -> bool:
    """Großzügigere Farbprobe für den Fall, dass die strenge nichts findet: Weiß, Silber und Grau gehören zusammen
    (Silk-Silber meldet das AMS oft als helles Grau, die Rolle als Weiß), sonst gleicher Farbton etwas weiter auseinander."""
    import colorsys

    x, y = _rgb(a), _rgb(b)
    if not x or not y:
        return False
    hx, sx, vx = colorsys.rgb_to_hsv(*(c / 255 for c in x))
    hy, sy, vy = colorsys.rgb_to_hsv(*(c / 255 for c in y))
    if sx < 0.25 and sy < 0.25:
        return abs(vx - vy) <= 0.45 and (vx > 0.55 or vy > 0.55 or abs(vx - vy) <= 0.2)
    if sx < 0.2 or sy < 0.2:
        return False
    dh = min(abs(hx - hy), 1 - abs(hx - hy)) * 360
    return dh <= 30 and abs(vx - vy) <= 0.3


def _family(mtype: str) -> str:
    """Materialfamilie: „PLA“, „PLA+“, „PLA Matte“, „PLA-Matte“ → PLA. Faserverstärkte (CF, GF) bleiben eigene Familie."""
    toks = [x for x in re.split(r"[\s+_/-]+", (mtype or "").strip().upper()) if x]
    if not toks:
        return ""
    return toks[0] + ("-" + toks[1] if len(toks) > 1 and toks[1] in ("CF", "GF") else "")


def _pnorm(s: Any) -> str:
    """Druckername zum Vergleichen: ohne Hersteller, Leer- und Sonderzeichen („Bambu Lab H2S“ → „h2s“)."""
    x = re.sub(r"bambu\s*lab|bambulab|bambu|\bprinter\b|\bdrucker\b", " ", str(s or "").lower())
    return re.sub(r"[^a-z0-9]", "", x)


def printer_match(names: list[str], roll_texts: list[str]) -> bool:
    """Gehört der Drucker (Kurzname, Anzeigename …) zu Ort/Drucker der Rolle? Namen dürfen leicht abweichen."""
    a = {_pnorm(x) for x in names if _pnorm(x)}
    b = {_pnorm(x) for x in roll_texts if _pnorm(x)}
    for x in a:
        for y in b:
            if x == y:
                return True
            s, l = (x, y) if len(x) <= len(y) else (y, x)
            if len(s) >= 2 and (l.startswith(s) or (len(s) >= 3 and s in l)):
                return True
    return False


def printer_names_of(store: Store, key: str) -> list[str]:
    from . import printers as pcfg
    from .ui import printer_names

    out = [key]
    for c in pcfg.load(store):
        if c["key"] == key:
            out.append(c.get("name") or "")
    out.append(printer_names(store).get(key, ""))
    return [x for x in out if x]


def _kg_key(r: dict[str, Any]) -> float:
    return -1.0 if r.get("eur_kg") is None else r["eur_kg"]


def _kg_html(r: dict[str, Any]) -> str:
    return "" if r.get("eur_kg") is None else f' <b>{e(fmt_num(r["eur_kg"], 2, "€"))}/kg</b>'


def _distinct(rolls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ein Vertreter je Preis (Unterschiede unter PRICE_EPS zählen als gleich)."""
    out: list[dict[str, Any]] = []
    for r in sorted(rolls, key=lambda x: _kg_key(x)):
        if not out or abs(_kg_key(r) - _kg_key(out[-1])) > PRICE_EPS:
            out.append(r)
    return out


MAP_KEY = "fm_printer_map"  # JSON {printlog-Kurzname: Filametrics-Lagerort | ""}; fehlt der Drucker, gilt der Namensabgleich
COLOR_NEAR = 50  # Farben bis zu diesem RGB-Abstand passen immer zusammen
COLOR_FAR = 150  # darüber passt nie etwas, auch nicht bei gleichem Farbton
HUE_MAX = 20  # Grad: gleicher Farbton (AMS-Profil und echte Rolle sind selten genau gleich, Marke egal)
VAL_MAX = 0.2  # Helligkeitsunterschied bei gleichem Farbton (Braun ist nicht Rot)
MEM_NEAR = 30  # gemerkte Antwort gilt auch für fast gleiche Farbtöne
NEAR_GAP = 25  # weitere Rollen zählen mit, wenn sie kaum weiter weg liegen als die beste


def location_map(store: Store) -> dict[str, str]:
    try:
        d = json.loads(store.settings().get(MAP_KEY) or "{}")
    except ValueError:
        return {}
    return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}


def set_location(store: Store, key: str, loc: str | None) -> None:
    """Lagerort in Filametrics für einen printlog-Drucker festlegen; None = automatisch, "" = keiner (nichts zuordnen)."""
    d = location_map(store)
    if loc is None:
        d.pop(key, None)
    else:
        d[key] = loc
    store.set_setting(MAP_KEY, json.dumps(d, ensure_ascii=False))


def known_locations(store: Store) -> list[dict[str, str]]:
    """Lagerorte aus dem Rollen-Cache (ohne zusätzlichen Abruf): {"name", "printer"}; Orte mit Drucker zuerst."""
    from . import filametrics

    seen: dict[str, str] = {}
    for r in filametrics.rolls(store):
        if r.get("loc"):
            seen[r["loc"]] = seen.get(r["loc"]) or r.get("printer") or ""
    return sorted(({"name": n, "printer": p} for n, p in seen.items()), key=lambda x: (not x["printer"], x["name"].casefold()))


def auto_location(store: Store, key: str) -> str | None:
    """Lagerort, der nach dem Namen zum Drucker passt (Drucker-Modell oder Ortsname), sonst None."""
    names = printer_names_of(store, key)
    hits = [x["name"] for x in known_locations(store) if x["printer"] and printer_match(names, [x["printer"], x["name"]])]
    return hits[0] if len(hits) == 1 else None


def printer_location(store: Store, key: str) -> str | None:
    """Gewählter Lagerort des Druckers: Einstellung, sonst automatisch; "" = ausdrücklich keiner."""
    m = location_map(store)
    return m[key] if key in m else auto_location(store, key)


def in_printer(store: Store, key: str, r: dict[str, Any], ctx: dict[str, Any] | None = None) -> bool:
    """Liegt die Rolle laut Filametrics im Drucker? Mit gewähltem Lagerort exakt, sonst nach dem Namen.
    ``ctx`` hält Ortszuordnung und Druckernamen, damit sie nicht pro Rolle neu aus der DB gelesen werden."""
    ctx = ctx if ctx is not None else {}
    if "map" not in ctx:
        ctx["map"] = location_map(store)
    m = ctx["map"]
    if key in m:
        return bool(m[key]) and r.get("loc") == m[key]
    if not (r.get("printer") or r.get("loc")):
        return False
    if key not in ctx:
        ctx[key] = printer_names_of(store, key)
    return printer_match(ctx[key], [r.get("printer") or "", r.get("loc") or ""])


_GENERIC = {"basic", "matte", "matt", "pla", "petg", "abs", "asa", "tpu", "bambu", "lab", "plus", "pro", "color", "colour", "filament"}


def _words(s: Any) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9äöüß]+", str(s or "").lower()) if len(w) >= 3}


def name_match(m: dict[str, Any], r: dict[str, Any]) -> bool:
    """Rolle ohne Farbwert (z. B. „Marble“, „Rainbow“): passt, wenn ihr Farbname oder Produktname im Materialnamen
    des Druckers vorkommt. Allgemeine Wörter wie „PLA“ oder „Matte“ zählen nicht."""
    mine = _words(m.get("name")) - _GENERIC
    theirs = (_words(r.get("color_name")) | _words(r.get("name"))) - _GENERIC
    return bool(mine & theirs)


FINISH = {"silk", "matte", "matt", "marble", "glow", "sparkle", "galaxy", "rainbow", "wood", "metal", "translucent",
          "transparent", "carbon", "glitter"}


def _finish_bonus(m: dict[str, Any], r: dict[str, Any], tags: dict[str, list[str]]) -> float:
    """Silk, Matte … steht bei manchen Rollen nur als Tag in Filametrics. Nur ein Hinweis zum Sortieren (nie ein
    Ausschluss): passt die Oberfläche, zählt die Rolle als etwas näher, passt sie nicht, als etwas weiter weg."""
    mine = _words(m.get("name")) & FINISH
    if not mine:
        return 0.0
    theirs = (_words(r.get("name")) | _words(r.get("color_name")) | set(tags.get(r.get("mid") or "", []))) & FINISH
    if not theirs:
        return 0.0
    return -20.0 if mine & theirs else 20.0


GUESS_DIST = 30.0  # Abstand, mit dem eine nur aus dem Namen geratene Farbe in die Rangfolge geht (echte Treffer gehen vor)
_WORD_GROUPS = [{"Schwarz", "Dunkelgrau"}, {"Grau", "Dunkelgrau", "Hellgrau"}, {"Weiß", "Hellgrau"}]


def guess_match(a: Any, b: Any) -> bool:
    """Passt eine aus dem Namen geratene Farbe (z. B. „Dark Green“) zur Farbe des Druckers? Gleiches Farbwort, Schwarz und
    Dunkelgrau, Weiß und Hellgrau gelten als gleich."""
    from .filneed import color_word

    x, y = _rgb(a), _rgb(b)
    if not x or not y:
        return False
    wa, wb = color_word("#%02X%02X%02X" % x), color_word("#%02X%02X%02X" % y)
    return wa == wb or any(wa in g and wb in g for g in _WORD_GROUPS)


def loaded_rolls(store: Store, printer: str, m: dict[str, Any], rolls: list[dict[str, Any]],
                 ts: float | None = None) -> list[dict[str, Any]]:
    """Rollen, die laut Filametrics im Drucker liegen, gleiche Materialfamilie, nach Farbnähe: die beste und alle,
    die kaum weiter weg liegen. Rollen im Regal kommen nie in Frage. Mit ``ts`` (Zeitpunkt des Drucks) zählt der damalige
    Lagerort, und Rollen, die inzwischen leer, gelöscht oder umgezogen sind, kommen mit in Frage."""
    fam = _family(m.get("type") or "")
    if not fam or not (_rgb(m.get("color")) or m.get("name")):
        return []
    try:
        from .swatch import mat_tags

        tags = mat_tags(store)
    except Exception:  # noqa: BLE001 – Tags sind nur ein Hinweis
        tags = {}
    scored = []
    ctx: dict[str, Any] = {}
    for r0 in rolls:
        r = at_time(r0, ts) if ts else r0
        if _family(r.get("type") or "") != fam or (not ts and (r.get("gone") or (r.get("g") is not None and r["g"] <= 1))):
            continue
        if ts and _unseen_then(r0, ts):
            continue
        if not in_printer(store, printer, r, ctx):
            continue
        r = r0
        if name_match(m, r):  # Produkt- oder Farbname kommt im Namen des Druckers vor (Marble, Rainbow …)
            scored.append((0.0, r))
            continue
        if not _rgb(m.get("color")) or not _rgb(r.get("color")):
            continue
        if r.get("cg"):  # Farbe nur aus dem Namen geraten: nur das Farbwort vergleichen, das schließt nie eine echte aus
            if guess_match(m.get("color"), r.get("color")):
                scored.append((GUESS_DIST, r))
            continue
        d = color_dist(m.get("color"), r.get("color"))
        if d is not None and color_match(m.get("color"), r.get("color")):
            scored.append((d, r))
    if not scored:  # nichts Passendes: großzügiger, aber nur Rollen, die wirklich im Drucker liegen
        ctx = {}
        for r0 in rolls:
            r = at_time(r0, ts) if ts else r0
            if _family(r.get("type") or "") != fam or (not ts and (r.get("gone") or (r.get("g") is not None and r["g"] <= 1))):
                continue
            if ts and _unseen_then(r0, ts):
                continue
            if _rgb(r.get("color")) and _rgb(m.get("color")) and in_printer(store, printer, r, ctx) \
                    and color_match_loose(m.get("color"), r.get("color")):
                scored.append((color_dist(m.get("color"), r.get("color")) or 0.0, r0))
    if not scored:
        return []
    best = min(d for d, _ in scored)  # wer dazu gehört, entscheidet nur die Farbe; die Oberfläche sortiert
    return [r for d, r in sorted(scored, key=lambda x: x[0] + _finish_bonus(m, x[1], tags)) if d <= best + NEAR_GAP]


def candidates(store: Store, printer: str, m: dict[str, Any], rolls: dict[str, dict[str, Any]] | None = None,
               ts: float | None = None) -> tuple[list[dict[str, Any]], bool]:
    """(Rollen in Frage, im Drucker?) für ein Material des Drucks. Leer = unbekannt."""
    rolls = rolls if rolls is not None else all_rolls(store)
    c = loaded_rolls(store, printer, m, list(rolls.values()), ts)
    return c, bool(c)


def _mem(store: Store) -> dict[str, str]:
    try:
        d = json.loads(store.settings().get(MEM_KEY) or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def mem_key(printer: str, m: dict[str, Any]) -> str:
    s = str(m.get("color") or "").strip().lstrip("#").upper()[:6]
    return f"{printer}|{_family(m.get('type') or '')}|{s}"


def remembered_roll(mem: dict[str, str], printer: str, m: dict[str, Any], cands: list[dict[str, Any]]) -> Any:
    """Gemerkte Antwort für Drucker + Typ + Farbe: Rolle aus ``cands``, ``"none"`` (egal, merken) oder None.
    Gilt auch für fast gleiche Farbtöne, weil das AMS denselben Farbton nie ganz gleich meldet."""
    key = mem_key(printer, m)
    v = mem.get(key)
    if v == "none":
        return "none"
    hit = next((r for r in cands if r["id"] == v), None)
    if hit:
        return hit
    prefix = key.rsplit("|", 1)[0] + "|"
    near = sorted(((_dist(m.get("color"), "#" + k[len(prefix):]), k, x) for k, x in mem.items()
                   if k.startswith(prefix) and k != key), key=lambda t: t[0])
    for d, _, x in near:
        if d > MEM_NEAR:
            break
        if x == "none":
            return "none"
        hit = next((r for r in cands if r["id"] == x), None)
        if hit:
            return hit
    return None


def picks(job: dict[str, Any]) -> dict[int, str]:
    try:
        d = json.loads(job.get("buy_pick") or "{}")
    except ValueError:
        return {}
    return {int(k): str(v) for k, v in d.items() if str(k).isdigit()} if isinstance(d, dict) else {}


SAME_DIST = 12  # Farben so nah beieinander gelten als „gleiche Farbe“ (AMS-Backup nimmt die nächste Rolle derselben Farbe)


def splits(job: dict[str, Any]) -> dict[int, list[dict[str, Any]]]:
    """Material → Rollen mit Gramm, wenn ein Material aus mehreren Rollen kam (``jobs.buy_split``)."""
    try:
        d = json.loads(job.get("buy_split") or "{}")
    except ValueError:
        return {}
    out: dict[int, list[dict[str, Any]]] = {}
    for k, v in (d.items() if isinstance(d, dict) else []):
        if str(k).isdigit() and isinstance(v, list):
            parts = [{"roll": str(x["roll"]), "g": float(x["g"])} for x in v
                     if isinstance(x, dict) and x.get("roll") and float(x.get("g") or 0) > 0]
            if parts:
                out[int(k)] = parts
    return out


def _dist(a: Any, b: Any) -> float:
    d = color_dist(a, b)
    return 999.0 if d is None else d


def job_factor(job: dict[str, Any]) -> float:
    if job.get("status") == "abgebrochen" and job.get("progress") is not None:
        return max(0.0, min(1.0, job["progress"] / 100.0))
    return 1.0


def suggest_split(total: float, cands: list[dict[str, Any]]) -> list[tuple[dict[str, Any], float]] | None:
    """Vorschlag wie beim AMS-Backup: Rollen gleicher Farbe, die kleinste zuerst ganz leer, der Rest von der nächsten.
    Nur wenn die kleinste allein nicht reicht (sonst weiß printlog nicht, welche zuerst dran war) und die Rollen
    zusammen reichen. Ähnliche, aber nicht gleiche Farben: kein Vorschlag, die Glocke fragt."""
    if total <= 0 or len(cands) < 2:
        return None
    base = cands[0]
    same = [r for r in cands if r.get("g") is not None and _dist(base.get("color"), r.get("color")) <= SAME_DIST]
    if len(same) < 2:
        return None
    parts, need = [], total
    for r in sorted(same, key=lambda x: x["g"]):
        take = min(float(r["g"]), need)
        if take > 0.4:
            parts.append((r, round(take, 1)))
        need -= take
        if need <= 0.5:
            break
    if need > 0.5 or len(parts) < 2:
        return None
    return parts


def _book_on(store: Store) -> bool:
    """Beim Abbuchen muss die Rolle auch bei gleichem Preis feststehen."""
    from . import fmbook

    return fmbook.mode(store) != "off"


def ask_since(store: Store) -> float | None:
    try:
        return float(store.settings().get("fm_buy_ask_since") or "")
    except ValueError:
        return None


def ask_when_missing(store: Store, job: dict[str, Any]) -> bool:
    """Soll die Glocke auch fragen, wenn im Drucker keine passende Rolle liegt? Nur für Drucke ab dem Start dieser
    Funktion (sonst fragt printlog für die ganze Historie) und nicht, wenn der Drucker keinem Lagerort zugeordnet sein soll."""
    since = ask_since(store)
    if since is None or (job.get("end_ts") or job.get("start_ts") or 0) < since:
        return False
    return location_map(store).get(job.get("printer") or "") != ""


def resolve(store: Store, job: dict[str, Any], materials: list[dict[str, Any]],
            rolls: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Je Material: {"roll": Rolle|None, "ask": [Rollen], "missing": bool} – die Glocke fragt, wenn ask gefüllt ist
    oder missing (nichts im Drucker gefunden, Auswahl nur über „Andere Rolle…“)."""
    rolls = rolls if rolls is not None else all_rolls(store)
    mem, pk, sp_all = _mem(store), picks(job), splits(job)
    out = []
    book_on = _book_on(store)
    since = ask_since(store)
    recent = since is None or (job.get("end_ts") or job.get("start_ts") or 0) >= since
    for i, m in enumerate(materials):
        res: dict[str, Any] = {"roll": None, "ask": [], "missing": False, "parts": []}
        out.append(res)
        if m.get("grams", 0) <= 0:
            continue
        sp = sp_all.get(i)
        if sp:  # aus mehreren Rollen (von dir bestätigt)
            tot = sum(x["g"] for x in sp) or 1.0
            res["parts"] = [{"id": x["roll"], "roll": rolls.get(x["roll"]), "frac": x["g"] / tot, "g": x["g"]} for x in sp]
            res["roll"] = res["parts"][0]["roll"]
            continue
        chosen = pk.get(i)
        if chosen == "none":
            continue
        if chosen:  # von dir gewählt (auch eine Rolle ohne Preis: dann bleibt der Einkauf leer)
            res["roll"] = rolls.get(chosen)
            res["parts"] = [{"id": chosen, "roll": res["roll"], "frac": 1.0}]
            continue
        try:  # Spule am Chip des Fachs schon mit einer Rolle verknüpft: die gilt
            from . import trays

            t = trays.tag(store, job["id"], i) if job.get("id") else None
            lid = trays.link(store, t["uid"]) if t else None
        except Exception:  # noqa: BLE001
            lid = None
        if lid and rolls.get(lid):
            res["roll"] = rolls[lid]
            res["parts"] = [{"id": lid, "roll": res["roll"], "frac": 1.0}]
            continue
        cands, in_printer = candidates(store, job.get("printer") or "", m, rolls, job_ts(job))
        if not cands:
            res["missing"] = bool(_family(m.get("type") or "")) and ask_when_missing(store, job)
            continue
        rem = remembered_roll(mem, job.get("printer") or "", m, cands)
        if rem == "none":  # „Keine davon, merken“: fester Preis, keine Frage
            continue
        hit = rem
        if hit:
            res["roll"] = hit
            res["parts"] = [{"id": hit["id"], "roll": hit, "frac": 1.0}]
            continue
        dist = _distinct(cands)
        if len(cands) == 1 or (len(dist) == 1 and not book_on):
            res["roll"] = dist[0] if len(dist) == 1 else cands[0]
            res["parts"] = [{"id": res["roll"]["id"], "roll": res["roll"], "frac": 1.0}]
        elif recent:  # alte Drucke fragen nicht (heute eingelegte Rollen sagen über damals nichts)
            res["ask"] = sorted(cands, key=lambda r: (_kg_key(r), r["id"]))
    return out


def apply(store: Store, job: dict[str, Any], materials: list[dict[str, Any]], factor: float,
          prices: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Felder cost_buy / buy_gain / buy_detail / buy_hint für costing.compute."""
    empty = {"cost_buy": None, "buy_gain": None, "buy_detail": None, "buy_hint": None}
    if not materials or not store._conn.execute("SELECT 1 FROM fm_buy LIMIT 1").fetchone():
        return empty
    res = resolve(store, job, materials)
    buy = cust = 0.0
    detail, asks, n = [], False, 0
    for m, r in zip(materials, res):
        if r["ask"] or r["missing"]:
            asks = True
        price = (prices.get(m["name"] or "") or {}).get("eur_per_kg")
        if price is None:
            price = (prices.get(m["type"] or "") or {}).get("eur_per_kg")
        for part in r["parts"]:
            roll = part["roll"]
            if not roll or roll.get("eur_kg") is None:  # Rolle ohne Preis: erkannt, aber kein Einkaufspreis
                continue
            g = m["grams"] * factor * part["frac"]
            b = g / 1000 * roll["eur_kg"]
            c = g / 1000 * price if price is not None else None
            buy += b
            n += 1
            if c is not None:
                cust += c
            detail.append({"brand": roll["brand"] or "?", "type": roll["type"], "g": round(g, 2), "buy": round(b, 4),
                           "roll": roll["id"], "label": " · ".join(x for x in (roll["brand"], roll["name"] or roll["color_name"]) if x),
                           "cust": round(c, 4) if c is not None else None})
    covered = [d for d in detail if d["cust"] is not None]
    return {"cost_buy": round(buy, 4) if n else None,
            "buy_gain": round(sum(d["cust"] - d["buy"] for d in covered), 4) if covered else None,
            "buy_detail": json.dumps(detail, ensure_ascii=False) if detail else None,
            # Keine Glocken-Frage mehr für den Einkaufspreis (Leif, 2026-12-25): eindeutige Rollen werden automatisch
            # zugeordnet, sonst bleibt der Einkaufspreis leer; die Rolle ist auf der Druckseite wählbar.
            "buy_hint": "" if job.get("buy_hint") is not None else None}


# ---- Glocke: „Welche Rolle?“ --------------------------------------------------

OPEN_SQL = "jobs.kind IS NULL AND jobs.state = 'done' AND jobs.buy_hint = '1'"


def questions(store: Store, job: dict[str, Any], rolls: dict[str, dict[str, Any]] | None = None
              ) -> list[tuple[int, dict[str, Any], list[dict[str, Any]]]]:
    from .costing import parse_materials

    mats = parse_materials(job.get("materials"))
    return [(i, mats[i], r["ask"]) for i, r in enumerate(resolve(store, job, mats, rolls)) if r["ask"] or r["missing"]]


def open_jobs(store: Store) -> list[dict[str, Any]]:
    """Früher: Drucke, zu denen die Glocke „Welche Rolle war im Drucker?“ (Einkaufspreis) fragte. Das fragt printlog nicht
    mehr; die Rolle bleibt auf der Druckseite wählbar. Fragen zum Abbuchen kommen aus app/fmbook.py."""
    return []


def count(store: Store) -> int:
    return len(open_jobs(store))


def known_roll(store: Store, roll_id: str) -> bool:
    from . import filametrics

    return roll_id in all_rolls(store) or any(r["id"] == roll_id for r in filametrics.rolls(store))


def set_pick(store: Store, job_id: int, idx: int, roll_id: str) -> bool:
    """Rolle für Material ``idx`` festlegen (``none`` = ohne Einkaufspreis) und den Druck neu rechnen."""
    from .costing import compute

    job = store.get(job_id)
    if not job or (roll_id != "none" and not known_roll(store, roll_id)):
        return False
    if roll_id != "none":
        try:
            from . import trays

            trays.learn(store, job_id, idx, roll_id)  # dieselbe Spule im Fach gilt künftig immer für diese Rolle
        except Exception:  # noqa: BLE001 – Verknüpfung ist nur eine Hilfe
            pass
    pk = picks(job)
    pk[idx] = roll_id
    sp = splits(job)
    sp.pop(idx, None)
    store.update(job_id, buy_pick=json.dumps({str(k): v for k, v in pk.items()}),
                 buy_split=json.dumps({str(k): v for k, v in sp.items()}))
    job = store.get(job_id) or job
    store.update(job_id, **compute(job, store))
    store.refresh_projects()
    return True


def materials_changed(store: Store, job_id: int) -> None:
    """Die Gramm der Materialien haben sich geändert (neu berechnet): Aufteilungen auf Rollen mitziehen (die ersten
    Rollen behalten ihre Gramm, die letzte bekommt den Rest), Preis neu rechnen, Abbuch-Protokoll neu aufbauen."""
    from . import fmbook
    from .costing import compute, parse_materials

    job = store.get(job_id)
    if not job:
        return
    mats = parse_materials(job.get("materials"))
    sp = splits(job)
    changed = False
    for i, parts in list(sp.items()):
        if i >= len(mats):
            sp.pop(i)
            changed = True
            continue
        need = float(mats[i].get("grams") or 0)
        new, rest = [], need
        for k, x in enumerate(parts):
            g = rest if k == len(parts) - 1 else min(x["g"], rest)
            if g > 0:
                new.append({"roll": x["roll"], "g": round(g, 1)})
                rest -= g
        if new != parts:
            sp[i] = new
            changed = True
    if changed:
        store.update(job_id, buy_split=json.dumps({str(k): v for k, v in sp.items()}))
        job = store.get(job_id) or job
    store.update(job_id, **compute(job, store))
    try:
        fmbook.rebuild(store, job_id)
    except Exception:  # noqa: BLE001
        pass


def set_split(store: Store, job_id: int, idx: int, parts: list[tuple[str, float]]) -> bool:
    """Material ``idx`` aus mehreren Rollen (Rolle, Gramm) – wie beim AMS-Backup – und den Druck neu rechnen."""
    from .costing import compute

    job = store.get(job_id)
    parts = [(r, g) for r, g in parts if g and g > 0]
    if not job or not parts or any(not known_roll(store, r) for r, _ in parts):
        return False
    merged: dict[str, float] = {}
    for r, g in parts:
        merged[r] = merged.get(r, 0.0) + g
    sp = splits(job)
    sp[idx] = [{"roll": r, "g": round(g, 1)} for r, g in merged.items()]
    pk = picks(job)
    pk.pop(idx, None)
    store.update(job_id, buy_split=json.dumps({str(k): v for k, v in sp.items()}),
                 buy_pick=json.dumps({str(k): v for k, v in pk.items()}))
    job = store.get(job_id) or job
    store.update(job_id, **compute(job, store))
    store.refresh_projects()
    return True


def answer_split(store: Store, job_id: int, idx: int, parts: list[tuple[str, float]]) -> bool:
    """Aufteilung bestätigen (Glocke oder Druckseite): Einkaufspreis gewichtet, Abbuchen je Rolle."""
    from . import fmbook

    if not set_split(store, job_id, idx, parts):
        return False
    fmbook.change_split(store, job_id, idx)
    return True


def answer(store: Store, job_id: int, idx: int, roll_id: str, remember: bool = False) -> bool:
    """Rolle wählen (Glocke oder Druckseite, auch nachträglich): Einkaufspreis und, falls schon notiert oder
    abgebucht, das Abbuchen gelten dann für diese Rolle."""
    from . import fmbook
    from .costing import parse_materials

    if not set_pick(store, job_id, idx, roll_id):
        return False
    job = store.get(job_id) or {}
    mats = parse_materials(job.get("materials"))
    if (roll_id != "none" or remember) and 0 <= idx < len(mats):  # „Keine davon“ nur mit „merken“
        mem = _mem(store)
        mem[mem_key(job.get("printer") or "", mats[idx])] = roll_id
        store.set_setting(MEM_KEY, json.dumps(mem))
    fmbook.reconsider(store, job_id)  # dieselbe Rolle gilt fürs Abbuchen
    if roll_id != "none":
        fmbook.change(store, job_id, idx, roll_id)
    return True


# ---- Rolle suchen („Andere Rolle…“) -------------------------------------------

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def roll_label(r: dict[str, Any]) -> str:
    gone = t("gelöscht") if r.get("gone") else ""
    return " · ".join(x for x in (r.get("brand"), r.get("name") or r.get("color_name"), r.get("loc"), gone) if x)


def search_rolls(store: Store, q: str, limit: int = 12) -> list[dict[str, Any]]:
    """Rollen aus dem Filametrics-Cache nach Text (Marke, Name, Farbe, Material, Ort) oder ID, auch aus einer
    eingefügten oder gescannten Filametrics-Adresse (QR-Code der Rolle)."""
    from . import filametrics

    q = (q or "").strip().lower()
    m = UUID_RE.search(q)
    if m:
        q = m.group(0).lower()
    toks = q.split()
    if not toks or (not m and len(q) < 2):
        return []
    prices = all_rolls(store)
    seen = {r["id"] for r in filametrics.rolls(store)}
    # in Filametrics inzwischen gelöschte Rollen bleiben auswählbar (bei Drucken, die sie noch verbraucht haben)
    pool = list(filametrics.rolls(store)) + [r for r in prices.values() if r["id"] not in seen]
    hits = []
    try:
        from .swatch import mat_tags

        tags = mat_tags(store)
    except Exception:  # noqa: BLE001
        tags = {}
    for r in pool:
        hay = (" ".join(str(r.get(k) or "") for k in ("id", "brand", "name", "color_name", "type", "loc", "printer"))
               + " " + " ".join(tags.get(r.get("mid") or "", []))).lower()
        if all(tk in hay for tk in toks):
            hits.append(r)
    hits.sort(key=lambda r: ((r.get("g") or 0) <= 1, (r.get("brand") or "").lower(), (r.get("name") or "").lower()))
    return [{"id": r["id"], "label": roll_label(r), "color": r.get("color") or "", "g": r.get("g"),
             "eur_kg": (prices.get(r["id"]) or {}).get("eur_kg")} for r in hits[:limit]]


PICKER_JS = """(function(){if(window.__rpk)return;window.__rpk=1;
function pick(box,id){var f=box.closest('form')||box.querySelector('form');if(!f)return;
 var b=document.createElement('input');b.type='hidden';b.name='roll';b.value=id;f.appendChild(b);f.submit()}
async function find(box,q){var out=box.querySelector('.rpkr');q=(q||'').trim();
 if(q.length<2&&!/[0-9a-f]{8}-[0-9a-f]{4}/i.test(q)){out.textContent='';return}
 var r=await fetch('api/rolls/search?q='+encodeURIComponent(q));var d=await r.json();out.textContent='';
 if(!d.length){var n=document.createElement('span');n.className='muted';n.textContent=box.dataset.none;out.appendChild(n);return}
 d.forEach(function(x){var b=document.createElement('button');b.type='button';b.className='btn';
  var sw=document.createElement('i');sw.className='fbsw';sw.style.background=x.color||'transparent';b.appendChild(sw);
  b.appendChild(document.createTextNode(x.label+(x.g!=null?' · '+Math.round(x.g)+' g':'')+(x.eur_kg?' · '+x.eur_kg.toFixed(2)+' €/kg':'')));
  b.onclick=function(){pick(box,x.id)};out.appendChild(b)})}
document.addEventListener('click',function(ev){var o=ev.target.closest&&ev.target.closest('.rpkopen');
 if(o){ev.preventDefault();var d=o.nextElementSibling;if(d&&d.showModal){d.showModal();var i=d.querySelector('input[type=search]');if(i)i.focus()}return}
 var c=ev.target.closest&&ev.target.closest('.rpkclose');if(c){ev.preventDefault();c.closest('dialog').close();return}
 if(ev.target.matches&&ev.target.matches('dialog.rpk'))ev.target.close()});
document.addEventListener('close',function(ev){var v=ev.target.querySelector&&ev.target.querySelector('video');
 if(v&&v.srcObject){v.srcObject.getTracks().forEach(function(t){t.stop()});v.srcObject=null;v.hidden=true}},true);
document.addEventListener('input',function(ev){var i=ev.target;if(!i.matches||!i.matches('.rpk input[type=search]'))return;
 var box=i.closest('.rpk');clearTimeout(box._t);box._t=setTimeout(function(){find(box,i.value)},250)});
document.addEventListener('click',async function(ev){var b=ev.target.closest&&ev.target.closest('.rpkscan');if(!b)return;
 ev.preventDefault();var box=b.closest('.rpk'),inp=box.querySelector('input[type=search]');
 if(!('BarcodeDetector' in window)||!navigator.mediaDevices){alert(box.dataset.noscan);return}
 var v=box.querySelector('video');if(v.srcObject){v.srcObject.getTracks().forEach(function(t){t.stop()});v.srcObject=null;v.hidden=true;return}
 try{var st=await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment'}});v.srcObject=st;v.hidden=false;await v.play();
  var det=new BarcodeDetector({formats:['qr_code']});
  (async function loop(){while(v.srcObject){try{var c=await det.detect(v);if(c.length){var m=/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i.exec(c[0].rawValue||'');
    if(m){st.getTracks().forEach(function(t){t.stop()});v.srcObject=null;v.hidden=true;inp.value=m[0];find(box,m[0]);return}}}catch(e){}
   await new Promise(function(r){setTimeout(r,250)})}})()}catch(e){alert(box.dataset.noscan)}});
})();"""


PICKER_CSS = (".rpkopen{margin-right:6px}dialog.rpk:not([open]){display:none}dialog.rpk{border:1px solid var(--line);border-radius:14px;background:var(--card);color:var(--fg);"
              "padding:16px 18px;width:min(720px,94vw);max-height:86vh;box-shadow:0 20px 60px rgba(0,0,0,.5)}"
              "dialog.rpk::backdrop{background:rgba(0,0,0,.55)}.rpkh{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px}"
              "dialog.rpk form{display:block!important}.btn.bsug{white-space:normal;text-align:left;height:auto;max-width:100%}.rpk .fctl{display:flex;gap:8px}.rpk input[type=search]{flex:1 1 auto;min-width:0}"
              ".rpk .rpkr{display:flex;flex-direction:column;gap:6px;margin-top:10px;max-height:58vh;overflow-y:auto}"
              ".rpk .rpkr .btn{text-align:left;width:100%;justify-content:flex-start}")


def picker_html(action: str | None = None, fields: dict[str, str] | None = None) -> str:
    """„Andere Rolle…“: Knopf, der ein Fenster mit der Suche in allen Rollen öffnet (Text, ID oder eingefügte Adresse,
    dazu QR-Scan der Rollen-Aufkleber). Mit ``action`` und ``fields`` ein eigenes Formular, sonst innerhalb eines
    vorhandenen Formulars."""
    hid = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in (fields or {}).items())
    inner = (f'<div class="rpkh"><b>🧵 {e(t("Andere Rolle…"))}</b><button type="button" class="btn sm rpkclose">✕ {e(t("Schließen"))}</button></div>'
             f'<span class="fctl"><input type="search" autocomplete="off" placeholder="{e(t("Marke, Farbe, Ort oder ID suchen"))}">'
             f'<button type="button" class="btn sm rpkscan" title="{e(t("QR-Code der Rolle scannen"))}">📷 {e(t("Scannen"))}</button></span>'
             f'<video hidden playsinline muted style="max-width:100%;width:360px;border-radius:8px;margin-top:8px"></video>'
             f'<div class="rpkr"></div>')
    body = f'<form method="post" action="{e(action)}">{hid}{inner}</form>' if action else inner
    return (f'<button type="button" class="btn sm rpkopen">{e(t("Andere Rolle…"))}</button>'
            f'<dialog class="rpk" data-none="{e(t("Nichts gefunden"))}" data-noscan="{e(t("Scannen geht hier nicht. Füge die Adresse vom QR-Code oder die ID ein."))}">'
            f'{body}</dialog><style>{PICKER_CSS}</style><script>{PICKER_JS}</script>')


def job_box(store: Store, job: dict[str, Any]) -> str:
    """Druckseite → Material: welche Rolle für den Einkaufspreis (und Abbuchen) gilt, nachträglich änderbar."""
    from .costing import parse_materials

    if not store._conn.execute("SELECT 1 FROM fm_buy LIMIT 1").fetchone():
        return ""
    mats = parse_materials(job.get("materials"))
    rolls_all = all_rolls(store)
    res = resolve(store, job, mats, rolls_all)
    try:
        det = json.loads(job.get("buy_detail") or "[]")
    except ValueError:
        det = []
    by_roll = {d.get("roll"): d for d in det if d.get("roll")}
    act = f"api/jobs/{job['id']}/buypick"
    back = f"job?id={job['id']}"
    rows = ""
    for i, (m, r) in enumerate(zip(mats, res)):
        if (m.get("grams") or 0) <= 0:
            continue
        roll = r["roll"]
        if len(r["parts"]) > 1:
            segs = []
            for x in r["parts"]:
                ro = x["roll"]
                segs.append(f'{e(fmt_num(m["grams"] * job_factor(job) * x["frac"], 0, "g"))} '
                            f'{e(roll_label(ro)) if ro else e(str(x["id"])[:8])}'
                            + (_kg_html(ro) if ro else ""))
            cur = "⛓ " + " + ".join(segs)
        elif roll:
            d = by_roll.get(roll["id"]) or {}
            cur = (f'{_swatch(roll["color"])}{e(roll_label(roll))}{_kg_html(roll)}'
                   + (f' <span class="muted">· {e(t("Einkauf {v}", v=fmt_num(d["buy"], 2, "€")))}</span>' if d.get("buy") is not None else ""))
        else:
            cur = f'<span class="muted">{e(t("Keine Rolle erkannt"))}</span>'
        none = (f'<form method="post" action="{act}" style="display:inline"><input type="hidden" name="back" value="{e(back)}">'
                f'<input type="hidden" name="i" value="{i}"><input type="hidden" name="roll" value="none">'
                f'<button class="btn sm">{e(t("Ohne Rolle"))}</button></form>')
        cands, _ = candidates(store, job.get("printer") or "", m, rolls_all, job_ts(job))
        split_ui = split_html(job, i, m, cands, m["grams"] * job_factor(job), back, splits(job).get(i))
        rows += (f'<div class="bq"><div class="bqh">{_swatch(m.get("color"))}<b>{e(m.get("name") or m.get("type") or "?")}</b> '
                 f'<span class="muted">{e(fmt_num(m["grams"], 0, "g"))}</span> · {cur}</div>'
                 f'<div class="mhopts">{split_ui}{picker_html(act, {"back": back, "i": str(i)})}{none}</div></div>')
    if not rows:
        return ""
    return (f'<details class="bjb"><summary>🧵 {e(t("Rolle für Einkaufspreis und Abbuchen"))} ▾</summary>{rows}</details>'
            f'<style>.bsw{{display:inline-block;width:14px;height:14px;border-radius:50%;border:1px solid var(--line);vertical-align:-2px;'
            f'margin-right:6px}}.bq{{margin:6px 0}}.bjb{{margin:8px 0}}.rpkb{{margin-top:6px}}.bjb>summary{{list-style:none;cursor:pointer;display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border:1px solid var(--line);border-radius:8px;background:var(--card)}}.bjb>summary::-webkit-details-marker{{display:none}}.bjb[open]>summary{{margin-bottom:6px}}</style>')


ALGO = "7"  # erhöhen, wenn sich die Zuordnung ändert → beim nächsten Abgleich werden alle Drucke neu gerechnet


def refresh_open(store: Store, days: int = 14) -> int:
    """Nach einem Abgleich: junge Drucke ohne Einkauf oder mit offener Frage neu rechnen (Rollen können neu sein).
    Hat sich die Zuordnung geändert (``ALGO``), einmal alle Drucke."""
    from .costing import compute

    redo = store.settings().get("fm_buy_algo") != ALGO
    since = 0 if redo else time.time() - days * 86400
    n = 0
    for r in store._conn.execute(
            "SELECT * FROM jobs WHERE kind IS NULL AND state = 'done' AND materials IS NOT NULL "
            "AND (? OR cost_buy IS NULL OR buy_hint = '1') AND COALESCE(end_ts, start_ts, 0) >= ?", (1 if redo else 0, since)).fetchall():
        j = dict(r)
        new = compute(j, store)
        if any(new.get(k) != j.get(k) for k in ("cost_buy", "buy_hint")):
            store.update(j["id"], **{k: new[k] for k in ("cost_buy", "buy_gain", "buy_detail", "buy_hint")})
            n += 1
    if redo:
        store.set_setting("fm_buy_algo", ALGO)
        if ask_since(store) is None:  # ab jetzt fragt die Glocke auch, wenn im Drucker nichts gefunden wird
            store.set_setting("fm_buy_ask_since", f"{time.time() - 86400:.0f}")
    if n:
        store.refresh_projects()
    return n


def _swatch(col: Any) -> str:
    c = "#" + str(col or "").lstrip("#")[:6] if _rgb(col) else "transparent"
    return f'<i class="bsw" style="background:{e(c)}"></i>'


def split_html(job: dict[str, Any], idx: int, m: dict[str, Any], cands: list[dict[str, Any]], total: float, back: str,
               current: list[dict[str, Any]] | None = None) -> str:
    """„Aufteilen“: ein Material kam aus mehreren Rollen (AMS-Backup). Vorschlag mit einem Tipp übernehmen oder im Fenster
    die Gramm je Rolle eintragen."""
    if len(cands) < 2 and not current:
        return ""
    act = f"api/jobs/{job['id']}/buysplit"
    sug = suggest_split(total, cands)
    pre: dict[str, float] = {x["roll"]: x["g"] for x in (current or [])}
    if not pre and sug:
        pre = {r["id"]: g for r, g in sug}
    hid = f'<input type="hidden" name="back" value="{e(back)}"><input type="hidden" name="i" value="{idx}">'
    out = ""
    if sug:
        txt = " + ".join(f'{e(fmt_num(g, 0, "g"))} {e(r["brand"])} {e(r["name"] or r["color_name"])} <span class="muted">({e(fmt_num(r["g"], 0, "g"))} {e(t("übrig"))})</span>'
                         for r, g in sug)
        hidden = "".join(f'<input type="hidden" name="g_{e(r["id"])}" value="{g}">' for r, g in sug)
        out += (f'<form method="post" action="{act}">{hid}{hidden}<button class="btn primary bsug" title="{e(t("Vorschlag wie beim AMS-Backup: die kleinste Rolle zuerst leer."))}">'
                f'⛓ {txt}</button></form>')
    rows = ""
    seen = {r["id"] for r in cands}
    allr = list(cands) + [{"id": rid, "brand": "", "name": rid[:8], "color_name": "", "color": "", "g": None, "loc": ""}
                          for rid in pre if rid not in seen]
    for r in allr[:8]:
        v = pre.get(r["id"])
        rows += (f'<label class="bspr">{_swatch(r.get("color"))}<span>{e(roll_label(r))}'
                 f'{(" · " + e(fmt_num(r["g"], 0, "g")) + " " + e(t("übrig"))) if r.get("g") is not None else ""}</span>'
                 f'<span class="ig"><input class="num" name="g_{e(r["id"])}" inputmode="decimal" value="{"" if v is None else f"{v:g}"}" '
                 f'style="width:80px"><i>g</i></span></label>')
    out += (f'<button type="button" class="btn sm rpkopen">{e(t("Aufteilen…"))}</button>'
            f'<dialog class="rpk"><form method="post" action="{act}">{hid}'
            f'<div class="rpkh"><b>⛓ {e(t("Aus mehreren Rollen"))}</b><button type="button" class="btn sm rpkclose">✕ {e(t("Schließen"))}</button></div>'
            f'<p class="muted" style="margin:0 0 8px">{e(m.get("name") or m.get("type") or "")} · '
            f'{e(t("Insgesamt {g}. Trag ein, wie viel von welcher Rolle kam (z. B. AMS-Backup: erst die kleine Rolle leer).", g=fmt_num(total, 0, "g")))}</p>'
            f'{rows}<p><button class="btn primary">{e(t("Aufteilung speichern"))}</button></p></form></dialog>'
            f'<style>{PICKER_CSS}.bspr{{display:flex;align-items:center;gap:10px;margin:6px 0}}.bspr>span:first-of-type{{flex:1}}</style>'
            f'<script>{PICKER_JS}</script>')
    return out


def card(store: Store, job: dict[str, Any], back: str) -> str:
    qs = questions(store, job)
    if not qs:
        return ""
    act = f"api/jobs/{job['id']}/buypick"
    from datetime import datetime
    from .ui import printer_names

    pn = printer_names(store).get(job.get("printer") or "", job.get("printer_name") or job.get("printer") or "")
    ts = job.get("end_ts") or job.get("start_ts")
    when = " · " + datetime.fromtimestamp(ts).strftime("%d.%m. %H:%M") if ts else ""
    img = f'<img loading="lazy" src="images/{e(job["image"])}" alt="">' if job.get("image") else ""
    rows = ""
    for i, m, cands in qs:
        opts = ""
        for r in cands[:8]:
            label = roll_label(r)
            opts += (f'<form method="post" action="{act}"><input type="hidden" name="back" value="{e(back)}">'
                     f'<input type="hidden" name="i" value="{i}"><input type="hidden" name="roll" value="{e(r["id"])}">'
                     f'<button class="btn">{_swatch(r["color"])}{e(label)}{_kg_html(r)}</button>{roll_link(r["id"], t("In Filametrics öffnen") + " ↗")}</form>')
        total = m["grams"] * job_factor(job)
        opts += split_html(job, i, m, cands, total, back)
        opts += picker_html(act, {"back": back, "i": str(i)})
        opts += (f'<form method="post" action="{act}"><input type="hidden" name="back" value="{e(back)}">'
                 f'<input type="hidden" name="i" value="{i}"><input type="hidden" name="roll" value="none">'
                 f'<button class="btn sm">{e(t("Keine davon / egal"))}</button></form>'
                 f'<form method="post" action="{act}"><input type="hidden" name="back" value="{e(back)}">'
                 f'<input type="hidden" name="i" value="{i}"><input type="hidden" name="roll" value="none">'
                 f'<input type="hidden" name="remember" value="1">'
                 f'<button class="btn sm" title="{e(t("Gilt auch für künftige Drucke in diesem Drucker mit dieser Farbe."))}">'
                 f'{e(t("Keine davon – merken"))}</button></form>')
        if not cands:
            opts = f'<span class="muted">{e(t("Keine passende Rolle im Drucker gefunden."))}</span> ' + opts
        rows += (f'<div class="bq"><div class="bqh">{_swatch(m.get("color"))}<b>{e(m.get("name") or m.get("type") or "?")}</b>'
                 f' <span class="muted">{e(fmt_num(m["grams"], 0, "g"))}</span></div><div class="mhopts">{opts}</div></div>')
    return (f'<div class="mhint ord" id="bh{job["id"]}"><div class="mhq"><div class="mhh"><b>🧵 {e(t("Welche Rolle war im Drucker?"))}</b></div>'
            f'<div class="bjob">{img}<div><a href="job?id={job["id"]}"><b>{e(job.get("task_name") or "")}</b></a>'
            f'<div class="muted">{e(pn)}{e(when)}</div>'
            f'<div class="muted">{e(t("Für den Einkaufspreis. Die Antwort merkt sich printlog für diesen Drucker und diese Farbe."))}</div></div></div>'
            f'{rows}</div></div><style>.bjob{{display:flex;gap:12px;align-items:center;margin:4px 0 8px}}.bjob img{{width:64px;height:64px;'
            f'object-fit:cover;border-radius:10px;border:1px solid var(--line)}}</style><style>.bsw{{display:inline-block;width:14px;height:14px;border-radius:50%;border:1px solid var(--line);'
            f'vertical-align:-2px;margin-right:6px}}.bq{{margin:6px 0}}.bq form{{display:inline-flex;align-items:center;gap:2px}}.fmlink{{text-decoration:none;font-weight:600}}</style>')


# ---- Statistik „Einkaufsvorteil“ ----------------------------------------------

def stats_data(store: Store, since: float, until: float) -> dict[str, Any]:
    from datetime import datetime

    brands: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    months: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    tot: dict[str, float] = defaultdict(float)
    for r in store._conn.execute(
            "SELECT start_ts, buy_detail, filament_g FROM jobs WHERE kind IS NULL AND state = 'done' AND buy_detail IS NOT NULL "
            "AND start_ts >= ? AND start_ts < ?", (since, until)):
        try:
            det = json.loads(r["buy_detail"])
        except ValueError:
            continue
        mon = datetime.fromtimestamp(r["start_ts"]).strftime("%Y-%m")
        for d in det:
            if d.get("cust") is None:
                continue
            for acc in (brands[d["brand"]], months[mon], tot):
                acc["g"] += d["g"]
                acc["buy"] += d["buy"]
                acc["cust"] += d["cust"]
    return {"tot": tot, "brands": brands, "months": months}


def stats_card(store: Store, since: float, until: float) -> str:
    d = stats_data(store, since, until)
    tot = d["tot"]
    if not tot["g"]:
        return ""

    def kg(v: float, g: float) -> str:
        return fmt_num(v / g * 1000, 2, "€") if g else "–"

    def rows(src: dict[str, dict[str, float]], by_name: bool) -> str:
        items = sorted(src.items(), key=lambda kv: (-(kv[1]["cust"] - kv[1]["buy"])) if by_name else kv[0])
        return "".join(
            f'<tr><td>{e(k)}</td><td class="n">{e(fmt_num(v["g"], 0, "g"))}</td><td class="n">{e(kg(v["cust"], v["g"]))}</td>'
            f'<td class="n">{e(kg(v["buy"], v["g"]))}</td>'
            f'<td class="n"><b>{e(fmt_num(v["cust"] - v["buy"], 2, "€"))}</b></td></tr>' for k, v in items)

    def head(first: str) -> str:
        return (f'<thead><tr><th>{e(first)}</th><th class="n">{t("Menge")}</th><th class="n">{t("Kundenpreis €/kg")}</th>'
            f'<th class="n">{t("Einkauf €/kg")}</th><th class="n">{t("Vorteil")}</th></tr></thead>')

    gain = tot["cust"] - tot["buy"]
    pct = f' · {fmt_num(gain / tot["cust"] * 100, 0, "%")}' if tot["cust"] else ""
    kp = (f'<div class="rvk"><div><span>{t("Kundenpreis Filament")}</span><b>{fmt_num(tot["cust"], 2, "€")}</b>'
          f'<small>{fmt_num(tot["g"] / 1000, 2)} kg</small></div>'
          f'<div><span>{t("Einkauf")}</span><b>{fmt_num(tot["buy"], 2, "€")}</b><small>{t("laut Filametrics-Rollenpreisen")}</small></div>'
          f'<div class="{"pos" if gain >= 0 else "neg"}"><span>{t("Einkaufsvorteil")}</span><b>{fmt_num(gain, 2, "€")}</b>'
          f'<small>{e(pct.lstrip(" ·"))}</small></div></div>')
    return (f'<h2>{e(t("Einkaufsvorteil"))}</h2><div class="card">{kp}'
            f'<div class="grid2"><div><h3>{e(t("Nach Hersteller"))}</h3><table class="stack">{head(t("Hersteller"))}<tbody>{rows(d["brands"], True)}</tbody></table></div>'
            f'<div><h3>{e(t("Nach Monat"))}</h3><table class="stack">{head(t("Monat"))}<tbody>{rows(d["months"], False)}</tbody></table></div></div>'
            f'<p class="muted" style="font-size:13px;margin:8px 0 0">{e(t("Nur Drucke, bei denen printlog die Rolle erkennen konnte. Vorteil = (Kundenpreis − Einkauf) × Gramm."))}</p></div>')
