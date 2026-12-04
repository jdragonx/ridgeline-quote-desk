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


def _desc(pn):
    return PRODUCTS[pn]["description"]


def _active_xref_row():
    xr = rows("cross_reference.csv")
    counts = Counter(r["competitor_part_number"] for r in xr)
    return next(r for r in xr if counts[r["competitor_part_number"]] == 1
                and PRODUCTS.get(r["ridgeline_part_number"], {}).get("status") == "active"
                and not r["notes"])


def test_abbreviation_expansion_matches_catalog_description():
    pn = next(p for p, r in PRODUCTS.items() if "stainless" in r["description"].lower() and r["category"] == "Valves")
    q = _desc(pn).lower().replace("stainless steel", "ss")
    m = match(line(as_written=q, description=q))
    assert m.ridgeline_part_number == pn and m.match_method == "description" and m.confidence <= 0.85


def test_description_gibberish_prefers_no_match():
    m = match(line(as_written="flux capacitor deluxe", description="flux capacitor deluxe"))
    assert m.ridgeline_part_number is None and "no_match" in m.flags


def test_xref_description_disagreement_penalized():
    r = _active_xref_row()
    base = match(line(part_number=r["competitor_part_number"]))
    pn = r["ridgeline_part_number"]
    other = next(p for p, x in PRODUCTS.items() if x["category"] != PRODUCTS[pn]["category"])
    m = match(line(part_number=r["competitor_part_number"], description=_desc(other)))
    assert m.ridgeline_part_number == pn
    assert "description_disagrees" in m.flags and m.confidence <= base.confidence - 0.19


def test_xref_agreeing_description_not_penalized():
    r = _active_xref_row()
    m = match(line(part_number=r["competitor_part_number"], description=_desc(r["ridgeline_part_number"])))
    assert "description_disagrees" not in m.flags


def test_xref_without_description_unchanged():
    r = _active_xref_row()
    m = match(line(part_number=r["competitor_part_number"], as_written=r["competitor_part_number"]))
    assert "description_disagrees" not in m.flags


def test_discontinued_suggests_replacement_without_swapping():
    pn = next(p for p, r in PRODUCTS.items() if r["status"] != "active" and r["replaced_by"])
    m = match(line(part_number=pn))
    assert m.ridgeline_part_number == pn
    assert f"suggested replacement {PRODUCTS[pn]['replaced_by']} (needs approval)" in m.note
