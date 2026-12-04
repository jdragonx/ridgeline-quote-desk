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

PROMPT = """You extract RFQ line items from a customer email into structured data.
Rules:
- One output line per requested item, in the order requested, numbered from 1. Ignore signatures, greetings, shipping/delivery notes.
- as_written: the requester's verbatim text for that item (for forwarded chains, the original line text).
- quantity: number as stated; unit: upper-case code EA, BX, CS, PK or PR (boxes=BX, cases=CS, each/none-with-count=EA, pair=PR); null if unknown.
- part_number: any part-number-looking token (e.g. RL..., NF-..., 6204-2RS, A42) else null. description: the item description. competitor: stated source supplier else null.
- Never guess. Vague quantities ('a few boxes') -> quantity null and flag 'vague_quantity'. 'Same as last order' style references -> flag 'no_history'. A bare count (e.g. '3', 'x 4', 'qty 24') is EA. If a unit is only hinted at ('we usually get boxes') or is otherwise unclear, set unit null and flag 'unit_unclear'. Do not put 'assumed' commentary in notes.
- Forwarded chains: later messages may change earlier quantities/specs. Output the FINAL intended quantity/spec, and say what changed in the line note (e.g. 'qty changed 2->3 per Rick'). Items explicitly left as is keep their values.
- Preferences like 'whatever you have that's equivalent' go in note. Never generate prices."""


class _Lines(BaseModel):
    lines: list[ExtractedLine]


def _failed(rfq_id: str, cid: Optional[str], why: str) -> ExtractedRFQ:
    return ExtractedRFQ(rfq_id=rfq_id, customer_id=cid, lines=[ExtractedLine(
        line=1, as_written="entire RFQ", flags=["extraction_failed"], note=why[:200])])


def _llm_lines(text: str) -> list[ExtractedLine]:
    from openai import OpenAI
    client = OpenAI(base_url=os.getenv("OPENAI_BASE_URL", "https://us.api.openai.com/v1"))  # US data residency
    r = client.chat.completions.parse(
        model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"), temperature=0,
        messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": text}],
        response_format=_Lines)
    lines = r.choices[0].message.parsed.lines
    for i, ln in enumerate(lines, 1):
        ln.line = i
        ln.unit = ln.unit.upper() if ln.unit else None
    return lines


_PDF_ROW = re.compile(r"^\s*(\d+)\s+(\S+)\s{2,}(.+?)\s{2,}(\d+(?:\.\d+)?)\s+([A-Za-z]+)\s*$")


def _pdf(text: str, rfq_id: str, cid) -> ExtractedRFQ:
    comp = re.search(r"current supplier \(([^)]+)\)", text)
    lines = []
    for raw in text.splitlines():
        m = _PDF_ROW.match(raw)
        if m:
            lines.append(ExtractedLine(
                line=len(lines) + 1, as_written=re.sub(r"\s{2,}", " | ", raw.strip()), part_number=m[2],
                description=m[3].strip(), quantity=float(m[4]), unit=m[5].upper(),
                competitor=comp.group(1) if comp else None))
    if not lines:  # table layout not recognized -> LLM
        lines = _llm_lines(text)
    return ExtractedRFQ(rfq_id=rfq_id, customer_id=cid, lines=lines)


_HEADERS = {
    "part_number": ("item", "part", "sku", "mfr", "number"),
    "description": ("desc",),
    "quantity": ("qty", "quantity"),
    "unit": ("uom", "unit"),
    "note": ("note", "comment", "remark"),
}


def _map_header(row) -> dict:
    cols = {}
    for i, c in enumerate(row):
        t = str(c or "").lower()
        for key, pats in _HEADERS.items():
            if key not in cols and t and any(p in t for p in pats):
                cols[key] = i
    return cols


def _xlsx(path: str, rfq_id: str, cid) -> ExtractedRFQ:
    rows = ingest.read_sheet(path)
    hi = next((i for i, r in enumerate(rows) if {"quantity", "description"} <= set(_map_header(r)) or
               ("quantity" in _map_header(r) and len(_map_header(r)) >= 3)), None)
    if hi is None:
        return _failed(rfq_id, cid, "no header row found")
    cols = _map_header(rows[hi])
    get = lambda r, k: (str(r[cols[k]]).strip() if k in cols and cols[k] < len(r) and r[cols[k]] not in (None, "") else None)
    lines = []
    for r in rows[hi + 1:]:
        pn, desc, qty, unit, note = (get(r, k) for k in ("part_number", "description", "quantity", "unit", "note"))
        if not (pn or desc or qty):
            continue
        if not pn and not qty:  # free text under the table (delivery notes etc.)
            continue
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
            line=len(lines) + 1, as_written=" | ".join(str(v) for v in r if v not in (None, "")),
            part_number=pn, description=desc, quantity=q, unit=unit.upper() if unit else None,
            flags=flags, note=note))
    return ExtractedRFQ(rfq_id=rfq_id, customer_id=cid, lines=lines)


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
            rows = ingest.read_sheet(path)
            cid = ingest.find_customer_id("\n".join(" ".join(str(c) for c in r if c) for r in rows[:5]))
            return _xlsx(path, rfq_id, cid)
        text = ingest.read_text(path)
        cid = ingest.find_customer_id(text)
        if ext == ".pdf":
            return _pdf(text, rfq_id, cid)
        return ExtractedRFQ.model_validate(
            {"rfq_id": rfq_id, "customer_id": cid, "lines": [l.model_dump() for l in _llm_lines(text)]})
    except Exception as e:  # never crash the pipeline
        return _failed(rfq_id, cid, f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    print(json.dumps(extract(sys.argv[1]).model_dump(), indent=2))
