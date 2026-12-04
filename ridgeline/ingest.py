"""File readers + deterministic customer lookup. No LLM here."""
import csv
import re
import subprocess
from pathlib import Path

import openpyxl

_SUFFIX = re.compile(r"(co|inc|llc|corp|company)$")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def read_text(path: str) -> str:
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        return subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True, check=True).stdout
    return p.read_text(errors="replace")


def read_sheets(path: str) -> list[list[list]]:
    """All worksheets, each as a list of rows."""
    wb = openpyxl.load_workbook(path, data_only=True)
    return [[list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets]


def find_customer_id(text: str, customers_csv: str = "data/customers.csv") -> str | None:
    """Sender domain label or company name in text; None unless exactly one customer matches."""
    with open(customers_csv, newline="") as f:
        customers = list(csv.DictReader(f))
    m = re.search(r"^From:.*?@([\w.-]+)", text, re.M | re.I)
    label = _norm(m.group(1).split(".")[0]) if m else ""
    body = _norm(text)
    hits = set()
    for c in customers:
        name = _SUFFIX.sub("", _norm(c["name"]))
        if label and len(label) >= 4 and (name.startswith(label) or label.startswith(name)):
            hits.add(c["customer_id"])
        elif name in body:
            hits.add(c["customer_id"])
    return hits.pop() if len(hits) == 1 else None
