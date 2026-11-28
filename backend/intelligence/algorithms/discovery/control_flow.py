"""Language-neutral flow IR, control-flow graph and data flow (closure W1 / SEM-02, SEM-03).

Each language front end lowers one function into the flow IR (``FLOW_IR_VERSION``):
a bounded tree of statements, each listing the names it reads and writes, how the
values it assigns are formed, and the effects it performs (method calls, stores,
calls, compound assignment). Python is lowered here (``python_statements``);
JavaScript and TypeScript by ``benchmark_worker/control_flow.cjs``. ``analyze``
is the one analysis for every language. It validates the IR, builds the CFG
(short-circuit conditions become edges), checks the graph's invariants and
computes, for normal synchronous flow:

- may-reaching definitions for every read (use-def), and the reads some path
  reaches before any definition;
- flow-sensitive may points-to over abstract objects (parameters, allocation
  sites, unknown results, merged element contents), from which every block
  reports the names whose objects it may mutate, through any alias;
- an explicit list of effects that could not be established.

Nothing is executed. Constructs outside the IR are recorded as unsupported and
make the graph partial; an effect without a documented contract is unknown and
is never assumed to be pure.
"""

import ast
import builtins as _builtins

FLOW_IR_VERSION = "samanvaya-flow-ir-v2"
FLOW_VERSION = 2
LANGUAGES = frozenset({"python", "javascript", "typescript"})
LIMIT = 96                       # lowered statements and condition tests per function
_MAX_BLOCKS = 4 * LIMIT
_MAX_NAMES = 64
_MAX_NAME = 128
_MAX_DEPTH = 24

OPS = frozenset({"simple", "branch", "loop", "return", "break", "continue", "raise", "bind", "unknown", "sequence"})
SOURCE_KINDS = frozenset({"name", "element", "container", "value", "choice", "call", "augment", "unpack"})
KINDS = frozenset({"list", "tuple", "dict", "set", "deque", "str", "int", "float", "bool", "none", "iterator",
                   "range", "map", "object"})
EDGE_LABELS = frozenset({"next", "true", "false", "back", "continue", "break", "return", "raise", "unknown"})
_SCALARS = frozenset({"int", "float", "bool", "str", "none"})
_REBINDING = _SCALARS | {"tuple", "range"}
ASSUMPTIONS = (
    "Normal synchronous flow only: exceptions raised inside calls and operations are not edges.",
    "Parameters of a mutable or unknown kind may refer to the same object (reported separately).",
    "Built-in and documented library effects follow their documented contracts; method contracts are used "
    "only for receivers of an established kind.",
    "Element and attribute contents of an object are merged into one abstract location.",
    "Arithmetic on a number, string or tuple yields a value of the same family (operator overloading aside).",
)


class _Unsupported(Exception):
    pass


class _Limit(Exception):
    pass


# ---------------------------------------------------------------------------
# Python front end
# ---------------------------------------------------------------------------

_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_CONTAINERS = {ast.List: "list", ast.Tuple: "tuple", ast.Set: "set", ast.Dict: "dict", ast.ListComp: "list",
               ast.SetComp: "set", ast.DictComp: "dict", ast.GeneratorExp: "iterator", ast.JoinedStr: "str"}
_OPERATORS = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.BitOr: "or", ast.BitAnd: "and", ast.BitXor: "xor"}


def _constant_kind(value):
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    return "none" if value is None else None


class _Facts:
    def __init__(self):
        self.reads, self.writes, self.may_writes = set(), set(), set()
        self.assigns, self.effects = [], []

    def document(self):
        names = self.reads | self.writes | self.may_writes
        if (len(names) > _MAX_NAMES or any(len(n) > _MAX_NAME for n in names)
                or len(self.assigns) > _MAX_NAMES or len(self.effects) > _MAX_NAMES):
            raise _Limit
        return {"reads": sorted(self.reads), "writes": sorted(self.writes),
                "may_writes": sorted(self.may_writes - self.writes), "assigns": self.assigns, "effects": self.effects}


def _names_in(node, scope):
    """Loaded names of an expression; a comprehension variable stands for what it iterates."""
    found = set()
    if node is None:
        return found
    if isinstance(node, ast.Name):
        if isinstance(node.ctx, ast.Load):
            found.update(scope.get(node.id, (node.id,)))
        return found
    if isinstance(node, _COMPREHENSIONS):
        inner = dict(scope)
        for generator in node.generators:
            iterated = _names_in(generator.iter, inner)
            found |= iterated
            for target in ast.walk(generator.target):
                if isinstance(target, ast.Name):
                    inner[target.id] = tuple(sorted(iterated))
            for condition in generator.ifs:
                found |= _names_in(condition, inner)
        for part in ([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]):
            found |= _names_in(part, inner)
        return found
    for child in ast.iter_child_nodes(node):
        found |= _names_in(child, scope)
    return found


def _loaded(nodes, scope):
    found = set()
    for node in nodes:
        found |= _names_in(node, scope)
    return sorted(found)


def _ref(expression, scope):
    """The names an object may come from: the root of a subscript/attribute chain
    (``element`` when reached through one)."""
    element = False
    while isinstance(expression, (ast.Subscript, ast.Attribute)):
        expression, element = expression.value, True
    if isinstance(expression, ast.Name):
        if expression.id in scope:
            return {"names": list(scope[expression.id]), "element": True} if scope[expression.id] else None
        return {"names": [expression.id], "element": element}
    return None


def _call(node, scope):
    args = [_loaded([a.value if isinstance(a, ast.Starred) else a], scope) for a in node.args]
    keywords = {(k.arg or "**"): _loaded([k.value], scope) for k in node.keywords}
    common = {"args": args, "keywords": keywords,
              "starred": any(isinstance(a, ast.Starred) for a in node.args) or "**" in keywords}
    func = node.func
    if isinstance(func, ast.Name) and func.id not in scope:
        return {"kind": "call", "callee": func.id, **common}
    if isinstance(func, ast.Attribute):
        receiver = _ref(func.value, scope)
        if receiver is not None:
            return {"kind": "method", "receiver": receiver, "method": func.attr, **common}
    return {"kind": "call", "callee": None, **common, "args": args + [_loaded([func], scope)]}


def _source(value, scope):
    if isinstance(value, ast.Name):
        if value.id in scope:
            return {"kind": "element", "names": list(scope[value.id]), "of": None}
        return {"kind": "name", "names": [value.id]}
    if isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Slice):
        return {"kind": "value", "constant": None, "names": _loaded([value], scope)}
    if isinstance(value, (ast.Subscript, ast.Attribute)):
        ref = _ref(value, scope)
        if ref:
            return {"kind": "element", "names": ref["names"], "of": None}
    container = _CONTAINERS.get(type(value))
    if container:
        return {"kind": "container", "container": container, "names": _loaded([value], scope)}
    if isinstance(value, ast.Constant):
        return {"kind": "value", "constant": _constant_kind(value.value), "names": []}
    if isinstance(value, ast.Compare) or (isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not)):
        return {"kind": "value", "constant": "bool", "names": []}
    if isinstance(value, ast.Call):
        return {"kind": "call", "call": _call(value, scope)}
    if isinstance(value, (ast.BoolOp, ast.IfExp)):
        return {"kind": "choice", "names": _loaded([value], scope)}
    return {"kind": "value", "constant": _literal_kind(value), "names": _loaded([value], scope)}


def _literal_kind(value):
    """Kind of an expression built only from literals (``-1``, ``2 ** 10``), else None."""
    kinds = set()
    for node in ast.walk(value):
        if isinstance(node, (ast.Name, ast.Call, ast.Attribute, ast.Subscript)):
            return None
        if isinstance(node, ast.Constant):
            kinds.add(_constant_kind(node.value))
    if kinds and kinds <= {"int", "bool"}:
        return "int"
    if kinds and kinds <= {"int", "float", "bool"}:
        return "float"
    return "str" if kinds == {"str"} else None


def _bind(name, value, facts, scope, may):
    (facts.may_writes if may else facts.writes).add(name)
    facts.assigns.append({"target": name, "may": may, "source": _source(value, scope)})


def _expr(node, facts, scope, conditional=False):
    if node is None:
        return
    if isinstance(node, (ast.Lambda, ast.Await, ast.Yield, ast.YieldFrom)):
        raise _Unsupported(f"{type(node).__name__} expression")
    if isinstance(node, ast.Name):
        if isinstance(node.ctx, ast.Load):
            facts.reads.update(scope.get(node.id, (node.id,)))
        return
    if isinstance(node, ast.NamedExpr):
        if scope:
            raise _Unsupported("assignment expression inside a comprehension")
        _expr(node.value, facts, scope, conditional)
        _bind(node.target.id, node.value, facts, scope, conditional)
        return
    if isinstance(node, ast.BoolOp):
        _expr(node.values[0], facts, scope, conditional)
        for value in node.values[1:]:
            _expr(value, facts, scope, True)
        return
    if isinstance(node, ast.IfExp):
        _expr(node.test, facts, scope, conditional)
        _expr(node.body, facts, scope, True)
        _expr(node.orelse, facts, scope, True)
        return
    if isinstance(node, _COMPREHENSIONS):
        inner = dict(scope)
        for generator in node.generators:
            if generator.is_async:
                raise _Unsupported("asynchronous comprehension")
            _expr(generator.iter, facts, inner, conditional)
            iterated = tuple(sorted(_names_in(generator.iter, inner)))
            for target in ast.walk(generator.target):
                if isinstance(target, ast.Name):
                    inner[target.id] = iterated
            for condition in generator.ifs:
                _expr(condition, facts, inner, True)
        for part in ([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]):
            _expr(part, facts, inner, True)   # runs zero or more times
        return
    if isinstance(node, ast.Call):
        _expr(node.func, facts, scope, conditional)
        for argument in node.args:
            _expr(argument, facts, scope, conditional)
        for keyword in node.keywords:
            _expr(keyword.value, facts, scope, conditional)
        facts.effects.append(_call(node, scope))
        return
    for child in ast.iter_child_nodes(node):
        _expr(child, facts, scope, conditional)


def _store_target(target, value_names, facts):
    _expr(target.value, facts, {})
    if isinstance(target, ast.Subscript):
        _expr(target.slice, facts, {})
    receiver = _ref(target.value, {})
    if receiver is None:
        raise _Unsupported("store into a computed object")
    facts.effects.append({"kind": "store", "receiver": receiver, "values": value_names})


def _assign_target(target, value, facts):
    if isinstance(target, ast.Name):
        _bind(target.id, value, facts, {}, False)
    elif isinstance(target, (ast.Tuple, ast.List)) and all(isinstance(e, ast.Name) for e in target.elts):
        if (isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts)
                and not any(isinstance(e, ast.Starred) for e in value.elts)):
            for element, part in zip(target.elts, value.elts):
                _bind(element.id, part, facts, {}, False)
        else:
            for element in target.elts:
                facts.writes.add(element.id)
                facts.assigns.append({"target": element.id, "may": False,
                                      "source": {"kind": "unpack", "names": _loaded([value], {})}})
    elif isinstance(target, (ast.Subscript, ast.Attribute)):
        _store_target(target, _loaded([value], {}), facts)
    else:
        raise _Unsupported("assignment target")


def _conservative(statement):
    """Facts for a statement outside the IR: everything it names may be read,
    written and mutated by an unknown operation."""
    facts = _Facts()
    for node in ast.walk(statement):
        if isinstance(node, ast.Name):
            (facts.reads if isinstance(node.ctx, ast.Load) else facts.may_writes).add(node.id)
        elif isinstance(node, ast.arg):
            facts.may_writes.add(node.arg)
    named = sorted(facts.reads | facts.may_writes)
    facts.assigns = [{"target": name, "may": True, "source": {"kind": "unpack", "names": named}}
                     for name in sorted(facts.may_writes)]
    facts.effects = [{"kind": "call", "callee": None, "args": [named], "keywords": {}, "starred": False}]
    return facts.document()


def python_statements(function):
    """Flow IR for a Python function (``FunctionDef``/``AsyncFunctionDef``/``Lambda``)."""
    count = 0

    def tick():
        nonlocal count
        count += 1
        if count > LIMIT:
            raise _Limit

    def leaf(expression):
        tick()
        facts = _Facts()
        _expr(expression, facts, {})
        return {"op": "test", "line": expression.lineno, "end": expression.end_lineno or expression.lineno,
                **facts.document()}

    def condition(expression):
        if isinstance(expression, ast.BoolOp):
            return {"op": "and" if isinstance(expression.op, ast.And) else "or",
                    "operands": [condition(value) for value in expression.values]}
        if isinstance(expression, ast.UnaryOp) and isinstance(expression.op, ast.Not):
            return {"op": "not", "operand": condition(expression.operand)}
        return leaf(expression)

    def lower(statement):
        tick()
        base = {"line": statement.lineno, "end": statement.end_lineno or statement.lineno, "body": [], "otherwise": []}
        try:
            return {**base, **shape(statement)}
        except _Unsupported as error:
            return {**base, "op": "unknown", "reason": str(error)[:160], **_conservative(statement)}

    def shape(statement):
        facts = _Facts()
        if isinstance(statement, ast.If):
            return {"op": "branch", "condition": condition(statement.test), "body": [lower(s) for s in statement.body],
                    "otherwise": [lower(s) for s in statement.orelse], **facts.document()}
        if isinstance(statement, ast.While):
            return {"op": "loop", "condition": condition(statement.test), "body": [lower(s) for s in statement.body],
                    "otherwise": [lower(s) for s in statement.orelse], **facts.document()}
        if isinstance(statement, ast.For):
            if any(isinstance(n, ast.expr) and not isinstance(n, (ast.Name, ast.Tuple, ast.List))
                   for n in ast.walk(statement.target)):
                raise _Unsupported("loop target pattern")
            header = leaf(statement.iter)
            tick()
            iterated = statement.iter
            of = iterated.func.id if isinstance(iterated, ast.Call) and isinstance(iterated.func, ast.Name) else None
            bound = _Facts()
            for name in (n.id for n in ast.walk(statement.target) if isinstance(n, ast.Name)):
                bound.writes.add(name)
                bound.assigns.append({"target": name, "may": False,
                                      "source": {"kind": "element", "names": _loaded([iterated], {}), "of": of}})
            # The target is defined only on an iteration edge, including for an empty
            # iterable whose target already has an outer binding.
            bind = {"op": "bind", "line": statement.lineno, "end": statement.lineno, "body": [], "otherwise": [],
                    **bound.document()}
            return {"op": "loop", "condition": header, "body": [bind] + [lower(s) for s in statement.body],
                    "otherwise": [lower(s) for s in statement.orelse], **facts.document()}
        if isinstance(statement, ast.Return):
            _expr(statement.value, facts, {})
            return {"op": "return", **facts.document()}
        if isinstance(statement, ast.Raise):
            _expr(statement.exc, facts, {})
            _expr(statement.cause, facts, {})
            return {"op": "raise", **facts.document()}
        if isinstance(statement, (ast.Break, ast.Continue, ast.Pass)):
            op = {ast.Break: "break", ast.Continue: "continue", ast.Pass: "simple"}[type(statement)]
            return {"op": op, **facts.document()}
        if isinstance(statement, ast.Assign):
            _expr(statement.value, facts, {})
            for target in statement.targets:
                _assign_target(target, statement.value, facts)
            return {"op": "simple", **facts.document()}
        if isinstance(statement, ast.AnnAssign):
            if statement.value is not None:
                _expr(statement.value, facts, {})
                _assign_target(statement.target, statement.value, facts)
            return {"op": "simple", **facts.document()}
        if isinstance(statement, ast.AugAssign):
            _expr(statement.value, facts, {})
            values = _loaded([statement.value], {})
            operator = _OPERATORS.get(type(statement.op), "other")
            target = statement.target
            if isinstance(target, ast.Name):
                facts.reads.add(target.id)
                facts.writes.add(target.id)
                facts.effects.append({"kind": "augment", "receiver": {"names": [target.id], "element": False},
                                      "operator": operator, "values": values})
                facts.assigns.append({"target": target.id, "may": False, "source": {
                    "kind": "augment", "names": [target.id], "values": values, "operator": operator}})
            elif isinstance(target, (ast.Subscript, ast.Attribute)):
                _store_target(target, values, facts)
            else:
                raise _Unsupported("augmented assignment target")
            return {"op": "simple", **facts.document()}
        if isinstance(statement, ast.Expr):
            _expr(statement.value, facts, {})
            return {"op": "simple", **facts.document()}
        raise _Unsupported(f"{type(statement).__name__} statement")

    try:
        if isinstance(function, ast.Lambda):
            tick()
            facts = _Facts()
            _expr(function.body, facts, {})
            line = function.body.lineno
            statements = [{"op": "return", "line": line, "end": function.body.end_lineno or line, "body": [],
                           "otherwise": [], **facts.document()}]
        else:
            statements = [lower(statement) for statement in function.body]
    except _Unsupported as error:
        return {"version": FLOW_IR_VERSION, "language": "python", "status": "unsupported", "reason": str(error)[:160]}
    except (_Limit, RecursionError):
        return {"version": FLOW_IR_VERSION, "language": "python", "status": "unsupported", "reason": "control-flow limit"}
    return {"version": FLOW_IR_VERSION, "language": "python", "status": "lowered", "statements": statements}


# ---------------------------------------------------------------------------
# IR validation
# ---------------------------------------------------------------------------

def _name_list(value):
    return (isinstance(value, list) and len(value) <= _MAX_NAMES
            and all(isinstance(n, str) and 0 < len(n) <= _MAX_NAME for n in value))


def _short(value, limit=_MAX_NAME):
    return isinstance(value, str) and 0 < len(value) <= limit


def _ref_ok(ref):
    return (isinstance(ref, dict) and _name_list(ref.get("names")) and bool(ref["names"])
            and isinstance(ref.get("element"), bool))


def _call_ok(spec):
    if not isinstance(spec, dict):
        return False
    args, keywords = spec.get("args"), spec.get("keywords", {})
    if not (isinstance(args, list) and len(args) <= _MAX_NAMES and all(_name_list(a) for a in args)):
        return False
    if not (isinstance(keywords, dict) and len(keywords) <= _MAX_NAMES
            and all(_short(k) and _name_list(v) for k, v in keywords.items())):
        return False
    if not isinstance(spec.get("starred", False), bool):
        return False
    if spec.get("kind") == "method":
        return _ref_ok(spec.get("receiver")) and _short(spec.get("method"))
    if spec.get("kind") == "call":
        return ((spec.get("callee") is None or _short(spec["callee"]))
                and isinstance(spec.get("construct", False), bool))
    return False


def _effect_ok(effect):
    if not isinstance(effect, dict):
        return False
    kind = effect.get("kind")
    if kind in ("method", "call"):
        return _call_ok(effect)
    if kind == "store":
        return _ref_ok(effect.get("receiver")) and _name_list(effect.get("values"))
    if kind == "augment":
        return (_ref_ok(effect.get("receiver")) and _short(effect.get("operator"), 16)
                and _name_list(effect.get("values")))
    return False


def _source_ok(source):
    if not isinstance(source, dict):
        return False
    kind = source.get("kind")
    if kind == "call":
        return _call_ok(source.get("call"))
    if kind not in SOURCE_KINDS or not _name_list(source.get("names")):
        return False
    if kind == "container":
        return source.get("container") in KINDS
    if kind == "value":
        return source.get("constant") is None or source.get("constant") in KINDS
    if kind == "element":
        return source.get("of") is None or _short(source["of"])
    if kind == "augment":
        return _name_list(source.get("values")) and _short(source.get("operator"), 16)
    return True


def _facts_ok(node):
    assigns, effects = node.get("assigns"), node.get("effects")
    return (all(_name_list(node.get(key)) for key in ("reads", "writes", "may_writes"))
            and isinstance(assigns, list) and len(assigns) <= _MAX_NAMES
            and all(isinstance(a, dict) and _short(a.get("target")) and isinstance(a.get("may"), bool)
                    and _source_ok(a.get("source")) for a in assigns)
            and isinstance(effects, list) and len(effects) <= _MAX_NAMES and all(_effect_ok(e) for e in effects))


def _lines_ok(node):
    line, end = node.get("line"), node.get("end")
    return (isinstance(line, int) and isinstance(end, int) and not isinstance(line, bool)
            and not isinstance(end, bool) and 0 < line <= end)


def validate_ir(document):
    """None when ``document`` is well-formed flow IR, otherwise the first problem found."""
    if not isinstance(document, dict) or document.get("version") != FLOW_IR_VERSION:
        return "unsupported flow IR version"
    if document.get("language") not in LANGUAGES:
        return "unsupported language"
    if document.get("status") == "unsupported":
        return None if _short(document.get("reason"), 240) else "malformed unsupported reason"
    if document.get("status") != "lowered" or not isinstance(document.get("statements"), list):
        return "malformed flow IR document"
    budget = [0]

    def spend():
        budget[0] += 1
        return budget[0] <= 2 * LIMIT

    def condition(node, depth):
        if not spend() or depth > _MAX_DEPTH or not isinstance(node, dict):
            return "malformed or oversized condition"
        op = node.get("op")
        if op in ("and", "or"):
            operands = node.get("operands")
            if not isinstance(operands, list) or len(operands) < 2:
                return f"'{op}' needs at least two operands"
            return next((e for e in (condition(o, depth + 1) for o in operands) if e), None)
        if op == "not":
            return condition(node.get("operand"), depth + 1)
        if op == "test":
            return None if _lines_ok(node) and _facts_ok(node) else "malformed condition test"
        return "unknown condition operator"

    def statement(node, depth):
        if not spend() or depth > _MAX_DEPTH or not isinstance(node, dict):
            return "malformed or oversized operation"
        op = node.get("op")
        if op not in OPS:
            return "unknown operation"
        if not _lines_ok(node) or not _facts_ok(node):
            return f"malformed '{op}' operation"
        if op in ("branch", "loop"):
            problem = condition(node.get("condition"), depth + 1)
            if problem:
                return problem
        elif node.get("condition") is not None:
            return f"'{op}' cannot carry a condition"
        for key in ("body", "otherwise"):
            children = node.get(key, [])
            if not isinstance(children, list) or (children and op not in ("branch", "loop", "sequence")):
                return f"'{op}' cannot carry '{key}'"
            problem = next((e for e in (statement(c, depth + 1) for c in children) if e), None)
            if problem:
                return problem
        for key in ("init", "update"):
            child = node.get(key)
            if child is None:
                continue
            if op != "loop":
                return f"'{op}' cannot carry '{key}'"
            problem = statement(child, depth + 1)
            if problem:
                return problem
        if op == "unknown" and not _short(node.get("reason"), 240):
            return "an unsupported operation must state its reason"
        return None

    return next((e for e in (statement(s, 0) for s in document["statements"]) if e), None)


# ---------------------------------------------------------------------------
# Control-flow graph
# ---------------------------------------------------------------------------

def _block(index, op_id, op, node, line=None, end=None):
    return {"id": index, "op_id": op_id, "op": op, "line": node.get("line", line), "end": node.get("end", end),
            "reads": list(node.get("reads", [])), "writes": list(node.get("writes", [])),
            "may_writes": list(node.get("may_writes", [])), "assigns": node.get("assigns", []),
            "effects": node.get("effects", [])}


def _build(statements, parameters):
    blocks = [_block(0, "op:entry", "entry", {"writes": list(parameters)})]
    edges, terminals, unsupported = [], [], []
    tests = {"branch", "loop", "test"}
    unreachable = [0]

    def add(op, op_id, node):
        if len(blocks) >= _MAX_BLOCKS:
            raise _Limit
        blocks.append(_block(len(blocks), op_id, op, node))
        return len(blocks) - 1

    def link(incoming, target, label=None):
        for source, original in incoming:
            # A test keeps its outcome label; other blocks take the edge's role.
            keep = blocks[source]["op"] in tests or original != "next"
            edges.append((source, target, original if keep or label is None else label))

    def condition(node, op_id, incoming, header):
        if node["op"] == "test":
            op, leaf_id = header.pop() if header else ("test", op_id)
            index = add(op, leaf_id, node)
            link(incoming, index)
            return [(index, "true")], [(index, "false")], index
        if node["op"] == "not":
            true, false, first = condition(node["operand"], op_id + ".not", incoming, header)
            return false, true, first
        collected, current, first = [], incoming, None
        for position, operand in enumerate(node["operands"]):
            true, false, start = condition(operand, f"{op_id}.{node['op']}{position}", current, header)
            first = start if first is None else first
            if node["op"] == "and":
                collected, current = collected + false, true
            else:
                collected, current = collected + true, false
        return (current, collected, first) if node["op"] == "and" else (collected, current, first)

    def sequence(nodes, incoming, prefix, loop):
        for position, node in enumerate(nodes):
            op_id = f"{prefix}{position}"
            if not incoming:
                unreachable[0] += len(nodes) - position
                break
            op = node["op"]
            if op == "sequence":
                incoming = sequence(node["body"], incoming, f"{op_id}.body.", loop)
            elif op == "branch":
                true, false, _ = condition(node["condition"], op_id, incoming, [("branch", op_id)])
                incoming = (sequence(node["body"], true, f"{op_id}.body.", loop)
                            + sequence(node.get("otherwise", []), false, f"{op_id}.else.", loop))
            elif op == "loop":
                if node.get("init") is not None:
                    index = add("simple", op_id + ".init", node["init"])
                    link(incoming, index)
                    incoming = [(index, "next")]
                true, false, head = condition(node["condition"], op_id, incoming, [("loop", op_id)])
                continues, breaks = [], []
                back = sequence(node["body"], true, f"{op_id}.body.", (continues, breaks))
                if node.get("update") is not None:
                    update = add("simple", op_id + ".update", node["update"])
                    link(back, update)
                    edges.extend((source, update, "continue") for source in continues)
                    edges.append((update, head, "back"))
                else:
                    link(back, head, "back")
                    edges.extend((source, head, "continue") for source in continues)
                incoming = sequence(node.get("otherwise", []), false, f"{op_id}.else.", loop) + breaks
            elif op in ("return", "raise"):
                index = add(op, op_id, node)
                link(incoming, index)
                terminals.append((index, op))
                incoming = []
            elif op in ("break", "continue") and loop is not None:
                index = add(op, op_id, node)
                link(incoming, index)
                (loop[1].append((index, "break")) if op == "break" else loop[0].append(index))
                incoming = []
            else:
                kind = op if op in ("simple", "bind") else "unknown"
                index = add(kind, op_id, node)
                link(incoming, index)
                if kind == "unknown":
                    reason = node.get("reason") or f"'{op}' outside a loop"
                    unsupported.append({"op_id": op_id, "line": node.get("line"), "reason": reason})
                    terminals.append((index, "unknown"))
                incoming = [(index, "next")]
        return incoming

    fallthrough = sequence(statements, [(0, "next")], "op:", None)
    exit_index = add("exit", "op:exit", {})
    link(fallthrough, exit_index)
    edges.extend((source, exit_index, label) for source, label in terminals)
    return blocks, edges, unsupported, unreachable[0]


def validate_graph(blocks, edges):
    """Names of the graph invariants that do not hold (empty when the CFG is valid)."""
    failures = []

    def check(name, holds):
        if not holds and name not in failures:
            failures.append(name)

    count = len(blocks)
    check("block ids are positions", all(block["id"] == i for i, block in enumerate(blocks)))
    check("one entry, first", count > 1 and blocks[0]["op"] == "entry" and sum(b["op"] == "entry" for b in blocks) == 1)
    check("one exit, last", count > 1 and blocks[-1]["op"] == "exit" and sum(b["op"] == "exit" for b in blocks) == 1)
    check("edge endpoints exist", all(0 <= s < count and 0 <= t < count for s, t, _ in edges))
    if failures:
        return failures
    exit_index = count - 1
    check("edge labels are known", all(label in EDGE_LABELS for _, _, label in edges))
    check("nothing enters the entry", all(target != 0 for _, target, _ in edges))
    check("nothing leaves the exit", all(source != exit_index for source, _, _ in edges))
    outgoing = [[] for _ in blocks]
    for source, target, label in edges:
        outgoing[source].append((target, label))
    for block in blocks:
        out = outgoing[block["id"]]
        labels = sorted(label for _, label in out)
        op = block["op"]
        if op in ("branch", "loop", "test"):
            check("a test has one true and one false successor", labels == ["false", "true"])
        elif op in ("return", "raise"):
            check("return and raise go only to the exit", out == [(exit_index, op)])
        elif op == "unknown":
            check("an unsupported operation may also leave the function",
                  len(out) == 2 and (exit_index, "unknown") in out)
        elif op == "break":
            check("break has one successor", labels == ["break"])
        elif op == "continue":
            check("continue has one successor", labels == ["continue"])
        elif op != "exit":
            check("straight-line blocks have one successor", len(labels) == 1 and labels[0] in ("next", "back"))
    check("true and false edges leave only tests", all(
        blocks[source]["op"] in ("branch", "loop", "test") for source, _, label in edges if label in ("true", "false")))
    headers = {block["id"] for block in blocks if block["op"] == "loop"}
    updates = {block["id"] for block in blocks if block["op_id"].endswith(".update")}
    check("back edges return to a loop header", all(target in headers for _, target, label in edges if label == "back"))
    check("continue edges return to a loop header or update",
          all(target in headers | updates for _, target, label in edges if label == "continue"))
    seen, pending = {0}, [0]
    while pending:
        for target, _ in outgoing[pending.pop()]:
            if target not in seen:
                seen.add(target)
                pending.append(target)
    check("every block is reachable from the entry", len(seen) == count)
    check("operation ids are unique", len({block["op_id"] for block in blocks}) == count)
    return failures


# ---------------------------------------------------------------------------
# Reaching definitions
# ---------------------------------------------------------------------------

_UNDEFINED = -1


def _reaching(blocks, predecessors, parameters):
    """May-reaching definitions per read; False when the fixpoint did not settle."""
    locals_ = {n for block in blocks[1:] for n in block["writes"] + block["may_writes"]} - set(parameters)
    outgoing = [None] * len(blocks)
    outgoing[0] = {**{name: {_UNDEFINED} for name in locals_}, **{p: {0} for p in parameters}}
    blocks[0].update(reaching={}, uninitialized=[])
    for _ in range(2 * len(blocks) + 2):
        changed = False
        for block in blocks[1:]:
            index = block["id"]
            definitions = {}
            for pred in predecessors[index]:
                for name, sites in (outgoing[pred] or {}).items():
                    definitions.setdefault(name, set()).update(sites)
            block["reaching"] = {name: sorted(s for s in definitions.get(name, ()) if s >= 0) for name in block["reads"]}
            block["uninitialized"] = sorted(n for n in block["reads"] if _UNDEFINED in definitions.get(n, ()))
            result = {name: set(sites) for name, sites in definitions.items()}
            for name in block["may_writes"]:
                result.setdefault(name, set()).add(index)
            for name in block["writes"]:
                result[name] = {index}
            if result != outgoing[index]:
                outgoing[index] = result
                changed = True
        if not changed:
            return True
    return False


# ---------------------------------------------------------------------------
# Effect contracts
# ---------------------------------------------------------------------------

def _contract(result=None, mutates=(), adds=(), element=False, callbacks=()):
    """``mutates``: positions ('self' for the receiver) whose objects change.
    ``adds``: (target, source) pairs; the target's contents may afterwards hold the
    source (an argument position, ('from', n) for arguments n.., or
    ('contents_from', n) for their contents). ``element``: the result may be an
    element of the receiver or arguments. ``callbacks``: argument positions or
    keyword names that are called."""
    return {"result": result, "mutates": tuple(mutates), "adds": tuple(adds), "element": element,
            "callbacks": tuple(callbacks)}


def _pure(result=None, element=False, callbacks=()):
    return _contract(result, element=element, callbacks=callbacks)


def _mutating(adds=None, element=False, callbacks=(), result="none"):
    return _contract(result, ("self",), (("self", adds),) if adds is not None else (), element, callbacks)


_ARGS = ("from", 0)
_ARG_CONTENTS = ("contents_from", 0)


def _table(pure=(), mutating=(), **special):
    table = {name: _pure(kind) for names, kind in pure for name in names}
    table.update({name: _mutating() for name in mutating})
    table.update(special)
    return table


_PY_STR = _table(pure=[(("join", "strip", "lstrip", "rstrip", "lower", "upper", "replace", "format", "title",
                         "capitalize", "casefold", "zfill", "ljust", "rjust", "center", "removeprefix",
                         "removesuffix", "swapcase", "expandtabs"), "str"),
                        (("startswith", "endswith", "isdigit", "isalpha", "isalnum", "isspace", "islower", "isupper",
                          "isnumeric", "isdecimal", "isidentifier"), "bool"),
                        (("find", "rfind", "index", "rindex", "count"), "int"),
                        (("split", "rsplit", "splitlines"), "list"), (("partition", "rpartition"), "tuple")])
_PY_LIST = _table(pure=[(("count", "index"), "int"), (("copy",), "list")], mutating=("remove", "clear", "reverse", "__imul__"),
                  append=_mutating(_ARGS), extend=_mutating(_ARG_CONTENTS), insert=_mutating(("from", 1)),
                  pop=_mutating(element=True, result=None), sort=_mutating(callbacks=("key",)),
                  __iadd__=_mutating(_ARG_CONTENTS))
_PY_DEQUE = {**_PY_LIST, "copy": _pure("deque"), "appendleft": _mutating(_ARGS), "extendleft": _mutating(_ARG_CONTENTS),
             "popleft": _mutating(element=True, result=None), "rotate": _mutating()}
_PY_DICT = _table(pure=[(("copy",), "dict"), (("keys", "values", "items"), "iterator")], mutating=("clear",),
                  get=_pure(element=True), setdefault=_mutating(_ARGS, element=True, result=None),
                  update=_mutating(_ARG_CONTENTS), pop=_mutating(element=True, result=None),
                  popitem=_mutating(element=True, result=None), __ior__=_mutating(_ARG_CONTENTS))
_PY_SET = _table(pure=[(("union", "intersection", "difference", "symmetric_difference", "copy"), "set"),
                       (("issubset", "issuperset", "isdisjoint"), "bool")],
                 mutating=("discard", "remove", "clear", "difference_update", "intersection_update",
                           "symmetric_difference_update", "__iand__", "__isub__", "__ixor__"),
                 add=_mutating(_ARGS), update=_mutating(_ARG_CONTENTS), pop=_mutating(element=True, result=None),
                 __ior__=_mutating(_ARG_CONTENTS))
_PY_METHODS = {"list": _PY_LIST, "deque": _PY_DEQUE, "dict": _PY_DICT, "set": _PY_SET, "str": _PY_STR,
               "int": _table(pure=[(("bit_length", "bit_count"), "int")]),
               "float": _table(pure=[(("is_integer",), "bool")]), "tuple": _table(pure=[(("count", "index"), "int")])}
_PY_IN_PLACE = {"add": "__iadd__", "mul": "__imul__", "or": "__ior__", "and": "__iand__", "sub": "__isub__",
                "xor": "__ixor__"}
_PY_BUILTINS = _table(
    pure=[(("len", "hash", "ord", "id", "int"), "int"), (("range",), "range"),
          (("abs", "sum", "pow", "round", "float"), "float"), (("list",), "list"), (("tuple", "divmod"), "tuple"),
          (("set", "frozenset"), "set"), (("dict",), "dict"), (("enumerate", "zip", "reversed", "iter"), "iterator"),
          (("str", "repr", "chr", "format", "bin", "hex", "oct"), "str"),
          (("bool", "isinstance", "issubclass", "any", "all", "callable", "hasattr"), "bool"),
          (("print",), "none"), (("type", "slice"), None)],
    min=_pure(element=True, callbacks=("key",)), max=_pure(element=True, callbacks=("key",)),
    sorted=_pure("list", callbacks=("key",)), map=_pure("iterator", callbacks=(0,)),
    filter=_pure("iterator", callbacks=(0,)), getattr=_pure(element=True),
    next=_contract(None, (0,), element=True), setattr=_contract("none", (0,), ((0, 2),)),
    delattr=_contract("none", (0,)))
_PY_LIBRARY = {
    "heapq": {"heappush": _contract("none", (0,), ((0, 1),)), "heappop": _contract(None, (0,), element=True),
              "heapify": _contract("none", (0,)), "heapreplace": _contract(None, (0,), ((0, 1),), element=True),
              "heappushpop": _contract(None, (0,), ((0, 1),), element=True),
              "nlargest": _pure("list", callbacks=("key",)), "nsmallest": _pure("list", callbacks=("key",)),
              "merge": _pure("iterator", callbacks=("key",))},
    "bisect": {**{name: _pure("int", callbacks=("key",)) for name in ("bisect", "bisect_left", "bisect_right")},
               **{name: _contract("none", (0,), ((0, 1),), callbacks=("key",))
                  for name in ("insort", "insort_left", "insort_right")}},
    "math": {"*": _pure("float")},
    "statistics": {"*": _pure("float")},
    "collections": {"deque": _pure("deque"), "Counter": _pure("dict"), "OrderedDict": _pure("dict"),
                    "defaultdict": _pure("dict", callbacks=(0,))},
    "itertools": {**{name: _pure("iterator") for name in ("chain", "product", "permutations", "combinations",
                                                          "combinations_with_replacement", "islice", "count",
                                                          "repeat", "cycle", "zip_longest", "pairwise")},
                  "accumulate": _pure("iterator", callbacks=(1, "func")),
                  "groupby": _pure("iterator", callbacks=(1, "key")),
                  **{name: _pure("iterator", callbacks=(0,)) for name in ("takewhile", "dropwhile", "filterfalse",
                                                                         "starmap")}},
    "functools": {"reduce": _pure(element=True, callbacks=(0,))},
    "copy": {"copy": _pure(), "deepcopy": _pure()},
    "random": {"shuffle": _contract("none", (0,)), "random": _pure("float"), "uniform": _pure("float"),
               "randint": _pure("int"), "randrange": _pure("int"), "choice": _pure(element=True),
               "sample": _pure("list")},
}

_JS_STR = _table(pure=[(("slice", "substring", "substr", "trim", "trimStart", "trimEnd", "toUpperCase",
                         "toLowerCase", "charAt", "replace", "replaceAll", "repeat", "padStart", "padEnd", "concat",
                         "at", "normalize", "toString"), "str"),
                        (("includes", "startsWith", "endsWith"), "bool"),
                        (("indexOf", "lastIndexOf", "charCodeAt", "codePointAt", "localeCompare"), "float"),
                        (("split",), "list"), (("match",), None)])
_JS_CALLBACKS = {"map": "list", "filter": "list", "flatMap": "list", "forEach": "none", "some": "bool",
                 "every": "bool", "findIndex": "float", "findLastIndex": "float"}
_JS_LIST = _table(pure=[(("slice", "concat", "flat"), "list"), (("indexOf", "lastIndexOf"), "float"),
                        (("includes",), "bool"), (("join", "toString"), "str"), (("keys", "values", "entries"), "iterator")],
                  mutating=("reverse", "copyWithin"),
                  push=_mutating(_ARGS, result="float"), unshift=_mutating(_ARGS, result="float"),
                  pop=_mutating(element=True, result=None), shift=_mutating(element=True, result=None),
                  splice=_mutating(("from", 2), element=True, result="list"), fill=_mutating(_ARGS, result=None),
                  sort=_mutating(callbacks=(0,), result=None), at=_pure(element=True),
                  find=_pure(element=True, callbacks=(0,)), findLast=_pure(element=True, callbacks=(0,)),
                  reduce=_pure(element=True, callbacks=(0,)), reduceRight=_pure(element=True, callbacks=(0,)),
                  **{name: _pure(kind, callbacks=(0,)) for name, kind in _JS_CALLBACKS.items()})
_JS_METHODS = {
    "list": _JS_LIST, "str": _JS_STR,
    "map": _table(pure=[(("has",), "bool"), (("keys", "values", "entries"), "iterator")], mutating=("delete", "clear"),
                  set=_mutating(_ARGS, result=None), get=_pure(element=True), forEach=_pure("none", callbacks=(0,))),
    "set": _table(pure=[(("has",), "bool"), (("keys", "values", "entries"), "iterator")], mutating=("delete", "clear"),
                  add=_mutating(_ARGS, result=None), forEach=_pure("none", callbacks=(0,))),
    "float": _table(pure=[(("toFixed", "toString", "toPrecision"), "str")]),
}
_JS_BUILTINS = _table(pure=[(("parseInt", "parseFloat", "Number", "BigInt"), "float"), (("isNaN", "isFinite", "Boolean"), "bool"),
                            (("String",), "str"), (("Array",), "list"), (("structuredClone",), None)])
_JS_CONSTRUCTORS = _table(pure=[(("Map", "WeakMap"), "map"), (("Set", "WeakSet"), "set"), (("Array",), "list"),
                                (("Date", "Error", "RegExp"), None)])
_JS_NAMESPACES = {
    "Math": {"*": _pure("float")},
    "JSON": {"stringify": _pure("str"), "parse": _pure()},
    "Object": {"keys": _pure("list"), "values": _pure("list"), "entries": _pure("list"), "fromEntries": _pure("object"),
               "is": _pure("bool"), "getPrototypeOf": _pure(), "create": _pure("object"),
               "assign": _contract(None, (0,), ((0, ("contents_from", 1)),), element=True),
               "freeze": _contract(None, (0,), element=True), "defineProperty": _contract(None, (0,), ((0, 2),))},
    "Array": {"isArray": _pure("bool"), "from": _pure("list", callbacks=(1,)), "of": _pure("list")},
    "Number": {**{n: _pure("bool") for n in ("isInteger", "isFinite", "isNaN", "isSafeInteger")},
               "parseFloat": _pure("float"), "parseInt": _pure("float")},
    "String": {"fromCharCode": _pure("str"), "fromCodePoint": _pure("str")},
    "console": {"*": _pure("none")},
}
_PY_BUILTIN_NAMES = frozenset(dir(_builtins))
_JS_GLOBAL_NAMES = frozenset({*_JS_BUILTINS, *_JS_CONSTRUCTORS, *_JS_NAMESPACES, "undefined", "NaN", "Infinity",
                              "globalThis", "Promise", "Symbol", "Reflect", "Proxy"})


def _annotation_kinds(text, language):
    """(kind, element kind) a parameter annotation establishes."""
    if not isinstance(text, str) or not text:
        return None, None
    text = text.replace(" ", "")
    if language == "python":
        outer, _, rest = text.partition("[")
        outer = outer.rsplit(".", 1)[-1]
        kind = {"list": "list", "List": "list", "Sequence": None, "dict": "dict", "Dict": "dict", "set": "set",
                "Set": "set", "frozenset": "set", "tuple": "tuple", "Tuple": "tuple", "deque": "deque", "str": "str",
                "int": "int", "float": "float", "bool": "bool", "Counter": "dict", "defaultdict": "dict",
                "OrderedDict": "dict"}.get(outer)
        element = None
        if kind in ("list", "set", "deque") and rest.endswith("]") and "," not in rest:
            element = _annotation_kinds(rest[:-1], language)[0]
        return kind, element
    if text.startswith("readonly"):
        text = text[len("readonly"):]
    if text.endswith("[]"):
        return "list", _annotation_kinds(text[:-2], language)[0]
    for prefix, kind in (("Array<", "list"), ("ReadonlyArray<", "list"), ("Map<", "map"), ("Set<", "set")):
        if text.startswith(prefix) and text.endswith(">"):
            inner = text[len(prefix):-1]
            return kind, (_annotation_kinds(inner, language)[0] if kind != "map" and "," not in inner else None)
    return {"string": "str", "number": "float", "boolean": "bool", "bigint": "float"}.get(text), None


# ---------------------------------------------------------------------------
# Points-to and effects
# ---------------------------------------------------------------------------

def _elem(loc):
    return loc if loc.startswith("elem:") else "elem:" + loc


class _Effects:
    """Flow-sensitive may points-to with a monotone, flow-insensitive heap."""

    def __init__(self, language, parameters, annotations, imports, module_names, dynamic_namespace, local_names):
        self.language = "python" if language == "python" else "javascript"
        self.parameters = list(parameters)
        self.imports = dict(imports or {})
        self.module_names = set(module_names or ())
        self.dynamic = dynamic_namespace
        self.locals = set(local_names)
        self.heap, self.kinds, self.opaque = {}, {"input": None}, {"input"}
        self.initial = {}
        for name in self.parameters:
            loc = "param:" + name
            kind, element = _annotation_kinds((annotations or {}).get(name), language)
            self.kinds[loc] = kind
            self.opaque.add(loc)
            if element:
                self.kinds[_elem(loc)] = element
            self.initial[name] = frozenset({loc} if kind in _SCALARS else {loc, "input"})

    # -- heap helpers -------------------------------------------------------
    def contents(self, loc):
        found = set(self.heap.get(loc, ()))
        if loc in self.opaque or loc.startswith(("elem:", "free:")):
            found.add(_elem(loc))
        return found

    def reach(self, locs):
        seen, pending = set(locs), list(locs)
        while pending:
            for nxt in self.contents(pending.pop()):
                if nxt not in seen:
                    seen.add(nxt)
                    pending.append(nxt)
        return seen

    def deep(self, locs):
        return self.reach({c for loc in locs for c in self.contents(loc)})

    def store(self, targets, values):
        for loc in targets:
            self.heap.setdefault(loc, set()).update(values)

    def fresh(self, site, kind, opaque=False):
        loc = "new:" + site
        if loc in self.kinds and self.kinds[loc] != kind:
            kind = None
        self.kinds[loc] = kind
        if opaque or kind is None:
            self.opaque.add(loc)
        return loc

    def kind_of(self, locs):
        kinds = {self.kinds.get(loc) for loc in locs if loc != "input"}
        return kinds.pop() if len(kinds) == 1 else None

    def derived(self, locs):
        kinds = {self.kinds.get(loc) for loc in locs if loc != "input"}
        if kinds and kinds <= {"int", "float", "bool"}:
            return "float" if "float" in kinds else "int"
        return kinds.pop() if len(kinds) == 1 and kinds <= {"str", "list", "tuple"} else None

    # -- names --------------------------------------------------------------
    def lookup(self, state, name):
        if name in state:
            return state[name]
        if name in self.locals or name in self.parameters:
            return frozenset()           # not defined on this path
        return frozenset({"free:" + name})

    def union(self, state, names):
        found = set()
        for name in names:
            found |= self.lookup(state, name)
        return found

    def ref(self, ref, state):
        base = self.union(state, ref["names"])
        return self.deep(base) if ref["element"] else base

    def local(self, name):
        return name in self.locals or name in self.parameters

    def builtin(self, name):
        return not self.local(name) and name not in self.module_names and not self.dynamic and (
            name in _PY_BUILTINS if self.language == "python" else name in _JS_BUILTINS)

    # -- contracts ----------------------------------------------------------
    def resolve(self, spec):
        """(contract, receiver names-or-None, reason) for a call or method effect."""
        if spec["kind"] == "method":
            names, method = spec["receiver"]["names"], spec["method"]
            root = names[0]
            if len(names) == 1 and not spec["receiver"]["element"] and not self.local(root):
                if root in self.imports:
                    module = self.imports[root].lstrip(".")
                    table = (_PY_LIBRARY if self.language == "python" else {}).get(module, {})
                    found = table.get(method) or table.get("*")
                    return found, None, None if found else f"'{module}.{method}' has no documented effect"
                if self.language != "python" and root in _JS_NAMESPACES and root not in self.module_names:
                    table = _JS_NAMESPACES[root]
                    found = table.get(method) or table.get("*")
                    return found, None, None if found else f"'{root}.{method}' has no documented effect"
            return None, names, None      # a method on a value: decided by the receiver's kind
        callee = spec.get("callee")
        if callee is None:
            return None, None, "a computed callee, or an operation outside the flow IR, may have any effect"
        if self.local(callee):
            return None, None, f"call through local value '{callee}'"
        if callee in self.imports:
            module, _, name = self.imports[callee].lstrip(".").rpartition(".")
            table = (_PY_LIBRARY if self.language == "python" else {}).get(module, {})
            found = table.get(name) or table.get("*")
            return found, None, None if found else f"'{module}.{name}' has no documented effect"
        if callee in self.module_names:
            return None, None, f"call to '{callee}': its effects are not summarised"
        if self.dynamic:
            return None, None, f"the module namespace is modified dynamically; '{callee}' is not established"
        if self.language == "python":
            found = _PY_BUILTINS.get(callee)
        else:
            found = (_JS_CONSTRUCTORS if spec.get("construct") else _JS_BUILTINS).get(callee)
        if found:
            return found, None, None
        builtin_names = _PY_BUILTIN_NAMES if self.language == "python" else _JS_GLOBAL_NAMES
        if callee in builtin_names:
            return None, None, f"built-in '{callee}' has no documented effect contract"
        return None, None, f"'{callee}' has no binding in this function or its module"

    def method_contract(self, spec, receiver):
        kind = self.kind_of(receiver) if receiver else None
        table = (_PY_METHODS if self.language == "python" else _JS_METHODS).get(kind, {})
        found = table.get(spec["method"])
        if found:
            return found, None
        label = ".".join(spec["receiver"]["names"][:1]) + ("[...]" if spec["receiver"]["element"] else "")
        if kind is None:
            return None, f"method '{spec['method']}' on '{label}', whose kind is not established"
        return None, f"'{kind}.{spec['method']}' has no documented effect"

    def pure_callable(self, name):
        if self.local(name) or name in self.module_names or self.dynamic:
            return False
        table = _PY_BUILTINS if self.language == "python" else _JS_BUILTINS
        contract = table.get(name)
        return bool(contract) and not contract["mutates"] and not contract["callbacks"]

    def gather(self, spec, state):
        args = [self.union(state, names) for names in spec["args"]]
        keywords = {key: self.union(state, names) for key, names in spec.get("keywords", {}).items()}
        everything = set().union(*args, *keywords.values()) if (args or keywords) else set()
        return args, keywords, everything

    def unknown(self, reason, touched):
        reached = self.reach(touched)
        self.opaque |= {loc for loc in reached if not loc.startswith("elem:")}
        self.store(reached, reached)
        return reached, reason

    def invoke(self, spec, state):
        """(mutated locations, unknown reason or None) for a call or method effect."""
        args, keywords, everything = self.gather(spec, state)
        contract, receiver_names, reason = self.resolve(spec)
        receiver = set()
        if receiver_names is not None:
            receiver = self.ref(spec["receiver"], state)
            contract, reason = self.method_contract(spec, receiver)
            if not receiver:
                contract, reason = None, f"the receiver of '{spec['method']}' is not defined on this path"
        if contract is None:
            return self.unknown(reason, everything | receiver)
        for callback in contract["callbacks"]:
            names = (spec["args"][callback] if isinstance(callback, int) and callback < len(spec["args"])
                     else spec.get("keywords", {}).get(callback) if isinstance(callback, str) else None)
            if names and not all(self.pure_callable(n) for n in names):
                return self.unknown(f"callback '{', '.join(names)}' may have any effect", everything | receiver)
        if spec.get("starred") and (contract["mutates"] or contract["adds"]):
            return self.unknown("starred arguments hide which object each position receives", everything | receiver)
        mutated = set()
        for target in contract["mutates"]:
            mutated |= receiver if target == "self" else (args[target] if target < len(args) else set())
        for target, source in contract["adds"]:
            objects = receiver if target == "self" else (args[target] if target < len(args) else set())
            if isinstance(source, int):
                values = args[source] if source < len(args) else set()
            else:
                start = source[1]
                values = set().union(*args[start:], *keywords.values()) if (args[start:] or keywords) else set()
                if source[0] == "contents_from":
                    values = self.deep(values)
            self.store(objects, values)
        return mutated, None

    def call_result(self, spec, state, site):
        args, keywords, everything = self.gather(spec, state)
        contract, receiver_names, _ = self.resolve(spec)
        receiver = set()
        if receiver_names is not None:
            receiver = self.ref(spec["receiver"], state)
            contract, _ = self.method_contract(spec, receiver)
        if contract is None:
            loc = self.fresh(site, None, opaque=True)
            self.store({loc}, self.reach(everything | receiver))
            return {loc} | self.reach(everything | receiver)
        loc = self.fresh(site, contract["result"])
        if contract["result"] not in _SCALARS:
            self.store({loc}, self.deep(everything | receiver))
        result = {loc}
        if contract["element"]:
            result |= {c for l in receiver | everything for c in self.contents(l)}
        return result

    # -- transfer -----------------------------------------------------------
    def apply(self, effect, state):
        kind = effect["kind"]
        if kind == "store":
            receiver = self.ref(effect["receiver"], state)
            if not receiver:
                return set(), f"store into '{effect['receiver']['names'][0]}', which is not defined on this path"
            self.store(receiver, self.union(state, effect["values"]))
            return set(receiver), None
        if kind == "augment":
            if self.language != "python":
                return set(), None        # compound assignment rebinds in JS/TS
            receiver = self.ref(effect["receiver"], state)
            kinds = {self.kinds.get(loc) for loc in receiver if loc != "input"}
            if kinds and kinds <= _REBINDING:
                return set(), None
            values = self.union(state, effect["values"])
            method = _PY_IN_PLACE.get(effect["operator"])
            contract = _PY_METHODS.get(self.kind_of(receiver), {}).get(method) if method else None
            if contract:
                self.store(receiver, self.deep(values))
                return set(receiver), None
            name = effect["receiver"]["names"][0]
            return self.unknown(f"compound assignment to '{name}', whose kind is not established", receiver | values)
        return self.invoke(effect, state)

    def source(self, source, state, site):
        kind = source["kind"]
        if kind == "call":
            return self.call_result(source["call"], state, site)
        base = self.union(state, source["names"])
        if kind == "name":
            return set(base)
        if kind == "element":
            if source.get("of") == "range" and self.builtin("range"):
                return {self.fresh(site, "int")}
            return {c for loc in base for c in self.contents(loc)}
        if kind == "container":
            loc = self.fresh(site, source["container"])
            self.store({loc}, self.reach(base))
            return {loc}
        if kind == "value":
            loc = self.fresh(site, source.get("constant") or self.derived(base))
            self.store({loc}, self.deep(base))
            return {loc}
        if kind == "choice":
            return set(base) | {self.fresh(site, None, opaque=True)}
        if kind == "augment":
            values = self.union(state, source["values"])
            kinds = {self.kinds.get(loc) for loc in base if loc != "input"}
            if self.language == "python":
                in_place = _PY_IN_PLACE.get(source["operator"])
                if in_place and in_place in _PY_METHODS.get(self.kind_of(base), {}):
                    return set(base)
            if kinds and kinds <= _REBINDING:
                # Arithmetic on a number, string or tuple target rebinds to a value of that family.
                loc = self.fresh(site, self.derived(base) or ("float" if kinds <= {"int", "float", "bool"} else None))
                self.store({loc}, self.deep(base | values))
                return {loc}
            if self.language == "python":
                return set(base) | {self.fresh(site, None, opaque=True)}
            loc = self.fresh(site, self.derived(base | values))
            self.store({loc}, self.deep(base | values))
            return {loc}
        loc = self.fresh(site, None, opaque=True)   # unpack
        return {loc} | self.reach(base)

    def transfer(self, block, state):
        state = dict(state)
        mutated, reasons = set(), []
        for effect in block["effects"]:
            changed, reason = self.apply(effect, state)
            mutated |= changed
            if reason:
                reasons.append(reason)
        # Right-hand sides are evaluated before any target is bound (a, b = b, a).
        values = [(a, self.source(a["source"], state, f"{block['id']}.{k}")) for k, a in enumerate(block["assigns"])]
        assigned = set()
        for assign, locs in values:
            target = assign["target"]
            previous = state.get(target, frozenset()) if assign["may"] else frozenset()
            state[target] = frozenset(locs) | previous
            assigned.add(target)
        for name in set(block["writes"]) - assigned:
            state[name] = frozenset({self.fresh(f"{block['id']}.{name}", None, opaque=True)})
        return state, mutated, reasons

    def signature(self):
        return (sum(len(v) for v in self.heap.values()), len(self.opaque), sum(k is None for k in self.kinds.values()),
                len(self.kinds))

    def run(self, blocks, predecessors):
        """Per-block effects; False when the fixpoint did not settle within its bound."""
        outgoing = [None] * len(blocks)
        outgoing[0] = dict(self.initial)

        def incoming(index):
            merged = {}
            for pred in predecessors[index]:
                for name, locs in (outgoing[pred] or {}).items():
                    merged[name] = merged.get(name, frozenset()) | locs
            return merged

        settled = False
        for _ in range(4 * len(blocks) + 8):
            before, changed = self.signature(), False
            for block in blocks[1:]:
                state, _, _ = self.transfer(block, incoming(block["id"]))
                if state != outgoing[block["id"]]:
                    outgoing[block["id"]] = state
                    changed = True
            if not changed and self.signature() == before:
                settled = True
                break
        everything = set()
        for block in blocks:
            state = incoming(block["id"]) if block["id"] else dict(self.initial)
            _, mutated, reasons = self.transfer(block, state) if block["id"] else ({}, set(), [])
            everything |= mutated
            candidates = set(state) | set(self.parameters) | {n for n in block["reads"] if not self.local(n)}
            own = mutated - {"input", _elem("input")}
            block["mutates"] = sorted(n for n in candidates
                                      if self.reach(set(self.lookup(state, n)) - {"input"}) & own)
            block["unknown_effects"] = list(dict.fromkeys(reasons))
        self.all_mutated = everything
        return settled


# ---------------------------------------------------------------------------
# Analysis entry point
# ---------------------------------------------------------------------------

def _unavailable(reason, language=None):
    return {"version": FLOW_VERSION, "ir_version": FLOW_IR_VERSION, "language": language, "status": "unavailable",
            "reason": reason}


def analyze(document, parameters, language=None, annotations=None, imports=None, module_names=None,
            dynamic_namespace=False):
    """CFG, reaching definitions and may-alias effects for one lowered function.

    ``status`` is ``available`` when every statement was in the IR, ``partial``
    when some were not (their facts are conservative and listed under
    ``unsupported``), and ``unavailable`` when the IR or the graph is invalid.
    ``effects_status`` is ``established`` only when no effect was unknown.
    """
    problem = validate_ir(document)
    if problem:
        return _unavailable(problem)
    family = {"python": "python", "javascript": "javascript", "typescript": "javascript"}
    if language is not None and family.get(language) != family[document["language"]]:
        return _unavailable("the flow IR language does not match the function", document["language"])
    language = document["language"]
    if document["status"] != "lowered":
        return _unavailable(document["reason"], language)
    parameters = [p for p in parameters if isinstance(p, str)]
    try:
        blocks, edges, unsupported, unreachable = _build(document["statements"], parameters)
    except (_Limit, RecursionError):
        return _unavailable("control-flow limit", language)
    failures = validate_graph(blocks, edges)
    if failures:
        return {**_unavailable("the control-flow graph failed validation", language),
                "validation": {"status": "invalid", "failed": failures}}
    predecessors = [[] for _ in blocks]
    for source, target, _ in edges:
        predecessors[target].append(source)
    settled_reaching = _reaching(blocks, predecessors, parameters)
    local_names = {n for block in blocks[1:] for n in block["writes"] + block["may_writes"]} - set(parameters)
    effects = _Effects(language, parameters, annotations, imports, module_names, dynamic_namespace, local_names)
    settled_effects = effects.run(blocks, predecessors)
    unknown_effects = [{"op_id": block["op_id"], "line": block["line"], "end_line": block["end"], "reason": reason}
                       for block in blocks for reason in block["unknown_effects"]]
    if not settled_effects:
        unknown_effects.append({"op_id": "op:entry", "line": None, "reason": "data-flow iteration bound reached"})
    own = effects.all_mutated - {"input", _elem("input")}
    mutated_parameters = sorted(p for p in parameters if effects.reach({"param:" + p}) & own)
    shared = effects.all_mutated & {"input", _elem("input")}
    aliased = sorted(p for p in parameters if p not in mutated_parameters and "input" in effects.initial[p] and shared)
    names = set(parameters)
    for block in blocks:
        names.update(block["reads"], block["writes"], block["may_writes"])
    builtin_names = _PY_BUILTIN_NAMES if language == "python" else _JS_GLOBAL_NAMES

    def symbol_kind(name):
        if name in parameters:
            return "parameter"
        if name in local_names:
            return "local"
        if name in (imports or {}):
            return "import"
        if name in (module_names or ()):
            return "module"
        return "builtin" if name in builtin_names and not dynamic_namespace else "free"

    for block in blocks:
        assigns = block.pop("assigns", [])
        block["aliases"] = {a["target"]: a["source"]["names"][0] for a in assigns
                            if not a["may"] and a["source"]["kind"] == "name" and a["source"]["names"]}
    return {
        "version": FLOW_VERSION, "ir_version": FLOW_IR_VERSION, "language": language,
        "status": "partial" if unsupported or not settled_reaching else "available",
        "scope": "normal synchronous flow",
        "blocks": blocks, "edges": edges,
        "symbols": [{"id": "sym:" + name, "name": name, "kind": symbol_kind(name)} for name in sorted(names)],
        "unsupported": unsupported, "unreachable_statements": unreachable,
        "effects_status": "unknown" if unknown_effects else "established",
        "unknown_effects": unknown_effects[:64],
        "parameters_mutated": mutated_parameters,
        "parameters_possibly_mutated_through_aliasing": aliased,
        "validation": {"status": "valid", "failed": []},
        "assumptions": list(ASSUMPTIONS),
    }



def observations(flow):
    """The language-independent facts of an analysed flow, keyed by stable operation ids.

    Equivalent functions in different languages must produce equal observations
    (the SEM-02 conformance check); source line numbers are deliberately excluded.
    """
    ids = [block["op_id"] for block in flow["blocks"]]
    return {
        "status": flow["status"],
        "blocks": [(block["op_id"], block["op"], tuple(block["reads"]), tuple(block["writes"]),
                    tuple(block["may_writes"])) for block in flow["blocks"]],
        "edges": sorted((ids[source], ids[target], label) for source, target, label in flow["edges"]),
        "reaching": {block["op_id"]: {name: [ids[i] for i in sites] for name, sites in block["reaching"].items()}
                     for block in flow["blocks"] if block["reaching"]},
        "uninitialized": {block["op_id"]: block["uninitialized"] for block in flow["blocks"] if block["uninitialized"]},
        "mutates": {block["op_id"]: block["mutates"] for block in flow["blocks"] if block["mutates"]},
        "parameters_mutated": flow["parameters_mutated"],
        "effects_status": flow["effects_status"],
    }
