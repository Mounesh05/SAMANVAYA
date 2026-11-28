"""Versioned language-neutral semantic IR (samanvaya-ir/1).

Language frontends (``lower_python`` and ``benchmark_worker/semantic_ir.cjs``)
only *lower syntax* into this shape. They never decide complexity. The shared
analyses (``cfg``, ``cost``) consume this IR for every supported language so an
equivalent Python, JavaScript or TypeScript function yields the same semantic
observations.

Shape (all nodes are plain JSON so the Node frontend can emit them):

Module::

    {"ir_version", "language", "path", "source_sha256", "truncated",
     "imports": {local_name: "module.attr"}, "module_bindings": [names],
     "classes": {name: {"methods": {method: qualified}, "bases": [names]}},
     "functions": {qualified: Function}, "diagnostics": [...]}

Function::

    {"id", "name", "qualified_name", "class_name", "line", "end_line",
     "params": [{"name", "annotation", "default", "rest"}],
     "free_names": [...], "body": [Stmt], "unsupported": [...]}

Statements carry ``"s"`` (kind) and ``"line"``; expressions carry ``"k"``.

Statement kinds: assign, expr, if, while, for_each, return, raise, break,
continue, try, def, unsupported.  ``while`` has an optional ``update`` list
that runs after the body and on ``continue`` (JS ``for(;;)`` lowering).

Expression kinds: const, name, binop, unop, compare, bool, cond, call, new,
attr, index, slice, collection, comprehension, lambda, spread, unknown.
"""

from __future__ import annotations

import hashlib

IR_VERSION = "samanvaya-ir/1"
SUPPORTED_LANGUAGES = ("python", "javascript", "typescript")

STATEMENT_KINDS = frozenset({
    "assign", "expr", "if", "while", "for_each", "return", "raise", "break",
    "continue", "try", "def", "unsupported",
})
EXPRESSION_KINDS = frozenset({
    "const", "name", "binop", "unop", "compare", "bool", "cond", "call", "new",
    "attr", "index", "slice", "collection", "comprehension", "lambda", "spread",
    "unknown",
})

MAX_FUNCTIONS = 256
MAX_NODES = 60_000


def source_hash(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8", "replace")).hexdigest()


class IRValidationError(ValueError):
    pass


def _walk_expr(expr, visit):
    if not isinstance(expr, dict):
        return
    visit(expr)
    for key, value in expr.items():
        if key in ("k", "line", "value", "op", "name", "attr", "ctype"):
            continue
        if isinstance(value, dict):
            if "k" in value:
                _walk_expr(value, visit)
            elif "s" in value:
                _walk_stmt(value, visit)
            else:
                for nested in value.values():
                    if isinstance(nested, dict) and "k" in nested:
                        _walk_expr(nested, visit)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and "k" in item:
                    _walk_expr(item, visit)
                elif isinstance(item, dict) and "s" in item:
                    _walk_stmt(item, visit)
                elif isinstance(item, dict):
                    for nested in item.values():
                        if isinstance(nested, dict) and "k" in nested:
                            _walk_expr(nested, visit)
                        elif isinstance(nested, list):
                            for leaf in nested:
                                if isinstance(leaf, dict) and "k" in leaf:
                                    _walk_expr(leaf, visit)


def _walk_stmt(stmt, visit):
    if not isinstance(stmt, dict):
        return
    visit(stmt)
    for key, value in stmt.items():
        if key in ("s", "line", "op", "construct"):
            continue
        if isinstance(value, dict) and "k" in value:
            _walk_expr(value, visit)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and "s" in item:
                    _walk_stmt(item, visit)
                elif isinstance(item, dict) and "k" in item:
                    _walk_expr(item, visit)
                elif isinstance(item, dict):
                    for nested in item.values():
                        if isinstance(nested, list):
                            for leaf in nested:
                                if isinstance(leaf, dict) and "s" in leaf:
                                    _walk_stmt(leaf, visit)
                        elif isinstance(nested, dict) and "k" in nested:
                            _walk_expr(nested, visit)


def walk(body, visit):
    """Visit every statement and expression node of a function body."""
    for stmt in body or []:
        _walk_stmt(stmt, visit)


def validate_module(module: dict) -> dict:
    """Reject foreign versions, unknown node kinds and unbounded output."""
    if not isinstance(module, dict) or module.get("ir_version") != IR_VERSION:
        raise IRValidationError("unsupported IR version")
    if module.get("language") not in SUPPORTED_LANGUAGES:
        raise IRValidationError("unsupported IR language")
    functions = module.get("functions")
    if not isinstance(functions, dict) or len(functions) > MAX_FUNCTIONS:
        raise IRValidationError("function table missing or over bound")
    count = 0

    def visit(node):
        nonlocal count
        count += 1
        if count > MAX_NODES:
            raise IRValidationError("IR node bound exceeded")
        if "s" in node and node["s"] not in STATEMENT_KINDS:
            raise IRValidationError(f"unknown statement kind {node['s']!r}")
        if "k" in node and node["k"] not in EXPRESSION_KINDS:
            raise IRValidationError(f"unknown expression kind {node['k']!r}")

    for qualified, function in functions.items():
        if not isinstance(function, dict) or function.get("qualified_name") != qualified:
            raise IRValidationError("function identity mismatch")
        walk(function.get("body"), visit)
    return module
