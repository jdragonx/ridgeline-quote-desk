"""Deterministic matcher: part number -> cross_reference -> description. No LLM, no prices."""
import csv
import math
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz

from .schema import ExtractedLine, Match

_IDF: dict[str, float] = {}
DATA = Path("data")
MIN_DESC_SCORE = 0.55
DESC_CAP = 0.85
DISCONTINUED_CAP = 0.6
RL_RE = re.compile(r"\bRL[-\s]?(\d{6})\b", re.I)
TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-/.][a-z0-9]+)*")
STOP = {"a", "an", "and", "the", "of", "for", "with", "in", "x", "pcs", "pc", "ea", "each", "qty", "need", "please", "quote"}
UNIT_MAP = {"EA": "EA", "EACH": "EA", "PC": "EA", "PCS": "EA", "BX": "BX", "BOX": "BX", "CS": "CS", "CASE": "CS",
            "PK": "PK", "PKG": "PK", "PACK": "PK", "PR": "PR", "PAIR": "PR"}
KNOWN_UNITS = set(UNIT_MAP.values())
ABBREV = {"hyd": "hydraulic", "ss": "stainless", "gr": "grade", "inch": "in", "inches": "in", "feet": "ft", "foot": "ft",
          "dia": "diameter", "id": "id", "od": "od", "lb": "lb", "lbs": "lb", "oz": "oz", "gal": "gallon", "mfg": "mfr",
          "galv": "galvanized", "blk": "black", "stn": "stainless", "nit": "nitrile", "cs": "cs"}
# decisive: if a line states one of these and the target lacks it, the match is suspect
DECISIVE_WORDS = {"2rs", "zz", "stainless", "brass", "steel", "nylon", "copper", "nitrile", "vinyl", "ptfe", "cobalt",
                  "foam", "cellulose", "zinc", "hydraulic", "pneumatic", "tee", "elbow", "straight", "flange"}
SYNONYMS = {"sealed": {"2rs", "rubber"}, "shielded": {"zz", "metal"}, "shield": {"zz", "metal"},
            "ss": {"stainless"}, "inch": {"in"}, "inches": {"in"}}


def _norm_pn(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


@lru_cache(maxsize=1)
def _load():
    with open(DATA / "products.csv", newline="") as f:
        products = {r["part_number"]: r for r in csv.DictReader(f)}
    xref: dict[str, list[dict]] = {}
    with open(DATA / "cross_reference.csv", newline="") as f:
        for r in csv.DictReader(f):
            xref.setdefault(_norm_pn(r["competitor_part_number"]), []).append(r)
    index = [(pn, p, _tokens(p["description"] + " " + p["category"])) for pn, p in products.items()]
    df: dict[str, int] = {}
    for _, _, toks in index:
        for t in toks:
            df[t] = df.get(t, 0) + 1
    n = len(index)
    idf = {t: math.log((n + 1) / (c + 1)) + 1 for t, c in df.items()}
    _IDF.update(idf)
    return products, xref, index


def catalog_unit(pn: str | None) -> str | None:
    if not pn:
        return None
    p = _load()[0].get(pn)
    return (p["unit"].strip().upper() or None) if p else None


def _stem(t: str) -> str:
    return t[:-1] if len(t) > 3 and t.endswith("s") and not t[-2].isdigit() and not t.endswith("ss") else t


def _prep(text: str) -> str:
    text = text.lower()
    text = re.sub(r'(?<=[\d/])\s*"', " in ", text)
    text = re.sub(r"(?<=\d)\s*'", " ft ", text)
    text = re.sub(r"\bgr\.?\s*(\d)", r"grade \1", text)
    return text


def _tokens(text: str) -> set[str]:
    out = set()
    for t in TOKEN_RE.findall(_prep(text)):
        t = ABBREV.get(t, t)
        out.add(_stem(t))
        for sub in re.split(r"[-]", t):
            if sub:
                out.add(_stem(sub))
    return out - STOP


def _candidates(line: ExtractedLine) -> list[str]:
    cands = []
    if line.part_number:
        cands.append(line.part_number)
    cands += re.findall(r"[A-Za-z0-9][A-Za-z0-9\-_/]{3,}", line.as_written or "")
    return [c for c in cands if re.search(r"[A-Za-z]", c)]  # bare numbers (sizes) are never PNs


def _finish(m: Match, line: ExtractedLine, products: dict) -> Match:
    p = products.get(m.ridgeline_part_number) if m.ridgeline_part_number else None
    if not p:
        return m
    if p["status"] != "active":
        m.flags.append("discontinued")
        rb = p.get("replaced_by")
        m.note = ((m.note + "; ") if m.note else "") + f"{p['status']}" + (f"; suggested replacement {rb} (needs approval)" if rb else "")
        m.confidence = min(m.confidence, DISCONTINUED_CAP)
    lu = line.unit.strip().upper() if line.unit else None
    lu = UNIT_MAP.get(lu, lu)
    cu = UNIT_MAP.get(p["unit"].strip().upper(), p["unit"].strip().upper()) if p["unit"] else None
    if lu and cu and lu != cu and cu in KNOWN_UNITS:
        m.flags.append("unit_mismatch")
        m.note = ((m.note + "; ") if m.note else "") + f"RFQ unit {line.unit.upper()} vs catalog {p['unit']}"
        m.confidence = max(0.0, m.confidence - 0.15)
    m.confidence = round(m.confidence, 2)
    m.flags = list(dict.fromkeys(m.flags))
    return m


def _by_part_number(line, products):
    unknown = None
    for c in _candidates(line):
        mo = RL_RE.search(c) if not re.fullmatch(r"[A-Za-z]*\d+", c) or c.upper().startswith("RL") else None
        if mo:
            pn = "RL" + mo.group(1)
            if pn in products:
                return Match(ridgeline_part_number=pn, match_method="ridgeline_part_number", confidence=1.0)
            unknown = pn
    if unknown:
        return Match(confidence=0.0, flags=["unknown_part_number"], note=f"{unknown} not in catalog")
    return None


def _by_xref(line, products, xref):
    for c in _candidates(line):
        rows = xref.get(_norm_pn(c))
        if not rows:
            continue
        targets = {r["ridgeline_part_number"] for r in rows}
        conf, flags, notes = 0.95, [], []
        for r in rows:
            n = (r["notes"] or "").lower()
            if "close sub" in n:
                flags.append("close_sub"); conf -= 0.15
            if "pkg qty" in n:
                flags.append("pkg_qty_differs"); conf -= 0.10
            if "thickness" in n:
                flags.append("check_note"); conf -= 0.10
            elif "dup" in n:
                flags.append("check_note"); conf -= 0.10
            if n:
                notes.append(r["notes"])
            lv = r["last_verified"]
            if not lv:
                flags.append("stale_xref"); conf -= 0.05; notes.append("xref never verified")
            else:
                try:
                    if (date.today() - date.fromisoformat(lv)).days > 730:
                        flags.append("stale_xref"); conf -= 0.10; notes.append(f"xref last verified {lv}")
                except ValueError:
                    pass
        if len(targets) > 1:
            return Match(ridgeline_part_number=None, match_method="cross_reference", confidence=0.4,
                         flags=["ambiguous"] + flags, note="competitor PN maps to multiple parts: " + ", ".join(sorted(targets)))
        pn = targets.pop()
        if pn not in products:
            return Match(confidence=0.0, flags=["unknown_part_number"], note=f"xref target {pn} not in catalog")
        return Match(ridgeline_part_number=pn, match_method="cross_reference", confidence=conf,
                     flags=flags, note="; ".join(dict.fromkeys(notes)) or None)
    return None


def _desc_disagrees(line, pn, products, index) -> list[str]:
    """Decisive tokens the line states (ignoring PN/qty) that the xref target lacks."""
    text = " ".join(x for x in (line.description, line.as_written) if x)
    if not text.strip():
        return []
    for c in _candidates(line):
        text = re.sub(re.escape(c), " ", text, flags=re.I)
    toks = next(t for p, _, t in index if p == pn)
    out = []
    for t in _tokens(text):
        if t in toks or t not in _IDF:
            continue
        numeric = any(ch.isdigit() for ch in t)
        if (numeric and not t.isdigit()) or (t.isdigit() and len(t) >= 3) or t in DECISIVE_WORDS:
            out.append(t)
    return out


def _by_description(line, index):
    text = " ".join(x for x in (line.description, line.as_written, line.part_number) if x)
    q = set()
    for t in _tokens(text):
        q.add(t)
        q |= SYNONYMS.get(t, set())
    if line.part_number:
        q |= _tokens(line.part_number)
    if not q:
        return None
    w = lambda t: _IDF.get(t, 1.5) * (2.5 if any(ch.isdigit() for ch in t) else 1.0)
    qnum = [t for t in q if any(ch.isdigit() for ch in t)]
    scored = []
    for pn, p, toks in index:
        # synonyms are alternatives: only count them toward coverage when hit, never as misses
        hit = sum(w(t) for t in q if t in toks)
        base = sum(w(t) for t in _tokens(text))
        cov = min(1.0, hit / base) if base else 0.0
        numhit = sum(1 for t in qnum if t in toks) / len(qnum) if qnum else 1.0
        fz = fuzz.token_set_ratio(text.lower(), p["description"].lower()) / 100
        score = 0.6 * cov + 0.15 * fz + 0.25 * numhit
        scored.append((score, numhit, pn))
    scored.sort(reverse=True)
    best, numhit, pn = scored[0]
    if best < MIN_DESC_SCORE or numhit < 0.5:
        return Match(confidence=0.0, flags=["no_match"], note="no catalog description matched")
    margin = best - scored[1][0] if len(scored) > 1 else best
    conf = min(DESC_CAP, best * 0.9)
    flags, note = [], f"description score {best:.2f}, margin {margin:.2f}"
    if margin < 0.05:
        flags.append("ambiguous"); conf = min(conf, 0.5)
        note += f"; runner-up {scored[1][2]}"
    elif margin < 0.12:
        conf = min(conf, 0.7)
    return Match(ridgeline_part_number=pn, match_method="description", confidence=conf, flags=flags, note=note)


def match(line: ExtractedLine, customer_id: str | None = None) -> Match:
    products, xref, index = _load()
    m = _by_part_number(line, products) or _by_xref(line, products, xref)
    if m is not None and m.match_method == "cross_reference" and m.ridgeline_part_number:
        bad = _desc_disagrees(line, m.ridgeline_part_number, products, index)
        if bad:
            m.flags.append("description_disagrees")
            m.confidence = max(0.0, m.confidence - 0.2)
            m.note = ((m.note + "; ") if m.note else "") + "line text mentions " + ", ".join(sorted(bad)) + " not in catalog item"
    if m is None or (m.ridgeline_part_number is None and "unknown_part_number" not in m.flags and "ambiguous" not in m.flags):
        m = _by_description(line, index) or Match(flags=["no_match"])
    if m.ridgeline_part_number is None and m.match_method is None and not m.flags:
        m.flags.append("no_match")
    return _finish(m, line, products)
