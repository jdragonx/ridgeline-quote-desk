"""python run.py  -> writes outputs/<rfq_id>.json for every RFQ in data/rfqs."""
import sys
from ridgeline.pipeline import run_all

if __name__ == "__main__":
    run_all(*(sys.argv[1:2] or ["data/rfqs"]))
