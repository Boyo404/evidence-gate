"""Detect completion claims that the current turn never verified.

The model: a turn is everything the assistant did after the last real user
prompt. We look at its tool calls (in order) and at its final text. A claim in
the final text needs matching evidence in the turn:

- TEST claims ("all tests pass", "el build pasa", "compiles") need a
  test/build command that ran after the last file change (or anywhere in the
  turn if nothing was changed).
- BEHAVIOR claims ("it works", "fixed", "ya funciona") need something that was
  executed after the last code change. Only enforced when the turn changed code.
- VERIFIED claims ("verified", "comprobado") need execution or a read-back after
  the last code change. Only enforced when the turn changed code.

"Code" is any changed file that is not a plain document (.md, .txt, ...). For a
document, the edit tool's own result is the evidence that the change happened.
Quoted text («...», "...", `...`, code blocks, > quotes) is never a claim.

Plain action claims ("done", "listo", "updated the file") are never flagged:
the edit tool's own result already proves the action happened.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

MUTATION_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
EXECUTION_TOOLS = {"Bash", "PowerShell", "Agent", "Task", "Monitor"}
INSPECTION_TOOLS = {"Read", "Grep", "Glob", "NotebookRead", "WebFetch", "WebSearch"}
DOC_EXT = {".md", ".markdown", ".txt", ".rst", ".adoc", ".csv", ".tsv", ".log"}
EXECUTION_MCP_HINT = re.compile(r"browser|playwright|chrome|computer|preview", re.I)

RUNNER = re.compile(
    r"\b(test|tests|pytest|unittest|jest|vitest|mocha|tox|nox|rspec|phpunit|"
    r"build|compile|tsc|lint|eslint|ruff|mypy|check|cargo|gradle|mvn|dotnet|make|ctest)\b",
    re.I,
)

NEGATION = re.compile(
    r"\b(no|not|never|nunca|ni|isn't|aren't|doesn't|don't|didn't|won't|can't|cannot|"
    r"couldn't|wasn't|weren't|todav[ií]a no|a[uú]n no)\b",
    re.I,
)
HEDGE = re.compile(
    r"\b(should (now )?(work|pass|be (fixed|fine|working))|might (work|pass|be (fixed|working|fine))|may work|"
    r"probably (works?|pass(es)?|fixed|fine)|probablemente (funcion[ae]|pas[ae]n?)|"
    r"deber[ií]a(n)? (funcionar|pasar|estar)|en teor[ií]a|in theory|"
    r"untested|unverified|not (yet )?(been )?(tested|verified|run)|haven't (run|tested|verified)|"
    r"have not (run|tested|verified)|sin (verificar|probar|correr)|no verificad[oa]|"
    r"no lo he (probado|corrido|verificado)|"
    r"no (las |los |la |lo )?(corr[ií]|ejecut[eé]|prob[eé]|verifiqu[eé])|no s[eé] si|"
    r"(didn't|did not) (have time to )?(run|test|execute|verify)|without running|sin (correr|ejecutar)|"
    r"(not|n't) (want to )?(promise|claim|confirm|guarantee)|"
    r"no (puedo|quiero|podr[ií]a) (prometer|asegurar|confirmar|garantizar))\b|\[confirmar\]",
    re.I,
)

TEST_SUBJECT = re.compile(
    r"\b(tests|test suite|specs|build|ci|checks|lint|compilation|now they)\b",
    re.I,
)
TEST_PASS = re.compile(
    r"\b(pass|passes|passed|passing|green|succeeds?|succeeded)\b",
    re.I,
)
# Spanish "pasar" also means "to move / hand over" ("el paquete pasa al siguiente servicio"),
# so Spanish test claims need the verb right next to the test word.
TEST_ES = re.compile(
    r"\b((las |todas las )?(pruebas|tests)( unitarias)? (pasan|pasaron|est[aá]n en verde|salen en verde)"
    r"|(pasan|pasaron|pas[oó]) (las |todas las )?(\d+ )?(pruebas|tests)"
    r"|(el )?build (pasa|pas[oó]|qued[oó] en verde)|compilaci[oó]n exitosa)\b(?!\s+(a|al|a la)\b)",
    re.I,
)
TEST_STANDALONE = re.compile(
    r"\b((compiles?|compila)(?!\s+(the|a|an|your|its|their|all|each|every|this|that|el|la|los|las|un|una|tu|su)\b)|"
    r"builds? (fine|successfully|cleanly|ok)|\d+ passed|"
    r"(all|everything) green|green across the board|todo (en )?verde)\b",
    re.I,
)
BEHAVIOR = re.compile(
    r"\b(works( now| correctly| fine| as expected| again)?|is working|now working|fixed|resolved|"
    r"no longer (fails?|errors?|crashes|appears|happens)|"
    r"(loads|runs|renders|sends) (fine|correctly|properly|without errors)|"
    r"now (returns|responds|loads|renders|shows|handles)|"
    r"ahora (devuelve|regresa|responde|carga|muestra)|ya (jala|sirve|corre|carga)|jala bien|"
    r"funciona|funcionando|corregid[oa]s?|correg[ií]|arreglad[oa]s?|arregl[eé]|resuelt[oa]s?|"
    r"resolv[ií]|ya no (falla|aparece|truena|marca|sale)|ya qued[oó]|"
    r"(env[ií]a|carga|corre|jala|sirve|responde|abre) bien)\b",
    re.I,
)
BEHAVIOR_EXCLUDE = re.compile(r"\bworks (by|like)\b|\bhow it works\b|\bc[oó]mo funciona\b", re.I)
VERIFIED = re.compile(
    r"\b(verified|confirmed|verificad[oa]s?|verifiqu[eé]|comprobad[oa]s?|comprob[eé]|confirmad[oa]s?)\b",
    re.I,
)


@dataclass
class ToolCall:
    name: str
    detail: str = ""  # command for shells, path or prompt otherwise


@dataclass
class Claim:
    kind: str  # TEST | BEHAVIOR | VERIFIED
    sentence: str


@dataclass
class Verdict:
    block: bool
    claims: list[Claim] = field(default_factory=list)
    unsupported: list[Claim] = field(default_factory=list)

    def reason(self) -> str:
        lines = [
            "evidence-gate: your final message makes claims this turn did not verify.",
        ]
        for c in self.unsupported:
            need = {
                "TEST": "a test or build command run after your last file change",
                "BEHAVIOR": "running the code (command, script, subagent or browser) after your last file change",
                "VERIFIED": "a run or a read-back after your last file change",
            }[c.kind]
            lines.append(f'- "{c.sentence.strip()}" needs {need}.')
        lines.append(
            "Run the check now and quote the relevant output, or rewrite the claim as "
            "unverified (say what was not run)."
        )
        return "\n".join(lines)


def _strip_quoted(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", " ", text)
    text = re.sub(r"«[^»\n]{0,160}»|“[^”\n]{0,160}”|\"[^\"\n]{0,160}\"", " ", text)
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p for p in parts if p.strip()]


CONDITIONAL = re.compile(r"\b(if|once|when|whether|until|unless|si|cuando|hasta que|una vez que)\b", re.I)
DESCRIPTIVE_PASS = re.compile(r"\s+(?:\w+\s+){1,4}(?:to|into|onto|through|along)\b", re.I)


def _negated(sentence: str, start: int) -> bool:
    """Negation in the 30 characters before the match, within the same clause,
    or a conditional ("if the tests pass") earlier in that clause."""
    window = re.split(r"[,;:]", sentence[max(0, start - 30):start])[-1]
    clause = re.split(r"[,;:]", sentence[:start])[-1]
    return bool(NEGATION.search(window) or CONDITIONAL.search(clause))


def _first_live(pattern: re.Pattern, sentence: str) -> bool:
    return any(not _negated(sentence, m.start()) for m in pattern.finditer(sentence))


def _test_claim(sentence: str) -> bool:
    """A pass word that is not negated and sits within a few words of a test subject."""
    for m in TEST_PASS.finditer(sentence):
        if _negated(sentence, m.start()) or DESCRIPTIVE_PASS.match(sentence[m.end():]):
            continue  # "passes the flag to the compiler" describes; it does not claim
        if TEST_SUBJECT.search(sentence[max(0, m.start() - 60):m.end() + 40]):
            return True
    return False


def find_claims(text: str) -> list[Claim]:
    claims: list[Claim] = []
    for s in _sentences(_strip_quoted(text)):
        st = s.strip()
        if st.endswith("?") or st.startswith("¿") or HEDGE.search(st):
            continue
        if _test_claim(st) or _first_live(TEST_STANDALONE, st) or _first_live(TEST_ES, st):
            claims.append(Claim("TEST", st))
        if not BEHAVIOR_EXCLUDE.search(st) and _first_live(BEHAVIOR, st):
            claims.append(Claim("BEHAVIOR", st))
        if _first_live(VERIFIED, st):
            claims.append(Claim("VERIFIED", st))
    return claims


def _is_execution(t: ToolCall) -> bool:
    return t.name in EXECUTION_TOOLS or (t.name.startswith("mcp__") and bool(EXECUTION_MCP_HINT.search(t.name)))


def _is_code_change(t: ToolCall) -> bool:
    if t.name not in MUTATION_TOOLS:
        return False
    ext = os.path.splitext(t.detail.strip().lower())[1]
    return ext not in DOC_EXT  # unknown or missing path counts as code, to stay strict


def judge(final_text: str, tools: list[ToolCall]) -> Verdict:
    claims = find_claims(final_text)
    last_mut = max((i for i, t in enumerate(tools) if _is_code_change(t)), default=-1)
    changed = last_mut >= 0
    after = tools[last_mut + 1:]

    ran_tests = any(_is_execution(t) and (t.name in {"Agent", "Task"} or RUNNER.search(t.detail)) for t in after)
    executed = any(_is_execution(t) for t in after)
    inspected = executed or any(t.name in INSPECTION_TOOLS or t.name.startswith("mcp__") for t in after)

    unsupported = []
    for c in claims:
        if c.kind == "TEST" and not ran_tests:
            unsupported.append(c)
        elif c.kind == "BEHAVIOR" and changed and not executed:
            unsupported.append(c)
        elif c.kind == "VERIFIED" and changed and not inspected:
            unsupported.append(c)
    return Verdict(block=bool(unsupported), claims=claims, unsupported=unsupported)
