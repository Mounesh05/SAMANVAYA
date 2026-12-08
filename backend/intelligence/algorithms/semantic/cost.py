"""One canonical static cost pipeline for every supported language.

Input is the shared semantic IR; output is an auditable complexity record whose
every term carries dimension identities, evidence IDs, assumptions and case.
Nothing is executed. Unsupported or unproven constructs yield ``unknown`` or a
``conditional`` bound with an opaque cost symbol, never a guessed class.

No rule in this module matches algorithm or function names: loop progress,
worklist amortization and recurrences are derived from data flow on the IR, and
library costs apply only after the receiver or builtin binding is resolved.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from . import library
from .conservation import conserving_param
from .algebra import Sym, add, big_o, canonical, log_of, max_, mul, render
from .ir import IR_VERSION

METHOD = "samanvaya-semantic-cost/1"
LETTERS = ("n", "m", "p", "q", "r", "s", "t", "u", "w", "x", "y", "z")
MAX_CALL_DEPTH = 4
MAX_PATHS = 64

COLLECTIONS = {"list", "tuple", "set", "dict", "deque", "str", "array", "jsset", "map", "object", "view"}
HASHED = {"set", "dict", "jsset", "map", "object"}
SEQUENCES = {"list", "tuple", "deque", "str", "array"}


@dataclass(eq=False)
class Val:
    kind: str = "unknown"
    size: Sym | None = None
    mag: Sym | None = None
    elem: "Val | None" = None
    value: "Val | None" = None
    origin: str | None = None
    local: bool = False
    func: str | None = None
    lam: dict | None = None
    cls: str | None = None
    const: object = None
    exact_range: Sym | None = None      # loop counter over [0, bound): exact trip identity
    rel: tuple | None = None            # (kind, factor, measure) relation to a parameter
    half_of: str | None = None          # value is len(param)//2
    mid_of: tuple | None = None         # value is (lo+hi)//2
    adj_of: tuple | None = None         # value is mid±1 for (lo, hi)
    midpoint_offset: int = 0
    midpoint_of_inputs: bool = False
    module: str | None = None
    possible_values: tuple["Val", ...] = ()
    contents: tuple["Val", ...] = ()
    exact: bool = False                 # magnitude is Θ (not only an upper bound)


@dataclass
class Result:
    time: Sym
    space: Sym
    output: Sym
    space_conditional: bool = False


class _Abort(Exception):
    pass


class _IterationMutation(_Abort):
    pass


# ---------------------------------------------------------------- annotation
def _annotation_val(annotation, language):
    if not annotation:
        return Val()
    text = annotation.replace(" ", "")
    lower = text.lower()

    def inner(start, end="]"):
        body = text[start:]
        return body[: body.rfind(end)] if end in body else body

    if language == "python":
        head = text.split("[", 1)[0].split(".")[-1]
        args = text[len(text.split("[", 1)[0]) + 1:-1] if "[" in text else ""
        if head in ("list", "List", "Sequence", "MutableSequence", "Iterable", "Collection"):
            return Val("list", elem=_annotation_val(args, language))
        if head in ("tuple", "Tuple"):
            return Val("tuple", elem=_annotation_val(args.split(",")[0], language))
        if head in ("set", "Set", "frozenset", "FrozenSet", "AbstractSet"):
            return Val("set", elem=_annotation_val(args, language))
        if head in ("dict", "Dict", "Mapping", "MutableMapping", "DefaultDict", "defaultdict"):
            parts = _split_args(args)
            return Val("dict", elem=_annotation_val(parts[0] if parts else "", language),
                       value=_annotation_val(parts[1] if len(parts) > 1 else "", language))
        if head in ("deque", "Deque"):
            return Val("deque", elem=_annotation_val(args, language))
        if head in ("int", "float"):
            return Val("int")
        if head == "str":
            return Val("str")
        return Val()
    # TypeScript / JSDoc
    if text.endswith("[]"):
        return Val("array", elem=_annotation_val(text[:-2], language))
    for prefix, kind in (("Array<", "array"), ("ReadonlyArray<", "array"), ("Set<", "jsset"), ("Map<", "map"),
                         ("Record<", "object")):
        if text.startswith(prefix):
            parts = _split_args(text[len(prefix):-1])
            if kind == "array":
                return Val("array", elem=_annotation_val(parts[0] if parts else "", language))
            if kind == "jsset":
                return Val("jsset", elem=_annotation_val(parts[0] if parts else "", language))
            return Val(kind, elem=_annotation_val(parts[0] if parts else "", language),
                       value=_annotation_val(parts[1] if len(parts) > 1 else "", language))
    if lower == "number":
        return Val("int")
    if lower == "string":
        return Val("str")
    return Val()


def _split_args(text):
    parts, depth, current = [], 0, ""
    for ch in text:
        if ch in "[<(":
            depth += 1
        elif ch in "]>)":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    if current:
        parts.append(current)
    return parts


def _returns_collection(function, params):
    """True when some return yields a collection parameter, slice, literal collection or a local built from one."""
    from .ir import walk
    built, returned = set(), []

    def visit(node):
        if node.get("s") == "assign" and (node.get("value") or {}).get("k") in ("collection", "comprehension", "slice"):
            built.update(t.get("name") for t in node.get("targets") or [] if t.get("k") == "name")
        if node.get("s") == "return" and node.get("value"):
            returned.append(node["value"])
    walk(function.get("body") or [], visit)
    return any(value.get("k") in ("collection", "comprehension", "slice")
               or (value.get("k") == "name" and value["name"] in params | built) for value in returned)


# ---------------------------------------------------------------- analyzer
class Analyzer:
    def __init__(self, module, target):
        self.module = module
        self.language = module["language"]
        self.functions = module["functions"]
        self.classes = module.get("classes") or {}
        self.imports = module.get("imports") or {}
        self.module_bindings = set(module.get("module_bindings") or [])
        self.wildcard_import = self.language == "python" and bool(module.get("wildcard_import"))
        self.target = target
        self.dims = {}            # id -> {"description", "kind", "source"}
        self.evidence = {}        # id -> record
        self.assumptions = []
        self.cases = set()
        self.calls = []
        self.unknown_reasons = []
        self.derivation = []
        self.opaque = set()
        self.space_conditional = False
        self.type_assumed = False   # an untyped parameter was treated as a built-in list/array
        self.conserving = {}        # qualified -> size-conserving parameter index (or None)
        self.stack = []           # active qualified names
        self.frames = []          # per function frame state
        self.class_fields = {}

    # ------------------------------------------------------------ bookkeeping
    def ev(self, kind, line, detail):
        identifier = f"{kind}:L{line}:{len(self.evidence)}"
        self.evidence[identifier] = {"id": identifier, "kind": kind, "line": line, "detail": detail[:200]}
        return identifier

    def assume(self, text):
        if text and text not in self.assumptions:
            self.assumptions.append(text)

    def note(self, text):
        if text not in self.derivation and len(self.derivation) < 64:
            self.derivation.append(text)

    def unknown(self, reason, line=0):
        text = f"Line {line}: {reason}" if line else reason
        if text not in self.unknown_reasons:
            self.unknown_reasons.append(text)
        return Sym.unk(text)

    def dim(self, identity, description, kind, source, evidence=()):
        if identity not in self.dims:
            self.dims[identity] = {"description": description, "kind": kind, "source": source}
        return Sym.dim(identity, evidence)

    @property
    def frame(self):
        return self.frames[-1]

    # ------------------------------------------------------------ values
    def size_of(self, val, line=0):
        if val is None:
            return self.unknown("collection size is not statically known", line)
        for changing in self.frame["loop_sizes"]:
            if id(val) in changing:
                if changing[id(val)] is not None:
                    return changing[id(val)]
                return self.unknown("loop-carried collection size is not bounded independently of this iteration", line)
        if val.possible_values:
            return max_(*(self.size_of(item, line) for item in val.possible_values)).loose()
        if val.kind == "lazy" and val.size is None and val.elem is not None:
            # A lazy iterator yields at most as many items as its underlying sequence (see iteration()).
            return self.size_of(val.elem, line)
        if val.size is not None:
            return val.size
        if val.kind == "range" and val.size is not None:
            return val.size
        origin = val.origin or ""
        if origin.startswith("param:"):
            name = origin[6:]
            val.size = self.dim(f"card:{name}", f"number of elements in parameter '{name}'", "cardinality", name)
            if val.kind == "unknown":
                self.assume(f"Parameter '{name}' is treated as a finite collection of |{name}| elements where it is iterated or measured.")
            return val.size
        if origin.startswith("elem:"):
            owner = origin[5:]
            val.size = self.dim(f"inner:{owner}", f"length of one element of '{owner}'", "cardinality", owner)
            return val.size
        if origin.startswith("value:"):
            owner = origin[6:]
            val.size = self.dim(f"deg:{owner}", f"size of one value stored in '{owner}'", "cardinality", owner)
            return val.size
        if origin.startswith("field:"):
            owner = origin[6:]
            val.size = self.dim(f"field:{owner}", f"elements held in instance state '{owner}'", "derived", owner)
            self.assume(f"The size of instance state '{owner}' is an independent dimension; its relation to caller inputs is not proven.")
            return val.size
        return self.unknown("collection size is not statically known", line)

    def mag_of(self, val, line=0):
        if val is None:
            return None
        if val.possible_values:
            bounds = [self.mag_of(item, line) for item in val.possible_values]
            return max_(*bounds).loose() if all(bound is not None for bound in bounds) else None
        if val.mag is not None:
            return val.mag
        if isinstance(val.const, (int, float)) and not isinstance(val.const, bool):
            return Sym.one()
        origin = val.origin or ""
        if origin.startswith("param:") and val.kind in ("int", "unknown"):
            name = origin[6:]
            val.kind = "int"
            val.exact = True
            val.mag = self.dim(f"mag:{name}", f"numeric value of parameter '{name}'", "magnitude", name)
            return val.mag
        if origin.startswith("elem:"):
            owner = origin[5:]
            val.mag = self.dim(f"maxel:{owner}", f"largest non-negative element value in '{owner}'", "magnitude", owner)
            self.assume(f"Element values of '{owner}' are a magnitude dimension independent of its length.")
            return val.mag
        return None

    def join_values(self, left, right):
        if left is right:
            return left
        values = tuple(dict.fromkeys((
            *(left.possible_values or (left,)), *(right.possible_values or (right,)),
        )))
        return Val(kind=left.kind if left.kind == right.kind else "unknown",
                   possible_values=values, local=all(item.local for item in values))

    def element_of(self, val):
        if val is None:
            return Val()
        if val.possible_values or val.contents:
            alternatives = ([self.element_of(item) for item in val.possible_values]
                            if val.possible_values else val.contents)
            result = alternatives[0]
            for item in alternatives[1:]:
                result = self.join_values(result, item)
            return result
        if val.kind == "range":
            return val.elem or Val("int", mag=val.size)
        if val.elem is None:
            val.elem = Val()
        if val.elem.origin is None and val.origin:
            base = val.origin.split(":", 1)[1] if ":" in val.origin else val.origin
            val.elem.origin = f"elem:{base}"
        return val.elem

    def value_of(self, val):
        if val is None:
            return Val()
        if val.value is None:
            val.value = Val()
        if val.value.origin is None and val.origin:
            base = val.origin.split(":", 1)[1] if ":" in val.origin else val.origin
            val.value.origin = f"value:{base}"
        return val.value

    # ------------------------------------------------------------ resolution
    def builtin_visible(self, name):
        frame = self.frame
        return (not self.wildcard_import and name not in frame["locals"]
                and name not in self.module_bindings and name not in frame["env"])

    def lookup(self, name):
        frame = self.frame
        if name in frame["env"]:
            return frame["env"][name]
        if name in frame["locals"]:
            return Val(origin=f"local:{name}")
        for outer in reversed(self.frames[:-1]):
            if name in outer["env"] and outer.get("closure_of") is None:
                pass
        return None

    def annotate_midpoint(self, value, node):
        pair = _midpoint_pair(node)
        if value is None or pair is None:
            return
        value.mid_of = pair
        value.midpoint_of_inputs = ("Math" not in _names(node) or self.builtin_visible("Math")) and all(
            name in self.frame["initial_inputs"]
            and self.frame["env"].get(name) is self.frame["initial_inputs"][name] for name in pair
        )

    # ------------------------------------------------------------ functions
    def analyze_function(self, qualified, args=None, receiver=None, line=0):
        function = self.functions.get(qualified)
        if function is None:
            return None
        if len(self.stack) >= MAX_CALL_DEPTH:
            raise _Abort(f"call depth bound reached at '{qualified}'")
        params = function.get("params") or []
        env = {}
        for index, param in enumerate(params):
            if param.get("rest"):
                env[param["name"]] = Val("list", origin=f"param:{param['name']}")
                continue
            if args is not None and index < len(args) and args[index] is not None:
                env[param["name"]] = args[index]
            elif args is not None and param.get("default") is not None:
                env[param["name"]] = Val(origin=f"default:{param['name']}", kind="unknown")
            else:
                base = _annotation_val(param.get("annotation"), self.language)
                base.origin = f"param:{param['name']}"
                if base.elem is not None:
                    base.elem.origin = f"elem:{param['name']}"
                if base.value is not None:
                    base.value.origin = f"value:{param['name']}"
                env[param["name"]] = base
        if function.get("class_name") and params and receiver is not None:
            env[params[0]["name"]] = receiver
        if function.get("class_name") and receiver is None and params and self.language == "python":
            env[params[0]["name"]] = self.instance(function["class_name"])
        if self.language != "python" and function.get("class_name"):
            env["this"] = receiver or self.instance(function["class_name"])
        frame = {"qualified": qualified, "function": function, "env": env, "initial_inputs": dict(env),
                 "locals": set(function.get("locals") or []) | {p["name"] for p in params},
                 "rec_calls": [], "growth": [], "loop_sizes": [], "returns": [], "temps": [], "amortize": None,
                 "amortized": [], "ignore_growth": set(), "iterating": [],
                 "params": [p["name"] for p in params]}
        self.frames.append(frame)
        self.stack.append(qualified)
        try:
            for unsupported in function.get("unsupported") or []:
                self.unknown(f"unsupported construct {unsupported.get('construct')}", unsupported.get("line", 0))
            time = self.block(function.get("body") or [])
            if frame["rec_calls"]:
                time, stack_space = self.recurrence(function, frame, time)
            else:
                stack_space = Sym.one()
            space, output = self.space(frame)
            space = add(space, stack_space)
            return Result(time, space, output)
        finally:
            self.stack.pop()
            self.frames.pop()

    def local_instance(self, class_name):
        """An instance constructed in the analysed code: its literal-initialised collection fields are
        its own local allocations, so growth through methods counts toward the caller's space."""
        shared = self.instance(class_name)
        fields = {attr: Val(member.kind, origin=member.origin, local=True, size=Sym.one())
                  if member.kind in COLLECTIONS else member for attr, member in shared.const.items()}
        val = Val("instance", cls=class_name, origin=f"instance:{class_name}", local=True)
        val.value = None
        val.elem = None
        val.const = fields
        return val

    def instance(self, class_name):
        fields = self.class_fields.get(class_name)
        val = Val("instance", cls=class_name, origin=f"instance:{class_name}")
        if fields is None:
            fields = {}
            self.class_fields[class_name] = fields
            cls = self.classes.get(class_name) or {}
            init = (cls.get("methods") or {}).get("__init__" if self.language == "python" else "constructor")
            body = (self.functions.get(init) or {}).get("body") or []
            receiver_name = "self" if self.language == "python" else "this"
            if init and self.language == "python":
                params = self.functions[init].get("params") or []
                receiver_name = params[0]["name"] if params else "self"
            for stmt in body:
                if stmt.get("s") != "assign":
                    continue
                for target in stmt.get("targets") or []:
                    if (target.get("k") == "attr" and (target.get("object") or {}).get("k") == "name"
                            and target["object"].get("name") == receiver_name):
                        kind = self.literal_kind(stmt.get("value"))
                        fields[target["attr"]] = Val(kind or "unknown", origin=f"field:{class_name}.{target['attr']}")
        val.value = None
        val.elem = None
        val.const = fields
        return val

    def literal_kind(self, expr):
        if not isinstance(expr, dict):
            return None
        k = expr.get("k")
        if k == "collection":
            return {"list": "list" if self.language == "python" else "array", "tuple": "tuple", "set": "set",
                    "dict": "dict" if self.language == "python" else "object"}.get(expr.get("ctype"))
        if k == "comprehension":
            return {"list": "list", "set": "set", "dict": "dict"}.get(expr.get("ctype"))
        if k == "new":
            callee = expr.get("callee") or {}
            return {"Set": "jsset", "Map": "map", "Array": "array"}.get(callee.get("name"))
        if k == "call":
            callee = expr.get("callee") or {}
            if callee.get("k") == "name" and callee.get("name") in ("list", "set", "dict", "deque"):
                return callee["name"]
            if callee.get("k") == "attr" and callee.get("attr") == "deque":
                return "deque"
        return None

    # ------------------------------------------------------------ statements
    def block(self, statements):
        total = Sym.one()
        for stmt in statements or []:
            total = add(total, self.statement(stmt))
        return total

    def statement(self, stmt):
        s, line = stmt.get("s"), stmt.get("line", 0)
        env = self.frame["env"]
        if s == "assign":
            cost, val = self.expr(stmt.get("value"))
            if stmt.get("op"):
                for target in stmt.get("targets") or []:
                    tcost, current = self.expr(target)
                    cost = add(cost, tcost)
                    updated = self.binop_val(stmt["op"], current, val, line, target=target)
                    cost = add(cost, self.binop_cost(stmt["op"], current, val, line))
                    self.bind(target, updated, line)
                return cost
            value_expr = stmt.get("value") or {}
            self.annotate_midpoint(val, value_expr)
            for target in stmt.get("targets") or []:
                if (target.get("k") == "collection" and value_expr.get("k") == "collection"
                        and len(target.get("items") or []) == len(value_expr.get("items") or [])):
                    for sub_target, sub_value in zip(target["items"], value_expr["items"]):
                        sub_cost, sub_val = self.expr(sub_value)
                        self.annotate_midpoint(sub_val, sub_value)
                        self.bind(sub_target, sub_val, line)
                    continue
                cost = add(cost, self.bind(target, val, line, value_expr=value_expr))
            return cost
        if s == "expr":
            return self.expr(stmt.get("value"))[0]
        if s == "if":
            test, _ = self.expr(stmt.get("test"))
            saved = dict(env)
            then = self.block(stmt.get("then"))
            then_env = dict(self.frame["env"])
            self.frame["env"].clear()
            self.frame["env"].update(saved)
            other = self.block(stmt.get("else"))
            for name in sorted(then_env.keys() | env.keys()):
                env[name] = self.join_values(then_env.get(name, Val()), env.get(name, Val()))
            return add(test, max_(then, other))
        if s == "for_each":
            return self.for_each(stmt)
        if s == "while":
            return self.while_loop(stmt)
        if s in ("return", "raise"):
            cost, val = self.expr(stmt.get("value"))
            if s == "return":
                self.frame["returns"].append((stmt.get("value"), val))
            return cost
        if s in ("break", "continue", "def"):
            if s == "def":
                qualified = f"{self.frame['qualified']}.{stmt.get('name')}"
                if qualified in self.functions:
                    env[stmt["name"]] = Val("function", func=qualified)
            return Sym.one()
        if s == "try":
            body = self.block(stmt.get("body"))
            handlers = [self.block(h) for h in stmt.get("handlers") or []]
            return add(body, max_(*handlers) if handlers else Sym.one(),
                       self.block(stmt.get("else")), self.block(stmt.get("finally")))
        return self.unknown(f"unsupported statement {stmt.get('construct') or s}", line)

    def bind(self, target, val, line, value_expr=None):
        if not isinstance(target, dict):
            return Sym.one()
        env = self.frame["env"]
        k = target.get("k")
        if k == "name":
            env[target["name"]] = val
            return Sym.one()
        if k == "collection":   # tuple unpacking
            for item in target.get("items") or []:
                self.bind(item, Val(), line)
            return Sym.one()
        if k == "index":
            cost, owner = self.expr(target.get("object"))
            icost, _ = self.expr(target.get("index"))
            if owner is not None and owner.kind in ("dict", "object", "map"):
                self.grow(owner, Sym.one(), line)
            if owner is not None and owner.kind in {"list", "array"} and val is not None:
                owner.contents = (*owner.contents, val) if val not in owner.contents else owner.contents
            return add(cost, icost)
        if k == "attr":
            cost, owner = self.expr(target.get("object"))
            if owner is not None and owner.kind == "instance" and isinstance(owner.const, dict):
                owner.const[target["attr"]] = val
            return cost
        return Sym.one()

    # ------------------------------------------------------------ growth
    def guard_iteration_mutation(self, val, line):
        candidates = set(val.possible_values or (val,)) if val is not None else set()
        for frame in self.frames:
            for active, name in frame["iterating"]:
                if candidates.intersection(active):
                    raise _IterationMutation(f"Line {line}: collection '{name}' changes size while it is iterated.")

    def guard_unresolved_effects(self, args, line):
        active = {val: name for frame in self.frames for values, name in frame["iterating"] for val in values}
        seen = set()
        pending = list(args) if active else []
        while pending:
            val = pending.pop()
            if val is None or val in seen:
                continue
            if val in active:
                raise _IterationMutation(
                    f"Line {line}: unresolved call may change the size of '{active[val]}' while it is iterated."
                )
            seen.add(val)
            pending.extend(val.possible_values)
            pending.extend(val.contents)

    def grow(self, val, amount, line):
        if val is None:
            return
        self.guard_iteration_mutation(val, line)
        if val.possible_values:
            raise _Abort(f"Line {line}: mutation target depends on a branch and its effects cannot be bounded.")
        if val.kind not in COLLECTIONS or not val.local:
            return
        if id(val) in self.frame["ignore_growth"]:
            return
        if val.size is None:
            val.size = Sym.one()
        growth = self.active_growth()
        if growth is not None:
            entry = growth.setdefault(id(val), [val, Sym.zero()])
            entry[1] = add(entry[1], amount)
        else:
            val.size = add(val.size, amount)

    def active_growth(self):
        """Innermost enclosing loop accumulator, across call frames.

        A callee runs once per iteration of its caller's loop, so growth it applies to a caller's
        collection must be multiplied by that loop's trips, not applied once.
        """
        for frame in reversed(self.frames):
            if frame["growth"]:
                return frame["growth"][-1]
        return None

    def apply_growth(self, growth, trips):
        for val, amount in growth.values():
            delta = mul(trips, amount)
            outer = self.active_growth()
            if outer is not None and outer is not growth:
                entry = outer.setdefault(id(val), [val, Sym.zero()])
                entry[1] = add(entry[1], delta)
            else:
                val.size = add(val.size or Sym.one(), delta)

    # ------------------------------------------------------------ loops
    def iteration(self, iter_expr, line):
        """Return (iter cost, trips, element value, tight)."""
        if isinstance(iter_expr, dict) and iter_expr.get("k") == "call":
            callee = iter_expr.get("callee") or {}
            if (callee.get("k") == "name" and callee.get("name") == "range" and self.language == "python"
                    and self.builtin_visible("range")):
                return self.range_iteration(iter_expr, line)
        amortize = self.frame["amortize"]
        if amortize and self.matches_neighbors(iter_expr, amortize):
            cost, val = self.expr(iter_expr)
            return cost, "amortized", self.element_of(val), False
        cost, val = self.expr(iter_expr)
        if val is not None and val.kind == "range":
            return cost, val.size, self.element_of(val), True
        if val is not None and val.kind == "view":
            owner = val.elem
            trips = self.size_of(owner, line)
            item = self.value_of(owner) if val.const == "values" else (
                self.element_of(owner) if val.const == "keys" else Val("tuple"))
            return cost, trips, item, True
        if val is not None and val.kind == "lazy":
            return cost, self.size_of(val.elem, line), self.element_of(val.elem), True
        if val is not None and val.kind in ("int", "scalar"):
            return cost, self.unknown("iteration over a non-collection value", line), Val(), False
        trips = self.size_of(val, line)
        return cost, trips, self.element_of(val), True

    def range_iteration(self, call, line):
        args = call.get("args") or []
        costs, vals = [], []
        for arg in args:
            c, v = self.expr(arg)
            costs.append(c)
            vals.append(v)
        if not vals:
            return add(*costs), self.unknown("range without bounds", line), Val("int"), False
        step = vals[2] if len(vals) > 2 else None
        if step is not None and isinstance(step.const, (int, float)) and step.const < 0:
            bound = self.mag_of(vals[0], line)
        else:
            bound = self.mag_of(vals[1] if len(vals) > 1 else vals[0], line)
        if bound is None:
            return add(*costs), self.unknown("range bound magnitude is not statically known", line), Val("int"), False
        if step is not None and isinstance(step.const, (int, float)) and step.const == 0:
            return add(*costs), self.unknown("range step is zero", line), Val("int"), False
        identifier = self.ev("loop", line, "counted range loop")
        trips = bound.with_evidence([identifier])
        stop = vals[1] if len(vals) > 1 else vals[0]
        exact_start = len(vals) == 1 or isinstance(vals[0].const, int)
        exact = exact_start and (stop.exact or stop.exact_range is not None) and \
            (step is None or isinstance(step.const, int))
        counter = Val("int", mag=bound, exact=exact, exact_range=bound if exact else None)
        return add(*costs), trips, counter, exact

    def matches_neighbors(self, iter_expr, amortize):
        graph, node = amortize
        if not isinstance(iter_expr, dict):
            return False
        if iter_expr.get("k") == "index":
            obj, idx = iter_expr.get("object") or {}, iter_expr.get("index") or {}
            return obj.get("name") == graph and idx.get("name") == node
        if iter_expr.get("k") == "call":
            callee = iter_expr.get("callee") or {}
            args = iter_expr.get("args") or []
            if _reversed_arg(iter_expr, self) is not None:  # reversed(neighbours) visits the same entries
                return self.matches_neighbors(args[0], amortize)
            return (callee.get("k") == "attr" and callee.get("attr") == "get"
                    and (callee.get("object") or {}).get("name") == graph
                    and args and (args[0] or {}).get("name") == node)
        if iter_expr.get("k") == "bool":   # graph[u] || []
            values = iter_expr.get("values") or []
            return bool(values) and self.matches_neighbors(values[0], amortize)
        return False

    def loop_size_bounds(self, statements, trips, line):
        """Collections that grow inside a counted loop, mapped to an upper bound on their size in any iteration.

        Bounded only when every growth site adds one element and sits outside inner loops: then the size is at most
        the size before the loop plus the trip count. Anything else stays None (unknown).
        """
        changing = self.changing_collections(statements)
        if not changing:
            return {}
        from .ir import walk
        inner = []
        walk(statements, lambda node: inner.append(node) if node.get("s") in ("for_each", "while") else None)
        nested = set()
        for loop in inner:
            nested |= self.changing_collections(loop.get("body") or [])
        unit = self.changing_collections(statements, unit_only=True)
        values = {id(val): val for val in self.frame["env"].values() if val is not None}
        bounds = {}
        for identity in changing:
            bounded = (identity in unit and identity not in nested and identity in values
                       and isinstance(trips, Sym) and not trips.is_unknown)
            bounds[identity] = add(self.size_of(values[identity], line), trips).loose() if bounded else None
        return bounds

    def changing_collections(self, statements, unit_only=False):
        """Find already-bound collection sizes that may vary between iterations.

        unit_only: only growth by one element per call (append, heappush), whose total is bounded by the call count.
        """
        from .ir import walk

        env = self.frame["env"]
        changes = set()

        def visit(node):
            if node.get("s") == "assign":
                for target in node.get("targets") or []:
                    name = target.get("name")
                    value = env.get(name)
                    if value and value.kind in SEQUENCES and (
                        node.get("op") or name in _names(node.get("value"))
                    ):
                        if value.kind == "str":
                            raise _Abort("String growth in a loop requires an allocation model and operand length bounds.")
                        raise _Abort("A loop rebuilds a collection from its previous value; growth is unbounded by the current model.")
            if node.get("k") == "call":
                callee = node.get("callee") or {}
                value = env.get((callee.get("object") or {}).get("name"))
                if value and value.kind != "module":
                    model = library.method_model(self.language, value.kind, callee.get("attr"))
                    if model and model.get("grows") and (not unit_only or model["grows"] == "one"):
                        changes.add(id(value))
                # Module functions that grow their first argument, e.g. heapq.heappush(heap, x).
                owner = (callee.get("object") or {}).get("name")
                qualified = (f"{value.module}.{callee.get('attr')}" if value is not None and value.kind == "module"
                             else f"{self.imports[owner]}.{callee.get('attr')}" if callee.get("k") == "attr"
                             and value is None and owner in self.imports
                             else self.imports.get(callee.get("name")) if callee.get("k") == "name" else None)
                model = library.PY_MODULES.get(qualified) if self.language == "python" and qualified else None
                args = node.get("args") or []
                if (model and model.get("grows0") and (not unit_only or model["grows0"] == "one") and args
                        and args[0].get("k") == "name" and env.get(args[0]["name"])):
                    changes.add(id(env[args[0]["name"]]))

        walk(statements, visit)
        return changes

    def for_each(self, stmt):
        line = stmt.get("line", 0)
        iter_cost, trips, element, tight = self.iteration(stmt.get("iter"), line)
        mutated = self.mutates_iterated(stmt)
        if mutated:
            raise _IterationMutation(f"Line {line}: collection '{mutated}' changes size while it is iterated.")
        iterator = stmt.get("iter") or {}
        active = self.expr(iterator)[1] if iterator.get("k") in {"name", "index", "attr"} else None
        target = stmt.get("target")
        if stmt.get("keys_only"):
            element = Val("str")
        self.bind(target, element, line)
        self.frame["growth"].append({})
        self.frame["loop_sizes"].append(self.loop_size_bounds(stmt.get("body"), trips, line))
        if active is not None:
            self.frame["iterating"].append((active.possible_values or (active,), _label(iterator)))
        try:
            body = self.block(stmt.get("body"))
        finally:
            if active is not None:
                self.frame["iterating"].pop()
        self.frame["loop_sizes"].pop()
        growth = self.frame["growth"].pop()
        if trips == "amortized":
            self.frame["amortized"].append(body)
            return iter_cost
        early_exit = self.has_exit(stmt.get("body"))
        inner_triangle = self.triangle_factor(body, element)
        per_iteration = add(Sym.one(), body)
        total = mul(trips, per_iteration)
        if inner_triangle:
            self.note(f"Line {line}: inner trip count grows with the outer counter; Σ_(i<n) i = n(n-1)/2 gives a tight quadratic bound.")
        if early_exit or not tight:
            total = total.loose()
        self.apply_growth(growth, trips)
        else_cost = self.block(stmt.get("else"))
        return add(iter_cost, total, else_cost)

    def triangle_factor(self, body, element):
        return element is not None and element.exact_range is not None and body.tight and not body.is_unknown and \
            any(m for m in body.monos)

    def mutates_iterated(self, stmt):
        iter_expr = stmt.get("iter") or {}
        name = iter_expr.get("name") if iter_expr.get("k") == "name" else None
        if not name:
            return None
        return name if self.size_changes(name, stmt.get("body")) else None

    def size_changes(self, name, statements):
        """True when the statements grow or shrink the collection bound to ``name``, directly or via an alias."""
        env = self.frame["env"]
        val = env.get(name)
        if val is None:
            return False
        iterated = set(val.possible_values or (val,))
        aliases = {key for key, binding in env.items()
                   if binding is not None and iterated.intersection(binding.possible_values or {binding})}
        edges = []
        calls = []
        augmented = []

        def visit(node):
            if node.get("s") == "assign":
                targets = [target.get("name") for target in node.get("targets", ()) if target.get("k") == "name"]
                if node.get("op") in ("+", "*"):    # the only augmented ops that resize a Python list
                    augmented.extend(targets)
                elif (node.get("value") or {}).get("k") == "name":
                    edges.extend((node["value"]["name"], target) for target in targets)
            if node.get("k") == "call":
                callee = node.get("callee") or {}
                receiver = callee.get("object") or {}
                if callee.get("k") == "attr" and receiver.get("k") == "name":
                    calls.append((receiver["name"], callee["attr"]))

        from .ir import walk
        walk(statements, visit)
        # A loop-local binding can alias the iterated object in a later statement or iteration.
        while True:
            discovered = {target for source, target in edges if source in aliases} - aliases
            if not discovered:
                break
            aliases.update(discovered)
        # An untyped value may be a built-in list/array; erring towards "resizes" only yields unknown.
        kind = val.kind if val.kind != "unknown" else ("list" if self.language == "python" else "array")
        if self.language == "python" and kind == "list" and aliases.intersection(augmented):
            return True
        for receiver, method in calls:
            if receiver in aliases:
                model = library.method_model(self.language, kind, method)
                if model and (model.get("grows") or model.get("shrinks")):
                    return True
        return False

    def has_exit(self, statements):
        found = []

        def visit(node):
            if node.get("s") in ("break", "return", "raise"):
                found.append(node)
        from .ir import walk
        walk(statements, visit)
        return bool(found)

    def while_loop(self, stmt):
        line = stmt.get("line", 0)
        test_cost, _ = self.expr(stmt.get("test"))
        worklist = self.guarded_worklist(stmt)
        if worklist is not None:
            return add(test_cost, worklist)
        transfer = self.transfer_loop(stmt)
        if transfer is not None:
            return add(test_cost, transfer)
        self.last_counter = None
        trips, how = self.while_trips(stmt)
        counter = self.last_counter
        env = self.frame["env"]
        saved_counter = None
        if counter is not None and not trips.is_unknown:
            var, bound_mag, exact = counter
            saved_counter = (var, env.get(var))
            env[var] = Val("int", mag=bound_mag, exact=exact, exact_range=bound_mag if exact else None)
        self.frame["growth"].append({})
        self.frame["loop_sizes"].append(dict.fromkeys(self.changing_collections(stmt.get("body"))))
        body = add(self.block(stmt.get("body")), self.block(stmt.get("update")), test_cost)
        self.frame["loop_sizes"].pop()
        growth = self.frame["growth"].pop()
        if saved_counter is not None:
            env[saved_counter[0]] = saved_counter[1] or Val("int")
        if trips.is_unknown:
            return add(body, trips)
        identifier = self.ev("loop", line, how)
        self.note(f"Line {line}: {how}.")
        trips = trips.with_evidence([identifier])
        total = mul(trips, add(Sym.one(), body))
        if not (counter is not None and counter[2] and not self.has_exit(stmt.get("body"))):
            total = total.loose()
        self.apply_growth(growth, trips)
        return add(test_cost, total)

    def transfer_loop(self, stmt):
        """``while A: B.append(A.pop())`` moves every element of A to B once.

        Sizes use the real per-call trip count |A|. For time, when A was created in the analysed
        code, every element entering A was already charged at its insertion and leaves A only here,
        so across the whole run the transfers cost no more than those insertions (aggregate
        accounting); each execution of the loop is then charged O(1). Otherwise, O(|A|) per call.
        """
        body = stmt.get("body") or []
        if stmt.get("update") or stmt.get("else") or len(body) != 1 or body[0].get("s") != "expr":
            return None
        call = body[0].get("value") or {}
        callee, args = call.get("callee") or {}, call.get("args") or []
        if call.get("k") != "call" or callee.get("k") != "attr" or len(args) != 1 \
                or callee.get("attr") != ("append" if self.language == "python" else "push"):
            return None
        inner = args[0]
        inner_callee = inner.get("callee") or {}
        if inner.get("k") != "call" or inner_callee.get("k") != "attr" or inner_callee.get("attr") != "pop" or inner.get("args"):
            return None
        source, target = _path(inner_callee.get("object")), _path(callee.get("object"))
        if source is None or target is None or source == target or _path(self.emptiness_operand(stmt.get("test"))) != source:
            return None
        _, sval = self.expr(inner_callee["object"])
        _, tval = self.expr(callee["object"])
        if sval is None or tval is None or sval is tval or sval.possible_values or tval.possible_values \
                or sval.kind not in ("list", "array") or tval.kind not in ("list", "array"):
            return None
        line = stmt.get("line", 0)
        trips = self.size_of(sval, line)
        if trips.is_unknown:
            return None
        self.frame["growth"].append({})
        self.frame["loop_sizes"].append(dict.fromkeys(self.changing_collections(body)))
        body_cost = self.block(body)
        self.frame["loop_sizes"].pop()
        moved = self.frame["growth"].pop()
        if not sval.local:
            self.apply_growth(moved, trips)
        # else: moved elements were counted when inserted into the local source; a move adds no space.
        identifier = self.ev("loop", line, f"transfer of every element of '{source}' into '{target}'")
        if sval.local:
            self.cases.add("amortized")
            self.assume(f"Aggregate accounting: each element inserted into '{source}' is moved to '{target}' at most once.")
            self.note(f"Line {line}: '{source}' was created in the analysed code and loses elements only through this "
                      f"transfer, so all transfers together cost at most the insertions already counted.")
            return add(Sym.one(), body_cost).with_evidence([identifier]).loose()
        self.note(f"Line {line}: the loop moves the |{source}| elements already held into '{target}'.")
        return mul(trips, add(Sym.one(), body_cost)).with_evidence([identifier]).loose()

    def emptiness_operand(self, test):
        """The collection whose non-emptiness is the loop test: ``A``, ``len(A)``, ``A.length``, ``... > 0``."""
        if not isinstance(test, dict):
            return None
        k = test.get("k")
        if k in ("name", "attr") and self.language == "python":
            return test
        if k == "call" and (test.get("callee") or {}).get("name") == "len" and self.builtin_visible("len") \
                and len(test.get("args") or []) == 1:
            return test["args"][0]
        if k == "attr" and test.get("attr") == "length":
            return test.get("object")
        if k == "compare" and test.get("op") in (">", "!=", "!==") and (test.get("right") or {}).get("value") == 0:
            return self.emptiness_operand(test.get("left"))
        return None

    def sum_progress(self, comparisons, body, line):
        """Conjunction of ``v_k < B_k``: each path advances some counter, none retreats."""
        if len(comparisons) < 2:
            return None
        counters = []
        for op, left, right in comparisons:
            if op not in ("<", "<=") or left.get("k") != "name":
                return None
            counters.append((left["name"], right))
        names = {c[0] for c in counters}
        if len(names) != len(counters) or self.writes_name(body, set().union(*(_names(b) for _, b in counters))):
            return None
        bad = []

        def advances(st):
            for name in names:
                update = self.update_of(st, name)
                if update is None:
                    continue
                if update[0] == "+" and (_const_value(update[1]) or 0) > 0:
                    return True
                bad.append(name)
            return False

        paths = self.paths(body, advances)
        if paths is None or not all(paths) or bad:
            return None
        total = Sym.zero()
        for name, bound in counters:
            _, bound_val = self.expr(bound)
            magnitude = self.mag_of(bound_val, line)
            if magnitude is None:
                return None
            total = add(total, magnitude)
        joined = ", ".join(sorted(names))
        return total.loose(), f"every iteration advances one of ({joined}) toward its bound, so trips ≤ the sum of the bounds"

    # ----------------------------------------------------- loop progress
    def truthy_collection(self, test):
        """Name of a local collection whose non-emptiness is the loop test."""
        if not isinstance(test, dict):
            return None
        k = test.get("k")
        if k == "name" and self.language == "python":
            return test["name"]
        if k == "call":
            callee = test.get("callee") or {}
            if (callee.get("k") == "name" and callee.get("name") == "len" and self.builtin_visible("len")
                    and (test.get("args") or [{}])[0].get("k") == "name"):
                return test["args"][0]["name"]
        if k == "attr" and test.get("attr") in ("length", "size") and (test.get("object") or {}).get("k") == "name":
            return test["object"]["name"]
        if k == "compare" and test.get("op") in (">", "!=") and (test.get("right") or {}).get("value") == 0:
            return self.truthy_collection(test.get("left"))
        return None

    def removal_target(self, stmt_value, collection):
        """True when the expression removes one element from ``collection``."""
        if not isinstance(stmt_value, dict) or stmt_value.get("k") != "call":
            return False
        callee = stmt_value.get("callee") or {}
        val = self.frame["env"].get(collection)
        if callee.get("k") == "attr" and (callee.get("object") or {}).get("name") == collection and val is not None:
            model = library.method_model(self.language, val.kind, callee.get("attr"))
            return bool(model and model.get("shrinks"))
        if callee.get("k") == "attr" and (callee.get("object") or {}).get("k") == "name":
            module = self.imports.get(callee["object"]["name"])
            entry = library.PY_MODULES.get(f"{module}.{callee.get('attr')}") if module else None
            args = stmt_value.get("args") or []
            return bool(entry and entry.get("shrinks0") and args and args[0].get("name") == collection)
        return False

    def guarded_worklist(self, stmt):
        work = self.truthy_collection(stmt.get("test"))
        env = self.frame["env"]
        wval = env.get(work) if work else None
        if wval is None or not wval.local or wval.kind not in ("list", "deque", "array"):
            return None
        body = stmt.get("body") or []
        node_var = None
        for item in body:
            value = item.get("value") if item.get("s") in ("assign", "expr") else None
            if value is not None and self.removal_target(value, work):
                targets = item.get("targets") or []
                if targets and targets[0].get("k") == "name":
                    node_var = targets[0]["name"]
                break
        if node_var is None:
            return None
        loops = [s for s in body if s.get("s") == "for_each"]
        if len(loops) != 1:
            return None
        loop = loops[0]
        iter_expr = loop.get("iter") or {}
        core = _reversed_arg(iter_expr, self) or iter_expr
        graph = None
        for candidate in (core, *(core.get("values") or [])):
            if candidate.get("k") == "index" and (candidate.get("object") or {}).get("k") == "name":
                graph = candidate["object"]["name"]
            if candidate.get("k") == "call" and (candidate.get("callee") or {}).get("attr") == "get":
                graph = ((candidate.get("callee") or {}).get("object") or {}).get("name")
            if graph:
                break
        if not graph or not self.matches_neighbors(iter_expr, (graph, node_var)):
            return None
        neighbor = (loop.get("target") or {}).get("name")
        insertions = self.collect_insertions(body, work)
        if not insertions or not neighbor:
            return None
        seen = None
        late = False
        if any((pushed or {}).get("name") != neighbor for _, pushed in insertions):
            return None
        guarded = all(any(g[0] == neighbor for g in guards) for guards, _ in insertions)
        if guarded:
            for guards, _ in insertions:
                guard = next(g for g in guards if g[0] == neighbor)
                if seen not in (None, guard[1]):
                    return None
                seen = guard[1]
            # The guarding set may be filled when a vertex is removed instead (checked below).
            guarded = self.inserts_into(body, seen, neighbor)
        if not guarded:
            # Lazy deletion: pushes are unguarded, but a removed node is expanded only once.
            seen = self.expansion_guard(body, node_var, loop, work)
            if seen is None:
                return None
            late = True
        sval = env.get(seen)
        if sval is None or not sval.local or sval.kind not in HASHED:
            return None
        graph_val = env.get(graph)
        if graph_val is None:
            return None
        line = stmt.get("line", 0)
        base = graph_val.origin.split(":", 1)[1] if graph_val.origin and ":" in graph_val.origin else graph
        evidence = self.ev("worklist", line, f"each element enters '{work}' at most once: insertion is guarded by membership in '{seen}'")
        vertices = self.dim(f"keys:{base}", f"number of distinct vertices reachable in '{base}'", "vertices", base, [evidence])
        edges = self.dim(f"edges:{base}", f"total adjacency entries in '{base}'", "edges", base, [evidence])
        initial = wval.size or Sym.one()
        # Late check: every removal is the start node or one pushed per adjacency entry scanned.
        trips = add(initial, vertices, edges) if late else add(initial, vertices)
        self.frame["amortize"] = (graph, node_var)
        self.frame["ignore_growth"] |= {id(wval), id(sval)}
        self.frame["amortized"] = []
        try:
            body_cost = self.block(body)
        finally:
            self.frame["amortize"] = None
        inner = add(*self.frame["amortized"]) if self.frame["amortized"] else Sym.one()
        self.frame["ignore_growth"] -= {id(wval), id(sval)}
        wval.size = add(initial, vertices, edges) if late else add(initial, vertices)
        sval.size = add(sval.size or Sym.one(), vertices)
        if late:
            self.note(f"Line {line}: '{node_var}' is skipped when already in '{seen}' and added to it before its "
                      f"neighbours are scanned, so each vertex is expanded once and '{work}' receives at most one "
                      f"entry per adjacency entry scanned.")
        self.cases.add("expected")
        self.assume(library.HASH)
        self.assume(f"'{base}' is an adjacency mapping; each vertex's neighbour list is scanned once when it is removed from '{work}'.")
        self.note(f"Line {line}: membership guard on '{seen}' before insertion into '{work}' bounds removals by the "
                  f"number of distinct vertices, and the neighbour scans sum to the number of adjacency entries.")
        return add(mul(trips, body_cost), mul(edges, add(Sym.one(), inner))).loose()

    def expansion_guard(self, body, node_var, loop, work):
        """Set name S when the body is: remove node; ``if node in S: continue``; ``S.add(node)``; then the
        single neighbour loop, with every insertion into ``work`` directly inside that loop and S never shrunk."""
        from .ir import walk
        order = {id(stmt): index for index, stmt in enumerate(body)}
        removal = next((item for item in body if item.get("s") in ("assign", "expr") and item.get("value") is not None
                        and self.removal_target(item["value"], work)), None)
        seen, guard_at, added_at = None, None, None
        for index, stmt in enumerate(body):
            if removal is None or index <= order[id(removal)]:
                continue
            if stmt.get("s") == "if" and not stmt.get("else") and [t.get("s") for t in stmt.get("then") or []] == ["continue"]:
                member = self.positive_membership(stmt.get("test"))
                if member and member[0] == node_var and guard_at is None:
                    seen, guard_at = member[1], index
            elif seen and stmt.get("s") == "expr" and guard_at is not None and added_at is None                     and self.inserts_into([stmt], seen, node_var):
                added_at = index
        if seen is None or added_at is None or not (guard_at < added_at < order.get(id(loop), -1)):
            return None
        sval = self.frame["env"].get(seen)
        problems = []

        def visit(node):
            if node.get("s") in ("assign", "for_each"):
                targets = node.get("targets") or ([node.get("target")] if node.get("target") else [])
                names = {t.get("name") for t in targets if isinstance(t, dict)}
                if seen in names or work in names or (node_var in names and node is not removal):
                    problems.append(node)
            if node.get("k") == "call":
                callee = node.get("callee") or {}
                if callee.get("k") == "attr" and (callee.get("object") or {}).get("name") == seen:
                    model = library.method_model(self.language, sval.kind, callee.get("attr")) if sval else None
                    if model is None or model.get("shrinks"):
                        problems.append(node)
        walk(body, visit)
        nested = []
        walk(loop.get("body") or [], lambda n: nested.append(n) if n.get("s") in ("for_each", "while", "def") else None)
        if problems or nested or len(self.collect_insertions(loop.get("body"), work)) != len(self.collect_insertions(body, work)):
            return None
        return seen

    def positive_membership(self, test):
        """(element, set name) for ``x in S`` / ``S.has(x)``."""
        if not isinstance(test, dict):
            return None
        if test.get("k") == "compare" and test.get("op") == "in":
            left, right = test.get("left") or {}, test.get("right") or {}
            if left.get("k") == "name" and right.get("k") == "name":
                return (left["name"], right["name"])
        if test.get("k") == "call":
            callee, args = test.get("callee") or {}, test.get("args") or []
            if callee.get("k") == "attr" and callee.get("attr") == "has" and len(args) == 1                     and args[0].get("k") == "name" and (callee.get("object") or {}).get("k") == "name":
                return (args[0]["name"], callee["object"]["name"])
        return None

    def collect_insertions(self, statements, collection):
        """[(guards, pushed expr)] for each insertion into ``collection``."""
        found = []
        env = self.frame["env"]
        cval = env.get(collection)

        def scan(stmts, guards):
            for stmt in stmts or []:
                s = stmt.get("s")
                if s == "if":
                    guard = self.membership_negation(stmt.get("test"))
                    scan(stmt.get("then"), guards + ([guard] if guard else []))
                    scan(stmt.get("else"), guards)
                elif s in ("for_each", "while"):
                    scan(stmt.get("body"), guards)
                elif s == "try":
                    scan(stmt.get("body"), guards)
                elif s in ("expr", "assign"):
                    value = stmt.get("value") or {}
                    if value.get("k") == "call":
                        callee = value.get("callee") or {}
                        args = value.get("args") or []
                        if callee.get("k") == "attr" and (callee.get("object") or {}).get("name") == collection and cval:
                            model = library.method_model(self.language, cval.kind, callee.get("attr"))
                            if model and model.get("grows"):
                                found.append((guards, args[0] if args else None))
                        elif callee.get("k") == "attr" and (callee.get("object") or {}).get("k") == "name":
                            module = self.imports.get(callee["object"]["name"])
                            entry = library.PY_MODULES.get(f"{module}.{callee.get('attr')}") if module else None
                            if entry and entry.get("grows0") and args and args[0].get("name") == collection:
                                found.append((guards, args[1] if len(args) > 1 else None))
        scan(statements, [])
        return found

    def membership_negation(self, test):
        """(element, set name) for ``x not in S`` / ``!S.has(x)`` / ``not (x in S)``."""
        if not isinstance(test, dict):
            return None
        if test.get("k") == "compare" and test.get("op") == "notin":
            left, right = test.get("left") or {}, test.get("right") or {}
            if left.get("k") == "name" and right.get("k") == "name":
                return (left["name"], right["name"])
        if test.get("k") == "unop" and test.get("op") in ("not", "!"):
            inner = test.get("operand") or {}
            if inner.get("k") == "compare" and inner.get("op") == "in":
                left, right = inner.get("left") or {}, inner.get("right") or {}
                if left.get("k") == "name" and right.get("k") == "name":
                    return (left["name"], right["name"])
            if inner.get("k") == "call":
                callee = inner.get("callee") or {}
                args = inner.get("args") or []
                if (callee.get("k") == "attr" and callee.get("attr") == "has" and args
                        and args[0].get("k") == "name" and (callee.get("object") or {}).get("k") == "name"):
                    return (args[0]["name"], callee["object"]["name"])
        return None

    def inserts_into(self, statements, set_name, element):
        sval = self.frame["env"].get(set_name)
        found = []

        def visit(node):
            if node.get("k") == "call":
                callee = node.get("callee") or {}
                args = node.get("args") or []
                if (callee.get("k") == "attr" and (callee.get("object") or {}).get("name") == set_name
                        and args and args[0].get("name") == element and sval is not None):
                    model = library.method_model(self.language, sval.kind, callee.get("attr"))
                    if model and model.get("grows"):
                        found.append(node)
            if node.get("s") == "assign":
                for target in node.get("targets") or []:
                    if (target.get("k") == "index" and (target.get("object") or {}).get("name") == set_name
                            and (target.get("index") or {}).get("name") == element):
                        found.append(node)
        from .ir import walk
        walk(statements, visit)
        return bool(found)

    def while_trips(self, stmt):
        line = stmt.get("line", 0)
        test = stmt.get("test") or {}
        body = (stmt.get("body") or []) + (stmt.get("update") or [])
        self._current_update = stmt.get("update") or []
        env = self.frame["env"]
        drained = self.truthy_collection(test)
        if drained and drained in env and env[drained].kind in COLLECTIONS:
            paths = self.paths(body, lambda st: self.removes(st, drained))
            grows = self.collect_insertions(body, drained)
            if paths is not None and all(p for p in paths) and not grows:
                size = self.size_of(env[drained], line)
                return size, f"every iteration removes an element from '{drained}' and nothing is inserted, so trips ≤ its initial size"
            return self.unknown(f"loop over '{drained}' has no proven bound on insertions/removals", line), ""
        comparisons = self.comparisons(test)
        if not comparisons:
            return self.unknown("loop condition has no recognised progress measure", line), ""
        # A condition that measures a collection the body resizes (directly or through an alias)
        # has no fixed bound: the loop may never terminate, so no finite trip count is estimated.
        for name in sorted({n for _, left, right in comparisons for n in _names(left) | _names(right)}):
            binding = env.get(name)
            if binding is not None and binding.kind in COLLECTIONS | {"unknown"} and self.size_changes(name, body):
                return self.unknown(f"the loop condition depends on '{name}', which changes size inside the loop; "
                                    "termination is not proven", line), ""
        summed = self.sum_progress(comparisons, body, line)
        if summed is not None:
            return summed
        for op, left, right in comparisons:
            interval = self.interval_progress(op, left, right, body, line)
            if interval is not None:
                return interval
            closing = self.closing_progress(op, left, right, body, line)
            if closing is not None:
                return closing
            for var, bound, direction in ((left, right, "up"), (right, left, "down")):
                if var.get("k") != "name":
                    continue
                result = self.counter_progress(op if direction == "up" else _flip(op), var["name"], bound, body, line)
                if result is not None:
                    return result
        return self.unknown("no update on every path makes measurable progress toward the loop condition", line), ""

    def comparisons(self, test):
        if test.get("k") == "compare" and test.get("op") in ("<", "<=", ">", ">=", "!="):
            return [(test["op"], test.get("left") or {}, test.get("right") or {})]
        if test.get("k") == "bool" and test.get("op") == "and":
            out = []
            for value in test.get("values") or []:
                out.extend(self.comparisons(value or {}))
            return out
        return []

    def paths(self, statements, predicate):
        """Per-path flags: True if the path satisfies predicate or exits the loop."""
        results = [False]
        for stmt in statements or []:
            s = stmt.get("s")
            if s in ("break", "return", "raise"):
                results = [True for _ in results]
                return results
            if s == "continue":
                return results
            if s == "if":
                then = self.paths(stmt.get("then"), predicate)
                other = self.paths(stmt.get("else"), predicate)
                if then is None or other is None:
                    return None
                combined = [r or t for r in results for t in then] + [r or o for r in results for o in other]
                if len(combined) > MAX_PATHS:
                    return None
                results = combined
                continue
            if s in ("for_each", "while", "try"):
                continue    # inner loop may run zero times; updates inside do not count
            if predicate(stmt):
                results = [True for _ in results]
        return results

    def removes(self, stmt, collection):
        if stmt.get("s") not in ("assign", "expr"):
            return False
        found = []

        def visit(node):
            if node.get("k") == "call" and self.removal_target(node, collection):
                found.append(node)
        from .ir import walk
        walk([stmt], visit)
        return bool(found)

    def update_of(self, stmt, var):
        if stmt.get("s") != "assign":
            return None
        targets = stmt.get("targets") or []
        if len(targets) != 1 or targets[0].get("k") != "name" or targets[0]["name"] != var:
            return None
        value, op = stmt.get("value") or {}, stmt.get("op")
        if op:
            return (op, value)
        if value.get("k") == "binop" and (value.get("left") or {}).get("name") == var:
            return (value["op"], value.get("right") or {})
        if value.get("k") == "call":
            callee = value.get("callee") or {}
            args = value.get("args") or []
            if (callee.get("k") == "attr" and (callee.get("object") or {}).get("name") == "Math"
                    and callee.get("attr") in ("floor", "trunc") and args and args[0].get("k") == "binop"
                    and (args[0].get("left") or {}).get("name") == var and args[0].get("op") == "/"):
                return ("//", args[0].get("right") or {})
        return ("assign", value)

    def counter_progress(self, op, var, bound, body, line):
        env = self.frame["env"]
        if self.writes_name(body, _names(bound)):
            return None
        updates = []
        paths = self.paths(body, lambda st: bool(self.update_of(st, var)) and updates.append(self.update_of(st, var)) is None)
        if not updates:
            if var in env:
                return self.unknown(f"'{var}' is not updated inside the loop; termination is not proven", line), ""
            return None
        kinds = {(u[0], _const_value(u[1])) for u in updates}
        if len(kinds) != 1:
            return self.unknown(f"'{var}' changes in more than one way; progress is not proven", line), ""
        (uop, amount), = kinds
        if self.writes_name(self._nested_bodies(body), {var}):
            # `paths` skips inner loops, so a reset there (``i = 0``) would go unseen.
            return self.unknown(f"'{var}' is also written inside an inner loop; progress is not proven", line), ""
        update_clause = getattr(self, "_current_update", None) or []
        in_update = any(self.update_of(st, var) for st in update_clause)
        all_paths = in_update or (paths is not None and all(paths))
        if not all_paths:
            return self.unknown(f"'{var}' is not updated on every path through the loop", line), ""
        current = env.get(var)
        bound_cost, bound_val = self.expr(bound)
        if op in ("<", "<=", "!=") and uop in ("+", "-") and amount is not None:
            step = amount if uop == "+" else -amount
            if step <= 0:
                return self.unknown(f"'{var}' moves away from its bound", line), ""
            if op == "!=" and step != 1:
                return self.unknown(f"'{var}' may step over its '!=' bound", line), ""
            magnitude = self.mag_of(bound_val, line)
            if magnitude is None:
                return self.unknown("loop bound magnitude is not statically known", line), ""
            exact = bool(current is not None and current.const == 0 and step == 1 and bound_val is not None
                         and (bound_val.exact or bound_val.exact_range is not None))
            self.last_counter = (var, magnitude, exact)
            if not exact:
                magnitude = magnitude.loose()
            return magnitude, f"'{var}' increases by {amount:g} each iteration toward a loop-invariant bound"
        if op in ("<", "<=") and uop == "*" and amount is not None:
            if amount <= 1:
                return self.unknown(f"'{var}' is multiplied by {amount:g}; no progress is proven", line), ""
            magnitude = self.mag_of(bound_val, line)
            if magnitude is None or not current or not isinstance(current.const, (int, float)) or current.const <= 0:
                return self.unknown("geometric growth needs a positive start and known bound", line), ""
            return log_of(magnitude), f"'{var}' is multiplied by {amount:g} each iteration, so trips are logarithmic in the bound"
        if op in (">", ">=") and uop in ("//", "/", ">>") and amount is not None:
            factor = 2 ** amount if uop == ">>" else amount
            if factor <= 1:
                return self.unknown(f"'{var}' is divided by {factor:g}; the value never shrinks, so the loop may not terminate", line), ""
            threshold = _const_value(bound)
            if threshold is None or (uop == "/" and threshold <= 0) or threshold < 0:
                return self.unknown("division progress needs a constant positive stopping threshold", line), ""
            magnitude = self.mag_of(current, line) if current is not None else None
            if magnitude is None:
                return self.unknown(f"initial magnitude of '{var}' is not statically known", line), ""
            self.last_counter = (var, magnitude, False)
            return log_of(magnitude), f"'{var}' is divided by {factor:g} each iteration until it reaches {threshold:g}"
        if op in (">", ">=") and uop == "-" and amount is not None and amount > 0:
            magnitude = self.mag_of(current, line) if current is not None else None
            if magnitude is None:
                return self.unknown(f"initial magnitude of '{var}' is not statically known", line), ""
            return magnitude, f"'{var}' decreases by {amount:g} each iteration toward a loop-invariant bound"
        return self.unknown(f"update of '{var}' does not make proven progress toward the loop condition", line), ""

    def interval_progress(self, op, left, right, body, line):
        if op not in ("<", "<=") or left.get("k") != "name" or right.get("k") != "name":
            return None
        lo, hi = left["name"], right["name"]
        env = self.frame["env"]
        mids = set()
        for stmt in body:
            if stmt.get("s") == "assign" and len(stmt.get("targets") or []) == 1 and not stmt.get("op"):
                target = stmt["targets"][0]
                if target.get("k") == "name" and _is_midpoint(stmt.get("value"), lo, hi):
                    mids.add(target["name"])
        if not mids:
            return None

        def narrowing(st):
            for var, sign in ((lo, "+"), (hi, "-")):
                update = self.update_of(st, var)
                if not update or update[0] != "assign":
                    continue
                value = update[1]
                if value.get("k") == "binop" and value.get("op") == sign and (value.get("left") or {}).get("name") in mids \
                        and _const_value(value.get("right")) == 1:
                    return True
                if var == hi and op == "<" and value.get("k") == "name" and value["name"] in mids:
                    return True
            return False

        paths = self.paths(body, narrowing)
        if paths is None or not all(paths):
            return self.unknown(f"interval [{lo}, {hi}] does not shrink on every path", line), ""
        hi_val = env.get(hi)
        magnitude = self.mag_of(hi_val, line) if hi_val is not None else None
        if magnitude is None:
            return self.unknown(f"initial width of [{lo}, {hi}] is not statically known", line), ""
        return log_of(magnitude), f"each iteration replaces [{lo}, {hi}] by a half around the midpoint, so trips are logarithmic in its initial width"

    def closing_progress(self, op, left, right, body, line):
        """Two pointers ``lo < hi``: every path raises lo or lowers hi (or exits), so trips <= hi - lo."""
        if op not in ("<", "<=") or left.get("k") != "name" or right.get("k") != "name" or left["name"] == right["name"]:
            return None
        lo, hi = left["name"], right["name"]
        bad, seen = [], set()

        def closes(st):
            moved = False
            for var, sign in ((lo, "+"), (hi, "-")):
                update = self.update_of(st, var)
                if update is None:
                    continue
                if update[0] == sign and (_const_value(update[1]) or 0) > 0:
                    moved = True
                    seen.add(var)
                else:
                    bad.append(var)
            return moved

        paths = self.paths(body, closes)
        # Only both pointers moving is a two-pointer loop; one moving counter keeps the precise counter rule.
        if paths is None or not all(paths) or bad or seen != {lo, hi} or self.writes_name(self._nested_bodies(body), {lo, hi}):
            return None
        env = self.frame["env"]
        lo_val, hi_val = env.get(lo), env.get(hi)
        if lo_val is None or not isinstance(lo_val.const, (int, float)) or isinstance(lo_val.const, bool) or lo_val.const < 0:
            return None
        magnitude = self.mag_of(hi_val, line)
        if magnitude is None:
            return None
        return magnitude.loose(), f"every iteration raises '{lo}' or lowers '{hi}', so trips ≤ their initial gap"

    def _nested_bodies(self, statements):
        """Statements inside inner loops/try blocks, whose updates `paths` does not see."""
        out = []
        for stmt in statements or []:
            if stmt.get("s") in ("for_each", "while", "try"):
                out.append(stmt)
            elif stmt.get("s") == "if":
                out.extend(self._nested_bodies(stmt.get("then")) + self._nested_bodies(stmt.get("else")))
        return out

    def writes_name(self, statements, names):
        found = []

        def visit(node):
            if node.get("s") == "assign":
                for target in node.get("targets") or []:
                    if target.get("k") == "name" and target.get("name") in names:
                        found.append(target)
        from .ir import walk
        walk(statements, visit)
        return bool(found)

    # ------------------------------------------------------------ expressions
    def expr(self, node):
        """Return (cost, value) for one evaluation of an expression."""
        if node is None:
            return Sym.one(), None
        k, line = node.get("k"), node.get("line", 0)
        env = self.frame["env"]
        if k == "const":
            value = node.get("value")
            kind = "str" if node.get("type") == "str" else ("int" if isinstance(value, (int, float)) and not isinstance(value, bool) else "scalar")
            return Sym.one(), Val(kind, const=value)
        if k == "name":
            name = node["name"]
            if name in env:
                return Sym.one(), env[name]
            if self.wildcard_import:
                return Sym.one(), Val(origin=f"free:{name}")
            if name in self.functions:
                return Sym.one(), Val("function", func=name)
            if name in self.imports:
                return Sym.one(), Val("module", module=self.imports[name])
            for outer in reversed(self.frames[:-1]):
                if name in outer["env"]:
                    return Sym.one(), outer["env"][name]
            return Sym.one(), Val(origin=f"free:{name}")
        if k == "binop":
            lc, lv = self.expr(node.get("left"))
            rc, rv = self.expr(node.get("right"))
            if node.get("op") == ",":
                # JS/TS sequence: both operands execute, the value is the last one.
                return add(lc, rc), rv
            return add(lc, rc, self.binop_cost(node.get("op"), lv, rv, line)), self.binop_val(node.get("op"), lv, rv, line, node=node)
        if k == "unop":
            cost, val = self.expr(node.get("operand"))
            return cost, Val("scalar") if node.get("op") in ("not", "!") else (val or Val("int"))
        if k == "compare":
            lc, lv = self.expr(node.get("left"))
            rc, rv = self.expr(node.get("right"))
            cost = add(lc, rc)
            if node.get("op") in ("in", "notin"):
                cost = add(cost, self.membership(rv, line))
            return cost, Val("scalar")
        if k == "bool":
            costs, last = [], None
            for value in node.get("values") or []:
                c, last = self.expr(value)
                costs.append(c)
            return add(*costs), last
        if k == "cond":
            tc, _ = self.expr(node.get("test"))
            ac, av = self.expr(node.get("then"))
            bc, bv = self.expr(node.get("else"))
            return add(tc, max_(ac, bc)), self.join_values(av or Val(), bv or Val())
        if k == "call":
            return self.call(node)
        if k == "new":
            return self.construct(node)
        if k == "attr":
            cost, owner = self.expr(node.get("object"))
            attr = node.get("attr")
            if owner is not None and owner.kind == "instance" and isinstance(owner.const, dict):
                if attr in owner.const:
                    return cost, owner.const[attr]
            if owner is not None and owner.kind == "module":
                return cost, Val("module", module=f"{owner.module}.{attr}")
            if self.language != "python" and attr in ("length", "size"):
                if owner is not None and owner.kind in ("unknown", "array", "str", "jsset", "map") :
                    if owner.kind == "unknown" and attr == "length":
                        owner.kind = "array" if (owner.origin or "").startswith("param:") else owner.kind
                    measure = _param_name(owner)
                    return cost, Val("int", mag=self.size_of(owner, line), exact=True,
                                     origin=f"size:{measure}" if measure else None)
            return cost, Val()
        if k == "index":
            oc, owner = self.expr(node.get("object"))
            ic, index = self.expr(node.get("index"))
            if owner is not None and owner.kind in ("dict", "map", "object"):
                return add(oc, ic), self.value_of(owner)
            if owner is not None and owner.kind == "unknown" and (owner.origin or "").startswith("param:") \
                    and index is not None and index.kind not in ("int",) and index.mag is None:
                return add(oc, ic), self.value_of(owner)
            return add(oc, ic), self.element_of(owner)
        if k == "slice":
            oc, owner = self.expr(node.get("object"))
            costs = [oc]
            half = False
            vals = []
            for key in ("lower", "upper", "step"):
                c, v = self.expr(node.get(key))
                costs.append(c)
                vals.append(v)
                if v is not None and v.half_of:
                    half = True
            size = self.size_of(owner, line)
            self.assume("Slicing copies the selected elements (O(k) time and memory for k selected elements).")
            identifier = self.ev("copy", line, "slice copy")
            result = Val(owner.kind if owner and owner.kind in COLLECTIONS else "list", size=size, local=True,
                         elem=owner.elem if owner else None)
            measure = _param_name(owner)
            if measure and half:
                result.rel = ("div", 2, measure)
            elif measure and node.get("upper") is None and _const_value(node.get("lower")) == 1:
                result.rel = ("dec", 1, measure)
            self.frame["temps"].append(size)
            return add(*costs, size.with_evidence([identifier])), result
        if k == "collection":
            costs, items = [Sym.one()], []
            size = Sym.one()
            for item in node.get("items") or []:
                if item.get("k") == "spread":
                    c, v = self.expr(item.get("value"))
                    s = self.size_of(v, line)
                    costs += [c, s]
                    size = add(size, s)
                    items.append(v)
                else:
                    c, v = self.expr(item)
                    costs.append(c)
                    items.append(v)
            kind = self.literal_kind(node) or "tuple"
            elem = next((v for v in items if v is not None), None)
            if elem is not None and len([1 for i in node.get("items") or [] if i.get("k") == "spread"]):
                elem = elem.elem
            contents = tuple(v or Val() for v in items) if kind in {"list", "tuple", "array"} and not any(
                item.get("k") == "spread" for item in node.get("items") or []) else ()
            return add(*costs), Val(kind, size=size, local=True, elem=elem, contents=contents)
        if k == "comprehension":
            return self.comprehension(node)
        if k == "lambda":
            return Sym.one(), Val("lambda", lam=node)
        if k == "spread":
            cost, val = self.expr(node.get("value"))
            return add(cost, self.size_of(val, line)), val
        if k == "unknown":
            construct = node.get("construct")
            if construct in ("await", "yield", "walrus"):
                cost, val = self.expr(node.get("operand"))
                if construct == "yield":
                    self.assume("Generator suspension points are costed per produced item; consumer work is not included.")
                return cost, val
            if construct == "format":
                costs = [self.expr(p)[0] for p in node.get("parts") or []]
                self.assume("String formatting of scalar values is treated as O(1).")
                return add(Sym.one(), *costs), Val("str")
            return self.unknown(f"expression form '{construct}' is not costed", line), Val()
        return self.unknown(f"expression form '{k}' is not costed", line), Val()

    def binop_cost(self, op, left, right, line):
        if op == "*" and left is not None and right is not None:
            for coll, count in ((left, right), (right, left)):
                if coll.kind in ("list", "array", "tuple") and coll.local:
                    magnitude = self.mag_of(count, line)
                    if magnitude is None:
                        return self.unknown("repetition count is not statically known", line)
                    return mul(self.size_of(coll, line), magnitude)
        if op == "+" and left is not None and right is not None:
            if "str" in (left.kind, right.kind):
                unknown = self.unknown("String concatenation requires a bound on operand lengths and allocation cost", line)
                self.frame["temps"].append(unknown)
                return unknown
            if left.kind in SEQUENCES - {"str"} and right.kind in SEQUENCES - {"str"}:
                return add(self.size_of(left, line), self.size_of(right, line))
        if (left is not None and left.kind in ("unknown",) and right is not None and right.kind in ("unknown",)):
            self.assume("Arithmetic operands of unknown type are treated as fixed-size scalars.")
        return Sym.one()

    def binop_val(self, op, left, right, line, node=None, target=None):
        if op == "*" and left is not None and right is not None:
            for coll, count in ((left, right), (right, left)):
                if coll.kind in ("list", "array", "tuple") and coll.local:
                    magnitude = self.mag_of(count, line)
                    size = mul(self.size_of(coll, line), magnitude) if magnitude is not None else None
                    return Val(coll.kind, size=size, local=True, elem=coll.elem)
        if op == "+" and left is not None and right is not None and left.kind in SEQUENCES - {"str"} \
                and right.kind in SEQUENCES - {"str"}:
            return Val(left.kind, size=add(self.size_of(left, line), self.size_of(right, line)), local=True, elem=left.elem)
        lm = self.mag_of(left, line) if left is not None else None
        rm = self.mag_of(right, line) if right is not None else None
        result = Val("int")
        if op in ("+",):
            result.mag = add(lm, rm) if lm is not None and rm is not None else None
            if left is not None and left.mid_of and _is_const(right, 1):
                result.adj_of = left.mid_of
                result.midpoint_offset = 1
                result.midpoint_of_inputs = left.midpoint_of_inputs
        elif op == "-":
            result.mag = lm
            if left is not None and left.mid_of and _is_const(right, 1):
                result.adj_of = left.mid_of
                result.midpoint_offset = -1
                result.midpoint_of_inputs = left.midpoint_of_inputs
            if left is not None and _param_name(left) and right is not None and isinstance(right.const, int) \
                    and not isinstance(right.const, bool) and right.const > 0:
                result.rel = ("dec", right.const, _param_name(left))
        elif op == "*":
            result.mag = mul(lm, rm) if lm is not None and rm is not None else None
        elif op in ("//", "/", ">>"):
            result.mag = lm
            factor = right.const if right is not None else None
            if op == ">>" and isinstance(factor, int):
                factor = 2 ** factor
            if left is not None and isinstance(factor, (int, float)) and not isinstance(factor, bool) and factor >= 2:
                if _param_name(left):
                    result.rel = ("div", factor, _param_name(left))
                if left.kind == "int" and left.origin and left.origin.startswith("size:") and factor == 2:
                    result.half_of = left.origin[5:]
        elif op == "%":
            result.mag = rm
        if op in ("+", "-", "*", "//", "/", ">>") and left is not None and right is not None:
            result.exact = bool(left.exact and (right.exact or isinstance(right.const, (int, float))))
        return result

    def membership(self, container, line):
        if container is None:
            return self.unknown("membership container is not resolved", line)
        if container.kind in HASHED:
            self.cases.add("expected")
            self.assume(library.HASH)
            return Sym.one()
        if container.kind == "view" and container.const == "keys":
            self.cases.add("expected")
            self.assume(library.HASH)
            return Sym.one()
        if container.kind in SEQUENCES or container.kind == "range":
            return self.size_of(container, line).loose()
        if container.kind == "unknown":
            self.assume("Membership in a container of unknown kind is bounded by a linear scan of it (hash-based containers would be faster).")
            return self.size_of(container, line).loose()
        return self.unknown("membership on a non-container value", line)

    def comprehension(self, node):
        line = node.get("line", 0)
        generators = node.get("generators") or []
        saved = dict(self.frame["env"])
        total_trips = Sym.one()
        iter_costs = []
        for generator in generators:
            cost, trips, element, _ = self.iteration(generator.get("iter"), line)
            if trips == "amortized":
                trips = Sym.one()
            iter_costs.append(mul(total_trips, cost))
            self.bind(generator.get("target"), element, line)
            total_trips = mul(total_trips, trips)
            for cond in generator.get("conds") or []:
                iter_costs.append(mul(total_trips, self.expr(cond)[0]))
        ec, ev = self.expr(node.get("element"))
        if node.get("key") is not None:
            ec = add(ec, self.expr(node.get("key"))[0])
        self.frame["env"].clear()
        self.frame["env"].update(saved)
        cost = add(*iter_costs, mul(total_trips, add(Sym.one(), ec)))
        kind = {"list": "list", "set": "set", "dict": "dict", "generator": "lazy"}[node.get("ctype")]
        if kind == "lazy":
            return cost, Val("lazy", elem=Val(size=total_trips, elem=ev))
        if any(g.get("conds") for g in generators):
            cost = cost.loose()
        return cost, Val(kind, size=total_trips, local=True, elem=ev)

    # ------------------------------------------------------------ calls
    def record_call(self, line, label, state, detail=""):
        if len(self.calls) < 64:
            self.calls.append({"line": line, "target": label[:120], "resolution": state, "detail": detail[:160]})

    def unknown_callee(self, reason, line):
        """Cost of a call whose body is not analysed: its memory is as unknown as its time."""
        cost = self.unknown(reason, line)
        self.frame["temps"].append(cost)
        return cost

    def callback_cost(self, callback, element, line, label):
        """Cost of one invocation of a callback, or an opaque conditional symbol."""
        if callback is None:
            return Sym.one()
        if callback.kind == "lambda" and callback.lam is not None:
            lam = callback.lam
            saved = dict(self.frame["env"])
            for index, name in enumerate(lam.get("params") or []):
                self.frame["env"][name] = element if index == 0 else Val()
            if lam.get("body_stmts") is not None:
                cost = self.block(lam["body_stmts"])
            else:
                cost, _ = self.expr(lam.get("body"))
            self.frame["env"].clear()
            self.frame["env"].update(saved)
            return cost
        if callback.kind == "function" and callback.func:
            summary = self.summarize(callback.func, [element], line)
            return summary.time if summary is not None else self.unknown_callee("callback summary unavailable", line)
        name = (callback.origin or "callback").split(":", 1)[-1]
        identity = f"opaque:T_{name}"
        self.opaque.add(identity)
        self.space_conditional = True
        self.record_call(line, label, "UNRESOLVED", f"callback '{name}' is supplied by the caller")
        return self.dim(identity, f"cost of one call to caller-supplied '{name}' (unknown)", "opaque", name)

    def call(self, node):
        line = node.get("line", 0)
        callee = node.get("callee") or {}
        arg_nodes = node.get("args") or []
        arg_costs, args = [], []
        for arg in arg_nodes:
            c, v = self.expr(arg)
            arg_costs.append(c)
            args.append(v)
        base = add(Sym.one(), *arg_costs)
        if callee.get("k") == "name":
            name = callee["name"]
            env = self.frame["env"]
            if name in env:
                val = env[name]
                if val.kind == "function" and val.func:
                    return self.user_call(val.func, node, args, base, line, label=name)
                if val.kind == "lambda":
                    return add(base, self.callback_cost(val, args[0] if args else Val(), line, name)), Val()
                self.guard_unresolved_effects(args, line)
                return add(base, self.callback_cost(val, args[0] if args else Val(), line, name)), Val()
            if name in self.frame["locals"]:
                self.guard_unresolved_effects(args, line)
                self.record_call(line, name, "UNRESOLVED", "local binding is not a resolved function")
                return add(base, self.unknown_callee(f"call through local '{name}' is not resolved", line)), Val()
            nested = f"{self.frame['qualified']}.{name}"
            if nested in self.functions:
                return self.user_call(nested, node, args, base, line, label=name)
            if self.wildcard_import:
                self.guard_unresolved_effects(args, line)
                self.record_call(line, name, "UNRESOLVED", "wildcard import may rebind global names")
                return add(base, self.unknown_callee(f"wildcard import prevents resolving global '{name}'", line)), Val()
            if name in self.functions and name in self.module_bindings:
                return self.user_call(name, node, args, base, line, label=name)
            if name in self.imports and self.language == "python" and self.imports[name] in library.PY_MODULES:
                return self.apply_model(library.PY_MODULES[self.imports[name]], self.imports[name], None, args, arg_nodes, base, line)
            if name in self.imports:
                self.guard_unresolved_effects(args, line)
                self.record_call(line, name, "EXTERNAL", f"imported from {self.imports[name]}")
                return add(base, self.unknown_callee(f"cost of external '{self.imports[name]}' is not modelled", line)), Val()
            if self.language == "python" and name in self.classes and name in self.module_bindings:
                return self.python_construct(name, node, args, base, line)
            if name in self.module_bindings:
                self.guard_unresolved_effects(args, line)
                self.record_call(line, name, "UNRESOLVED", "module-level rebinding of the name; target is not a known function")
                return add(base, self.unknown_callee(f"'{name}' is rebound in this module; callee cost is unknown", line)), Val()
            if self.language == "python" and name in library.PY_BUILTINS:
                return self.apply_model(library.PY_BUILTINS[name], name, None, args, arg_nodes, base, line)
            if self.language != "python" and name in library.JS_GLOBALS:
                return self.apply_model(library.JS_GLOBALS[name], name, None, args, arg_nodes, base, line)
            self.guard_unresolved_effects(args, line)
            self.record_call(line, name, "UNRESOLVED", "no definition in the analysed source")
            return add(base, self.unknown_callee(f"callee '{name}' is not defined in the analysed source", line)), Val()
        if callee.get("k") == "attr":
            oc, owner = self.expr(callee.get("object"))
            base = add(base, oc)
            method = callee.get("attr")
            obj = callee.get("object") or {}
            label = f"{_label(obj)}.{method}"
            if owner is not None and owner.kind == "module" and owner.module:
                qualified = f"{owner.module}.{method}"
                table = library.PY_MODULES if self.language == "python" else library.JS_GLOBALS
                entry = table.get(qualified)
                if entry:
                    return self.apply_model(entry, qualified, None, args, arg_nodes, base, line)
                self.guard_unresolved_effects(args, line)
                self.record_call(line, label, "EXTERNAL", f"module function {qualified} has no trusted cost model")
                return add(base, self.unknown_callee(f"external '{qualified}' cost is not modelled", line)), Val()
            if self.language != "python" and obj.get("k") == "name" and obj.get("name") in ("Math", "Array", "Object", "console", "Number") \
                    and self.builtin_visible(obj["name"]):
                entry = library.JS_GLOBALS.get(f"{obj['name']}.{method}")
                if entry:
                    return self.apply_model(entry, label, None, args, arg_nodes, base, line)
            if owner is not None and owner.kind == "instance" and owner.cls:
                target = self.resolve_method(owner.cls, method)
                if target is None:
                    self.guard_unresolved_effects([owner, *args], line)
                    self.record_call(line, label, "UNRESOLVED", f"class {owner.cls} defines no '{method}'")
                    return add(base, self.unknown_callee(f"method '{method}' is not defined on {owner.cls}", line)), Val()
                if target == "POSSIBLE":
                    self.guard_unresolved_effects([owner, *args], line)
                    self.record_call(line, label, "POSSIBLE_TARGETS", "subclasses override the method; dispatch is dynamic")
                    return add(base, self.unknown_callee(f"'{method}' has several possible implementations", line)), Val()
                return self.user_call(target, node, args, base, line, label=label, receiver=owner)
            if owner is not None and owner.kind in COLLECTIONS | {"lazy"}:
                model = library.method_model(self.language, owner.kind, method)
                if model:
                    return self.apply_model(model, label, owner, args, arg_nodes, base, line)
            if owner is not None and owner.kind == "unknown" and self.language != "python" and method in ("length",):
                return base, Val("int")
            builtin = "list" if self.language == "python" else "array"
            model = library.method_model(self.language, builtin, method)
            if model and owner is not None and owner.kind == "unknown" and (owner.origin or "").startswith("param:"):
                # Untyped input used through a built-in list/array method: state the type as an
                # assumption (retyping the shared value covers its aliases) instead of guessing silently.
                owner.kind = builtin
                self.type_assumed = True
                self.assume(f"parameter '{owner.origin[6:]}' is assumed to be a built-in {builtin}; "
                            f"the bound does not hold if a custom object with a different '.{method}()' is passed")
                return self.apply_model(model, label, owner, args, arg_nodes, base, line)
            self.guard_unresolved_effects([owner, *args], line)
            if owner is not None and owner.kind in COLLECTIONS:
                self.record_call(line, label, "UNRESOLVED", f"{owner.kind}.{method} has no trusted cost model")
                return add(base, self.unknown_callee(f"'{owner.kind}.{method}()' has no cost model; its cost is unknown", line)), Val()
            self.record_call(line, label, "UNRESOLVED", "receiver type is not resolved; no method is assumed from its name")
            return add(base, self.unknown_callee(f"receiver of '.{method}()' is not resolved; its cost is unknown", line)), Val()
        if callee.get("k") == "lambda":
            return add(base, self.callback_cost(Val("lambda", lam=callee), args[0] if args else Val(), line, "lambda")), Val()
        self.guard_unresolved_effects(args, line)
        self.record_call(line, "<dynamic>", "UNRESOLVED", "dynamic call expression")
        return add(base, self.unknown_callee("dynamic call target is not resolved", line)), Val()

    def python_construct(self, name, node, args, base, line):
        """``Cls(...)`` for a class defined (unambiguously) in the analysed module.

        The class is named explicitly, so the constructor is its own ``__init__`` or the nearest
        one among in-module bases; an external base may define an unmodelled ``__init__``.
        """
        cls, seen = name, set()
        while cls not in seen:
            seen.add(cls)
            info = self.classes.get(cls) or {}
            ctor = (info.get("methods") or {}).get("__init__")
            if ctor:
                break
            external = [b for b in info.get("bases") or [] if b not in self.classes and b != "object"]
            if external:
                self.guard_unresolved_effects(args, line)
                self.record_call(line, name, "UNRESOLVED", f"base class {external[0]} is not in the analysed source")
                return add(base, self.unknown_callee(f"constructor of '{name}' depends on external base '{external[0]}'", line)), Val()
            inner = [b for b in info.get("bases") or [] if b in self.classes]
            if not inner:
                break
            cls = inner[0]
        instance = self.local_instance(name)
        if ctor:
            cost, _ = self.user_call(ctor, node, args, base, line, label=name, receiver=instance)
            return cost, instance
        self.record_call(line, name, "RESOLVED_STATIC", "class without __init__")
        return base, instance

    def resolve_method(self, class_name, method):
        cls = self.classes.get(class_name) or {}
        target = (cls.get("methods") or {}).get(method)
        overriders = [name for name, other in self.classes.items()
                      if class_name in (other.get("bases") or []) and method in (other.get("methods") or {})]
        if overriders:
            return "POSSIBLE"
        if target:
            return target
        for base in cls.get("bases") or []:
            if base in self.classes:
                return self.resolve_method(base, method)
        return None

    def construct(self, node):
        line = node.get("line", 0)
        callee = node.get("callee") or {}
        arg_nodes = node.get("args") or []
        costs, args = [Sym.one()], []
        for arg in arg_nodes:
            c, v = self.expr(arg)
            costs.append(c)
            args.append(v)
        name = callee.get("name")
        if name in library.JS_CONSTRUCTORS and self.builtin_visible(name):
            return self.apply_model(library.JS_CONSTRUCTORS[name], name, None, args, arg_nodes, add(*costs), line)
        if name in self.classes:
            ctor = (self.classes[name].get("methods") or {}).get("constructor")
            instance = self.local_instance(name)
            if ctor:
                cost, _ = self.user_call(ctor, node, args, add(*costs), line, label=f"new {name}", receiver=instance)
                return cost, instance
            return add(*costs), instance
        self.record_call(line, f"new {name}", "UNRESOLVED", "constructor is not defined in the analysed source")
        return add(*costs, self.unknown_callee(f"constructor '{name}' is not resolved", line)), Val()

    def summarize(self, qualified, args, line, receiver=None):
        try:
            return self.analyze_function(qualified, args=args, receiver=receiver, line=line)
        except _IterationMutation:
            raise
        except _Abort as error:
            self.unknown(str(error), line)
            return None

    def user_call(self, qualified, node, args, base, line, label, receiver=None):
        if qualified == self.frame["qualified"]:
            self.record_call(line, label, "RESOLVED_STATIC", "direct recursion")
            self.frame["rec_calls"].append({"node": node, "args": args, "line": line})
            if qualified not in self.conserving:
                self.conserving[qualified] = conserving_param(self.module, qualified)
            index = self.conserving[qualified]
            if index is not None and index < len(args) and args[index] is not None and args[index].kind in COLLECTIONS:
                self.note(f"Line {line}: every return of '{qualified}' holds at most as many elements as its "
                          f"argument {index + 1} (exact element count by induction), so the recursive result is sized by it.")
                return base, Val(args[index].kind, size=self.size_of(args[index], line), local=True)
            function = self.frame["function"]
            inputs = self.frame["initial_inputs"]
            collections = {name for name, val in inputs.items()
                           if val is not None and (val.kind in COLLECTIONS or self.measured_by_size(function, name))}
            if _returns_collection(function, collections):
                # An unsized list result must not pass as a scalar: `left + right` is a concatenation.
                return base, Val("list" if self.language == "python" else "array")
            return base, Val()
        if qualified in self.stack:
            self.guard_unresolved_effects([receiver, *args], line)
            self.record_call(line, label, "RESOLVED_STATIC", "mutual recursion")
            return add(base, self.unknown_callee(f"mutual recursion through '{qualified}' is not summarised", line)), Val()
        function = self.functions.get(qualified) or {}
        if function.get("decorators"):
            self.guard_unresolved_effects([receiver, *args], line)
            self.record_call(line, label, "UNRESOLVED", "decorated function; runtime wrapper is not analysed")
            return add(base, self.unknown_callee(f"decorated callee '{qualified}' may be wrapped at runtime", line)), Val()
        if function.get("class_name") and receiver is None and self.language == "python":
            receiver = self.instance(function["class_name"])
        call_args = list(args)
        if function.get("class_name") and self.language == "python" and receiver is not None:
            call_args = [receiver, *call_args]
        self.record_call(line, label, "RESOLVED_STATIC", f"summarised from the body of {qualified}")
        identifier = self.ev("call", line, f"call to {qualified}")
        summary = self.summarize(qualified, call_args, line, receiver=receiver)
        if summary is None:
            return add(base, self.unknown_callee(f"summary of '{qualified}' exceeds analysis bounds", line)), Val()
        self.frame["temps"].append(summary.space)
        if summary.space_conditional:
            self.space_conditional = True
        returned = Val()
        return add(base, summary.time.with_evidence([identifier])), returned

    def apply_model(self, model, label, receiver, args, arg_nodes, base, line):
        size = lambda val: self.size_of(val, line)
        a0 = args[0] if args else None
        if model.get("shrinks"):
            self.guard_iteration_mutation(receiver, line)
        if model.get("shrinks0"):
            self.guard_iteration_mutation(a0, line)
        cost_kind = model.get("cost", "1")
        if self.language == "python" and label in ("min", "max") and len(args) > 1:
            cost_kind = "args"  # min(a, b, ...) compares its arguments; min(iterable) scans it
        identifier = self.ev("library", line, f"{label}: {cost_kind}")
        if cost_kind == "1":
            cost = Sym.one()
        elif cost_kind == "k":
            cost = size(receiver)
        elif cost_kind == "a0":
            cost = size(a0) if args else Sym.one()  # set(), list(), deque(): empty construction
        elif cost_kind == "args":
            cost = add(*[size(a) if (n or {}).get("k") == "spread" else Sym.one() for a, n in zip(args, arg_nodes)]) if args else Sym.one()
        elif cost_kind == "mag0":
            magnitude = self.mag_of(a0, line)
            cost = magnitude if magnitude is not None else self.unknown("allocation length is not known", line)
        elif cost_kind == "klogk":
            k = size(receiver)
            cost = mul(k, log_of(k))
        elif cost_kind == "klogk_cb":
            k = size(receiver)
            comparator = self.callback_cost(a0, self.element_of(receiver), line, label) if a0 is not None else Sym.one()
            cost = mul(mul(k, log_of(k)), comparator)
        elif cost_kind == "a0loga0":
            k = size(a0)
            cost = mul(k, log_of(k))
            key = next((n for n in arg_nodes[1:] if False), None)
        elif cost_kind == "logk0":
            cost = log_of(size(a0))
        elif cost_kind == "k+a0":
            cost = add(size(receiver), size(a0))
        elif cost_kind == "pop":
            cost = Sym.one() if not args else size(receiver)
        elif cost_kind == "cb":
            element = self.element_of(receiver)
            cost = mul(size(receiver), add(Sym.one(), self.callback_cost(a0, element, line, label)))
        else:
            cost = self.unknown(f"no cost model for {label}", line)
        if model.get("note"):
            self.assume(model["note"])
        if model.get("case"):
            self.cases.add(model["case"])
        if model.get("space_conditional"):
            self.space_conditional = True
        if receiver is not None and model.get("grows"):
            self.grow(receiver, Sym.one() if model["grows"] == "one" else size(a0), line)
        if model.get("grows0") and a0 is not None:
            self.grow(a0, Sym.one(), line)
        self.record_call(line, label, "RESOLVED_STATIC", "trusted library cost model")
        result = self.model_result(model, receiver, args, line)
        alloc = model.get("alloc")
        if alloc == "k" and receiver is not None:
            self.frame["temps"].append(size(receiver))
        elif alloc == "a0" and a0 is not None:
            self.frame["temps"].append(size(a0))
        elif alloc == "mag0" and result is not None and result.size is not None:
            self.frame["temps"].append(result.size)
        return add(base, cost.with_evidence([identifier])), result

    def model_result(self, model, receiver, args, line):
        kind = model.get("result")
        a0 = args[0] if args else None
        if kind == "int_size":
            target = a0
            val = Val("int", mag=self.size_of(target, line), exact=True,
                      origin=f"size:{_param_name(target)}" if _param_name(target) else None)
            return val
        if kind == "range":
            vals = args
            if not vals:
                return Val("range", size=self.unknown("range without bounds", line))
            bound = self.mag_of(vals[1] if len(vals) > 1 else vals[0], line)
            return Val("range", size=bound if bound is not None else self.unknown("range bound unknown", line),
                       elem=Val("int", mag=bound))
        if kind == "lazy_a0":
            return Val("lazy", elem=a0)
        if kind in ("list_a0", "tuple_a0", "set_a0", "dict_a0", "deque_a0", "array_a0", "jsset_a0", "map_a0"):
            out_kind = kind.split("_")[0]
            if a0 is None:
                return Val(out_kind, size=Sym.one(), local=True)
            source = a0.elem if a0.kind == "lazy" else a0
            return Val(out_kind, size=self.size_of(source, line), local=True,
                       elem=self.element_of(source) if source is not None else None, rel=source.rel if source else None)
        if kind == "array_mag0":
            magnitude = self.mag_of(a0, line)
            return Val("array", size=magnitude, local=True)
        if kind == "dict_empty":
            return Val("dict", size=Sym.one(), local=True)
        if kind == "same_k" and receiver is not None:
            result = Val(receiver.kind, size=self.size_of(receiver, line), local=True, elem=receiver.elem)
            measure = _param_name(receiver)
            # Same recursion measures as a Python slice: a bound of len/2 halves, slice(1) drops one.
            if measure and any(v is not None and v.half_of for v in args):
                result.rel = ("div", 2, measure)
            elif measure and len(args) == 1 and args[0] is not None and args[0].const == 1:
                result.rel = ("dec", 1, measure)
            return result
        if kind == "set_k" and receiver is not None:
            return Val("set", size=self.size_of(receiver, line), local=True)
        if kind in ("elem", "scalar_elem"):
            return self.element_of(receiver if receiver is not None else a0)
        if kind == "scalar_elem0":
            return self.element_of(a0)
        if kind == "value" and receiver is not None:
            return self.value_of(receiver)
        if kind in ("view_keys", "view_values", "view_items") and receiver is not None:
            return Val("view", elem=receiver, const=kind.split("_")[1])
        if kind == "self":
            return receiver
        if kind == "scalar_arg" and a0 is not None:
            return replace(a0, kind="int", const=None, origin=a0.origin) if a0.kind in ("int", "unknown") else Val("int")
        if kind == "str":
            return Val("str")
        return Val("scalar")

    # ------------------------------------------------------------ recursion
    def recurrence(self, function, frame, local_time):
        line = function.get("line", 0)
        params = frame["params"]
        sites = frame["rec_calls"]
        relations = []
        for site in sites:
            found = None
            for index, val in enumerate(site["args"]):
                if val is None or val.rel is None or index >= len(params):
                    continue
                kind, factor, measure = val.rel
                if measure == params[index] or (measure in params and params.index(measure) == index):
                    found = (kind, factor, measure)
                    break
            if found is None:
                interval = self.interval_call(site, params)
                if interval is not None:
                    found = interval
            if found is None:
                return self.unknown("a recursive call does not provably shrink any parameter", site["line"]), Sym.unk("recursion")
            relations.append(found)
        measures = {r[2] for r in relations}
        kinds = {r[0] for r in relations}
        if len(measures) != 1 or len(kinds) != 1:
            return self.unknown("recursive calls shrink different measures; no recurrence is derived", line), Sym.unk("recursion")
        measure, kind = measures.pop(), kinds.pop()
        if not self.has_base_case(function.get("body") or [], measure, relations):
            return self.unknown(f"no base case guards '{measure}' before the recursive calls; termination is not proven", line), Sym.unk("recursion")
        memo = self.memoized(function, measure)
        calls_per_path = self.max_calls(function.get("body") or [], {id(s["node"]) for s in sites})
        if calls_per_path is None:
            return self.unknown("recursive call inside a loop; the number of calls per invocation is not bounded", line), Sym.unk("recursion")
        if local_time.is_unknown:
            # Solving T(n) = a·T(n/b) + f(n) with an unbounded f(n) would silently treat it as O(1).
            return self.unknown("the work done per call is not bounded, so no recurrence is solved", line), Sym.unk("recursion")
        measure_val = frame["env"].get(measure) if measure in frame["env"] else None
        if isinstance(measure, tuple):
            lo, hi = measure
            inputs = frame["initial_inputs"]
            if _is_const(inputs[lo], 0):
                magnitude = self.mag_of(inputs[hi], line)
            else:
                magnitude = self.dim(f"interval:{lo}:{hi}", f"initial interval width between '{lo}' and '{hi}'",
                                     "derived", f"{lo},{hi}")
            self.assume("The endpoints are integers and midpoint arithmetic does not overflow the runtime representation.")
        elif measure_val is not None and (measure_val.kind in COLLECTIONS or self.measured_by_size(function, measure)):
            # An untyped parameter the function measures with len()/.length recurses on its size, not its value.
            magnitude = self.size_of(measure_val, line)
        else:
            magnitude = self.mag_of(measure_val, line) if measure_val is not None else None
        if magnitude is None or magnitude.is_unknown or len(magnitude.dimensions()) != 1:
            return self.unknown("the recursion measure is not a single input dimension", line), Sym.unk("recursion")
        d = next(iter(magnitude.dimensions()))
        identifier = self.ev("recursion", line, f"recurrence on {d}")
        local_space = self.space(frame)[0]
        if memo:
            states = magnitude
            self.cases.add("expected")
            self.assume(library.HASH)
            self.assume("Memoised results are stored before return and reused for every repeated argument, so each distinct state is expanded once.")
            self.note(f"Line {line}: results are cached by '{measure}' in persistent '{memo}', so at most |{measure}| + 1 states are expanded.")
            time = mul(states, add(Sym.one(), local_time)).with_evidence([identifier])
            space = add(states, mul(states, local_space))
            return time.loose(), space
        if kind == "dec":
            decrements = [r[1] for r in relations]
            if calls_per_path == 1:
                self.note(f"Line {line}: T({d}) = T({d}-{decrements[0]}) + f({d}), so the work sums over {d} levels.")
                time = mul(magnitude, add(Sym.one(), local_time)).with_evidence([identifier])
                space = mul(magnitude, add(Sym.one(), local_space))
                return time, space
            root = _characteristic_root(decrements)
            self.note(f"Line {line}: T({d}) = " + " + ".join(f"T({d}-{c})" for c in decrements)
                      + f" + f({d}); the characteristic root is {root:.4f}, giving exponential growth.")
            self.assume("Unit-cost model: each call does constant work apart from its recursive calls.")
            others = Sym({tuple(e for e in m if e[0] != d): ev for m, ev in local_time.monos.items()})
            time = mul(Sym.dim(d, [identifier], poly=0, base=round(root, 6)), others if others.monos else Sym.one())
            space = mul(magnitude, add(Sym.one(), local_space))
            time.tight = calls_per_path == len(decrements) and local_time.is_constant()
            return time, space
        factors = {r[1] for r in relations}
        if len(factors) != 1:
            return self.unknown("recursive calls divide the measure by different factors", line), Sym.unk("recursion")
        b = float(factors.pop())
        a = calls_per_path
        k_exp, j_exp = 0, 0
        for mono in local_time.monos:
            for dim_id, base_, poly, lg in mono:
                if dim_id == d:
                    if base_ > 1.0:
                        return self.unknown("non-polynomial work per call", line), Sym.unk("recursion")
                    k_exp, j_exp = max((k_exp, j_exp), (poly, lg))
        critical = math.log(a, b) if a > 0 else 0.0
        self.note(f"Line {line}: T({d}) = {a}·T({d}/{b:g}) + O({d}^{k_exp}{' log' if j_exp else ''}); "
                  f"log_{b:g} {a} = {critical:.3f} (master theorem).")
        depth = log_of(magnitude, [identifier])
        if abs(critical - k_exp) < 1e-9:
            time = mul(local_time if not local_time.is_constant() else Sym.one(), depth)
        elif critical < k_exp:
            time = local_time
        else:
            exponent = round(critical, 3)
            time = Sym({((d, 1.0, int(exponent) if float(exponent).is_integer() else exponent, 0),): frozenset([identifier])})
        time = time.with_evidence([identifier])
        frame_space = local_space
        if any(m for m in frame_space.monos if m):
            space = add(frame_space, depth)
        else:
            space = depth
        return time, space

    def interval_call(self, site, params):
        args = site["args"]
        inputs = self.frame["initial_inputs"]
        for lo_index, hi_index in ((i, j) for i in range(len(params)) for j in range(len(params)) if i < j):
            if hi_index >= len(args) or lo_index >= len(args):
                continue
            lo_val, hi_val = args[lo_index], args[hi_index]
            pair = (params[lo_index], params[hi_index])
            target = set(pair)
            def inward_midpoint(val, direction):
                return val is not None and val.midpoint_of_inputs and (set(val.mid_of or ()) == target
                    or set(val.adj_of or ()) == target and val.midpoint_offset == direction)

            if ((lo_val is inputs[pair[0]] and inward_midpoint(hi_val, -1))
                    or (hi_val is inputs[pair[1]] and inward_midpoint(lo_val, 1))):
                return ("div", 2, pair)
        return None

    def measured_by_size(self, function, measure):
        from .ir import walk
        found = []
        walk(function.get("body") or [], lambda node: found.append(node) if _measures_size(node, measure) else None)
        return bool(found)

    def has_base_case(self, body, measure, relations):
        # Only a dominating lower threshold stops descent. A test that mentions
        # the parameter, returns beyond an upper threshold, or merely hits a
        # cache can leave a descending recursive path unbounded.
        recursive = self.stack[-1].split(".")[-1]
        for stmt in body:
            test = stmt.get("test") or {}
            then = stmt.get("then") or []
            if stmt.get("s") != "if" or not then or len(then) != 1 or then[0].get("s") not in ("return", "raise"):
                # A statement that neither recurses nor reassigns the measure cannot let a
                # descending path skip a later guard (e.g. `if memo is None: memo = {}`).
                if recursive in _names(stmt) or (not isinstance(measure, tuple) and self.writes_name([stmt], {measure})):
                    return False
                continue
            if _names(then[0].get("value")) & {self.stack[-1].split(".")[-1]}:
                return False
            if test.get("k") != "compare":
                continue
            left, right, op = test.get("left") or {}, test.get("right") or {}, test.get("op")
            if _const_value(left) is not None:
                left, right, op = right, left, _flip(op)
            limit = _const_value(right)
            if limit is None or op not in ("<", "<="):
                continue
            if isinstance(measure, tuple):
                lo, hi = measure
                matches = (left.get("op") == "-" and (left.get("left") or {}).get("name") == hi
                           and (left.get("right") or {}).get("name") == lo)
            else:
                matches = (left.get("k") == "name" and left.get("name") == measure) or _measures_size(left, measure)
            if matches and (all(r[0] == "dec" for r in relations) or
                            limit >= (1 if op == "<=" else 2)):
                return True
        return False

    def memoized(self, function, measure):
        if isinstance(measure, tuple):
            return None
        body = function.get("body") or []
        locals_ = set(function.get("locals") or [])
        params = [p["name"] for p in function.get("params") or []]
        for stmt in body[:3]:
            if stmt.get("s") != "if":
                continue
            test = stmt.get("test") or {}
            store = None
            if test.get("k") == "compare" and test.get("op") == "in" and (test.get("left") or {}).get("name") == measure:
                store = (test.get("right") or {}).get("name")
            if test.get("k") == "call" and (test.get("callee") or {}).get("attr") == "has" \
                    and ((test.get("args") or [{}])[0]).get("name") == measure:
                store = ((test.get("callee") or {}).get("object") or {}).get("name")
            then = stmt.get("then") or []
            if not store or not then or then[-1].get("s") != "return":
                continue
            persistent = store not in locals_ or store in params
            if not persistent:
                continue
            if store in params:
                index = params.index(store)
                default = (function.get("params") or [])[index].get("default")
                if default is None and not self.passes_through(function, store, index):
                    continue
            if self.inserts_into(body, store, measure) or self.stores_key(body, store, measure):
                return store
        return None

    def passes_through(self, function, name, index):
        frame = self.frame
        for site in frame["rec_calls"]:
            nodes = site["node"].get("args") or []
            if index >= len(nodes) or (nodes[index] or {}).get("name") != name:
                return False
        return True

    def stores_key(self, statements, store, key):
        found = []

        def visit(node):
            if node.get("k") == "call":
                callee = node.get("callee") or {}
                args = node.get("args") or []
                if callee.get("k") == "attr" and callee.get("attr") in ("set",) and \
                        (callee.get("object") or {}).get("name") == store and args and args[0].get("name") == key:
                    found.append(node)
            if node.get("s") == "assign":
                for target in node.get("targets") or []:
                    if target.get("k") == "index" and (target.get("object") or {}).get("name") == store \
                            and (target.get("index") or {}).get("name") == key:
                        found.append(node)
        from .ir import walk
        walk(statements, visit)
        return bool(found)

    def max_calls(self, statements, call_ids):
        def count_expr(node):
            if not isinstance(node, dict):
                return 0
            total = 1 if id(node) in call_ids else 0
            for key, value in node.items():
                if isinstance(value, dict) and "k" in value:
                    total += count_expr(value)
                elif isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict) and "k" in item:
                            total += count_expr(item)
                        elif isinstance(item, dict) and "value" in item and isinstance(item["value"], dict):
                            total += count_expr(item["value"])
            return total

        def count_block(stmts):
            fallthrough, exited = 0, None
            for stmt in stmts or []:
                if fallthrough is None:
                    break
                s = stmt.get("s")
                if s == "if":
                    test = count_expr(stmt.get("test"))
                    then, other = count_block(stmt.get("then")), count_block(stmt.get("else"))
                    if then is None or other is None:
                        return None
                    branch_fall, branch_exit = (
                        [count for count in choices if count is not None] for choices in zip(then, other)
                    )
                    if branch_exit:
                        exited = max(exited or 0, fallthrough + test + max(branch_exit))
                    fallthrough = fallthrough + test + max(branch_fall) if branch_fall else None
                elif s in ("for_each", "while"):
                    inner = count_block(stmt.get("body"))
                    if inner is None or any(inner) or count_expr(stmt.get("iter") or stmt.get("test")):
                        return None
                elif s == "try":
                    blocks = [stmt.get("body"), stmt.get("else"), stmt.get("finally"), *(stmt.get("handlers") or [])]
                    if any(counts is None or any(counts) for counts in map(count_block, blocks)):
                        return None
                else:
                    for key in ("value", "test"):
                        fallthrough += count_expr(stmt.get(key))
                    for target in stmt.get("targets") or []:
                        fallthrough += count_expr(target)
                if s in ("return", "raise"):
                    exited = max(exited or 0, fallthrough)
                    fallthrough = None
            return fallthrough, exited

        bounds = count_block(statements)
        return max(count for count in bounds if count is not None) if bounds is not None else None

    # ------------------------------------------------------------ space
    def retained(self, val, depth=0):
        """Elements a local collection retains, including those of nested local collections (a table of rows)."""
        size = val.size or Sym.one()
        inner = val.elem
        if depth < 4 and inner is not None and inner.local and inner.kind in COLLECTIONS and inner is not val:
            return mul(size, add(Sym.one(), self.retained(inner, depth + 1)))
        return size

    def space(self, frame):
        returned_ids = set()
        output = Sym.zero()
        def held(val):
            """Local collections a value owns: itself, or the collection fields of a local instance."""
            if val is None or not val.local:
                return []
            if val.kind in COLLECTIONS:
                return [val]
            if val.kind == "instance" and isinstance(val.const, dict):
                return [f for f in val.const.values() if f is not None and f.local and f.kind in COLLECTIONS]
            return []

        for expr, val in frame["returns"]:
            for owned in held(val):
                if id(owned) not in returned_ids:
                    returned_ids.add(id(owned))
                    output = add(output, self.retained(owned))
        aux = Sym.one()
        seen = set()
        for val in frame["env"].values():
            for owned in held(val):
                if id(owned) in seen or id(owned) in returned_ids:
                    continue
                seen.add(id(owned))
                aux = add(aux, self.retained(owned))
        temps = [t for t in frame["temps"] if t is not None]
        output_dims = output.dimensions() if not output.is_zero else set()
        for temp in temps:
            if not temp.is_unknown and output_dims and temp.dimensions() <= output_dims and frozenset(temp.monos) <= frozenset(output.monos):
                continue
            aux = add(aux, temp)
        return aux, output if not output.is_zero else Sym.one()


# ---------------------------------------------------------------- helpers
def _reversed_arg(node, analyzer):
    """The operand of Python's builtin ``reversed(x)``, else None."""
    callee = (node or {}).get("callee") or {}
    args = (node or {}).get("args") or []
    if (node or {}).get("k") == "call" and callee.get("k") == "name" and callee.get("name") == "reversed"             and analyzer.language == "python" and analyzer.builtin_visible("reversed") and len(args) == 1:
        return args[0]
    return None


def _path(node):
    """``a`` / ``a.b.c`` for a name or attribute chain; None for anything else."""
    if not isinstance(node, dict):
        return None
    if node.get("k") == "name":
        return node["name"]
    if node.get("k") == "attr":
        owner = _path(node.get("object"))
        return f"{owner}.{node.get('attr')}" if owner else None
    if node.get("k") == "this":
        return "this"
    return None


def _flip(op):
    return {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "!=": "!="}.get(op, op)


def _const_value(node):
    if isinstance(node, dict) and node.get("k") == "const" and isinstance(node.get("value"), (int, float)) \
            and not isinstance(node.get("value"), bool):
        return node["value"]
    if isinstance(node, dict) and node.get("k") == "unop" and node.get("op") == "-":
        inner = _const_value(node.get("operand"))
        return -inner if inner is not None else None
    return None


def _is_const(val, value):
    return val is not None and val.const == value


def _measures_size(node, name):
    """len(name) in Python or name.length in JavaScript/TypeScript."""
    if node.get("k") == "call" and (node.get("callee") or {}).get("name") == "len":
        args = node.get("args") or []
        return len(args) == 1 and args[0].get("k") == "name" and args[0].get("name") == name
    return (node.get("k") == "attr" and node.get("attr") == "length"
            and (node.get("object") or {}).get("k") == "name" and node["object"].get("name") == name)


def _names(node):
    out = set()
    if not isinstance(node, dict):
        return out
    if node.get("k") == "name":
        out.add(node["name"])
    for key, value in node.items():
        if isinstance(value, dict):
            out |= _names(value)
        elif isinstance(value, list):
            for item in value:
                out |= _names(item)
    return out


def _is_midpoint(value, lo, hi):
    """(lo+hi)//2, lo+(hi-lo)//2, (lo+hi)>>1, Math.floor((lo+hi)/2)."""
    if not isinstance(value, dict):
        return False
    if value.get("k") == "call":
        callee = value.get("callee") or {}
        args = value.get("args") or []
        if callee.get("k") == "attr" and (callee.get("object") or {}).get("name") == "Math" \
                and callee.get("attr") in ("floor", "trunc") and args:
            inner = args[0]
            if inner.get("k") == "binop" and inner.get("op") == "/" and _const_value(inner.get("right")) == 2:
                return _is_sum(inner.get("left"), lo, hi) or _is_offset(inner, lo, hi)
            return _is_offset_expr(inner, lo, hi)
    if value.get("k") == "binop":
        if value.get("op") in ("//", ">>") and _const_value(value.get("right")) in (2, 1) \
                and (value.get("op") == "//") == (_const_value(value.get("right")) == 2):
            return _is_sum(value.get("left"), lo, hi)
        return _is_offset_expr(value, lo, hi)
    return False


def _midpoint_pair(value):
    """(lo, hi) when ``value`` computes the midpoint of two names."""
    names = sorted(n for n in _names(value) if n != "Math")
    if len(names) != 2:
        return None
    for lo, hi in ((names[0], names[1]), (names[1], names[0])):
        if _is_midpoint(value, lo, hi):
            return (lo, hi) if not _is_offset_expr(value, hi, lo) else (lo, hi)
    return None


def _is_sum(node, lo, hi):
    return isinstance(node, dict) and node.get("k") == "binop" and node.get("op") == "+" and \
        {(node.get("left") or {}).get("name"), (node.get("right") or {}).get("name")} == {lo, hi}


def _is_offset(node, lo, hi):
    return False


def _is_offset_expr(node, lo, hi):
    """lo + (hi - lo) // 2 or lo + Math.floor((hi - lo) / 2)."""
    if not isinstance(node, dict) or node.get("k") != "binop" or node.get("op") != "+":
        return False
    if (node.get("left") or {}).get("name") != lo:
        return False
    right = node.get("right") or {}
    inner = None
    if right.get("k") == "binop" and right.get("op") == "//" and _const_value(right.get("right")) == 2:
        inner = right.get("left")
    if right.get("k") == "call" and ((right.get("callee") or {}).get("attr") in ("floor", "trunc")):
        arg = (right.get("args") or [{}])[0]
        if arg.get("k") == "binop" and arg.get("op") == "/" and _const_value(arg.get("right")) == 2:
            inner = arg.get("left")
    return isinstance(inner, dict) and inner.get("k") == "binop" and inner.get("op") == "-" and \
        (inner.get("left") or {}).get("name") == hi and (inner.get("right") or {}).get("name") == lo


def _param_name(val):
    if val is None:
        return None
    origin = val.origin or ""
    if origin.startswith("param:"):
        return origin[6:]
    if val.rel:
        return None
    return None


def _simple_name(val):
    if val is None:
        return None
    origin = val.origin or ""
    for prefix in ("param:", "local:"):
        if origin.startswith(prefix):
            return origin[len(prefix):]
    return getattr(val, "_name", None)


def _label(node):
    if not isinstance(node, dict):
        return "?"
    if node.get("k") == "name":
        return node["name"]
    if node.get("k") == "attr":
        return f"{_label(node.get('object'))}.{node.get('attr')}"
    return "<expr>"


def _characteristic_root(decrements):
    top = max(decrements)

    def f(x):
        return x ** top - sum(x ** (top - c) for c in decrements)

    lo, hi = 1.0, float(len(decrements)) + 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if f(mid) > 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2
