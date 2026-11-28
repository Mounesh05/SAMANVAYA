"""Shared language-neutral semantic analysis (IR, CFG/data flow, cost).

``lower(source, path, language)`` lowers Python/JavaScript/TypeScript source to
the versioned IR; ``analyze(module, qualified)`` returns the canonical complexity
record. Neither step executes the analysed source.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from .ir import IR_VERSION, IRValidationError, validate_module
from .lower_python import lower_module as lower_python
from .report import analyze, unknown_record

_NODE_LOWERING = Path(__file__).resolve().parents[3] / "benchmark_worker" / "semantic_ir.cjs"


def lower(source: str, path: str, language: str) -> dict:
    if language == "python":
        return lower_python(source, path)
    if language not in ("javascript", "typescript"):
        raise IRValidationError(f"unsupported language {language!r}")
    node = shutil.which("node")
    if not node:
        raise IRValidationError("Node parser runtime unavailable")
    completed = subprocess.run(
        [node, "--max-old-space-size=128", str(_NODE_LOWERING)],
        input=json.dumps({"source": source, "path": path}).encode(),
        capture_output=True, timeout=15, check=False,
    )
    if completed.returncode or len(completed.stdout) > 4_000_000:
        raise IRValidationError("TypeScript lowering failed or exceeded its output bound")
    return validate_module(json.loads(completed.stdout))


def function_cost(module, language, function):
    """Bind the result to the precise source declaration selected by discovery."""
    qualified = function.get("qualified_name")
    definition = (module or {}).get("functions", {}).get(qualified)
    if not definition or definition.get("line") != function.get("line"):
        return unknown_record(language, "The discovered definition could not be bound to a semantic IR declaration.")
    try:
        return analyze(module, qualified)
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        return unknown_record(language, "The semantic analysis could not establish a bound.")


__all__ = ["IR_VERSION", "IRValidationError", "analyze", "lower", "lower_python", "unknown_record", "validate_module"]
