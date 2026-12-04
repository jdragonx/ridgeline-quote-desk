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


def _real_pn():
    from ridgeline.match import _load
    return next(iter(_load()[0]))


def _unit_run(monkeypatch, line_kw, pn=None):
    pn = pn or _real_pn()
    kw = dict(as_written="x", quantity=1, unit=None); kw.update(line_kw)
    return run(monkeypatch, ExtractedLine(line=1, **kw), M(pn=pn, conf=0.95)), pn


def test_unit_inferred_from_catalog(monkeypatch):
    from ridgeline.match import catalog_unit
    out, pn = _unit_run(monkeypatch, dict(unit=None, quantity=3))
    assert out.unit == catalog_unit(pn) and "unit_inferred" in out.flags and out.needs_review is False


def test_unit_not_inferred_when_unclear_or_no_quantity(monkeypatch):
    out, _ = _unit_run(monkeypatch, dict(unit=None, quantity=3, flags=["unit_unclear"], as_written="we usually get boxes"))
    assert out.unit is None and "unit_inferred" not in out.flags and out.needs_review is True
    out, _ = _unit_run(monkeypatch, dict(unit=None, quantity=None))
    assert out.unit is None and "unit_inferred" not in out.flags


def test_bare_count_unit_unclear_dropped_and_inferred(monkeypatch):
    out, _ = _unit_run(monkeypatch, dict(unit=None, quantity=3, flags=["unit_unclear"], as_written="ABC-123 x 3"))
    assert out.unit is not None and "unit_unclear" not in out.flags and "unit_inferred" in out.flags


def test_stated_unit_kept(monkeypatch):
    out, _ = _unit_run(monkeypatch, dict(unit="CS", quantity=3))
    assert out.unit == "CS" and "unit_inferred" not in out.flags
