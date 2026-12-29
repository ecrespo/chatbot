"""Tests for the built-in tools and the tool runner."""

from __future__ import annotations

import ast
import asyncio
import datetime
import json
import platform
from typing import Any

import pytest

from reflex_chatbot import tools

MAX_INT_BITS = 14_000


def calc(expression: Any) -> dict[str, Any]:
    result = tools.calculate(expression)
    json.dumps(result, allow_nan=False)
    return result


def assert_error(expression: Any) -> str:
    result = calc(expression)
    assert set(result) == {"error"}
    assert len(result["error"]) < 2500
    return result["error"]


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("1 + 2 * 3", 7),
        ("10 - 4", 6),
        ("2**100", 2**100),
        ("(18 * 7) / 3", 42.0),
        ("-5 + +2", -3),
        ("17 % 5", 2),
        ("17 // 5", 3),
        ("-7 // 2", -4),
        ("7.5 * 2", 15.0),
        ("2**-2", 0.25),
        ("2.0**10", 1024.0),
        ("0**1000", 0),
        ("1**1000", 1),
        ("(-1)**1000", 1),
        ("9**1000", 9**1000),
    ],
)
def test_ordinary_arithmetic(expression: str, expected: float) -> None:
    result = calc(expression)
    assert result == {"expression": expression, "result": expected}
    assert type(result["result"]) is type(expected)


@pytest.mark.parametrize("expression", ["((9**1000)**1000)**1000", "(9**1000)**1000"])
def test_nested_powers_are_refused(expression: str) -> None:
    assert "too large" in assert_error(expression)


@pytest.mark.parametrize("base", ["0", "1", "-1", "2", "2.0"])
@pytest.mark.parametrize("exponent", ["1001", "-1001"])
def test_exponent_limit(base: str, exponent: str) -> None:
    assert "exponent too large" in assert_error(f"({base})**{exponent}")


def test_int_size_boundary() -> None:
    # 2**13 has 14 bits, so the estimate for the power is exactly the limit.
    largest = calc("(2**13)**1000")["result"]
    assert largest == 2**13000
    assert "too large" in assert_error("(2**14)**1000")


@pytest.mark.parametrize(
    "expression",
    [
        "(9**1000) * (9**1000) * (9**1000) * (9**1000) * (9**1000)",
        "((2**13)**1000) * (2**1000)",
    ],
)
def test_large_products_are_refused(expression: str) -> None:
    assert "too large" in assert_error(expression)


def test_every_literal_and_intermediate_is_checked() -> None:
    with pytest.raises(ValueError, match="too large"):
        tools._safe_eval(ast.Constant(1 << MAX_INT_BITS))
    top = f"(2**999 * (2**13)**{MAX_INT_BITS // 14})"
    # 2**999 * 2**13000 has exactly 14_000 bits; doubling it is one too many.
    assert calc(top)["result"].bit_length() == MAX_INT_BITS
    assert "too large" in assert_error(f"{top} + {top}")
    assert "too large" in assert_error(f"({top} + {top}) * 0")


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("1 / 0", "division"),
        ("1 // 0", "division"),
        ("1 % 0", "zero"),
        ("0**-1", "zero"),
        ("0.0**-1", "zero"),
        ("10.0**1000", "out of range"),
        ("0.1**-1000", "out of range"),
        ("(10**400)**-1", "too large"),
        ("10**400 + 1.0", "too large"),
        ("10**400 * 1.5", "too large"),
        ("10**400 / 1", "too large"),
    ],
)
def test_arithmetic_errors_are_clean(expression: str, message: str) -> None:
    assert message in assert_error(expression)


@pytest.mark.parametrize("expression", ["True", "False + 1", "-True", "2**True"])
def test_bools_are_rejected(expression: str) -> None:
    assert "unsupported" in assert_error(expression)


@pytest.mark.parametrize("expression", ["(-8)**(1/3)", "(-1)**0.5"])
def test_complex_results_are_rejected(expression: str) -> None:
    assert "not a real number" in assert_error(expression)


@pytest.mark.parametrize("expression", ["1e999", "-1e999", "1e308 * 10", "1e999 - 1e999"])
def test_non_finite_floats_are_rejected(expression: str) -> None:
    assert "not a finite number" in assert_error(expression)


@pytest.mark.parametrize("expression", ["1j", "'a' * 3", "abs(1)", "1 << 5", "~1", "x", "1 +"])
def test_unsupported_expressions(expression: str) -> None:
    assert_error(expression)


def test_length_limit() -> None:
    assert calc("1" + " " * 499)["result"] == 1
    expression = "1+" * 100_000 + "1"
    error = assert_error(expression)
    assert "500" in error
    assert "1+1+" not in error


@pytest.mark.parametrize("expression", ["-" * 499 + "1", "(" * 250 + "1" + ")" * 249])
def test_deep_nesting_within_limit(expression: str) -> None:
    result = calc(expression)
    assert "error" in result or result["result"] == -1


@pytest.mark.parametrize("error", [RecursionError, MemoryError])
def test_parser_resource_errors(monkeypatch: pytest.MonkeyPatch, error: type[Exception]) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(tools.ast, "parse", fail)
    result = tools.calculate("1")
    monkeypatch.undo()
    assert set(result) == {"error"}
    json.dumps(result)


@pytest.mark.parametrize(
    "expression",
    [None, 12, 1.5, b"1+1", ["1"], 10**5000],
    ids=["none", "int", "float", "bytes", "list", "huge-int"],
)
def test_non_string_expression(expression: Any) -> None:
    assert "must be a string" in assert_error(expression)


@pytest.fixture
def registry():
    """Restore the tool registry after a test registers its own tools."""
    functions = dict(tools._REGISTRY)
    schemas = list(tools.TOOL_SCHEMAS)
    yield
    tools._REGISTRY.clear()
    tools._REGISTRY.update(functions)
    tools.TOOL_SCHEMAS[:] = schemas


def test_run_tool_unknown() -> None:
    assert asyncio.run(tools.run_tool("nope", {})) == {"error": "unknown tool 'nope'"}


@pytest.mark.parametrize("args", [{"bogus": 1}, {}, None, ["1"]])
def test_run_tool_bad_arguments(args: Any) -> None:
    result = asyncio.run(tools.run_tool("calculate", args))
    assert result["error"].startswith("TypeError:")
    json.dumps(result)


def test_run_tool_sync_and_async(registry: None) -> None:
    @tools.tool("test_sync", "Sync tool.")
    def sync_tool(x: int) -> int:
        return x + 1

    @tools.tool("test_async", "Async tool.")
    async def async_tool(x: int) -> int:
        return x * 2

    @tools.tool("test_failing", "Failing async tool.")
    async def failing_tool() -> None:
        raise RuntimeError("boom")

    assert asyncio.run(tools.run_tool("test_sync", {"x": 2})) == 3
    assert asyncio.run(tools.run_tool("test_async", {"x": 2})) == 4
    assert asyncio.run(tools.run_tool("test_failing", {})) == {"error": "RuntimeError: boom"}


@pytest.mark.parametrize("timezone", ["UTC", "utc", ""])
def test_current_time_utc(timezone: str) -> None:
    result = tools.get_current_time(timezone)
    assert result["timezone"].upper() == "UTC"
    now = datetime.datetime.fromisoformat(result["iso"])
    assert now.utcoffset() == datetime.timedelta(0)


def test_current_time_valid_zone() -> None:
    result = tools.get_current_time("America/Caracas")
    assert result["timezone"] == "America/Caracas"
    now = datetime.datetime.fromisoformat(result["iso"])
    assert now.utcoffset() == datetime.timedelta(hours=-4)
    assert result["human"].endswith(now.strftime("%H:%M"))


def test_current_time_invalid_zone_falls_back() -> None:
    result = tools.get_current_time("Not/AZone")
    assert result["timezone"] == "UTC"
    assert result["iso"].endswith("+00:00")


def test_system_info() -> None:
    result = tools.system_info()
    assert set(result) == {"os", "python", "machine"}
    assert result["python"] == platform.python_version()
    json.dumps(result)
