"""Lower Python source into the shared semantic IR without executing it.

Only ``ast.parse`` is used. No import, ``compile``-for-exec or evaluation of the
submitted source occurs (I-16).
"""

from __future__ import annotations

import ast
from collections import Counter

from .ir import IR_VERSION, MAX_FUNCTIONS, source_hash

_BINOPS = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//",
    ast.Mod: "%", ast.Pow: "**", ast.LShift: "<<", ast.RShift: ">>",
    ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^", ast.MatMult: "@",
}
_CMPOPS = {
    ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==",
    ast.NotEq: "!=", ast.In: "in", ast.NotIn: "notin", ast.Is: "is", ast.IsNot: "isnot",
}
_UNOPS = {ast.Not: "not", ast.USub: "-", ast.UAdd: "+", ast.Invert: "~"}


def _const(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return value[:64]
    return repr(value)[:64]


class _Lowerer:
    def __init__(self, qualified_prefix=""):
        self.unsupported = []

    # ---------------------------------------------------------------- exprs
    def expr(self, node):
        if node is None:
            return None
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Constant):
            return {"k": "const", "line": line, "value": _const(node.value),
                    "type": type(node.value).__name__}
        if isinstance(node, ast.Name):
            return {"k": "name", "line": line, "name": node.id}
        if isinstance(node, ast.BinOp):
            return {"k": "binop", "line": line, "op": _BINOPS.get(type(node.op), "?"),
                    "left": self.expr(node.left), "right": self.expr(node.right)}
        if isinstance(node, ast.UnaryOp):
            return {"k": "unop", "line": line, "op": _UNOPS.get(type(node.op), "?"),
                    "operand": self.expr(node.operand)}
        if isinstance(node, ast.BoolOp):
            return {"k": "bool", "line": line, "op": "and" if isinstance(node.op, ast.And) else "or",
                    "values": [self.expr(v) for v in node.values]}
        if isinstance(node, ast.Compare):
            # a < b < c lowers to a conjunction of pairwise comparisons.
            parts, left = [], node.left
            for op, right in zip(node.ops, node.comparators):
                parts.append({"k": "compare", "line": line, "op": _CMPOPS.get(type(op), "?"),
                              "left": self.expr(left), "right": self.expr(right)})
                left = right
            return parts[0] if len(parts) == 1 else {"k": "bool", "line": line, "op": "and", "values": parts}
        if isinstance(node, ast.IfExp):
            return {"k": "cond", "line": line, "test": self.expr(node.test),
                    "then": self.expr(node.body), "else": self.expr(node.orelse)}
        if isinstance(node, ast.Call):
            return {"k": "call", "line": line, "callee": self.expr(node.func),
                    "args": [self.expr(a) for a in node.args],
                    "kwargs": [{"name": kw.arg, "value": self.expr(kw.value)} for kw in node.keywords]}
        if isinstance(node, ast.Attribute):
            return {"k": "attr", "line": line, "object": self.expr(node.value), "attr": node.attr}
        if isinstance(node, ast.Subscript):
            if isinstance(node.slice, ast.Slice):
                return {"k": "slice", "line": line, "object": self.expr(node.value),
                        "lower": self.expr(node.slice.lower), "upper": self.expr(node.slice.upper),
                        "step": self.expr(node.slice.step)}
            return {"k": "index", "line": line, "object": self.expr(node.value), "index": self.expr(node.slice)}
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            ctype = {ast.List: "list", ast.Tuple: "tuple", ast.Set: "set"}[type(node)]
            return {"k": "collection", "line": line, "ctype": ctype, "items": [self.expr(e) for e in node.elts]}
        if isinstance(node, ast.Dict):
            items = []
            for key, value in zip(node.keys, node.values):
                items.append(self.expr(value) if key is None else
                             {"k": "collection", "line": line, "ctype": "pair",
                              "items": [self.expr(key), self.expr(value)]})
            return {"k": "collection", "line": line, "ctype": "dict", "items": items}
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            ctype = {ast.ListComp: "list", ast.SetComp: "set", ast.GeneratorExp: "generator",
                     ast.DictComp: "dict"}[type(node)]
            element = self.expr(node.value if isinstance(node, ast.DictComp) else node.elt)
            return {"k": "comprehension", "line": line, "ctype": ctype, "element": element,
                    "key": self.expr(node.key) if isinstance(node, ast.DictComp) else None,
                    "generators": [{"target": self.expr(g.target), "iter": self.expr(g.iter),
                                    "conds": [self.expr(c) for c in g.ifs]} for g in node.generators]}
        if isinstance(node, ast.Lambda):
            return {"k": "lambda", "line": line,
                    "params": [a.arg for a in (*node.args.posonlyargs, *node.args.args)],
                    "body": self.expr(node.body)}
        if isinstance(node, ast.Starred):
            return {"k": "spread", "line": line, "value": self.expr(node.value)}
        if isinstance(node, ast.Await):
            return {"k": "unknown", "line": line, "construct": "await", "operand": self.expr(node.value)}
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            return {"k": "unknown", "line": line, "construct": "yield", "operand": self.expr(node.value)}
        if isinstance(node, ast.JoinedStr):
            return {"k": "unknown", "line": line, "construct": "format",
                    "parts": [self.expr(v.value if isinstance(v, ast.FormattedValue) else v) for v in node.values]}
        if isinstance(node, ast.NamedExpr):
            return {"k": "unknown", "line": line, "construct": "walrus", "operand": self.expr(node.value)}
        self.unsupported.append({"line": line, "construct": type(node).__name__})
        return {"k": "unknown", "line": line, "construct": type(node).__name__}

    # ----------------------------------------------------------- statements
    def block(self, statements):
        out = []
        for stmt in statements:
            lowered = self.stmt(stmt)
            if lowered is None:
                continue
            out.extend(lowered if isinstance(lowered, list) else [lowered])
        return out

    def stmt(self, node):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Assign):
            return {"s": "assign", "line": line, "targets": [self.expr(t) for t in node.targets],
                    "value": self.expr(node.value), "op": None}
        if isinstance(node, ast.AnnAssign):
            if node.value is None:
                return None
            return {"s": "assign", "line": line, "targets": [self.expr(node.target)],
                    "value": self.expr(node.value), "op": None}
        if isinstance(node, ast.AugAssign):
            return {"s": "assign", "line": line, "targets": [self.expr(node.target)],
                    "value": self.expr(node.value), "op": _BINOPS.get(type(node.op), "?")}
        if isinstance(node, ast.Expr):
            return {"s": "expr", "line": line, "value": self.expr(node.value)}
        if isinstance(node, ast.If):
            return {"s": "if", "line": line, "test": self.expr(node.test),
                    "then": self.block(node.body), "else": self.block(node.orelse)}
        if isinstance(node, ast.While):
            return {"s": "while", "line": line, "test": self.expr(node.test),
                    "body": self.block(node.body), "update": [], "else": self.block(node.orelse)}
        if isinstance(node, (ast.For, ast.AsyncFor)):
            return {"s": "for_each", "line": line, "target": self.expr(node.target),
                    "iter": self.expr(node.iter), "body": self.block(node.body),
                    "else": self.block(node.orelse), "keys_only": False}
        if isinstance(node, ast.Return):
            return {"s": "return", "line": line, "value": self.expr(node.value)}
        if isinstance(node, ast.Raise):
            return {"s": "raise", "line": line, "value": self.expr(node.exc)}
        if isinstance(node, ast.Break):
            return {"s": "break", "line": line}
        if isinstance(node, ast.Continue):
            return {"s": "continue", "line": line}
        if isinstance(node, ast.Pass):
            return None
        if isinstance(node, ast.Assert):
            return {"s": "if", "line": line,
                    "test": {"k": "unop", "line": line, "op": "not", "operand": self.expr(node.test)},
                    "then": [{"s": "raise", "line": line, "value": self.expr(node.msg)}], "else": []}
        if isinstance(node, ast.Try) or type(node).__name__ == "TryStar":
            return {"s": "try", "line": line, "body": self.block(node.body),
                    "handlers": [self.block(h.body) for h in node.handlers],
                    "else": self.block(node.orelse), "finally": self.block(node.finalbody)}
        if isinstance(node, (ast.With, ast.AsyncWith)):
            prefix = [{"s": "expr", "line": line, "value": self.expr(item.context_expr)} for item in node.items]
            return prefix + self.block(node.body)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return {"s": "def", "line": line, "name": node.name}
        if isinstance(node, ast.ClassDef):
            return {"s": "def", "line": line, "name": node.name}
        if isinstance(node, (ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom)):
            return None
        self.unsupported.append({"line": line, "construct": type(node).__name__})
        return {"s": "unsupported", "line": line, "construct": type(node).__name__}


def _assigned_names(node):
    """Names bound inside a function body, excluding nested scopes."""
    return set().union(*(_module_statement_bindings(stmt) for stmt in node.body))


def _declared(node, kind):
    out, pending = set(), list(node.body)
    while pending:
        item = pending.pop()
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(item, kind):
            out.update(item.names)
        pending.extend(ast.iter_child_nodes(item))
    return out


def _function(node, qualified, class_name, lowerer):
    args = node.args
    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    params = []
    for arg, default in zip(positional, defaults):
        params.append({"name": arg.arg, "annotation": ast.unparse(arg.annotation) if arg.annotation else None,
                       "default": lowerer.expr(default) if default is not None else None, "rest": False})
    if args.vararg:
        params.append({"name": args.vararg.arg, "annotation": None, "default": None, "rest": True})
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        params.append({"name": arg.arg, "annotation": ast.unparse(arg.annotation) if arg.annotation else None,
                       "default": lowerer.expr(default) if default is not None else None, "rest": False})
    if args.kwarg:
        params.append({"name": args.kwarg.arg, "annotation": None, "default": None, "rest": True})
    start = len(lowerer.unsupported)
    body = lowerer.block(node.body)
    globals_ = _declared(node, ast.Global) | _declared(node, ast.Nonlocal)
    local_names = (_assigned_names(node) - globals_) | {p["name"] for p in params}
    return {
        "id": "fn:" + qualified, "name": node.name, "qualified_name": qualified, "class_name": class_name,
        "line": node.lineno, "end_line": getattr(node, "end_lineno", node.lineno),
        "is_async": isinstance(node, ast.AsyncFunctionDef),
        "decorators": [ast.unparse(d)[:80] for d in node.decorator_list],
        "params": params, "locals": sorted(local_names), "nonlocal": sorted(globals_),
        "body": body, "unsupported": lowerer.unsupported[start:],
    }


def _module_statement_bindings(statement):
    """Possible module bindings, without descending into nested lexical scopes."""
    names, pending = set(), [statement]
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
            # The body has its own scope, but defaults, decorators and
            # annotations can bind names in the enclosing scope. Include
            # annotations conservatively even when evaluation is deferred.
            pending.extend([node.args, *node.decorator_list])
            if node.returns is not None:
                pending.append(node.returns)
            continue
        if isinstance(node, ast.ClassDef):
            names.add(node.name)
            # Class headers and decorators execute in the enclosing scope;
            # the class body has separate namespace rules.
            pending.extend([*node.bases, *node.keywords, *node.decorator_list])
            continue
        if isinstance(node, ast.Lambda):
            # Defaults execute at definition time, unlike the lambda body.
            pending.append(node.args)
            continue
        if isinstance(node, ast.comprehension):
            # Comprehension iteration targets belong to the implicit inner
            # scope; walrus assignments in expressions still reach outward.
            pending.extend([node.iter, *node.ifs])
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            names.add(node.name)
        if isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
        pending.extend(ast.iter_child_nodes(node))
    return names


def _scope_bindings(node):
    counts = Counter()
    for stmt in node.body:
        counts.update(_module_statement_bindings(stmt))
    return counts


def _scope_writes(node, declaration):
    return _assigned_names(node) & _declared(node, declaration)


def _ambiguous_local_bindings(node):
    counts = _scope_bindings(node)
    ambiguous = {name for name, count in counts.items() if count > 1}
    if not isinstance(node, ast.Module):
        ambiguous.update(_declared(node, ast.Global))
        ambiguous.update(_declared(node, ast.Nonlocal))
        # Nonlocal writes in descendants can change an enclosing binding.
        # Conservatively invalidate a matching declaration even if the
        # nearest enclosing owner cannot be established statically.
        for child in ast.walk(node):
            if child is not node and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                ambiguous.update(_scope_writes(child, ast.Nonlocal))
    return ambiguous


def lower_module(source: str, path: str = "<memory>") -> dict:
    module = {"ir_version": IR_VERSION, "language": "python", "path": path,
              "source_sha256": source_hash(source), "truncated": False, "imports": {},
              "module_bindings": [], "classes": {}, "functions": {}, "diagnostics": []}
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        module["diagnostics"].append({"kind": "SyntaxError", "line": error.lineno or 0,
                                      "message": "Python parser reported invalid source."})
        return module
    lowerer = _Lowerer()
    bindings = Counter()
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                local = alias.asname or alias.name.split(".")[0]
                bindings[local] += 1
                module["imports"][local] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                local = alias.asname or alias.name
                bindings[local] += 1
                module["imports"][local] = f"{stmt.module or ''}.{alias.name}"
        else:
            bindings.update(_module_statement_bindings(stmt))
    global_writes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            global_writes.update(_scope_writes(node, ast.Global))
    module["wildcard_import"] = "*" in bindings
    module["module_bindings"] = sorted(set(bindings) | global_writes)
    # Any possible module rebinding invalidates the corresponding static
    # callable declaration or import. Wildcards additionally invalidate
    # global lookup in the cost engine without dropping source definitions.
    ambiguous = {name for name, count in bindings.items() if count > 1} | global_writes
    for name in ambiguous:
        module["imports"].pop(name, None)

    stack = [(tree, "", None)]
    while stack:
        node, scope, class_name = stack.pop()
        scope_ambiguous = _ambiguous_local_bindings(node) if scope else ambiguous
        for child in reversed(getattr(node, "body", [])):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                    and child.name in scope_ambiguous:
                continue
            if isinstance(child, ast.ClassDef):
                qualified = f"{scope}.{child.name}" if scope else child.name
                module["classes"][qualified] = {
                    "bases": [ast.unparse(b)[:80] for b in child.bases],
                    "methods": {m.name: f"{qualified}.{m.name}" for m in child.body
                                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))},
                    "line": child.lineno,
                }
                stack.append((child, qualified, qualified))
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified = f"{scope}.{child.name}" if scope else child.name
                if len(module["functions"]) >= MAX_FUNCTIONS:
                    module["truncated"] = True
                    continue
                module["functions"][qualified] = _function(child, qualified, class_name, lowerer)
                stack.append((child, qualified, None))
    return module
