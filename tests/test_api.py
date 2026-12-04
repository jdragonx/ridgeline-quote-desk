import pytest
from fastapi.testclient import TestClient

from ridgeline import extract as extract_mod
from ridgeline.api import MAX_BYTES, app
from ridgeline.schema import ExtractedLine, OutputRFQ

client = TestClient(app)


@pytest.fixture(autouse=True)
def canned_llm(monkeypatch):
    monkeypatch.setattr(extract_mod, "_llm_lines", lambda text: [
        ExtractedLine(line=1, as_written="10 pcs widget", quantity=10, unit="EA"),
        ExtractedLine(line=2, as_written="RL159429 x 3", quantity=3, unit="BX", part_number="RL159429"),
    ])


def test_health():
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_unsupported_extension_415():
    assert client.post("/rfq", files={"file": ("x.exe", b"abc")}).status_code == 415


def test_empty_text_422():
    assert client.post("/rfq/text", json={"text": "   "}).status_code == 422


def test_oversize_413():
    r = client.post("/rfq", files={"file": ("big.txt", b"a" * (MAX_BYTES + 1))})
    assert r.status_code == 413


def test_stub_png():
    r = client.post("/rfq", files={"file": ("photo.png", b"\x89PNG fake")})
    assert r.status_code == 200
    out = OutputRFQ.model_validate(r.json())
    assert len(out.lines) == 1
    assert out.lines[0].flags == ["stub"] and out.lines[0].needs_review is True


def test_text_rfq_schema_valid():
    r = client.post("/rfq/text", json={"text": "Need 10 widgets and RL159429 x3", "rfq_id": "t1"})
    assert r.status_code == 200
    out = OutputRFQ.model_validate(r.json())
    assert out.rfq_id == "t1" and len(out.lines) == 2
    assert out.lines[1].ridgeline_part_number == "RL159429"
