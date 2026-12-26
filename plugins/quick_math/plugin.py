"""Safe offline Quick Math & Unit Converter plugin (JSON stdin -> stdout).

Uses Python's ast module with an explicit operator allowlist (NEVER uses eval()).
Requests ZERO filesystem, network, or secret permissions.
"""

from __future__ import annotations

import ast
import json
import operator
import re
import sys

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _safe_eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _safe_eval(node.left)
        right = _safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large (safety limit: 100).")
        return float(_BIN_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return float(_UNARY_OPS[type(node.op)](_safe_eval(node.operand)))
    raise ValueError("Sirf numbers aur +, -, *, /, %, ** operators allowed hain.")


def _try_unit_convert(text: str) -> str | None:
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(km|m|c|f|gb|mb)\s*(?:to|in|->)\s*(km|m|c|f|gb|mb)", text.lower())
    if not m:
        return None
    val = float(m.group(1))
    src, dst = m.group(2), m.group(3)
    if (src, dst) == ("km", "m"):
        return f"{val:g} km = {val * 1000:g} m"
    if (src, dst) == ("m", "km"):
        return f"{val:g} m = {val / 1000:g} km"
    if (src, dst) == ("c", "f"):
        return f"{val:g} C = {(val * 9 / 5) + 32:.2f} F"
    if (src, dst) == ("f", "c"):
        return f"{val:g} F = {(val - 32) * 5 / 9:.2f} C"
    if (src, dst) == ("gb", "mb"):
        return f"{val:g} GB = {val * 1024:g} MB"
    if (src, dst) == ("mb", "gb"):
        return f"{val:g} MB = {val / 1024:.3f} GB"
    return None


def main() -> int:
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        print(json.dumps({"ok": False, "error": "Invalid JSON request"}))
        return 1

    raw = str(req.get("input") or "").strip()
    if not raw:
        print(json.dumps({"ok": False, "error": "Input khaali hai. Example: 25 * 4 + 12 ya 5 km to m"}))
        return 0

    conv = _try_unit_convert(raw)
    if conv is not None:
        print(json.dumps({"ok": True, "output": conv}))
        return 0

    try:
        tree = ast.parse(raw, mode="eval")
        result = _safe_eval(tree)
        display = str(int(result)) if result.is_integer() else f"{result:.6g}"
        print(json.dumps({"ok": True, "output": f"{raw} = {display}"}))
    except ZeroDivisionError:
        print(json.dumps({"ok": False, "error": "Zero se divide nahi kar sakte."}))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
