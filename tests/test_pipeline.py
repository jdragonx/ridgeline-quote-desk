import pytest

from ridgeline import pipeline
from ridgeline.schema import INFO_FLAGS, THRESHOLD, ExtractedLine, ExtractedRFQ, Match


def run(monkeypatch, line: ExtractedLine, m: Match):
    monkeypatch.setattr("ridgeline.match.match", lambda l, cid=None: m)
    return pipeline.build_output(ExtractedRFQ(rfq_id="t", lines=[line])).lines[0]


def L(**kw):
    return ExtractedLine(line=1, as_written="x", quantity=1, unit="EA", **kw)


def M(conf=0.95, pn="RL1", flags=()):
    return Match(ridgeline_part_number=pn, match_method="description", confidence=conf, flags=list(flags))


def test_confident_clean_line_auto(monkeypatch):
    assert run(monkeypatch, L(), M()).needs_review is False


def test_low_confidence_review(monkeypatch):
    assert run(monkeypatch, L(), M(conf=THRESHOLD - 0.01)).needs_review is True


def test_threshold_boundary_is_auto(monkeypatch):
    assert run(monkeypatch, L(), M(conf=THRESHOLD)).needs_review is False


def test_missing_quantity_review(monkeypatch):
    line = ExtractedLine(line=1, as_written="x", quantity=None, unit="EA")
    assert run(monkeypatch, line, M()).needs_review is True


def test_blocking_flag_review(monkeypatch):
    assert run(monkeypatch, L(), M(flags=["discontinued"])).needs_review is True


def test_no_part_number_review(monkeypatch):
    assert run(monkeypatch, L(), M(conf=0.0, pn=None)).needs_review is True


@pytest.mark.parametrize("flag", sorted(INFO_FLAGS))
def test_info_flags_only_do_not_force_review(monkeypatch, flag):
    out = run(monkeypatch, L(), M(flags=[flag]))
    assert out.needs_review is False and flag in out.flags


@pytest.mark.parametrize("flag", ["stub", "extraction_failed"])
def test_stub_and_failed_pass_through(monkeypatch, flag):
    def boom(*a, **k):
        raise AssertionError("matcher must not run")
    monkeypatch.setattr("ridgeline.match.match", boom)
    line = ExtractedLine(line=1, as_written="entire RFQ", flags=[flag], note="why")
    out = pipeline.build_output(ExtractedRFQ(rfq_id="t", lines=[line])).lines[0]
    assert out.needs_review is True and out.flags == [flag] and out.note == "why"
    assert out.ridgeline_part_number is None


def test_extractor_flags_merge_with_match_flags(monkeypatch):
    out = run(monkeypatch, L(flags=["optional"]), M(flags=["stale_xref"]))
    assert set(out.flags) == {"optional", "stale_xref"} and out.needs_review is False
