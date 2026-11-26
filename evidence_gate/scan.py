"""Replay the detector over saved Claude Code transcripts.

Usage: python -m evidence_gate.scan <dir-or-file> [--show N] [--seed S]

Prints how many turns made claims and how many would have been blocked. With
--show, prints a random sample of N flagged sentences for manual labeling.
Everything stays on your machine; nothing is written.
"""
from __future__ import annotations

import glob
import os
import random
import sys
from collections import Counter

from .core import judge
from .transcript import read_entries, split_turns


def main(argv: list[str]) -> int:
    target = argv[0]
    show = int(argv[argv.index("--show") + 1]) if "--show" in argv else 0
    seed = int(argv[argv.index("--seed") + 1]) if "--seed" in argv else 0
    files = [target] if os.path.isfile(target) else glob.glob(os.path.join(target, "**", "*.jsonl"), recursive=True)
    turns = with_text = with_claims = blocked = 0
    kinds: Counter = Counter()
    flagged = []
    for path in files:
        try:
            ts = split_turns(read_entries(path))
        except OSError:
            continue
        for t in ts:
            turns += 1
            if not t.final_text.strip():
                continue
            with_text += 1
            v = judge(t.final_text, t.tools)
            if v.claims:
                with_claims += 1
            if v.block:
                blocked += 1
                for c in v.unsupported:
                    kinds[c.kind] += 1
                flagged.append((path, v))
    print(f"files={len(files)} turns={turns} turns_with_final_text={with_text} "
          f"turns_with_claims={with_claims} would_block={blocked} "
          f"({blocked / with_text:.1%} of turns with text)" if with_text else "no turns")
    print("unsupported claim kinds:", dict(kinds))
    if show:
        random.Random(seed).shuffle(flagged)
        for path, v in flagged[:show]:
            for c in v.unsupported:
                print(f"[{c.kind}] {c.sentence[:220]}")
            print("---")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
