"""Orchestration: extract -> match -> needs_review -> outputs/<rfq_id>.json."""
import json
from pathlib import Path

from .schema import INFO_FLAGS, THRESHOLD, ExtractedRFQ, OutputLine, OutputRFQ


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
        review = (m.ridgeline_part_number is None or m.confidence < threshold
                  or l.quantity is None or bool(set(flags) - INFO_FLAGS))
        lines.append(OutputLine(line=l.line, as_written=l.as_written, quantity=l.quantity,
                                unit=l.unit, ridgeline_part_number=m.ridgeline_part_number,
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
