"""Orchestration: extract -> match -> needs_review -> outputs/<rfq_id>.json."""
import json
import re
from pathlib import Path

from .schema import INFO_FLAGS, THRESHOLD, ExtractedRFQ, OutputLine, OutputRFQ


_BARE_COUNT = re.compile(r"(?:^|\s)(?:x|×|qty:?)\s*\d+(?:\.\d+)?\s*$|^\s*\d+\s*(?:x|×)\s", re.I)


def _is_bare_count(text: str) -> bool:
    """'x 3' / 'qty 24' / '3 x PN' style: a count with no unit word."""
    if re.search(r"box|case|pack|pkg|pair|each|pcs?\b|dozen|roll|pail|bag|carton|usual", text or "", re.I):
        return False
    return bool(_BARE_COUNT.search(text or ""))


def build_output(rfq: ExtractedRFQ, threshold: float = THRESHOLD) -> OutputRFQ:
    from .match import match

    lines = []
    for l in rfq.lines:
        if "stub" in l.flags or "extraction_failed" in l.flags:
            lines.append(OutputLine(line=l.line, as_written=l.as_written, quantity=l.quantity,
                                    unit=l.unit, flags=l.flags, note=l.note, needs_review=True))
            continue
        m = match(l, rfq.customer_id)
        flags = list(dict.fromkeys(l.flags + m.flags))
        note = "; ".join(x for x in (l.note, m.note) if x) or None
        unit = l.unit
        if unit is None and m.ridgeline_part_number and l.quantity is not None:
            if "unit_unclear" in flags and _is_bare_count(l.as_written):
                flags.remove("unit_unclear")
            if "unit_unclear" not in flags and "vague_quantity" not in flags:
                from .match import catalog_unit
                cu = catalog_unit(m.ridgeline_part_number)
                if cu:
                    unit = cu
                    flags.append("unit_inferred")
        review = (m.ridgeline_part_number is None or m.confidence < threshold
                  or l.quantity is None or bool(set(flags) - INFO_FLAGS))
        lines.append(OutputLine(line=l.line, as_written=l.as_written, quantity=l.quantity,
                                unit=unit, ridgeline_part_number=m.ridgeline_part_number,
                                match_method=m.match_method, confidence=round(m.confidence, 3),
                                needs_review=review, flags=flags, note=note))
    return OutputRFQ(rfq_id=rfq.rfq_id, customer_id=rfq.customer_id, lines=lines)


def run_all(rfq_dir: str = "data/rfqs", out_dir: str = "outputs", threshold: float = THRESHOLD):
    from .extract import extract

    Path(out_dir).mkdir(exist_ok=True)
    for p in sorted(Path(rfq_dir).iterdir()):
        if p.suffix.lower() not in {".txt", ".pdf", ".xlsx", ".png"}:
            continue
        out = build_output(extract(str(p)), threshold)
        (Path(out_dir) / f"{out.rfq_id}.json").write_text(out.model_dump_json(indent=2))
        n = sum(l.needs_review for l in out.lines)
        print(f"{out.rfq_id}: {len(out.lines)} lines, {n} need review")


def process_file(path: str, threshold: float = THRESHOLD) -> OutputRFQ:
    """Single RFQ file -> reviewable draft (used by run_all and the API)."""
    from .extract import extract

    return build_output(extract(path), threshold)
