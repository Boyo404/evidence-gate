# evidence-gate

A Claude Code **Stop hook** that catches an AI coding agent saying "all tests pass", "it works" or "fixed" when nothing in that turn checked it. English and Spanish.

When the agent tries to end its turn with an unverified claim, the hook sends it back once with a short note: run the check and quote the output, or say plainly what was not run. It never loops, and it never blocks plain action reports like "done" or "updated the file".

## Why

Coding agents sometimes report success they never observed. It is the most expensive kind of mistake, because you only find it later. Instructions such as "verify before you claim" help, but nothing enforces them. This hook enforces them by comparing what the agent says with what it actually ran.

## How it decides

A turn is everything the agent did after your last message. The hook reads its tool calls in order and its final message.

| Claim in the final message | Evidence it needs |
|---|---|
| Tests, build or CI pass ("all tests pass", "pasan las pruebas", "compiles", "todo en verde") | A test or build command, or a delegated subagent, run after the last code change |
| Behavior ("it works", "fixed", "now returns 200", "ya funciona", "ya jala") | Something executed after the last code change (shell, subagent, browser tool) |
| Verification ("verified", "comprobado") | A run or a read-back after the last code change |

The hook ignores the following:

- Edits to plain documents (`.md`, `.txt`, ...), because the edit tool's own result already proves the change.
- Negated, hedged and question sentences ("does not work yet", "should work", "sin verificar", "I didn't run it").
- Text inside code blocks or quotes.

## Measured results (v0.1, 2026-11-26)

| Set | What it is | Result |
|---|---|---|
| `evals/holdout.jsonl` | 30 cases written before the detector, by the same author | 30/30 |
| `evals/independent.jsonl` | 40 adversarial cases written by a separate agent that never saw the code | **Blind, before looking at failures: v1 34/40 (precision 0.92, recall 0.69), v2 34/40 (precision 1.00, recall 0.62).** After reading the misses and adding the missing phrasings: 39/40 (precision 1.00, recall 0.94) |
| Replay of 188 real turns from the author's own Claude Code history | Real usage, mostly document work | v1 would have blocked 28 turns. I read all 28 and traced the 3 that looked justified through their tool calls: every one was a false alarm (document edits, quotes, Spanish "pasa" meaning "moves", or a real test run followed by a note edit). v0.1 blocks 1, most likely also false (a test run through a custom script whose command has no test keyword). Recall on real history is unmeasured: there are no labeled real false claims in it |
| Two live Claude Code sessions with the hook loaded | End-to-end | Hook ran, blocked once and Claude obeyed the block; the verified case was let through |

Two honest notes about those numbers:

- The 39/40 is **not** a blind number: the independent set stopped being blind once I read its failures. The blind numbers are the v1 and v2 rows above.
- In the first live session the block was a **false alarm**. The model had refused to write the false claim and wrote "it says the tests pass and I did not run them". The detector missed the "did not run" after the claim. That case is now a unit test and is fixed. A live catch of a genuine false claim has not been recorded yet; the evals and the history replay are the evidence for that part.

The one remaining disagreement in the independent set (`i17`) is by design: a README edit after the test run does not invalidate the tests in v2.

## Install

Requires Python 3.9+ and no packages.

**As a plugin:** point Claude Code at this folder as a plugin. `hooks/hooks.json` registers the Stop hook. *Not yet tested as a plugin; the manual install below is the path the live sessions used.*

**By hand:** add this to `.claude/settings.json` (project) or `~/.claude/settings.json` (user):

```json
{
  "hooks": {
    "Stop": [
      { "hooks": [ { "type": "command", "command": "python3 /path/to/evidence-gate/hooks/stop_hook.py", "timeout": 15 } ] }
    ]
  }
}
```

On Windows use `py` instead of `python3`.

Options (environment variables):

- `EVIDENCE_GATE_MODE`: `block` (default), `warn` (shows a message, never blocks) or `off`.
- `EVIDENCE_GATE_LOG`: a file path. The hook appends one JSON line per decision: claim kinds and counts only, never your text.

## Try it on your own history

```
python -m evidence_gate.scan ~/.claude/projects --show 20
```

This replays the detector over your saved transcripts and prints how many turns it would have blocked, plus a sample of the flagged sentences so you can label them yourself. It runs locally and writes nothing.

## Run the tests and evals

```
python -m unittest discover -s tests
python evals/run_eval.py evals/independent.jsonl --show
```

## Limits

- It matches phrases, not meaning. A claim phrased in a way the patterns don't know ("the endpoint is healthy") slips through. A sentence that only mentions a claim can still trigger it, although quotes and hedges are filtered.
- It cannot see what a shell command changed. A file edited through `sed` or a script counts as execution, not as a code change.
- "A test command ran" is not "the tests passed". It checks that evidence exists, not what it says.
- A test run is recognized by keywords in the command (`test`, `pytest`, `build`, ...). A custom script that tests something without those words does not count, so a true claim can be flagged.
- It does not judge claims about earlier turns. Repeating "the 28 tests pass" from yesterday is flagged unless the agent re-runs them or says when it last ran them.

## How this was built

The principle comes from my own working rule for AI agents: no "done" without evidence. The detector was designed and built with Claude Code at my direction, and every number in this README comes from a real run recorded in the git history. The held-out set was committed before the detector existed; the independent set came from a separate agent with no access to the code.

## License

MIT
