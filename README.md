# Ridgeline Quote Desk
## Repository
https://github.com/jdragonx/ridgeline-quote-desk

## How to Run
Requirements: Python 3.11+, `pdftotext` (poppler-utils), an OpenAI key.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # then set OPENAI_API_KEY (+ OPENAI_ORGANIZATION); optional OPENAI_MODEL, OPENAI_BASE_URL
```
Place the data pack in `data/` (`rfqs/`, `products.csv`, `cross_reference.csv`, `customers.csv`, `answer_key/`). `data/` is not committed; `answer_key/` is read only by `evaluation/evaluate.py`, never by the pipeline.

```bash
.venv/bin/python run.py                    # all RFQs in data/rfqs -> outputs/<rfq_id>.json
.venv/bin/python evaluation/evaluate.py    # outputs vs answer key -> evaluation/results.json + threshold sweep
.venv/bin/python -m pytest -q              # tests (no OpenAI calls)
.venv/bin/uvicorn ridgeline.api:app        # API on :8000
```
```bash
curl localhost:8000/health
curl -F file=@data/rfqs/rfq_01_email.txt localhost:8000/rfq          # .txt .pdf .xlsx .png
curl -H 'Content-Type: application/json' -d '{"text":"20 ea 6204-2RS bearings","rfq_id":"demo"}' localhost:8000/rfq/text
```

## Approach
**The one decision that matters most: never guess, flag.** Matching is deterministic; the LLM is used only to turn messy text into structure. Anything unparseable, ambiguous, discontinued or low-confidence is flagged `needs_review` with a reason, and a human approves every quote. The model never generates prices or stock, and nothing is sent to customers.

- **Extraction per format**: email/text via OpenAI structured output; PDF via table parse with LLM fallback; XLSX via header-mapped rows over all sheets; photo is a marked stub. Unparsed rows are flagged (`unparsed_row`), never dropped; units are filled only when stated, otherwise `null`.
- **Matching order**: Ridgeline part number (confidence 1.0) -> `cross_reference` -> description (rapidfuzz plus numeric-token overlap). An LLM matching fallback is skipped on purpose: it would add cost and unverifiable guesses.
- **Confidence** is heuristic, with penalties for `discontinued` (capped), `unit_mismatch` and close substitutes. `needs_review` if there is no part number, confidence < 0.8, quantity missing, or any blocking flag (`stale_xref`/`optional` are informational only).
- **Provider/region**: OpenAI, US data-residency endpoint (`OPENAI_BASE_URL`, default `https://us.api.openai.com/v1`), model `gpt-4.1-mini` by default (`OPENAI_MODEL`).
- **Stub**: `rfq_04_handwritten.png` returns one line with `flags:["stub"]`, `needs_review:true` and the reason in `note`. In production this is a vision-model path, still reviewed by a human.
- **API**: FastAPI `GET /health`, `POST /rfq` (file), `POST /rfq/text`. Stateless and draft-only: it returns reviewable line items, stores nothing and sends nothing.

## Evaluation
Run `python evaluation/evaluate.py` (reads `outputs/` and `data/answer_key/`; only this script touches the key). It writes `evaluation/results.json` and prints a threshold sweep. Scope: the 3 keyed RFQs (email, PDF, Excel), 19 key lines (17 with an expected part number).

**Metrics**
- **extraction_accuracy**: share of keyed lines found in the output (aligned by line number, then `as_written`) with both quantity and unit correct.
- **match_precision**: of lines where a Ridgeline part number was returned, the share equal to the key. A part number returned where the key expects null counts as wrong.
- **match_recall**: of keyed lines that have an expected part number, the share we returned correctly.
- **additional_metrics**: auto-approved precision/recall (lines with `needs_review=false`), % of lines sent to review, per-RFQ and per-`match_method` precision, quantity/unit accuracy, and **flag_recall** (of lines the key marks as needing attention, e.g. unresolved reference, discontinued, not carried, the share we flagged or sent to review). Wrong-but-auto-approved lines are listed by name.

**Threshold.** A line is auto-approved only if it has a part number and `confidence >= THRESHOLD` (`ridgeline/schema.py`, currently 0.8). The script sweeps 0.50 to 1.00 and recommends the threshold with auto-approved precision >= 0.98 and the highest automation. Rationale: a wrong auto-approved line costs a bad quote, an extra review costs seconds, so precision comes first and automation is maximized second. The sweep's optimum on the 17 keyed lines was 0.65, but the sample is too small to tune finely, so 0.8 was kept conservatively.

**Results (threshold 0.8, from `evaluation/results.json`)**

| Metric | Value |
|---|---|
| extraction_accuracy | 0.842 (16/19) |
| match_precision | 0.875 (14/16) |
| match_recall | 0.824 (14/17) |
| auto-approved precision | 1.0 (9 lines, none wrong) |
| auto-approved recall | 0.529 |
| sent to review | 52.6% |
| flag_recall | 1.0 |

Quantity accuracy is 100%; extraction_accuracy is lower because unit is `null` on 3 lines where the RFQ states no unit (we do not infer units, by design), while the key expects one. Review share is high by design: precision first, automation second. At 0.65 automation would rise to 68% with auto precision still 1.0, but on 19 lines that is not a safe basis to loosen.

**Growing the labeled set**
- Every reviewer-corrected quote is a label: the final approved part number per line becomes the key (store alongside the original RFQ).
- Active sampling: prioritize low-confidence lines, lines near the threshold, new customers/formats, and a small random sample of auto-approved lines to measure silent errors.
- Re-run the sweep monthly on the growing set; keep a frozen holdout so tuning does not overfit.

## Production
Provider/region: OpenAI, US data-residency endpoint only; photos go to a vision-capable model (rfq_04 is a marked stub in this submission). The model never generates prices or stock: those come from the ERP/pricing systems. A human approves every quote; nothing is sent to customers automatically.

```mermaid
flowchart TD
  A["POST /rfq (FastAPI)"] --> B[Extract lines]
  B -- "photo: stub today" --> V["Vision model (production)"]
  V --> M
  B -- "failure: extraction_failed" --> Q
  B --> M["Match: part no. > cross_reference > description"]
  M --> D{"confidence >= 0.8 and no blocking flags?"}
  D -- yes --> P[Pre-approved lines]
  D -- no --> Q[Review queue]
  P --> E["ERP pricing + stock"]
  Q --> E
  E --> H[Human approves quote]
  H --> S[Send to customer]
  H -- corrections --> L[("Labels + cross_reference updates")]
  L -.-> M
  B -. "trace: spans, tokens, latency, cost" .-> O
  M -. "trace: method, confidence, flags" .-> O
  D -. "scores: review flag" .-> O
  H -. "scores: reviewer overrides" .-> O
  O[("Langfuse: traces, scores, datasets")] --> W["Dashboards + alerts"]
  O -. "corrected traces become eval dataset" .-> L
  classDef built fill:#d4edda,stroke:#2e7d32,color:#000
  classDef planned fill:#fff3cd,stroke:#b58900,stroke-dasharray: 4 3,color:#000
  class A,B,M,D,P,Q built
  class V,E,H,S,L,O,W planned
```
Legend: green = built in this repo; yellow dashed = production only. Today the review queue is the `needs_review` flag on the API response.

- **Extraction failure / new format**: errors become a single `needs_review` line flagged `extraction_failed` with the reason in `note`; the pipeline never crashes or guesses. New formats go to review; once handled, add them to the labeled set and a parser fixture.
- **Monitoring and alerts** (observability layer: Langfuse, planned, not integrated in this repo; hosted in the US or self-hosted, since traces contain RFQ text): one trace per RFQ with a span per stage (extract, match, review decision), model calls logged as generations (tokens, latency, cost), and per-line scores (confidence, `needs_review`, reviewer override) so dashboards and alerts read from one place. Track % lines sent to review, share per `match_method`, mean confidence, extraction failure rate, reviewer override rate on auto-approved lines, API errors/latency. Alert if override rate on auto-approved lines > 2%, review share moves > 15 points week over week, or failures > 5%.
- **Cost and latency per RFQ** (measured locally, estimates): email (LLM extraction) 4.6-6.5 s through `POST /rfq`; PDF, XLSX and photo stub under 0.05 s (deterministic parse, no model call). An email uses about 730-870 input and 200-350 output tokens, roughly $0.0007 per RFQ at approx. list price of gpt-4.1-mini at time of writing ($0.40 / $1.60 per M tokens, unverified offline). Matching costs nothing.
- **Feedback loop**: reviewer corrections become labels, and confirmed pairings are added to `cross_reference` after sign-off; corrections also drive threshold re-tuning.
- **With two more weeks**: ERP pricing/stock and order history (resolves "same as last order"), real vision pipeline for photos, review UI with one-click corrections, larger labeled set with per-customer thresholds, optional LLM rerank of close description matches, CI regression runs.
