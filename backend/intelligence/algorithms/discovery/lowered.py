"""Cost a JavaScript/TypeScript function through the one shared engine.

``benchmark_worker/lower_to_ir.cjs`` lowers a supported JS/TS function into the
semantic IR (the Python-AST subset that ``complexity.estimate`` analyses). This
module validates that IR, runs the same structural extractor and estimator the
Python path uses, and maps every reported line back to the original source.
The IR text is parsed with ``ast`` only; it is never compiled or executed.
"""

from __future__ import annotations

import ast
import re
from types import SimpleNamespace

from intelligence.algorithms.discovery import complexity, python_extractor

IR_VERSIONS = frozenset({"samanvaya-ir-lowering-v1"})
_MAX_IR_BYTES = 64_000
_LINE = re.compile(r"\b([Ll]ine) (\d+)\b")


def _unknown(language, reason):
    return {
        "method": complexity.METHOD, "status": "unknown", "language": language,
        "time_complexity": None, "space_complexity": None, "dimensions": [], "dimension_bindings": {},
        "derivation": [], "space_derivation": [], "assumptions": [], "evidence_refs": [], "evidence_lines": [],
        "confidence": "none", "unknown_reasons": [reason[:240]], "limitations": list(complexity._LIMITATIONS),
        "semantic_ir": None,
    }


def estimate_lowered(ir, language):
    """Complexity record for a lowered JS/TS function, or an explicit unknown."""
    if not isinstance(ir, dict) or ir.get("version") not in IR_VERSIONS:
        return _unknown(language, "No supported semantic IR was produced for this function.")
    if ir.get("status") != "lowered":
        where = f" (line {ir['line']})" if isinstance(ir.get("line"), int) else ""
        return {**_unknown(language, f"Not lowered to the shared IR{where}: {ir.get('reason') or 'unsupported construct'}"),
                "semantic_ir": {"version": ir.get("version"), "status": "unsupported"}}
    source, name = ir.get("source"), ir.get("function")
    if not isinstance(source, str) or not isinstance(name, str) or len(source.encode("utf-8")) > _MAX_IR_BYTES:
        return _unknown(language, "The semantic IR is malformed or exceeds its size bound.")
    try:
        tree = ast.parse(source, filename="<semantic-ir>")
    except SyntaxError:
        return _unknown(language, "The semantic IR could not be parsed; no bound is claimed.")
    node = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name), None)
    if node is None or len(tree.body) != 1:
        return _unknown(language, "The semantic IR does not contain exactly the lowered function.")
    mapping = {int(ir_line): int(src_line) for ir_line, src_line in ir.get("line_map") or []
               if isinstance(ir_line, int) and isinstance(src_line, int)}
    try:
        extracted = python_extractor.extract(source, "semantic_ir.py")
        record = next((r for r in extracted.get("functions") or extracted.get("records") or []
                       if r.get("name") == name), None) if isinstance(extracted, dict) else None
    except (SyntaxError, ValueError, RecursionError):
        record = None
    facts = [SimpleNamespace(**fact) for fact in (record or {}).get("facts") or []]
    annotations = {k: v for k, v in (ir.get("annotations") or {}).items() if isinstance(k, str) and isinstance(v, str)}
    result = complexity.estimate(node, name, facts=facts, parameter_annotations=annotations)

    def remap(text):
        return _LINE.sub(lambda m: f"{m.group(1)} {mapping.get(int(m.group(2)), m.group(2))}", text) if isinstance(text, str) else text

    for key in ("derivation", "space_derivation", "assumptions", "unknown_reasons"):
        result[key] = [remap(item) for item in result.get(key) or []]
    for key in ("time_complexity_reason", "space_complexity_reason"):
        if result.get(key):
            result[key] = remap(result[key])
    result["evidence_lines"] = [(kind, mapping.get(line, line)) if isinstance(line, int) else (kind, line)
                                for kind, line in result.get("evidence_lines") or []]
    result["language"] = language
    result["semantic_ir"] = {"version": ir["version"], "status": "lowered", "annotations": annotations}
    return result
