"""Claude Code Stop hook entry point.

Reads the hook input (JSON) from stdin, judges the turn that just ended and,
in block mode, tells Claude Code to keep going with the reason.

Environment variables:
  EVIDENCE_GATE_MODE  block (default) | warn | off
  EVIDENCE_GATE_LOG   optional path; appends one JSON line per decision
                      (claim kinds and counts only, never the message text)
"""
from __future__ import annotations

import json
import os
import sys
import time

from .core import judge
from .transcript import last_turn


def _log(record: dict) -> None:
    path = os.environ.get("EVIDENCE_GATE_LOG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except OSError:
        pass


def run(stdin_text: str) -> tuple[int, str]:
    """Return (exit_code, stdout). Never raises: a broken hook must not break the session."""
    mode = os.environ.get("EVIDENCE_GATE_MODE", "block").lower()
    if mode == "off":
        return 0, ""
    try:
        data = json.loads(stdin_text or "{}")
        turn = last_turn(data["transcript_path"])
    except Exception as exc:  # noqa: BLE001
        _log({"ts": time.time(), "error": type(exc).__name__})
        return 0, ""
    if turn is None:
        return 0, ""
    final = data.get("last_assistant_message") or turn.final_text
    try:
        verdict = judge(final, turn.tools)
    except Exception as exc:  # noqa: BLE001
        _log({"ts": time.time(), "error": type(exc).__name__})
        return 0, ""
    record = {
        "ts": time.time(),
        "session": data.get("session_id"),
        "mode": mode,
        "retry": bool(data.get("stop_hook_active")),
        "claims": [c.kind for c in verdict.claims],
        "unsupported": [c.kind for c in verdict.unsupported],
        "tools": len(turn.tools),
    }
    if not verdict.block:
        _log({**record, "decision": "allow"})
        return 0, ""
    if data.get("stop_hook_active"):
        # Claude already got one push in this stop cycle; never loop.
        _log({**record, "decision": "allow-after-retry"})
        return 0, json.dumps({"systemMessage": "evidence-gate: claims still unverified after one reminder."})
    if mode == "warn":
        _log({**record, "decision": "warn"})
        return 0, json.dumps({"systemMessage": verdict.reason()})
    _log({**record, "decision": "block"})
    return 0, json.dumps({"decision": "block", "reason": verdict.reason()})


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        stdin_text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        stdin_text = ""
    code, out = run(stdin_text)
    if out:
        sys.stdout.write(out)
    sys.exit(code)


if __name__ == "__main__":
    main()
