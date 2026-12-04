"""FastAPI service: POST an RFQ (file or text) -> draft line items with matches and review flags.
Nothing is sent to customers; every draft needs human approval. Run: uvicorn ridgeline.api:app"""
import re
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel

from .pipeline import process_file
from .schema import THRESHOLD, OutputRFQ

ALLOWED = {".txt", ".pdf", ".xlsx", ".png"}
MAX_BYTES = 10 * 1024 * 1024

app = FastAPI(title="Ridgeline Quote Desk", version="1.0")


class TextRFQ(BaseModel):
    text: str
    rfq_id: Optional[str] = None


def _run(data: bytes, filename: str) -> OutputRFQ:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(415, f"unsupported file type '{ext}'; allowed: {sorted(ALLOWED)}")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file too large (10 MB max)")
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(filename).stem) or "rfq"
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / f"{stem}{ext}"
        p.write_bytes(data)
        return process_file(str(p))


@app.get("/health")
def health():
    return {"status": "ok", "threshold": THRESHOLD}


@app.post("/rfq", response_model=OutputRFQ)
def rfq_file(file: UploadFile = File(...)):
    """Upload an RFQ file (.txt email, .pdf, .xlsx, .png)."""
    return _run(file.file.read(), file.filename or "rfq.txt")


@app.post("/rfq/text", response_model=OutputRFQ)
def rfq_text(body: TextRFQ):
    """Submit pasted RFQ email text."""
    if not body.text.strip():
        raise HTTPException(422, "text is empty")
    return _run(body.text.encode(), f"{body.rfq_id or 'rfq_text'}.txt")
