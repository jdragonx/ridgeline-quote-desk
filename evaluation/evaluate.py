"""Evaluate pipeline outputs against data/answer_key (the ONLY code allowed to read the key).

Usage: python evaluation/evaluate.py [--outputs outputs] [--key data/answer_key] [--results evaluation/results.json]
"""
import argparse, json, os, re, sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ridgeline.schema import THRESHOLD, OutputRFQ  # noqa: E402

RFQS = ["rfq_01_email", "rfq_02_clearwater", "rfq_03_tricounty"]
PRECISION_TARGET = 0.98


def norm(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def align(key_lines, out_lines):
    """Pair each key line with an output line: by line number, else by as_written, else None."""
    by_no = {l["line"]: l for l in out_lines}
    by_txt = {norm(l["as_written"]): l for l in out_lines}
    used, pairs = set(), []
    for k in key_lines:
        o = by_no.get(k["line"])
        if o is None or (norm(o["as_written"]) != norm(k["as_written"]) and norm(k["as_written"]) in by_txt):
            o = by_txt.get(norm(k["as_written"]), o)
        if o is not None and id(o) in used:
            o = None
        if o is not None:
            used.add(id(o))
        pairs.append((k, o))
    return pairs


def ratio(n, d):
    return round(n / d, 4) if d else None


def load(args):
    rows = []  # (rfq, key_line, out_line|None)
    for rid in RFQS:
        key = json.load(open(os.path.join(args.key, rid + ".json")))
        p = os.path.join(args.outputs, rid + ".json")
        out = OutputRFQ.model_validate_json(open(p).read()).model_dump() if os.path.exists(p) else {"lines": []}
        for k, o in align(key["lines"], out["lines"]):
            rows.append((rid, k, o))
    return rows


def correct(k, o):
    return o is not None and o["ridgeline_part_number"] is not None and o["ridgeline_part_number"] == k["expected_part_number"]


def metrics(rows, thr=None):
    """thr=None: use the pipeline's own needs_review; else auto = has part number and confidence >= thr."""
    def auto(o):
        if o is None or o["ridgeline_part_number"] is None:
            return False
        return (not o["needs_review"]) if thr is None else o["confidence"] >= thr
    returned = [(k, o) for _, k, o in rows if o and o["ridgeline_part_number"]]
    keyed = [(k, o) for _, k, o in rows if k["expected_part_number"]]
    au = [(k, o) for _, k, o in rows if auto(o)]
    n_ok = sum(correct(k, o) for k, o in returned)
    a_ok = sum(correct(k, o) for k, o in au)
    k_ok = sum(correct(k, o) for k, o in keyed)
    ak_ok = sum(correct(k, o) for k, o in keyed if auto(o))
    return {
        "match_precision": ratio(n_ok, len(returned)),
        "match_recall": ratio(k_ok, len(keyed)),
        "auto_precision": ratio(a_ok, len(au)) if au else 1.0,
        "auto_recall": ratio(ak_ok, len(keyed)),
        "automation_rate": ratio(len(au), len(rows)),
        "pct_sent_to_review": ratio(len(rows) - len(au), len(rows)),
        "n_lines": len(rows), "n_returned": len(returned), "n_auto": len(au),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outputs", default="outputs")
    ap.add_argument("--key", default="data/answer_key")
    ap.add_argument("--results", default="evaluation/results.json")
    args = ap.parse_args()
    rows = load(args)

    # extraction: line found + quantity and unit correct
    ext_ok = sum(1 for _, k, o in rows if o and o["quantity"] == k["quantity"] and norm(o["unit"]) == norm(k["unit"]))
    qty_ok = sum(1 for _, k, o in rows if o and o["quantity"] == k["quantity"])
    unit_ok = sum(1 for _, k, o in rows if o and norm(o["unit"]) == norm(k["unit"]))
    missing = sum(1 for _, _, o in rows if o is None)
    extraction = ratio(ext_ok, len(rows))

    cur = metrics(rows)
    at_thr = metrics(rows, THRESHOLD)

    # sweep
    sweep = []
    for t in [round(0.5 + 0.05 * i, 2) for i in range(11)]:
        m = metrics(rows, t)
        sweep.append({"threshold": t, **{x: m[x] for x in ("auto_precision", "auto_recall", "automation_rate", "pct_sent_to_review")}})
    ok = [s for s in sweep if s["auto_precision"] >= PRECISION_TARGET]
    best = max(ok, key=lambda s: (s["automation_rate"], s["threshold"])) if ok else None
    suggested = best["threshold"] if best else None

    # per RFQ / per method
    per_rfq = {}
    for rid in RFQS:
        r = [x for x in rows if x[0] == rid]
        per_rfq[rid] = {"extraction_accuracy": ratio(sum(1 for _, k, o in r if o and o["quantity"] == k["quantity"] and norm(o["unit"]) == norm(k["unit"])), len(r)), **metrics(r)}
    meth = defaultdict(lambda: [0, 0])
    for _, k, o in rows:
        if o and o["ridgeline_part_number"]:
            m = meth[o["match_method"] or "unknown"]
            m[0] += 1
            m[1] += correct(k, o)
    per_method = {m: {"n": n, "precision": ratio(c, n)} for m, (n, c) in meth.items()}

    # flag recall: lines the key says need human attention (null part / any flag) must end up needs_review
    attn = [(k, o) for _, k, o in rows if k["flags"] or not k["expected_part_number"]]
    flag_hit = sum(1 for k, o in attn if o is not None and (o["needs_review"] or o["flags"]))
    review_hit = sum(1 for k, o in attn if o is not None and o["needs_review"])
    unsafe = [(r, k["line"]) for r, k, o in rows if o and o["ridgeline_part_number"] and not correct(k, o) and not o["needs_review"]]

    results = {
        "threshold": THRESHOLD,
        "extraction_accuracy": extraction,
        "match_precision": cur["match_precision"],
        "match_recall": cur["match_recall"],
        "additional_metrics": {
            "auto_approved_precision": cur["auto_precision"],
            "auto_approved_recall": cur["auto_recall"],
            "pct_sent_to_review": cur["pct_sent_to_review"],
            "quantity_accuracy": ratio(qty_ok, len(rows)),
            "unit_accuracy": ratio(unit_ok, len(rows)),
            "lines_missing_from_output": missing,
            "flag_recall": ratio(flag_hit, len(attn)),
            "needs_review_recall_on_flagged": ratio(review_hit, len(attn)),
            "wrong_but_auto_approved": [f"{r}#{n}" for r, n in unsafe],
            "metrics_at_configured_threshold": at_thr,
            "per_rfq": per_rfq,
            "per_match_method": per_method,
            "threshold_sweep": sweep,
            "suggested_threshold": suggested,
        },
    }
    json.dump(results, open(args.results, "w"), indent=2)

    print(f"extraction={extraction} precision={cur['match_precision']} recall={cur['match_recall']} "
          f"auto_p={cur['auto_precision']} auto_r={cur['auto_recall']} review%={cur['pct_sent_to_review']} flag_recall={results['additional_metrics']['flag_recall']}")
    print("\nthr   auto_prec auto_rec automation review%")
    for s in sweep:
        print(f"{s['threshold']:<5} {s['auto_precision']!s:<9} {s['auto_recall']!s:<8} {s['automation_rate']!s:<10} {s['pct_sent_to_review']}")
    print(f"\nconfigured THRESHOLD={THRESHOLD}; suggested={suggested} (auto precision >= {PRECISION_TARGET}, max automation)")
    if suggested is not None and suggested != THRESHOLD:
        print("NOTE: sweep suggests changing ridgeline/schema.py THRESHOLD")
    if unsafe:
        print("WRONG but auto-approved:", unsafe)


if __name__ == "__main__":
    main()
