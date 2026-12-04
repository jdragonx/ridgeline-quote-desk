# Ridgeline Quote Desk
## Repository
https://github.com/jdragonx/ridgeline-quote-desk

## How to Run
## Approach
## Evaluation
Run `python evaluation/evaluate.py` (reads `outputs/` and `data/answer_key/`; only this script touches the key). It writes `evaluation/results.json` and prints a threshold sweep. Scope: the 3 keyed RFQs (email, PDF, Excel), 19 lines.

**Metrics**
- **extraction_accuracy**: share of keyed lines found in the output (aligned by line number, then `as_written`) with both quantity and unit correct.
- **match_precision**: of lines where a Ridgeline part number was returned, the share equal to the key. A part number returned where the key expects null counts as wrong.
- **match_recall**: of keyed lines that have an expected part number, the share we returned correctly.
- **additional_metrics**: auto-approved precision/recall (lines with `needs_review=false`), % of lines sent to review, per-RFQ and per-`match_method` precision, quantity/unit accuracy, and **flag_recall** (of lines the key marks as needing attention, e.g. unresolved reference, discontinued, not carried, the share we flagged or sent to review). Wrong-but-auto-approved lines are listed by name.

**Threshold.** A line is auto-approved only if it has a part number and `confidence >= THRESHOLD` (`ridgeline/schema.py`, currently 0.8). The script sweeps 0.50 to 1.00 and recommends the threshold with auto-approved precision >= 0.98 and the highest automation. Rationale: a wrong auto-approved line costs a bad quote, an extra review costs seconds, so precision comes first and automation is maximized second. Results: `<fill after real run: precision / recall / auto precision / % to review / chosen threshold>`. With only 19 labeled lines the sweep is coarse, so treat the threshold as a starting point.

**Growing the labeled set**
- Every reviewer-corrected quote is a label: the final approved part number per line becomes the key (store alongside the original RFQ).
- Active sampling: prioritize low-confidence lines, lines near the threshold, new customers/formats, and a small random sample of auto-approved lines to measure silent errors.
- Re-run the sweep monthly on the growing set; keep a frozen holdout so tuning does not overfit.

## Production
Provider/region: OpenAI, US data-residency endpoints only; photos go to a vision-capable model (rfq_04 is a marked stub in this submission). The model never generates prices or stock: those come from the ERP/pricing systems. A human approves every quote; nothing is sent to customers automatically.

```mermaid
flowchart LR
  A[RFQ: email / PDF / Excel / photo] --> B[Extract lines]
  B --> C[Match: part no. > cross_reference > description > llm]
  C --> D{confidence >= threshold?}
  D -- yes --> E[Pre-approved line]
  D -- no / flagged --> F[Review queue]
  E --> G[Pricing + stock from ERP]
  F --> G
  G --> H[Human approves quote]
  H --> I[Send to customer]
  H -- corrections --> J[(Labels + cross_reference updates)]
  J --> C
```

- **Extraction failure / new format**: unparseable files or lines become a single `needs_review` item with a flag and note, never a guess. Unknown formats go to a "new format" queue; once a reviewer handles one, add it to the labeled set and a parser fixture.
- **Monitoring and alerts**: track % lines sent to review, share of lines per `match_method`, mean confidence, extraction failure rate, reviewer override rate on auto-approved lines, and API error/latency. Alert when override rate on auto-approved lines exceeds 2%, review share shifts more than 15 points week over week, or failures exceed 5%.
- **Cost and latency per RFQ**: `<fill after real run>`. Deterministic matching (part number, cross_reference) costs nothing; model calls are only for extraction and the description/llm fallback, so expect a few cents and seconds to under a minute per RFQ.
- **Feedback loop**: reviewer corrections are written back. A confirmed competitor-to-Ridgeline pairing is added to `cross_reference` (after review sign-off), and corrections feed the labeled set and threshold re-tuning.
- **With two more weeks**: ERP integration for pricing/stock and customer order history (resolves "same as last order"), real vision pipeline for photos, review UI with one-click corrections, larger labeled set with per-customer thresholds, and automated regression runs in CI.

