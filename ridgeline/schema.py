"""Shared contract. Output JSON must match BRIEF.md / the challenge schema."""
from typing import Literal, Optional
from pydantic import BaseModel, Field

MatchMethod = Literal["ridgeline_part_number", "cross_reference", "description", "llm"]

THRESHOLD = 0.8  # needs_review if confidence < THRESHOLD (tuned in evaluation)
INFO_FLAGS = {"stale_xref", "optional", "unit_inferred", "llm_fallback"}  # informational: do not force review on their own


class ExtractedLine(BaseModel):
    """Output of extraction (no matching yet)."""
    line: int
    as_written: str
    quantity: Optional[float] = None
    unit: Optional[str] = None          # normalized upper-case: EA, BX, CS, PK, PR...
    part_number: Optional[str] = None   # any part-number-looking token (RL..., competitor, mfr)
    description: Optional[str] = None
    competitor: Optional[str] = None    # if the RFQ states the source supplier
    flags: list[str] = Field(default_factory=list)
    note: Optional[str] = None


class ExtractedRFQ(BaseModel):
    rfq_id: str                          # file name without extension
    customer_id: Optional[str] = None
    lines: list[ExtractedLine]


class Match(BaseModel):
    ridgeline_part_number: Optional[str] = None
    match_method: Optional[MatchMethod] = None
    confidence: float = 0.0
    flags: list[str] = Field(default_factory=list)   # e.g. discontinued, close_sub, pkg_qty_differs, ambiguous
    note: Optional[str] = None


class OutputLine(BaseModel):
    line: int
    as_written: str
    quantity: Optional[float] = None
    unit: Optional[str] = None
    ridgeline_part_number: Optional[str] = None
    match_method: Optional[MatchMethod] = None
    confidence: float = 0.0
    needs_review: bool = True
    flags: list[str] = Field(default_factory=list)
    note: Optional[str] = None


class OutputRFQ(BaseModel):
    rfq_id: str
    customer_id: Optional[str] = None
    lines: list[OutputLine]

# Function contracts:
#   ridgeline.extract.extract(path: str) -> ExtractedRFQ      (extraction worker)
#   ridgeline.match.match(line: ExtractedLine, customer_id: str|None) -> Match   (matching worker)
#   ridgeline.pipeline.run_all(rfq_dir, out_dir)  -> writes outputs/<rfq_id>.json  (orchestrator)
#   evaluation/evaluate.py: runs pipeline outputs vs data/answer_key, writes evaluation/results.json
