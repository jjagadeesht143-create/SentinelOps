"""Safe fix-proposal rules for the offline Fixer provider (Phase 3).

Safety contract:
- A unified diff is produced ONLY when the failing source line was actually
  retrieved AND the change is a mechanical, evidence-based edit (currently:
  a missing colon terminating a compound-statement header). The diff is
  computed in memory with :mod:`difflib`; no file is ever written.
- For every other category the proposal carries a clearly labelled
  suggested fix in words, with ``proposed_diff=None``. Values, names, and
  code are never invented when evidence is unavailable.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class FixDraft:
    affected_file: str | None
    affected_line: int | None
    problem_description: str
    suggested_fix: str
    change_explanation: str
    proposed_diff: str | None
    suggested_tests: list[str]

    @property
    def diff_available(self) -> bool:
        return self.proposed_diff is not None


_HEADER_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?P<kw>def|if|elif|else|for|while|class|try|except|finally|with)\b"
    r"(?P<rest>[^:#\n]*)$"
)

_BASE_TESTS = [
    "Re-run the failing scenario (or re-upload its log) and confirm the original exception no longer occurs.",
    "Run the existing test suite (pytest) and confirm no previously passing test now fails.",
]


def _unified_diff(display_path: str, original: list[str], modified: list[str]) -> str:
    diff = difflib.unified_diff(
        original,
        modified,
        fromfile=f"a/{display_path}",
        tofile=f"b/{display_path}",
        lineterm="",
        n=3,
    )
    return "\n".join(diff) + "\n"


def _missing_colon_diff(snippet, source_lines: list[str] | None) -> str | None:
    """Return a colon-insertion diff when the failing line reliably needs one."""
    if snippet is None or source_lines is None:
        return None
    idx = snippet.target_line - 1
    if idx < 0 or idx >= len(source_lines):
        return None
    line = source_lines[idx]
    m = _HEADER_RE.match(line)
    if not m:
        return None
    rest = m.group("rest")
    # Refuse ambiguous headers: unbalanced parens, line continuation, or a
    # trailing comment/comma mean a colon is not a certain fix.
    if rest.count("(") != rest.count(")") or rest.rstrip().endswith(("\\", ",", "(")):
        return None
    modified = list(source_lines)
    modified[idx] = line.rstrip() + ":"
    return _unified_diff(snippet.file, source_lines, modified)


def _entity(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text or "")
    return m.group(1) if m else None


def build_fix(*, diagnosis, snippet, source_lines) -> FixDraft:
    """Build a fix draft from a persisted diagnosis-like object.

    ``diagnosis`` needs: category, error_type, root_cause, explanation,
    affected_file, affected_line. ``snippet`` is a SourceSnippet or None.
    """
    category = diagnosis.category
    error_type = diagnosis.error_type
    root_cause = diagnosis.root_cause
    affected_file = snippet.file if snippet else None
    affected_line = snippet.target_line if snippet else diagnosis.affected_line
    loc = f"{affected_file} line {affected_line}" if affected_file and affected_line else (
        f"line {affected_line}" if affected_line else "an unknown location"
    )
    problem = f"{error_type} at {loc}: {root_cause}"
    if len(problem) > 400:
        problem = problem[:397] + "..."

    tests = list(_BASE_TESTS)
    diff: str | None = None

    if category == "syntax_error":
        diff = _missing_colon_diff(snippet, source_lines)
        if diff:
            suggested = (
                f"Suggested fix (human review required): add the missing ':' at the end of "
                f"the compound statement at {loc}, as shown in the proposed diff. "
                "This proposal has not been applied or verified."
            )
            change = (
                "The retrieved failing line is a compound-statement header without its "
                "terminating colon, which is exactly what the parser reported. Adding the "
                "colon is the minimal mechanical correction; no logic is changed."
            )
            tests.insert(0, f"Import or run the module containing {loc} and confirm it parses without SyntaxError.")
        else:
            suggested = (
                f"Suggested fix (no reliable diff available; human review required): inspect "
                f"the syntax around {loc} — check for unbalanced brackets, a missing colon, "
                "or inconsistent indentation near the reported line."
            )
            change = "No mechanical edit could be derived reliably from the retrieved source, so no diff was fabricated."
    elif category == "undefined_name":
        name = _entity(r"The name '([^']+)'", root_cause)
        who = f"'{name}'" if name else "the undefined name"
        suggested = (
            f"Suggested fix (no diff proposed; human review required): ensure {who} is "
            f"defined — assigned, imported, or passed as a parameter — before its use at "
            f"{loc}, and check for a spelling mismatch with an existing definition. "
            "SentinelOps does not invent an initial value for it."
        )
        change = "The diagnosis shows a use-before-definition. The correct definition and value depend on intent, so a human must supply them; no code was generated."
        tests.insert(0, f"Re-run the code path through {loc} and confirm {who} resolves without NameError.")
    elif category == "missing_dependency":
        module = _entity(r"The module '([^']+)'", root_cause)
        who = f"'{module}'" if module else "the missing module"
        suggested = (
            f"Suggested fix (environment change, not a code edit; human review required): "
            f"install {who} into the Python environment that runs this code, or correct "
            "the import if the module name is misspelled. No source diff is proposed."
        )
        change = "The failure is an unavailable dependency in the environment, not a defect in the referenced source line, so editing source would not fix it."
        tests.insert(0, f"Start the application (or import the module) and confirm {who} imports successfully.")
    elif category == "missing_file":
        path = _entity(r"The file '([^']+)'", root_cause)
        who = f"'{path}'" if path else "the referenced file"
        suggested = (
            f"Suggested fix (no diff proposed; human review required): make {who} "
            "available at the expected path, or correct the path the program builds "
            "(check relative-vs-absolute path and working directory assumptions)."
        )
        change = "The program referenced a file that does not exist at runtime. Whether to create the file or fix the path is an operational decision, so no code was generated."
    elif category == "missing_key":
        key = _entity(r"key '([^']+)'", root_cause)
        who = f"'{key}'" if key else "the missing key"
        suggested = (
            f"Suggested fix (no diff proposed; human review required): ensure the mapping "
            f"contains {who} before the lookup at {loc}, or handle its absence "
            "deliberately if the key is optional. Check the data producer for renamed or nested keys."
        )
        change = "The lookup assumed a key the data did not contain. Supplying the key or tolerating its absence is a data-contract decision for a human."
    elif category == "unknown":
        suggested = (
            "Suggested fix (insufficient evidence; human investigation required): no "
            "reliable fix can be proposed from the available diagnosis. Start from the "
            "exception line and last traceback frame in the diagnosis evidence, reproduce "
            "the failure, and diagnose again with the source file available if possible."
        )
        change = "The Phase 2 diagnosis could not establish a root cause, so proposing code changes would be fabrication. None were generated."
    else:
        suggested = (
            f"Suggested fix (no diff proposed; human review required): address the root "
            f"cause at {loc} — {root_cause} Review the retrieved source context in the "
            "diagnosis evidence and make the smallest change that removes that cause."
        )
        change = f"For category '{category}' no mechanical edit can be derived reliably from the evidence, so the proposal describes the needed change in words instead of fabricating a diff."

    if snippet is None and category != "unknown":
        change += " The referenced source file was not retrieved, so no diff could be produced."

    return FixDraft(
        affected_file=affected_file,
        affected_line=affected_line,
        problem_description=problem,
        suggested_fix=suggested,
        change_explanation=change,
        proposed_diff=diff,
        suggested_tests=tests,
    )
