"""python run.py [rfq_dir]  -> writes outputs/<rfq_id>.json for every RFQ. Exit 1 if any extraction failed."""
import sys
from pathlib import Path

from ridgeline.pipeline import run_all

if __name__ == "__main__":
    run_all(*(sys.argv[1:2] or ["data/rfqs"]))
    failed = [p.stem for p in Path("outputs").glob("*.json") if "extraction_failed" in p.read_text()]
    if failed:
        print("EXTRACTION FAILED:", ", ".join(failed), file=sys.stderr)
        sys.exit(1)
