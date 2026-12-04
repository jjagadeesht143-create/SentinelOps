"""Tests for the heuristic log parser service."""

import pytest

from app.services.log_parser import extract_traceback, parse_log_content


@pytest.mark.parametrize(
    ("log_line", "expected_type"),
    [
        ("NameError: name 'foo' is not defined", "NameError"),
        ("TypeError: unsupported operand type(s)", "TypeError"),
        ("ValueError: invalid literal for int()", "ValueError"),
        ("ImportError: No module named 'requests'", "ImportError"),
        ("ModuleNotFoundError: No module named 'numpy'", "ModuleNotFoundError"),
        ("AttributeError: 'NoneType' object has no attribute 'x'", "AttributeError"),
        ("KeyError: 'missing'", "KeyError"),
        ("ZeroDivisionError: division by zero", "ZeroDivisionError"),
    ],
)
def test_detects_common_python_exceptions(log_line: str, expected_type: str) -> None:
    result = parse_log_content(log_line + "\n")
    assert result.error_type == expected_type
    assert result.error_message  # message extracted, non-empty


def test_extracts_traceback_and_final_exception() -> None:
    log = (
        "Starting app...\n"
        "Traceback (most recent call last):\n"
        '  File "main.py", line 5, in <module>\n'
        "    run()\n"
        '  File "main.py", line 3, in run\n'
        "    raise ValueError('bad config')\n"
        "ValueError: bad config\n"
    )
    result = parse_log_content(log)
    assert result.error_type == "ValueError"
    assert result.error_message == "bad config"
    assert result.traceback is not None
    assert "Traceback (most recent call last)" in result.traceback
    assert "ValueError: bad config" in result.traceback


def test_multiple_errors_last_one_wins() -> None:
    log = (
        "ValueError: first problem\n"
        "some other log line\n"
        "Traceback (most recent call last):\n"
        '  File "a.py", line 1, in <module>\n'
        "NameError: name 'y' is not defined\n"
    )
    result = parse_log_content(log)
    assert result.error_type == "NameError"
    assert "y" in result.error_message


def test_log_without_python_exception() -> None:
    log = "INFO server started on port 8000\nINFO request handled in 12ms\n"
    result = parse_log_content(log)
    assert result.error_type == "UnknownError"
    assert result.error_message  # falls back to first meaningful line
    assert result.severity == "low"


def test_empty_and_whitespace_input() -> None:
    result = parse_log_content("")
    assert result.error_type == "UnknownError"

    result_ws = parse_log_content("   \n  \n")
    assert result_ws.error_type == "UnknownError"


def test_extract_traceback_none_when_absent() -> None:
    assert extract_traceback("ValueError: no traceback here\n") is None


def test_error_message_extraction() -> None:
    result = parse_log_content("TypeError: 'int' object is not subscriptable\n")
    assert result.error_type == "TypeError"
    assert result.error_message == "'int' object is not subscriptable"


def test_bare_exception_word_with_message_detected() -> None:
    # A generic "raise Exception('boom')" ends its traceback with this line.
    result = parse_log_content("Exception: boom\n")
    assert result.error_type == "Exception"
    assert result.error_message == "boom"


def test_stop_iteration_detected_with_and_without_colon() -> None:
    assert parse_log_content("StopIteration: \n").error_type == "StopIteration"

    log = (
        "Traceback (most recent call last):\n"
        '  File "a.py", line 1, in <module>\n'
        "StopIteration\n"
    )
    result = parse_log_content(log)
    assert result.error_type == "StopIteration"


def test_bare_exception_trailer_terminates_traceback() -> None:
    log = (
        "Traceback (most recent call last):\n"
        '  File "a.py", line 1, in <module>\n'
        "KeyboardInterrupt\n"
        "INFO server shutting down\n"
    )
    result = parse_log_content(log)
    assert result.error_type == "KeyboardInterrupt"
    assert result.traceback is not None
    assert "KeyboardInterrupt" in result.traceback
    assert "INFO server shutting down" not in result.traceback


def test_severity_assignment() -> None:
    assert parse_log_content("ImportError: nope\n").severity == "high"
    assert parse_log_content("ValueError: nope\n").severity == "medium"
    assert parse_log_content("just an info line\n").severity == "low"
