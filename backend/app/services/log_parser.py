"""Heuristic log parser for Python error logs.

This is deterministic pattern matching — it extracts exception names,
messages and tracebacks from log text. It is NOT AI root-cause analysis.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Exceptions recognised by the parser. The first five are required by the
# Phase 1 spec; the rest are common Python exceptions handled the same way.
KNOWN_EXCEPTIONS: tuple[str, ...] = (
    "NameError",
    "TypeError",
    "ValueError",
    "ImportError",
    "ModuleNotFoundError",
    "AttributeError",
    "KeyError",
    "IndexError",
    "RuntimeError",
    "FileNotFoundError",
    "FileExistsError",
    "PermissionError",
    "ZeroDivisionError",
    "StopIteration",
    "StopAsyncIteration",
    "AssertionError",
    "NotImplementedError",
    "RecursionError",
    "MemoryError",
    "TimeoutError",
    "ConnectionError",
    "KeyboardInterrupt",
    "SystemExit",
    "GeneratorExit",
    "OSError",
    "IOError",
    "SyntaxError",
    "IndentationError",
    "UnicodeDecodeError",
    "UnicodeEncodeError",
    "ArithmeticError",
    "LookupError",
    "EOFError",
    "Exception",
)

# Severity heuristic per exception type. Unknown / unparsed logs are "low".
_SEVERITY_MAP: dict[str, str] = {
    "ImportError": "high",
    "ModuleNotFoundError": "high",
    "SyntaxError": "high",
    "IndentationError": "high",
    "MemoryError": "high",
    "RecursionError": "high",
    "NameError": "medium",
    "TypeError": "medium",
    "AttributeError": "medium",
    "KeyError": "medium",
    "IndexError": "medium",
    "ValueError": "medium",
    "RuntimeError": "medium",
    "FileNotFoundError": "medium",
    "PermissionError": "medium",
    "ZeroDivisionError": "medium",
    "AssertionError": "medium",
    "NotImplementedError": "medium",
    "OSError": "medium",
    "ConnectionError": "medium",
    "TimeoutError": "medium",
}

# Matches lines such as:
#   NameError: name 'x' is not defined
#   my.module.CustomError: something broke
# The exception name must end with Error / Exception / Warning-ish suffixes
# captured by the alternation below, or be one of the known names. A name
# that consists of exactly one suffix word (e.g. "Exception: boom") is also
# accepted via the second alternative.
_EXCEPTION_SUFFIXES = (
    "Error", "Exception", "Warning", "Exit", "Interrupt", "Timeout", "Iteration",
)
_EXCEPTION_LINE_RE = re.compile(
    r"^(?P<indent>\s*)"
    r"(?P<exc>(?:[A-Za-z_][\w]*\.)*(?:[A-Za-z_][\w]*(?:"
    + "|".join(_EXCEPTION_SUFFIXES)
    + r")|"
    + "|".join(_EXCEPTION_SUFFIXES)
    + r"))"
    r"\s*:\s*(?P<msg>.*)$"
)

# Matches a line that is exactly one exception name with no colon/message,
# e.g. the bare "StopIteration" or "KeyboardInterrupt" line that terminates
# a real Python traceback when the exception carries no message.
_BARE_EXCEPTION_LINE_RE = re.compile(
    r"^\s*(?P<exc>(?:[A-Za-z_][\w]*\.)*[A-Za-z_][\w]*)\s*$"
)


def _bare_exception_name(line: str) -> str | None:
    """Return the exception name when *line* is a bare exception trailer."""
    m = _BARE_EXCEPTION_LINE_RE.match(line)
    if not m:
        return None
    short = m.group("exc").rsplit(".", 1)[-1]
    if short in KNOWN_EXCEPTIONS or short.endswith(_EXCEPTION_SUFFIXES):
        return short
    return None

_TRACEBACK_HEADER = "Traceback (most recent call last):"


@dataclass(frozen=True)
class ParsedLog:
    """Result of parsing one log file's text content."""

    error_type: str
    error_message: str
    traceback: str | None
    severity: str


def _severity_for(error_type: str) -> str:
    return _SEVERITY_MAP.get(error_type, "low")


def extract_traceback(content: str) -> str | None:
    """Return the last traceback block in *content*, or None.

    The block runs from the last ``Traceback (most recent call last):``
    header to the end of its exception line (inclusive). Any trailing
    blank lines are stripped.
    """
    idx = content.rfind(_TRACEBACK_HEADER)
    if idx == -1:
        return None

    block = content[idx:]
    lines = block.splitlines()

    # Find the exception line that terminates this traceback: the first
    # non-indented "SomethingError: ..." line after the header.
    end = len(lines)
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "":
            continue
        # Traceback frames and chained-exception markers are indented or
        # known phrases; the terminating exception line is not indented.
        if not line[0].isspace() and (
            _EXCEPTION_LINE_RE.match(line) or _bare_exception_name(line)
        ):
            end = i + 1
            break
        if not line[0].isspace() and line.strip().startswith("During handling"):
            continue

    result = "\n".join(lines[:end]).strip()
    return result or None


def parse_log_content(content: str) -> ParsedLog:
    """Parse raw log text and extract the most relevant error.

    Behaviour:
    - When multiple exceptions appear, the LAST one wins — in a Python
      traceback the final exception is the one that propagated.
    - When a traceback is present it is attached to the result.
    - When no known Python exception is found, returns
      ``UnknownError`` with the first meaningful log line as the message
      (or a placeholder for whitespace-only input) and severity ``low``.
      The caller is responsible for rejecting truly empty files before
      calling this function.
    """
    if content is None:
        content = ""

    traceback_text = extract_traceback(content)

    # Collect every exception-looking line, keep the last match.
    last_exc: str | None = None
    last_msg: str = ""
    for line in content.splitlines():
        m = _EXCEPTION_LINE_RE.match(line)
        if m:
            raw_exc = m.group("exc")
            # Normalise dotted names: my.module.CustomError -> CustomError
            short = raw_exc.rsplit(".", 1)[-1]
            # Accept any *Error/*Exception name, but prefer known ones.
            # This keeps custom exceptions working without an allowlist.
            last_exc = short
            last_msg = (m.group("msg") or "").strip()
            continue
        # Bare trailer line (e.g. "StopIteration" with no message) still
        # identifies the exception that terminated a traceback.
        bare = _bare_exception_name(line)
        if bare is not None:
            last_exc = bare
            last_msg = ""

    if last_exc is not None:
        return ParsedLog(
            error_type=last_exc,
            error_message=last_msg or f"{last_exc} raised (no message in log)",
            traceback=traceback_text,
            severity=_severity_for(last_exc),
        )

    # No identifiable Python exception.
    first_line = ""
    for line in content.splitlines():
        stripped = line.strip()
        if stripped:
            first_line = stripped
            break

    return ParsedLog(
        error_type="UnknownError",
        error_message=first_line[:500] if first_line else "No identifiable Python exception found in log",
        traceback=traceback_text,
        severity="low",
    )


# Backwards-friendly alias: some callers prefer a verb phrase.
parse_log = parse_log_content
