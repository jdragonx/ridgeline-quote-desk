import csv
from collections import Counter
from pathlib import Path

from ridgeline.match import match
from ridgeline.schema import THRESHOLD, ExtractedLine

DATA = Path(__file__).resolve().parent.parent / "data"


def rows(name):
    with open(DATA / name, newline="") as f:
        return list(csv.DictReader(f))


PRODUCTS = {r["part_number"]: r for r in rows("products.csv")}


def line(**kw):
    kw.setdefault("as_written", kw.get("part_number") or "x")
    return ExtractedLine(line=1, quantity=1, **kw)


def test_ridgeline_part_number_exact():
    pn = next(p for p, r in PRODUCTS.items() if r["status"] == "active")
    m = match(line(part_number=pn, unit=PRODUCTS[pn]["unit"]))
    assert m.ridgeline_part_number == pn
    assert m.match_method == "ridgeline_part_number" and m.confidence == 1.0


def test_known_cross_reference():
    xr = rows("cross_reference.csv")
    counts = Counter((r["competitor"], r["competitor_part_number"]) for r in xr)
    r = next(r for r in xr if counts[(r["competitor"], r["competitor_part_number"])] == 1
             and PRODUCTS.get(r["ridgeline_part_number"], {}).get("status") == "active")
    m = match(line(part_number=r["competitor_part_number"], competitor=r["competitor"]))
    assert m.match_method == "cross_reference"
    assert m.ridgeline_part_number == r["ridgeline_part_number"]
    assert 0 < m.confidence <= 1.0


def test_unknown_part_is_no_match():
    m = match(line(part_number="ZZZ-NOPE-99999", as_written="ZZZ-NOPE-99999 qqqq"))
    assert m.ridgeline_part_number is None
    assert "no_match" in m.flags


def test_discontinued_is_flagged_and_capped():
    pn = next(p for p, r in PRODUCTS.items() if r["status"] != "active")
    m = match(line(part_number=pn, unit=PRODUCTS[pn]["unit"]))
    assert m.ridgeline_part_number == pn
    assert "discontinued" in m.flags
    assert m.confidence < THRESHOLD  # capped below auto-approve so it goes to review
