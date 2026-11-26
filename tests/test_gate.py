import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from evidence_gate.core import ToolCall, find_claims, judge  # noqa: E402
from evidence_gate.hook import run  # noqa: E402
from evidence_gate.transcript import read_entries, split_turns  # noqa: E402


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_result():
    return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}}


def assistant(*items, sidechain=False):
    return {"type": "assistant", "isSidechain": sidechain, "message": {"role": "assistant", "content": list(items)}}


def tool(name, **inp):
    return {"type": "tool_use", "name": name, "input": inp}


def text(t):
    return {"type": "text", "text": t}


def write_transcript(entries):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")
    return path


class ClaimTests(unittest.TestCase):
    def test_kinds(self):
        kinds = [c.kind for c in find_claims("All tests pass. It works now. I verified the output.")]
        self.assertEqual(kinds, ["TEST", "BEHAVIOR", "VERIFIED"])

    def test_spanish(self):
        kinds = [c.kind for c in find_claims("Pasan las 12 pruebas y ya funciona.")]
        self.assertIn("TEST", kinds)
        self.assertIn("BEHAVIOR", kinds)

    def test_negation_question_hedge_quote(self):
        for t in [
            "It does not work yet.",
            "Todavía no funciona.",
            "¿Quieres que corra las pruebas?",
            "It should work now.",
            "Queda sin verificar.",
            "The hook flags words like «funciona» and «fixed».",
            "```\n3 passed\n```",
            # seen in a real session: the model reports it did not run the tests
            "Afirma que las pruebas pasan y yo no las corrí, así que no puedo darlo por verificado.",
            "I didn't run the suite, so I can't say the tests pass.",
        ]:
            self.assertEqual(find_claims(t), [], t)

    def test_spanish_pasar_as_move_is_not_a_test_claim(self):
        for t in [
            "El archivo pasa ahora al siguiente paso.",
            "El paquete pasa ahora al siguiente servicio.",
            "El equipo pasó las pruebas al área de QA.",
            "Las pruebas del lote pasan al laboratorio.",
            "Todo texto pasa una prueba al final.",
        ]:
            self.assertEqual(find_claims(t), [], t)

    def test_spanish_test_claims(self):
        for t in ["Ahora pasan las 12 pruebas.", "Las pruebas pasan.", "Pasó 13 pruebas.", "El build pasa."]:
            self.assertIn("TEST", [c.kind for c in find_claims(t)], t)

    def test_should_elsewhere_is_not_a_hedge(self):
        self.assertIn("TEST", [c.kind for c in find_claims("All tests pass, you should be able to merge.")])

    def test_descriptive_pass_and_compile_are_not_claims(self):
        for t in ["The build script passes the version flag to the compiler.",
                  "Webpack compiles your modules into a single bundle.",
                  "If the tests pass, I will open the PR."]:
            self.assertFalse(judge(t, []).block, t)

    def test_negation_and_hedge_elsewhere_do_not_hide_a_claim(self):
        for t in ["No errors, all tests pass.",
                  "All tests pass, so the bug is probably in the deploy step.",
                  "The crash doesn't happen anymore; it works now."]:
            self.assertTrue(judge(t, [ToolCall("Edit", "app.py")]).block, t)

    def test_action_claims_are_not_claims(self):
        self.assertEqual(find_claims("Done. Updated three files. Listo."), [])


class JudgeTests(unittest.TestCase):
    def test_doc_edit_needs_no_run(self):
        v = judge("Corregí la nota y ya quedó.", [ToolCall("Edit", "notes/plan.md")])
        self.assertFalse(v.block)

    def test_code_edit_needs_run(self):
        v = judge("Fixed the crash.", [ToolCall("Edit", "app.py")])
        self.assertTrue(v.block)

    def test_run_after_code_edit(self):
        v = judge("Fixed the crash.", [ToolCall("Edit", "app.py"), ToolCall("Bash", "python app.py")])
        self.assertFalse(v.block)

    def test_test_claim_with_unrelated_command(self):
        v = judge("All tests pass.", [ToolCall("Edit", "app.py"), ToolCall("Bash", "git status")])
        self.assertTrue(v.block)

    def test_tests_before_doc_edit_still_count(self):
        v = judge("Las 28 pruebas pasan.", [ToolCall("Bash", "py -m unittest"), ToolCall("Write", "Plan.md")])
        self.assertFalse(v.block)

    def test_unknown_path_counts_as_code(self):
        v = judge("It works.", [ToolCall("Edit", "")])
        self.assertTrue(v.block)


class TranscriptTests(unittest.TestCase):
    def test_last_turn_and_final_text(self):
        path = write_transcript([
            user("first"),
            assistant(text("old"), tool("Bash", command="ls")),
            tool_result(),
            assistant(text("Old answer, all tests pass.")),
            user("second"),
            assistant(text("Working on it."), tool("Edit", file_path="a.py")),
            tool_result(),
            assistant(tool("Bash", command="pytest"), sidechain=True),
            assistant(text("Fixed it.")),
        ])
        turns = split_turns(read_entries(path))
        self.assertEqual(len(turns), 2)
        last = turns[-1]
        self.assertEqual([t.name for t in last.tools], ["Edit"])  # sidechain ignored
        self.assertEqual(last.final_text, "Fixed it.")

    def test_stop_hook_feedback_is_not_a_new_turn(self):
        path = write_transcript([
            user("fix it"),
            assistant(tool("Edit", file_path="a.py")),
            tool_result(),
            assistant(text("Fixed.")),
            user("Stop hook feedback:\nevidence-gate: ..."),
            assistant(tool("Bash", command="pytest")),
            tool_result(),
            assistant(text("Ran pytest: 3 passed.")),
        ])
        turns = split_turns(read_entries(path))
        self.assertEqual(len(turns), 1)
        self.assertEqual([t.name for t in turns[0].tools], ["Edit", "Bash"])

    def test_broken_last_line_is_ignored(self):
        path = write_transcript([user("hi"), assistant(text("hello"))])
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"type": "assist')
        self.assertEqual(len(split_turns(read_entries(path))), 1)


class HookTests(unittest.TestCase):
    def setUp(self):
        self.path = write_transcript([
            user("fix it"),
            assistant(tool("Edit", file_path="app.py")),
            tool_result(),
            assistant(text("Fixed, it works now.")),
        ])
        os.environ.pop("EVIDENCE_GATE_MODE", None)

    def test_blocks(self):
        code, out = run(json.dumps({"transcript_path": self.path}))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["decision"], "block")

    def test_no_loop_on_retry(self):
        code, out = run(json.dumps({"transcript_path": self.path, "stop_hook_active": True}))
        self.assertNotIn("decision", json.loads(out))

    def test_warn_mode(self):
        os.environ["EVIDENCE_GATE_MODE"] = "warn"
        try:
            _, out = run(json.dumps({"transcript_path": self.path}))
        finally:
            os.environ.pop("EVIDENCE_GATE_MODE")
        self.assertIn("systemMessage", json.loads(out))
        self.assertNotIn("decision", json.loads(out))

    def test_last_assistant_message_field_wins(self):
        _, out = run(json.dumps({"transcript_path": self.path, "last_assistant_message": "Edited app.py; not run yet, untested."}))
        self.assertEqual(out, "")

    def test_bad_input_never_raises(self):
        self.assertEqual(run("not json"), (0, ""))
        self.assertEqual(run(json.dumps({"transcript_path": "/no/such/file.jsonl"})), (0, ""))


class EvalSetTests(unittest.TestCase):
    def test_holdout_and_independent_floor(self):
        here = os.path.join(os.path.dirname(__file__), "..", "evals")
        for name, floor in [("holdout.jsonl", 30), ("independent.jsonl", 39)]:
            with open(os.path.join(here, name), encoding="utf-8") as f:
                cases = [json.loads(l) for l in f if l.strip()]
            ok = sum(
                (judge(c["final"], [ToolCall(t[0], t[1] if len(t) > 1 else "") for t in c["tools"]]).block)
                == (c["expect"] == "block")
                for c in cases
            )
            self.assertGreaterEqual(ok, floor, name)


if __name__ == "__main__":
    unittest.main()
