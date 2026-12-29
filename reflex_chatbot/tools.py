"""Tools the model may call, described in OpenAI function-calling format.

Adding a tool is two steps: write a function that returns something
JSON-serializable, then register it with :func:`tool` together with its JSON
schema. The chat loop sends ``TOOL_SCHEMAS`` with the request and runs
:func:`run_tool` for every call the model makes.
"""

from __future__ import annotations

import ast
import datetime
import inspect
import math
import operator
import platform
from collections.abc import Callable
from typing import Any

__all__ = ["TOOL_SCHEMAS", "run_tool", "tool"]

_REGISTRY: dict[str, Callable[..., Any]] = {}
TOOL_SCHEMAS: list[dict[str, Any]] = []


def tool(name: str, description: str, parameters: dict[str, Any] | None = None):
    """Register ``fn`` as a tool the model can call."""

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        _REGISTRY[name] = fn
        TOOL_SCHEMAS.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": parameters or {"type": "object", "properties": {}},
                },
            }
        )
        return fn

    return decorator


async def run_tool(name: str, args: dict[str, Any]) -> Any:
    """Execute one tool call and return a JSON-serializable result."""
    fn = _REGISTRY.get(name)
    if fn is None:
        return {"error": f"unknown tool {name!r}"}
    try:
        result = fn(**(args or {}))
        if inspect.isawaitable(result):
            result = await result
        return result
    except Exception as exc:  # noqa: BLE001 - reported back to the model
        return {"error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------- #
# Built-in tools
# --------------------------------------------------------------------- #

_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


_MAX_EXPRESSION_LENGTH = 500
_MAX_EXPONENT = 1000
# About 4215 digits, below Python's 4300-digit limit for int-to-str conversion.
MAX_INT_BITS = 14_000


def _check_size(bits: int) -> None:
    if bits > MAX_INT_BITS:
        raise ValueError("number too large")


def _checked(value: Any) -> int | float:
    """Reject values that are too big or cannot be serialized as JSON."""
    if isinstance(value, int):
        _check_size(value.bit_length())
    elif not isinstance(value, float):
        raise ValueError("result is not a real number")
    elif not math.isfinite(value):
        raise ValueError("result is not a finite number")
    return value


def _safe_eval(node: ast.AST) -> int | float:
    """Evaluate an arithmetic AST without going near ``eval``."""
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    # An exact type check, because bool is a subclass of int.
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return _checked(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        left, right = _safe_eval(node.left), _safe_eval(node.right)
        both_int = isinstance(left, int) and isinstance(right, int)
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT:
                raise ValueError("exponent too large")
            if both_int:
                _check_size(left.bit_length() * right)
        elif isinstance(node.op, ast.Mult) and both_int:
            # A product has at least this many bits.
            _check_size(left.bit_length() + right.bit_length() - 1)
        return _checked(_OPERATORS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPERATORS:
        return _checked(_OPERATORS[type(node.op)](_safe_eval(node.operand)))
    raise ValueError("unsupported expression")


@tool(
    "get_current_time",
    "Return the current date and time on the server.",
    {
        "type": "object",
        "properties": {
            "timezone": {
                "type": "string",
                "description": "IANA timezone name, for example America/Caracas. Defaults to UTC.",
            }
        },
    },
)
def get_current_time(timezone: str = "UTC") -> dict[str, str]:
    now = datetime.datetime.now(datetime.UTC)
    resolved = timezone or "UTC"
    if resolved.upper() != "UTC":
        try:
            from zoneinfo import ZoneInfo

            now = now.astimezone(ZoneInfo(resolved))
        except Exception:  # noqa: BLE001 - a bad timezone falls back to UTC
            resolved = "UTC"
    return {
        "iso": now.isoformat(timespec="seconds"),
        "human": now.strftime("%A %d %B %Y, %H:%M"),
        "timezone": resolved,
    }


@tool(
    "calculate",
    "Evaluate an arithmetic expression such as '(18 * 7) / 3'.",
    {
        "type": "object",
        "properties": {
            "expression": {"type": "string", "description": "The arithmetic expression."}
        },
        "required": ["expression"],
    },
)
def calculate(expression: str) -> dict[str, Any]:
    if not isinstance(expression, str):
        return {"error": "expression must be a string"}
    if len(expression) > _MAX_EXPRESSION_LENGTH:
        return {"error": f"expression is longer than {_MAX_EXPRESSION_LENGTH} characters"}
    try:
        value = _safe_eval(ast.parse(expression, mode="eval"))
    except ZeroDivisionError:
        reason = "division by zero"
    except OverflowError:
        reason = "number too large or out of range"
    except (RecursionError, MemoryError):
        reason = "expression is too deeply nested"
    except Exception as exc:  # noqa: BLE001 - reported back to the model
        reason = str(exc)
    else:
        return {"expression": expression, "result": value}
    return {"error": f"could not evaluate {expression!r}: {reason}"}


@tool("system_info", "Report the operating system and Python version of the server.")
def system_info() -> dict[str, str]:
    return {
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "machine": platform.machine(),
    }
