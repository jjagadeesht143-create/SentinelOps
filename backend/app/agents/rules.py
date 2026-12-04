"""Deterministic root-cause rules for the offline Diagnoser provider.

Each rule inspects the error type/message and returns a root-cause
hypothesis (category, cause, explanation, checks, base confidence).
The provider then adjusts confidence with evidence bonuses (traceback
frames, retrieved source snippets). No code is generated or patched —
rules only explain and suggest checks for a human.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class RuleResult:
    category: str
    root_cause: str
    explanation: str
    base_confidence: float
    entity: str | None  # key value extracted from the message (name/module/key/...)
    suggested_checks: list[str]


def _loc(ctx) -> str:
    if ctx.frames:
        f = ctx.frames[-1]
        return f" at {f.file} line {f.line}" + (f" in {f.function}" if f.function else "")
    return ""


def _name_error(ctx) -> RuleResult | None:
    if ctx.error_type != "NameError":
        return None
    m = re.search(r"name ['\"]([^'\"]+)['\"] is not defined", ctx.error_message)
    name = m.group(1) if m else None
    cause = (
        f"The name '{name}' was referenced before any value was assigned to it."
        if name else "A name was referenced before any value was assigned to it."
    )
    return RuleResult(
        category="undefined_name",
        root_cause=cause,
        explanation=(
            f"Python raised NameError{_loc(ctx)}: the interpreter reached a use of "
            f"'{name or 'a variable'}' but found no assignment, import, parameter, or "
            "built-in with that name in scope at that point."
        ),
        base_confidence=0.72,
        entity=name,
        suggested_checks=[
            f"Check whether '{name}' is assigned before its first use{_loc(ctx)}." if name else "Check whether the variable is assigned before its first use.",
            "Check for a spelling difference between the assignment and the use.",
            "Check whether an assignment exists only inside a branch, loop, or function that did not run.",
        ],
    )


def _missing_dependency(ctx) -> RuleResult | None:
    if ctx.error_type not in {"ModuleNotFoundError", "ImportError"}:
        return None
    m = re.search(r"No module named ['\"]?([\w.]+)", ctx.error_message)
    module = m.group(1) if m else None
    top = module.split(".")[0] if module else None
    return RuleResult(
        category="missing_dependency",
        root_cause=(
            f"The module '{module}' could not be imported because it is not available in this Python environment."
            if module else "An import failed because a module is not available in this Python environment."
        ),
        explanation=(
            f"The import{_loc(ctx)} failed: Python searched the installed packages and "
            f"sys.path but could not find '{module or 'the requested module'}'."
        ),
        base_confidence=0.74,
        entity=module,
        suggested_checks=[
            f"Check whether '{top}' is installed in the environment that ran the code." if top else "Check whether the package is installed in the environment that ran the code.",
            "Check whether the import runs under a different virtual environment than the one where the package was installed.",
            f"Check the spelling of '{module}' and whether it needs a different install name." if module else "Check the module spelling.",
        ],
    )


def _type_error(ctx) -> RuleResult | None:
    if ctx.error_type != "TypeError":
        return None
    msg = ctx.error_message
    return RuleResult(
        category="type_mismatch",
        root_cause=f"An operation received a value of an unexpected type: {msg}",
        explanation=(
            f"Python raised TypeError{_loc(ctx)}. This happens when operands or "
            "arguments have incompatible types, an object is used as if it were a "
            "different kind of value, or a call passes the wrong number/kind of arguments."
        ),
        base_confidence=0.68,
        entity=None,
        suggested_checks=[
            "Check the actual runtime types of the operands/arguments at the failing line.",
            "Check whether a value expected to be a number, string, list, or mapping is a different type (for example text read from input or a file).",
            "Check the call against the function signature for missing, extra, or misnamed arguments.",
        ],
    )


def _value_error(ctx) -> RuleResult | None:
    if ctx.error_type != "ValueError":
        return None
    m = re.search(r"invalid literal for (\w+)\(\) with base \d+: ['\"]([^'\"]*)", ctx.error_message)
    if m:
        func, raw = m.groups()
        return RuleResult(
            category="invalid_value",
            root_cause=f"The text '{raw}' was converted with {func}() but is not a valid {func} value.",
            explanation=(
                f"The conversion{_loc(ctx)} received '{raw}', which cannot be parsed as "
                f"a number by {func}(). The input likely came from user input, a file, or "
                "another external source without validation."
            ),
            base_confidence=0.70,
            entity=raw,
            suggested_checks=[
                f"Check where the value '{raw}' comes from and what formats are accepted.",
                "Check whether empty, whitespace-padded, or non-numeric text can reach the conversion.",
            ],
        )
    return RuleResult(
        category="invalid_value",
        root_cause=f"A value had the right type but an unacceptable content: {ctx.error_message}",
        explanation=f"Python raised ValueError{_loc(ctx)}: the argument's value is outside the accepted range or format for the operation.",
        base_confidence=0.64,
        entity=None,
        suggested_checks=["Check the range/format constraints of the failing call and the actual value passed."],
    )


def _attribute_error(ctx) -> RuleResult | None:
    if ctx.error_type != "AttributeError":
        return None
    m = re.search(r"['\"]([^'\"]+)['\"] object has no attribute ['\"]([^'\"]+)", ctx.error_message)
    obj_type, attr = (m.group(1), m.group(2)) if m else (None, None)
    if obj_type == "NoneType":
        cause = f"Attribute '{attr}' was accessed on a value that is None."
        expl = (
            f"The code{_loc(ctx)} used '.{attr}' on None, which has no attributes. "
            "An earlier function or lookup that was expected to return an object "
            "returned None instead."
        )
    else:
        cause = f"A {obj_type or 'value'} has no attribute '{attr}'." if attr else f"An attribute access failed: {ctx.error_message}"
        expl = (
            f"The code{_loc(ctx)} accessed '.{attr}' on a {obj_type or 'value'}, but that "
            "kind of object does not provide it. The value may be of a different type "
            "than the code expects, or the attribute name may be misspelled."
        )
    return RuleResult(
        category="missing_attribute",
        root_cause=cause,
        explanation=expl,
        base_confidence=0.68,
        entity=attr,
        suggested_checks=[
            "Check the type of the object at the failing line and whether it should provide the attribute.",
            "If the object is None, check the earlier call or lookup that produced it.",
            f"Check the spelling of '{attr}'." if attr else "Check the attribute spelling.",
        ],
    )


def _key_error(ctx) -> RuleResult | None:
    if ctx.error_type != "KeyError":
        return None
    key = ctx.error_message.strip("'\"")
    return RuleResult(
        category="missing_key",
        root_cause=f"The mapping was accessed with key '{key}', which it does not contain.",
        explanation=(
            f"The lookup{_loc(ctx)} asked for key '{key}', but the dictionary/mapping "
            "had no such entry at runtime. The data source may be missing the key, "
            "use a different key name, or have unexpected casing/whitespace."
        ),
        base_confidence=0.70,
        entity=key or None,
        suggested_checks=[
            f"Check which keys the mapping actually contains where '{key}' is accessed.",
            "Check whether the data producer renamed, omitted, or nested the key.",
        ],
    )


def _index_error(ctx) -> RuleResult | None:
    if ctx.error_type != "IndexError":
        return None
    return RuleResult(
        category="index_out_of_range",
        root_cause="A sequence was indexed at a position that does not exist.",
        explanation=f"The index used{_loc(ctx)} was outside the sequence's current length, or the sequence was empty when the code expected at least one element.",
        base_confidence=0.70,
        entity=None,
        suggested_checks=["Check the sequence length and the index value at the failing line.", "Check whether the sequence can be empty or shorter than expected."],
    )


def _zero_division(ctx) -> RuleResult | None:
    if ctx.error_type != "ZeroDivisionError":
        return None
    return RuleResult(
        category="division_by_zero",
        root_cause="A division or modulo operation used zero as the divisor.",
        explanation=f"The divisor{_loc(ctx)} evaluated to 0. The value likely comes from a count, measurement, or input that can legitimately be zero when there is no data.",
        base_confidence=0.78,
        entity=None,
        suggested_checks=["Check where the divisor value comes from and whether zero/empty input is possible.", "Check whether the divisor is a computed count that is zero when a collection is empty."],
    )


def _file_not_found(ctx) -> RuleResult | None:
    if ctx.error_type != "FileNotFoundError":
        return None
    m = re.search(r"No such file or directory: ['\"]([^'\"]+)", ctx.error_message)
    path = m.group(1) if m else None
    return RuleResult(
        category="missing_file",
        root_cause=f"The file '{path}' does not exist at the path used by the program." if path else "A file path used by the program does not exist.",
        explanation=f"The open/read{_loc(ctx)} failed because the path does not resolve to an existing file from the program's working directory.",
        base_confidence=0.72,
        entity=path,
        suggested_checks=[
            f"Check whether '{path}' exists relative to the program's working directory." if path else "Check the path relative to the working directory.",
            "Check for relative-vs-absolute path assumptions and working-directory differences between runs.",
        ],
    )


def _syntax_error(ctx) -> RuleResult | None:
    if ctx.error_type not in {"SyntaxError", "IndentationError"}:
        return None
    return RuleResult(
        category="syntax_error",
        root_cause=f"The Python parser could not parse the source: {ctx.error_message}",
        explanation=f"The file containing the failing line{_loc(ctx)} is not valid Python, so the program failed before (or while) executing it. Usual causes are unbalanced brackets, a missing colon, or inconsistent indentation near the reported line.",
        base_confidence=0.74,
        entity=None,
        suggested_checks=["Check the reported line and the lines just above it for unbalanced brackets, missing colons, or mixed indentation.", "Check whether the file was truncated or generated with invalid content."],
    )


def _permission_error(ctx) -> RuleResult | None:
    if ctx.error_type != "PermissionError":
        return None
    return RuleResult(
        category="permission_denied",
        root_cause=f"The operating system denied access for the operation: {ctx.error_message}",
        explanation=f"The process{_loc(ctx)} lacked permission for the file or resource it tried to use, or the resource was locked by another process.",
        base_confidence=0.66,
        entity=None,
        suggested_checks=["Check file permissions and whether another process holds the file open.", "Check whether the process runs with a different user than the file owner."],
    )


def _external_failure(ctx) -> RuleResult | None:
    if ctx.error_type not in {"ConnectionError", "TimeoutError"} and "Timeout" not in ctx.error_type:
        return None
    return RuleResult(
        category="external_failure",
        root_cause=f"An external service or network operation failed: {ctx.error_message}",
        explanation=f"The operation{_loc(ctx)} depended on a network or external service that timed out or could not be reached.",
        base_confidence=0.55,
        entity=None,
        suggested_checks=["Check whether the external service is reachable from this machine.", "Check timeouts, ports, and proxy/firewall settings for the call."],
    )


def _assertion_error(ctx) -> RuleResult | None:
    if ctx.error_type != "AssertionError":
        return None
    return RuleResult(
        category="assertion_failure",
        root_cause=f"An assertion check failed: {ctx.error_message or 'an expected condition was false.'}",
        explanation=f"An assert{_loc(ctx)} evaluated to false, meaning an assumption the code makes about its state did not hold at runtime.",
        base_confidence=0.60,
        entity=None,
        suggested_checks=["Check the asserted condition and the values it depends on at the failing line."],
    )


_KNOWN_RULES = [
    _name_error,
    _missing_dependency,
    _type_error,
    _value_error,
    _attribute_error,
    _key_error,
    _index_error,
    _zero_division,
    _file_not_found,
    _syntax_error,
    _permission_error,
    _external_failure,
    _assertion_error,
]


def diagnose_with_rules(ctx) -> RuleResult:
    """Return the best rule result for *ctx* (always returns one)."""
    for rule in _KNOWN_RULES:
        result = rule(ctx)
        if result is not None:
            return result

    if ctx.error_type and ctx.error_type != "UnknownError":
        # A recognised-looking but unhandled exception (incl. custom *Error).
        return RuleResult(
            category="unknown",
            root_cause=(
                f"{ctx.error_type} was raised{_loc(ctx)}: {ctx.error_message}. "
                "No specific root-cause pattern is known for this exception."
            ),
            explanation=(
                f"The log records {ctx.error_type}{_loc(ctx)}, but the offline "
                "diagnoser has no rule that explains this exception type. The "
                "exception line and traceback (when present) are attached as evidence."
            ),
            base_confidence=0.30,
            entity=None,
            suggested_checks=["Read the exception line and the last traceback frame to locate where it was raised."],
        )

    return RuleResult(
        category="unknown",
        root_cause="No identifiable Python exception was found in the log, so the root cause cannot be determined from the available evidence.",
        explanation=(
            "The log contains no recognisable Python exception line or traceback. "
            "It may be normal application output, a non-Python error, or a truncated log."
        ),
        base_confidence=0.12,
        entity=None,
        suggested_checks=["Check whether the uploaded file is the application's error output (stderr) rather than normal output.", "Check whether the log was truncated before the exception was written."],
    )
