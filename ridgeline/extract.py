"""extract(path) -> ExtractedRFQ. Emails: LLM; PDF/XLSX: deterministic parse; PNG: stub."""
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic import BaseModel

from ridgeline import ingest
from ridgeline.schema import ExtractedLine, ExtractedRFQ

load_dotenv()

PROMPT = """You extract RFQ line items from a customer RFQ (email text, PDF text or a spreadsheet dump with '[sheet N row M]' prefixes) into structured data. Skip header rows, titles, delivery/terms notes.
Rules:
- One output line per requested item, in the order requested, numbered from 1. Ignore signatures, greetings, shipping/delivery notes.
- as_written: the requester's verbatim text for that item (for forwarded chains, the original line text).
- quantity: number as stated; unit: upper-case code EA, BX, CS, PK or PR (boxes=BX, cases=CS, each/none-with-count=EA, pair=PR); null if unknown.
- part_number: any part-number-looking token (e.g. RL..., NF-..., 6204-2RS, A42) else null. description: the item description. competitor: stated source supplier else null.
- Never guess. Vague quantities ('a few boxes') -> quantity null and flag 'vague_quantity'. 'Same as last order' style references -> flag 'no_history'. Only set unit when the text states one (ea, each, pcs, box, case, pair, pk...). A bare count ('x 3', 'qty 24', '3 RL159429') has unit null. A unit merely hinted at ('we usually get boxes') or unclear -> unit null and flag 'unit_unclear'. Do not put 'assumed' commentary in notes.
- Forwarded chains: later messages may change earlier quantities/specs. Output the FINAL intended quantity/spec, and say what changed in the line note (e.g. 'qty changed 2->3 per Rick'). Items explicitly left as is keep their values.
- References like 'same as above' / 'same as line 2' are NOT resolved: keep the text as written, leave missing fields null, flag 'ambiguous_reference'.
- Preferences like 'whatever you have that's equivalent' go in note. Never generate prices."""


class _Lines(BaseModel):
    lines: list[ExtractedLine]


def _failed(rfq_id: str, cid: Optional[str], why: str) -> ExtractedRFQ:
    return ExtractedRFQ(rfq_id=rfq_id, customer_id=cid, lines=[ExtractedLine(
        line=1, as_written="entire RFQ", flags=["extraction_failed"], note=why[:200])])


def _llm_lines(text: str) -> list[ExtractedLine]:
    from openai import OpenAI
    client = OpenAI(base_url=os.getenv("OPENAI_BASE_URL", "https://us.api.openai.com/v1"),  # US data residency
                    timeout=30, max_retries=2)  # SDK backs off exponentially on API/connection errors
    r = client.chat.completions.parse(
        model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"), temperature=0,
        messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
        response_format=_Lines)
    lines = r.choices[0].message.parsed.lines
    for i, ln in enumerate(lines, 1):
        ln.line = i
        ln.unit = ln.unit.upper() if ln.unit else None
        _postcheck(ln)
    return lines


_UNIT_WORDS = {
    "EA": r"ea|each|pcs?|pieces?", "BX": r"bx|box(es)?", "CS": r"cs|cases?",
    "PK": r"pk|packs?|packages?", "PR": r"pr|pairs?",
}
_HINT = re.compile(r"\b(usually|typically|normally|generally|often)\b[^,;)]*\b(bx|box|boxes|case|cases|pack|packs|pair|pairs|pcs|each)\b", re.I)
_SIZE_CONTEXT = re.compile(r"o-?rings?|gaskets?|tires?|size|seals?|hose|washers?", re.I)


def _postcheck(ln: ExtractedLine) -> None:
    """Deterministic guards on LLM output: stated units only; no bare size numbers as part numbers."""
    text = ln.as_written
    if ln.unit:
        pat = _UNIT_WORDS.get(ln.unit)
        if _HINT.search(text) or (pat and not re.search(rf"(?<![A-Za-z])({pat})(?![A-Za-z])", text, re.I)):
            ln.unit = None
            if "unit_unclear" not in ln.flags:
                ln.flags.append("unit_unclear")
    pn = ln.part_number
    if pn and re.search(r"\s", pn.strip()):  # part-number tokens have no spaces; this is a spec string
        ln.description = ln.description or pn
        ln.part_number = pn = None
    if pn and re.fullmatch(r"\d{1,4}", pn.strip()) and _SIZE_CONTEXT.search(text) and not re.search(r"bearing", text, re.I):
        ln.description = ln.description or text
        ln.part_number = None


_PDF_ROW = re.compile(r"^\s*(\d+)\s+(\S+)\s{2,}(.+?)\s{2,}(\d+(?:\.\d+)?)\s+([A-Za-z]+)\s*$")
_PDF_HEAD = re.compile(r"^\s*(line|item|#)\b.*\b(qty|quantity)\b", re.I)
_PDF_END = re.compile(r"^\s*(ship to|terms|notes?:|buyer|bill to|total)\b", re.I)


def _suspicious(ln: ExtractedLine) -> bool:
    """Parsed row with no quantity and no part-number+description pair."""
    return ln.quantity is None and not (ln.part_number and ln.description)


def _fallback_reason(lines: list[ExtractedLine], header_found: bool, expected: int) -> Optional[str]:
    parsed = [l for l in lines if "unparsed_row" not in l.flags]
    if not header_found:
        return "no header row found"
    if not parsed:
        return "zero rows parsed"
    # single-cell/plain-text rows (titles, footers) are notes; multi-cell rows we could not read are not
    if any("unparsed_row" in l.flags and re.search(r"\s\|\s|\s{2,}", l.as_written) for l in lines):
        return "unparsed rows"
    if len(parsed) < expected:
        return "fewer rows parsed than detected"
    if any(_suspicious(l) for l in parsed):
        return "row without quantity or part/description"
    return None


def _resolve(det: list[ExtractedLine], reason: Optional[str], text: str, rfq_id: str, cid) -> ExtractedRFQ:
    """Deterministic result unless a fallback condition fired; then the LLM; if that fails, keep deterministic rows."""
    if reason:
        try:
            lines = _llm_lines(text)
            if lines:
                for ln in lines:
                    ln.flags.append("llm_fallback")
                return ExtractedRFQ(rfq_id=rfq_id, customer_id=cid, lines=lines)
        except Exception as e:
            if not det:
                return _failed(rfq_id, cid, f"{type(e).__name__}: {str(e)[:150]} (fallback after: {reason})")
    if not det:
        return _failed(rfq_id, cid, "no line items found")
    return ExtractedRFQ(rfq_id=rfq_id, customer_id=cid, lines=det)


def _pdf(text: str, rfq_id: str, cid) -> ExtractedRFQ:
    if len(text.strip()) < 20:
        return ExtractedRFQ(rfq_id=rfq_id, customer_id=cid, lines=[ExtractedLine(
            line=1, as_written="entire RFQ", flags=["needs_ocr"], note="scanned PDF: needs OCR or a vision model")])
    comp = re.search(r"current supplier \(([^)]+)\)", text)
    rows = text.splitlines()
    start = next((i for i, r in enumerate(rows) if _PDF_HEAD.match(r)), None)
    lines, numbered = [], 0
    for raw in (rows[start + 1:] if start is not None else []):
        if _PDF_END.match(raw):
            break
        if not raw.strip():
            continue
        numbered += bool(re.match(r"^\s*\d+\s+\S", raw))
        m = _PDF_ROW.match(raw)
        if m:
            lines.append(ExtractedLine(
                line=len(lines) + 1, as_written=re.sub(r"\s{2,}", " | ", raw.strip()), part_number=m[2],
                description=m[3].strip(), quantity=float(m[4]), unit=m[5].upper(),
                competitor=comp.group(1) if comp else None))
        else:
            lines.append(ExtractedLine(line=len(lines) + 1, as_written=raw.strip(), flags=["unparsed_row"]))
    return _resolve(lines, _fallback_reason(lines, start is not None, numbered), text, rfq_id, cid)


# longest matching pattern wins per column; each field takes one column
_HEADERS = {
    "part_number": ("item #", "item no", "part", "sku", "mfr", "number", "product code", "code", "item"),
    "description": ("description", "desc", "product", "name"),
    "quantity": ("quantity", "qty", "amount", "count"),
    "unit": ("uom", "unit"),
    "note": ("note", "comment", "remark"),
}


def _map_header(row) -> dict:
    best = {}  # field -> (score, col)
    for i, c in enumerate(row):
        t = str(c or "").lower()
        scored = [(max((len(p) for p in pats if p in t), default=0), key) for key, pats in _HEADERS.items()]
        score, key = max(scored)
        if score and (key not in best or score > best[key][0]):
            best[key] = (score, i)
    return {k: v[1] for k, v in best.items()}


def _is_header(r) -> bool:
    m = _map_header(r)
    return "quantity" in m and len(m) >= 3


def _raw(r) -> str:
    return " | ".join(str(v) for v in r if v not in (None, ""))


def _sheet_text(sheets) -> str:
    out = []
    for si, rows in enumerate(sheets, 1):
        for ri, r in enumerate(rows, 1):
            if any(v not in (None, "") for v in r):
                out.append(f"[sheet {si} row {ri}] " + _raw(r))
    return "\n".join(out)


def _xlsx(path: str, rfq_id: str, cid) -> ExtractedRFQ:
    sheets = ingest.read_sheets(path)
    text = _sheet_text(sheets)
    if len(text.strip()) < 5:
        return _failed(rfq_id, cid, "empty workbook: no cell text (image-only or blank sheets need OCR)")
    lines, found, expected = [], False, 0
    for rows in sheets:
        hi = next((i for i, r in enumerate(rows) if _is_header(r)), None)
        if hi is None:  # sheet without a table: surface content rather than drop it
            for r in rows:
                if any(v not in (None, "") for v in r):
                    lines.append(ExtractedLine(line=len(lines) + 1, as_written=_raw(r), flags=["unparsed_row"]))
            continue
        found = True
        cols = _map_header(rows[hi])
        get = lambda r, k: (str(r[cols[k]]).strip() if k in cols and cols[k] < len(r) and r[cols[k]] not in (None, "") else None)
        for r in rows[hi + 1:]:
            if not any(v not in (None, "") for v in r):
                continue
            pn, desc, qty, unit, note = (get(r, k) for k in ("part_number", "description", "quantity", "unit", "note"))
            if not pn and not qty:  # free text / row we cannot read as a line item
                lines.append(ExtractedLine(line=len(lines) + 1, as_written=_raw(r), flags=["unparsed_row"]))
                continue
            expected += 1
            flags, q = [], None
            try:
                q = float(qty) if qty else None
            except ValueError:
                pass
            if q is None:
                flags.append("unparseable_quantity")
            if not pn:
                flags.append("no_part_number")
            if desc and re.search(r"\bsame as\b|\bas above\b", desc + " " + (note or ""), re.I):
                flags.append("ambiguous_reference")
            if note and re.search(r"if available", note, re.I):
                flags.append("optional")
            lines.append(ExtractedLine(
                line=len(lines) + 1, as_written=_raw(r), part_number=pn, description=desc, quantity=q,
                unit=unit.upper() if unit else None, flags=flags, note=note))
    return _resolve(lines, _fallback_reason(lines, found, expected), text, rfq_id, cid)


def extract(path: str) -> ExtractedRFQ:
    p = Path(path)
    rfq_id, ext = p.stem, p.suffix.lower()
    cid = None
    try:
        if ext == ".png":
            return ExtractedRFQ(rfq_id=rfq_id, lines=[ExtractedLine(
                line=1, as_written="entire RFQ", flags=["stub"],
                note="photo source: needs OCR or a vision model")])
        if ext == ".xlsx":
            sheets = ingest.read_sheets(path)
            cid = ingest.find_customer_id("\n".join(" ".join(str(c) for c in r if c) for rows in sheets for r in rows[:5]))
            return _xlsx(path, rfq_id, cid)
        text = ingest.read_text(path)
        cid = ingest.find_customer_id(text)
        if ext == ".pdf":
            return _pdf(text, rfq_id, cid)
        lines = _llm_lines(text)
        return ExtractedRFQ.model_validate(
            {"rfq_id": rfq_id, "customer_id": cid, "lines": [l.model_dump() for l in lines]})
    except Exception as e:  # never crash the pipeline
        return _failed(rfq_id, cid, f"{type(e).__name__}: {str(e)[:150]}")


if __name__ == "__main__":
    print(json.dumps(extract(sys.argv[1]).model_dump(), indent=2))
