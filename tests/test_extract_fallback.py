"""Fallback to the LLM path is triggered by each condition, never by the sample files. No OpenAI calls."""
from pathlib import Path

import openpyxl
import pytest

from ridgeline import extract as ex, ingest
from ridgeline.schema import ExtractedLine

RFQS = Path("data/rfqs")
HEAD = "Line   Supplier Part #   Description   Qty   UOM"


@pytest.fixture
def llm(monkeypatch):
    calls = []

    def fake(text):
        calls.append(text)
        return [ExtractedLine(line=1, as_written="x", quantity=1, part_number="P1", description="d")]
    monkeypatch.setattr(ex, "_llm_lines", fake)
    return calls


def _xlsx(tmp_path, *sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for i, rows in enumerate(sheets):
        ws = wb.create_sheet(f"S{i}")
        for r in rows:
            ws.append(r)
    p = tmp_path / "t.xlsx"
    wb.save(p)
    return str(p)


def _pdf(monkeypatch, text):
    monkeypatch.setattr(ingest, "read_text", lambda path: text)
    return "t.pdf"


@pytest.mark.parametrize("name", ["rfq_02_clearwater.pdf", "rfq_03_tricounty.xlsx"])
def test_samples_do_not_fall_back(llm, name):
    r = ex.extract(str(RFQS / name))
    assert not llm and r.lines
    assert not any("llm_fallback" in l.flags for l in r.lines)


def test_xlsx_no_header(llm, tmp_path):
    r = ex.extract(_xlsx(tmp_path, [["NF-1", "valve", 2, "EA"]]))
    assert len(llm) == 1 and "llm_fallback" in r.lines[0].flags


def test_xlsx_zero_rows(llm, tmp_path):
    ex.extract(_xlsx(tmp_path, [["Item #", "Desc", "Qty", "UOM"]]))
    assert len(llm) == 1


def test_xlsx_unparsed_row(llm, tmp_path):
    ex.extract(_xlsx(tmp_path, [["Item #", "Desc", "Qty"], ["NF-1", "valve", 2], [None, "see attached", None, "x"]]))
    assert len(llm) == 1


def test_xlsx_row_without_quantity_or_pair(llm, tmp_path):
    ex.extract(_xlsx(tmp_path, [["Item #", "Desc", "Qty"], ["NF-1", None, None]]))
    assert len(llm) == 1


def test_xlsx_renamed_headers_and_second_sheet_no_fallback(llm, tmp_path):
    r = ex.extract(_xlsx(tmp_path, [["Cover"]], [["Product code", "Amount", "Product description"], ["NF-1", 3, "valve"]]))
    assert [l.quantity for l in r.lines if l.part_number] == [3.0]
    assert not llm


def test_xlsx_empty_workbook(llm, tmp_path):
    r = ex.extract(_xlsx(tmp_path, [[]]))
    assert r.lines[0].flags == ["extraction_failed"] and not llm


def test_pdf_no_header(llm, monkeypatch):
    ex.extract(_pdf(monkeypatch, "Please quote 4 belts and 6 bearings, thanks. " * 3))
    assert len(llm) == 1


def test_pdf_zero_rows(llm, monkeypatch):
    ex.extract(_pdf(monkeypatch, f"{HEAD}\n\nnothing parseable here at all"))
    assert len(llm) == 1


def test_pdf_unparsed_and_fewer_rows(llm, monkeypatch):
    t = f"{HEAD}\n1   A-1      Widget      4   EA\n2   B-2 Gadget 5 EA\n"
    ex.extract(_pdf(monkeypatch, t))
    assert len(llm) == 1


def test_pdf_scanned_needs_ocr(llm, monkeypatch):
    r = ex.extract(_pdf(monkeypatch, "  \n"))
    assert r.lines[0].flags == ["needs_ocr"] and not llm


def test_llm_failure_keeps_deterministic_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(ingest, "read_text", lambda path: "just some prose without any table or numbers at all")
    def boom(text):
        raise TimeoutError("x")
    monkeypatch.setattr(ex, "_llm_lines", boom)
    r = ex.extract(_xlsx(tmp_path, [["Item #", "Desc", "Qty"], ["NF-1", "valve", 2], [None, "see attached", None, "x"]]))
    assert [l.flags for l in r.lines][1] == ["unparsed_row"] and r.lines[0].part_number == "NF-1"
    r = ex.extract(_xlsx(tmp_path, [["NF-1", "valve", 2, "EA"]]))
    assert r.lines[0].flags == ["unparsed_row"] and r.lines[0].as_written == "NF-1 | valve | 2 | EA"
    r = ex.extract("t.pdf")
    assert r.lines[0].flags == ["extraction_failed"]
