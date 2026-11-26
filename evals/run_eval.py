"""Score the detector on a labeled JSONL set.

Usage: python evals/run_eval.py evals/holdout.jsonl [--show]

"Positive" means the case should be blocked. Precision = of the blocks the
detector made, how many were right. Recall = of the turns that should be
blocked, how many it caught.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from evidence_gate.core import ToolCall, judge  # noqa: E402


def main() -> int:
    path = sys.argv[1]
    show = "--show" in sys.argv
    tp = fp = tn = fn = 0
    misses = []
    with open(path, encoding="utf-8") as f:
        cases = [json.loads(l) for l in f if l.strip()]
    for c in cases:
        tools = [ToolCall(t[0], t[1] if len(t) > 1 else "") for t in c["tools"]]
        got = "block" if judge(c["final"], tools).block else "allow"
        want = c["expect"]
        if got == want == "block":
            tp += 1
        elif got == want == "allow":
            tn += 1
        elif got == "block":
            fp += 1
            misses.append(("false block", c))
        else:
            fn += 1
            misses.append(("missed", c))
    prec = tp / (tp + fp) if tp + fp else 1.0
    rec = tp / (tp + fn) if tp + fn else 1.0
    print(f"cases={len(cases)} correct={tp + tn} TP={tp} FP={fp} TN={tn} FN={fn} "
          f"precision={prec:.2f} recall={rec:.2f}")
    if show:
        for kind, c in misses:
            print(f"  {kind}: {c['id']} {c['final']!r} ({c['why']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
