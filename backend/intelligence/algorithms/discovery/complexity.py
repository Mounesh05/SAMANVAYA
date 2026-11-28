"""Static, evidence-referenced time and auxiliary-space complexity estimation.

Syntax only: submitted source is never executed, no measurement is inferred and
any bound that cannot be established is reported as unknown together with the
reason. Every estimate carries its dimensions, derivation and assumptions so a
reviewer can audit it without trusting a number.
"""

from __future__ import annotations

import ast
import copy
import builtins
import math
from dataclasses import dataclass, field

METHOD = "static-ast-complexity-v1"
LETTERS = ("n", "m", "p", "q", "r", "s", "t", "u", "w", "x", "y", "z")

_LIMITATIONS = (
    "Static syntax-derived bound: it is not a measurement and does not prove a runtime Big-O class.",
    "Dimensions denote the size of the referenced input or intermediate collection; the binding for each symbol is listed separately.",
    "Library costs use documented bounds (sorting, heap, hashing); unresolved call targets make the bound unknown.",
    "The worst case is reported, with one stated exception: operations on a value established as a set or dict "
    "(membership, get, setdefault, keyed access, add, discard, remove, keyed pop) use the expected constant cost of "
    "hashing, and every bound that relies on it lists that assumption. Membership on a sequence or a value of "
    "unestablished type is a scan bounded by its size. List appends are amortized constant time, also stated "
    "on the bound; repeated string concatenation has no claimed bound. Other amortized cases are not inferred.",
    "A bound derived from structural guards assumes the observed guard holds on every inspected path.",
)

_REMOVING_METHODS = frozenset({"pop", "popleft", "remove", "popitem"})
CONFIDENCE_LEVELS = ("high", "medium", "low", "none")


def canonical_confidence(record, legacy_default=None):
    """The one confidence contract for a complexity record (SEM-09, D-W1-11).

    Confidence is always present and one of high/medium/low/none. A record with no
    bound (status 'unknown', or no status) is 'none'. A missing, null or
    unrecognised value is 'none', except that a historical record may pass the
    default its own estimator documented (the legacy JS estimator used 'medium'
    for an estimated bound).
    """
    record = record or {}
    status = record.get("status")
    if status not in ("estimated", "partial"):
        return "none"
    value = record.get("confidence")
    if value in CONFIDENCE_LEVELS:
        return value
    return legacy_default if legacy_default in CONFIDENCE_LEVELS else "none"
_HASHED_KINDS = frozenset({"set", "mapping"})
HASHING_ASSUMPTION = ("Hashing model: set and dict membership and keyed operations take expected constant time (uniform hashing of "
                      "constant-size keys; inserts are amortized over table resizes); their worst case is linear in the "
                      "container size.")
APPEND_ASSUMPTION = ("Growth model: appending to a list takes amortized constant time per element; a single append "
                     "that resizes the array copies the current contents.")
STRING_CONCATENATION = ("Repeated string concatenation copies the accumulated string; its cost depends on the element "
                        "lengths and on interpreter-specific in-place reuse, so no bound is claimed.")


def _concatenation_target(statement):
    """The name extended by ``s += x`` or ``s = s + x``, else None."""
    if isinstance(statement, ast.AugAssign) and isinstance(statement.op, ast.Add) and isinstance(statement.target, ast.Name):
        return statement.target.id
    if (isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name)
            and isinstance(statement.value, ast.BinOp) and isinstance(statement.value.op, ast.Add)
            and isinstance(statement.value.left, ast.Name) and statement.value.left.id == statement.targets[0].id):
        return statement.targets[0].id
    return None


def _string_accumulators(node):
    """Locals initialised only from strings and extended by concatenation inside a loop."""
    strings, other, grown = set(), set(), set()
    for item in ast.walk(node):
        if isinstance(item, ast.Assign) and _concatenation_target(item) is None:
            for target in item.targets:
                if isinstance(target, ast.Name):
                    is_string = (isinstance(item.value, ast.Constant) and isinstance(item.value.value, str)
                                 or isinstance(item.value, ast.JoinedStr))
                    (strings if is_string else other).add(target.id)
        if isinstance(item, (ast.For, ast.AsyncFor, ast.While)):
            for inner in ast.walk(item):
                name = _concatenation_target(inner)
                if name:
                    grown.add(name)
    return (strings - other) & grown


def _hashed(expr, ctx):
    """True when expr is established as a set or dict, so the hashing model applies."""
    if isinstance(expr, (ast.Set, ast.SetComp, ast.Dict, ast.DictComp)):
        return True
    if isinstance(expr, ast.Name):
        return ctx.kinds.get(expr.id) in _HASHED_KINDS
    if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "keys"
            and not expr.args and isinstance(expr.func.value, ast.Name)):
        return ctx.kinds.get(expr.func.value.id) == "mapping"
    return False
_GROWING_METHODS = frozenset({"append", "add", "extend", "insert", "update", "appendleft"})


# --------------------------------------------------------------------------- #
# Symbolic algebra
# --------------------------------------------------------------------------- #

def C(value):
    return ("const", int(value))


def UNK(reason):
    return ("unknown", str(reason)[:240])


def D(name):
    return ("dim", str(name))


def LOG(term):
    return ("log", term)


def _dims(term):
    if term[0] == "dim":
        return {term[1]: 1}
    if term[0] == "pow":
        return {term[1][1]: term[2]} if term[1][0] == "dim" else {}
    if term[0] in ("mul", "log"):
        out = {}
        for child in term[1:]:
            for name, exp in _dims(child).items():
                out[name] = out.get(name, 0) + exp
        return out
    if term[0] == "add":
        out = {}
        for child in term[1]:
            for name, exp in _dims(child).items():
                out[name] = max(out.get(name, 0), exp)
        return out
    return {}


def _logs(term):
    if term[0] == "log":
        return 1 + _logs(term[1])
    if term[0] == "pow":
        return _logs(term[1]) * term[2]
    if term[0] in ("mul", "add"):
        children = term[1] if term[0] == "add" else term[1:]
        return max((_logs(c) for c in children), default=0)
    return 0


def _key(term):
    dims = _dims(term)
    return (sum(dims.values()), len(dims), _logs(term))


def MUL(left, right):
    for term in (left, right):
        if term[0] == "unknown":
            return term
    if left[0] == "const" and left[1] == 1:
        return right
    if right[0] == "const" and right[1] == 1:
        return left
    if left[0] == "const" and right[0] == "const":
        return C(left[1] * right[1])
    return _normalized_product(left, right)


def _product_factors(term, out):
    """Flatten a product into ordered (base, exponent) factors.

    Only dimensions and logarithms are merged; any other factor (a sum, an
    exponential, a constant) stays opaque so no identity is assumed for it.
    """
    if term[0] == "mul":
        _product_factors(term[1], out)
        _product_factors(term[2], out)
    elif term[0] == "pow" and term[1][0] in ("dim", "log"):
        out.append((term[1], term[2]))
    else:
        out.append((term, 1))


def _normalized_product(left, right):
    """n · (n log n) is n² log n: exponents of an identical base add.

    Dimensions keep their first-appearance order and stay independent; only an
    identical base is combined, so n and m are never merged.
    """
    factors = []
    _product_factors(left, factors)
    _product_factors(right, factors)
    merged, order = {}, []
    for index, (base, exponent) in enumerate(factors):
        key = base if base[0] in ("dim", "log") else ("opaque", index)
        if key not in merged:
            order.append(key)
            merged[key] = [base, 0]
        merged[key][1] += exponent
    ordered = [k for k in order if k[0] == "dim"] + [k for k in order if k[0] != "dim"]
    built = []
    for key in ordered:
        base, exponent = merged[key]
        built.append(base if exponent == 1 else ("pow", base, exponent))
    product = built[-1]
    for term in reversed(built[:-1]):
        product = ("mul", term, product)
    return product


def ADD(*terms):
    flat = []
    for term in terms:
        if term[0] == "unknown":
            return term
        if term[0] == "add":
            flat.extend(term[1])
        elif term[0] == "const" and term[1] <= 1:
            continue
        else:
            flat.append(term)
    unique = []
    for term in flat:
        if term not in unique:
            unique.append(term)
    if not unique:
        return C(1)
    if len(unique) == 1:
        return unique[0]
    # Degree alone cannot compare independent dimensions (n² and m).
    # Drop a term only when the same monomial factors are dominated.
    def factors(term):
        kind = term[0]
        if kind == "const":
            return {}
        if kind in ("dim", "log"):
            return {render(term): 1}
        if kind == "pow":
            base = factors(term[1])
            return None if base is None else {k: v * term[2] for k, v in base.items()}
        if kind == "mul":
            left, right = factors(term[1]), factors(term[2])
            if left is None or right is None:
                return None
            return {k: left.get(k, 0) + right.get(k, 0) for k in left.keys() | right.keys()}
        return None

    forms = [factors(term) for term in unique]

    def covers(other, form):
        # other >= form factor by factor; a missing log X may be paid by one
        # surplus unit of the same X (log X <= X), never by a different dimension.
        surplus = {k: other.get(k, 0) - v for k, v in form.items() if not k.startswith("log ")}
        surplus.update({k: v for k, v in other.items() if k not in form and not k.startswith("log ")})
        for k, v in form.items():
            if k.startswith("log "):
                short = v - other.get(k, 0)
                base = k[4:]
                if short > 0:
                    if surplus.get(base, 0) < short:
                        return False
                    surplus[base] -= short
            elif other.get(k, 0) < v:
                return False
        return True

    kept = []
    for index, term in enumerate(unique):
        form = forms[index]
        dominated = form is not None and any(
            other is not None and covers(other, form)
            and (other != form or other_index < index)
            for other_index, other in enumerate(forms) if other_index != index)
        if not dominated:
            kept.append(term)
    return kept[0] if len(kept) == 1 else ("add", kept)


_SUPERS = {2: "²", 3: "³", 4: "⁴", 5: "⁵", 6: "⁶", 7: "⁷", 8: "⁸", 9: "⁹"}


def render(term, precedence=0):
    kind = term[0]
    if kind == "unknown":
        return "unknown"
    if kind == "exponential":
        return f"{term[1]}^{render(term[2])}"
    if kind == "const":
        return str(term[1])
    if kind == "dim":
        return str(term[1])
    if kind == "log":
        return "log " + render(term[1], 3)
    if kind == "pow":
        base = render(term[1], 3)
        exponent = term[2]
        return base + (_SUPERS.get(exponent, f"^{exponent}") if term[1][0] == "dim" else f"^{exponent}")
    if kind == "mul":
        factors = []
        pending = [term]
        while pending:
            current = pending.pop(0)
            if current[0] == "mul":
                pending[:0] = [current[1], current[2]]
            else:
                factors.append(current)
        polynomial = [f for f in factors if f[0] == "dim" or f[0] == "pow" and f[1][0] == "dim"]
        others = [f for f in factors if f not in polynomial]
        # Dimensions and parenthesised sums join with "·"; logarithms follow after a space.
        multiplied = [render(f, 3) for f in polynomial] + [render(f, 2) for f in others if f[0] != "log"]
        logs = [render(f, 2) for f in others if f[0] == "log"]
        body = " ".join((["·".join(multiplied)] if multiplied else []) + logs)
        return f"({body})" if precedence > 2 else body
    body = " + ".join(render(child, 1) for child in term[1])
    return f"({body})" if precedence > 1 else body


def big_o(term):
    if term[0] == "unknown":
        return None
    return "O(" + render(term) + ")" if term[0] != "const" or term[1] > 1 else "O(1)"


# --------------------------------------------------------------------------- #
# Analysis context
# --------------------------------------------------------------------------- #

@dataclass
class Context:
    parameters: dict = field(default_factory=dict)      # name -> annotation text
    shadowed: set = field(default_factory=set)
    functions: dict = field(default_factory=dict)
    active_calls: tuple = ()
    heap_module: bool = True
    kinds: dict = field(default_factory=dict)           # name -> collection kind
    string_accumulators: set = field(default_factory=set)
    dims: dict = field(default_factory=dict)            # name -> canonical dimension term
    elements: dict = field(default_factory=dict)        # loop scalars -> source collections
    bindings: dict = field(default_factory=dict)        # canonical letter -> source label
    derivation: list = field(default_factory=list)
    assumptions: list = field(default_factory=list)
    unknown_reasons: list = field(default_factory=list)
    evidence_lines: list = field(default_factory=list)  # (line, kind) hints for evidence refs
    refinements: list = field(default_factory=list)
    self_name: str = ""                                 # the function being costed
    node: object = None                                 # its definition, for local size derivation
    deriving: set = field(default_factory=set)          # locals whose size is being derived
    summaries: dict = field(default_factory=dict)       # id(call) -> (time, space) of a resolved callee

    def note(self, text):
        if text not in self.derivation:
            self.derivation.append(text)

    def assume(self, text):
        if text not in self.assumptions:
            self.assumptions.append(text)

    def unknown(self, reason):
        if reason not in self.unknown_reasons:
            self.unknown_reasons.append(reason)

    def size(self, name, label=None, measure="length"):
        """Dimension of ``name``. For a loop element, ``measure`` says which quantity
        bounds the use: its numeric magnitude (``range(x)``, counter arithmetic) or
        its length (iterating or measuring it). They are independent dimensions."""
        if not isinstance(name, str) or not name:
            return UNK("collection size is not statically known")
        if name in self.elements:
            owner = self.elements[name]
            if measure == "magnitude":
                return self.size(owner + ":element", owner + ":maximum element magnitude")
            return self.size(owner + ":element length", owner + ":maximum element length")
        if name in self.dims:
            return self.dims[name]
        root = name.partition(":")[0]
        if root in self.shadowed and root not in self.parameters:
            # A local is never an input dimension: derive its size or abstain.
            if name != root:
                return UNK(f"elements of local '{root}' have no derived size")
            if root in self.deriving:
                return UNK(f"the size of local '{root}' depends on itself")
            self.deriving.add(root)
            try:
                term = _derive_local_size(root, self)
            finally:
                self.deriving.discard(root)
            if term[0] != "unknown":
                self.dims[root] = term
            return term
        if len(self.bindings) >= len(LETTERS):
            return UNK("input dimension limit reached")
        letter = LETTERS[len(self.bindings)]
        term = D(letter)
        self.dims[name] = term
        self.bindings[letter] = label or name
        return term


@dataclass
class _CallContext(Context):
    """Context for a resolved callee: each formal parameter's size is the size of
    the caller's argument, resolved lazily in the caller's context, so a summary
    introduces no dimension of its own."""
    caller: object = None
    actuals: dict = field(default_factory=dict)          # formal -> argument expression

    def size(self, name, label=None, measure="length"):
        if isinstance(name, str) and name not in self.elements:
            root, sep, rest = name.partition(":")
            if root in self.actuals:
                actual = self.actuals[root]
                if not sep:
                    if isinstance(actual, ast.Name):
                        return self.caller.size(actual.id, measure=measure)
                    if measure == "magnitude":
                        return _magnitude(actual, self.caller)
                    return collection_size(actual, self.caller)
                if isinstance(actual, ast.Name) and actual.id not in self.caller.elements:
                    return self.caller.size(actual.id + sep + rest, (label or name).replace(root, actual.id, 1))
                return UNK(f"an element of argument '{root}' has no input-level size")
        return super().size(name, label, measure)


_ANNOTATION_KINDS = (
    (("dict", "Mapping", "Dict", "DefaultDict", "TypedDict"), "mapping"),
    (("set", "Set", "frozenset", "FrozenSet"), "set"),
    (("list", "List", "Sequence", "tuple", "Tuple", "deque", "Deque", "Iterable"), "sequence"),
)


_LITERAL_KINDS = ((ast.List, ast.ListComp, "list", "sequence"), (ast.Set, ast.SetComp, "set", "set"),
                  (ast.Dict, ast.DictComp, "dict", "mapping"))


def _bind_local_kinds(node, ctx):
    """Give a local the built-in kind it is created with, when that cannot change.

    Only a single top-level assignment from a list/set/dict literal, comprehension or
    unshadowed constructor qualifies; any other store (augmented, loop, nested or
    tuple target) leaves the local untyped, so its methods keep an unknown cost.
    """
    stores = {}
    for item in ast.walk(node):
        if isinstance(item, ast.Name) and isinstance(item.ctx, (ast.Store, ast.Del)):
            stores[item.id] = stores.get(item.id, 0) + 1
    for stmt in node.body:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            continue
        name, value = stmt.targets[0].id, stmt.value
        if stores.get(name) != 1 or name in ctx.parameters or name in ctx.kinds:
            continue
        for literal, comprehension, constructor, kind in _LITERAL_KINDS:
            if (isinstance(value, (literal, comprehension))
                    or isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                    and value.func.id == constructor and constructor not in ctx.shadowed
                    and constructor not in ctx.parameters
                    and stores.get(constructor) is None):
                ctx.kinds[name] = kind
                break


def annotation_kind(annotation):
    if not isinstance(annotation, str):
        return None
    text = annotation.replace(" ", "")
    for needles, kind in _ANNOTATION_KINDS:
        if any(needle in text for needle in needles):
            return kind
    return None


# --------------------------------------------------------------------------- #
# Expression analysis
# --------------------------------------------------------------------------- #

def _call_label(node):
    parts = []
    value = node.func if isinstance(node, ast.Call) else node
    while isinstance(value, ast.Attribute):
        parts.append(value.attr)
        value = value.value
    if not isinstance(value, ast.Name):
        return None
    parts.append(value.id)
    return ".".join(reversed(parts))


def _literal_size(node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return C(max(1, abs(node.value)))
    if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        return C(len(node.elts if not isinstance(node, ast.Dict) else node.keys))
    return None


def collection_size(expr, ctx, *, allow_unknown=True):
    """Symbolic size of an expression, or an explicit unknown."""
    if expr is None:
        return UNK("expression is absent")
    literal = _literal_size(expr)
    if literal is not None:
        return literal
    if isinstance(expr, ast.Name):
        return ctx.size(expr.id)
    if isinstance(expr, ast.Call):
        label = _call_label(expr) or ""
        tail = label.rsplit(".", 1)[-1]
        if tail == "len" and expr.args:
            return collection_size(expr.args[0], ctx, allow_unknown=allow_unknown)
        if tail in ("list", "set", "tuple", "deque", "frozenset", "enumerate", "reversed", "sorted", "copy") and expr.args:
            return collection_size(expr.args[0], ctx, allow_unknown=allow_unknown)
        if tail in ("keys", "values", "items") and isinstance(expr.func, ast.Attribute):
            return collection_size(expr.func.value, ctx, allow_unknown=allow_unknown)
        if tail == "update" and expr.args:
            return collection_size(expr.args[0], ctx, allow_unknown=allow_unknown)
        if tail in ("get", "pop", "popitem") and isinstance(expr.func, ast.Attribute):
            return collection_size(expr.func.value, ctx, allow_unknown=allow_unknown)
        return UNK(f"size of call '{label}' is not statically known") if allow_unknown else C(1)
    if isinstance(expr, ast.Attribute):
        return collection_size(expr.value, ctx, allow_unknown=allow_unknown)
    if isinstance(expr, ast.Subscript):
        if isinstance(expr.slice, ast.Slice):
            return collection_size(expr.value, ctx, allow_unknown=allow_unknown)
        return UNK("size of an indexed element is not statically known") if allow_unknown else C(1)
    if isinstance(expr, (ast.ListComp, ast.SetComp, ast.DictComp)):
        cardinality = C(1)
        for generator in expr.generators:
            cardinality = MUL(cardinality, iteration_trips(generator.iter, ctx))
        return cardinality
    return UNK("size of this expression is not statically known") if allow_unknown else C(1)


def _alias_size(statement, ctx):
    """Let a collection copied from an input share that input's dimension.

    ``remaining = list(tasks)`` or ``heap = [... for t in tasks]`` has the size of
    ``tasks``; giving it a fresh letter would invent an unrelated input.
    """
    value = getattr(statement, "value", None)
    targets = getattr(statement, "targets", None) or [getattr(statement, "target", None)]
    if value is None or len(targets) != 1 or not isinstance(targets[0], ast.Name):
        return
    name = targets[0].id
    if name in ctx.dims or name in ctx.parameters:
        return
    if isinstance(value, ast.Name) or _literal_size(value) is not None:
        return
    source = value
    while isinstance(source, ast.Call) and source.args:
        source = source.args[0]
    if isinstance(source, (ast.ListComp, ast.SetComp, ast.DictComp)) and len(source.generators) == 1:
        source = source.generators[0].iter
    if not isinstance(source, ast.Name):
        return
    size = collection_size(value, ctx)
    if size[0] == "dim":
        ctx.dims[name] = size


SORT_ASSUMPTION = ("Sorting model: a comparison sort of k elements costs O(k log k) comparisons of constant cost "
                   "(CPython Timsort; JavaScript Array.prototype.sort is engine-defined). Its auxiliary space is "
                   "implementation-dependent (Timsort uses up to k/2 references) and is not charged separately.")


def _sorted_cost(value, ctx):
    size = collection_size(value, ctx)
    if size[0] == "unknown":
        return size
    ctx.assume(SORT_ASSUMPTION)
    return MUL(size, LOG(size))


def expression_cost(expr, ctx, *, depth=0):
    """Worst-case cost of evaluating an expression once."""
    if expr is None or depth > 24:
        return C(1) if expr is None else UNK("expression nesting exceeded the analysis bound")
    if isinstance(expr, ast.Constant):
        return C(1)
    if isinstance(expr, ast.Name):
        return C(1)
    if isinstance(expr, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        children = [*expr.keys, *expr.values] if isinstance(expr, ast.Dict) else expr.elts
        return ADD(C(1), *(expression_cost(child, ctx, depth=depth + 1) for child in children))
    if isinstance(expr, ast.Lambda):
        return C(1)
    if isinstance(expr, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        return comprehension_cost(expr, ctx, depth)
    if isinstance(expr, ast.BoolOp):
        return ADD(*(expression_cost(v, ctx, depth=depth + 1) for v in expr.values))
    if isinstance(expr, ast.BinOp):
        if isinstance(expr.op, ast.Mult):
            for value, count in ((expr.left, expr.right), (expr.right, expr.left)):
                if isinstance(value, (ast.List, ast.Tuple)):
                    return ADD(expression_cost(value, ctx, depth=depth + 1),
                               MUL(collection_size(value, ctx), collection_size(count, ctx)))
        return ADD(expression_cost(expr.left, ctx, depth=depth + 1),
                   expression_cost(expr.right, ctx, depth=depth + 1))
    if isinstance(expr, ast.UnaryOp):
        return expression_cost(expr.operand, ctx, depth=depth + 1)
    if isinstance(expr, ast.Compare):
        costs = [expression_cost(expr.left, ctx, depth=depth + 1)]
        for op, other in zip(expr.ops, expr.comparators):
            if isinstance(op, (ast.In, ast.NotIn)):
                costs.append(_membership_cost(other, expr.left, ctx))
            else:
                costs.append(expression_cost(other, ctx, depth=depth + 1))
        return ADD(*costs)
    if isinstance(expr, ast.IfExp):
        return ADD(expression_cost(expr.test, ctx, depth=depth + 1),
                   expression_cost(expr.body, ctx, depth=depth + 1),
                   expression_cost(expr.orelse, ctx, depth=depth + 1))
    if isinstance(expr, ast.Subscript):
        base = expression_cost(expr.value, ctx, depth=depth + 1)
        if isinstance(expr.slice, ast.Slice):
            ctx.assume("Slicing uses ordinary built-in list semantics and copies at most the input length.")
            bounds = (expr.slice.lower, expr.slice.upper, expr.slice.step)
            return ADD(base, collection_size(expr.value, ctx),
                       *(expression_cost(bound, ctx, depth=depth + 1) for bound in bounds))
        if _hashed(expr.value, ctx):
            ctx.assume(HASHING_ASSUMPTION)
        return ADD(base, expression_cost(expr.slice, ctx, depth=depth + 1))
    if isinstance(expr, ast.Attribute):
        return expression_cost(expr.value, ctx, depth=depth + 1)
    if isinstance(expr, ast.Starred):
        return expression_cost(expr.value, ctx, depth=depth + 1)
    if isinstance(expr, ast.JoinedStr):
        return ADD(*(expression_cost(v, ctx, depth=depth + 1) for v in expr.values))
    if isinstance(expr, ast.FormattedValue):
        return expression_cost(expr.value, ctx, depth=depth + 1)
    if isinstance(expr, ast.Await):
        return expression_cost(expr.value, ctx, depth=depth + 1)
    if isinstance(expr, ast.Yield):
        return expression_cost(expr.value, ctx, depth=depth + 1)
    if isinstance(expr, ast.YieldFrom):
        return expression_cost(expr.value, ctx, depth=depth + 1)
    if isinstance(expr, ast.Call):
        return call_cost(expr, ctx, depth)
    return UNK(f"expression form '{type(expr).__name__}' is not costed")


def _membership_cost(container, subject, ctx):
    if _hashed(container, ctx):
        ctx.assume(HASHING_ASSUMPTION)
        return C(1)
    ctx.assume("A membership test on a sequence or on a value of unestablished type scans it: bounded by its size.")
    return collection_size(container, ctx)


def comprehension_cost(expr, ctx, depth):
    body = expression_cost(expr.value if isinstance(expr, ast.DictComp) else expr.elt, ctx, depth=depth + 1)
    if isinstance(expr, ast.DictComp):
        body = ADD(body, expression_cost(expr.key, ctx, depth=depth + 1))
    for generator in reversed(expr.generators):
        trips = iteration_trips(generator.iter, ctx)
        conditions = ADD(C(1), *(expression_cost(cond, ctx, depth=depth + 1) for cond in generator.ifs))
        body = ADD(expression_cost(generator.iter, ctx, depth=depth + 1), MUL(trips, ADD(conditions, body)))
    return body


_SUMMARY_BLOCKERS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.Yield, ast.YieldFrom,
                     ast.Await, ast.Global, ast.Nonlocal)
_DYNAMIC_NAMESPACE = frozenset({"globals", "exec", "eval", "setattr", "vars", "__import__"})


def _module_binding_counts(module):
    """How often each name is bound at module level; None when the namespace is dynamic."""
    for item in ast.walk(module):
        if isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id in _DYNAMIC_NAMESPACE:
            return None
    counts = {}
    for statement in module.body:
        pending = [statement]
        while pending:
            current = pending.pop()
            names = []
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.append(current.name)
            elif isinstance(current, ast.Name) and isinstance(current.ctx, (ast.Store, ast.Del)):
                names.append(current.id)
            elif isinstance(current, ast.alias):
                names.append((current.asname or current.name).split(".")[0])
            elif isinstance(current, ast.ExceptHandler) and current.name:
                names.append(current.name)
            elif isinstance(current, (ast.MatchAs, ast.MatchStar)) and current.name:
                names.append(current.name)
            elif isinstance(current, ast.MatchMapping) and current.rest:
                names.append(current.rest)
            for name in names:
                counts[name] = counts.get(name, 0) + 1
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                pending.extend(current.decorator_list)
                continue   # a nested scope's locals are not module bindings
            if isinstance(current, ast.Lambda):
                continue
            pending.extend(ast.iter_child_nodes(current))
    return counts


_EMPTY_CONSTRUCTORS = frozenset({"list", "set", "dict", "deque"})


def resolvable_classes(module):
    """Plain module classes whose instances can be rewritten into local state.

    A class qualifies only when it is a top-level definition bound once, with no
    bases (or ``object``), decorators or keywords; its body holds only undecorated
    synchronous methods, no dunder other than ``__init__``; ``__init__(self)``
    assigns each attribute once from an empty collection or a constant; and no
    method stores to ``self``, calls another method or uses ``self`` other than as
    ``self.<attribute>``. The module must never assign or delete an attribute of
    the class. Returns {name: (state {attr: value}, methods {name: FunctionDef})}.
    """
    counts = _module_binding_counts(module) if isinstance(module, ast.Module) else None
    if counts is None:
        return {}
    patched = {item.value.id for item in ast.walk(module)
               if isinstance(item, ast.Attribute) and isinstance(item.ctx, (ast.Store, ast.Del))
               and isinstance(item.value, ast.Name)}
    declared_global = {n for item in ast.walk(module) if isinstance(item, ast.Global) for n in item.names}
    classes = {}
    for statement in module.body:
        if not isinstance(statement, ast.ClassDef) or counts.get(statement.name) != 1:
            continue
        if (statement.decorator_list or statement.keywords or statement.name in patched
                or statement.name in declared_global
                or any(not (isinstance(b, ast.Name) and b.id == "object") for b in statement.bases)):
            continue
        summary = _plain_class(statement)
        if summary is not None:
            classes[statement.name] = summary
    return classes


def _plain_class(cls):
    body = list(cls.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    methods = {}
    for item in body:
        if not isinstance(item, ast.FunctionDef) or item.decorator_list or item.name in methods:
            return None
        if item.name.startswith("__") and item.name != "__init__":
            return None
        arguments = item.args
        if (arguments.vararg or arguments.kwarg or arguments.kwonlyargs or arguments.defaults
                or arguments.kw_defaults or arguments.posonlyargs or not arguments.args):
            return None
        methods[item.name] = item
    init = methods.pop("__init__", None)
    state = {}
    if init is not None:
        if len(init.args.args) != 1:
            return None
        receiver = init.args.args[0].arg
        for statement in init.body:
            if (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)
                    and statement is init.body[0]):
                continue
            if not (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                    and isinstance(statement.targets[0], ast.Attribute)
                    and isinstance(statement.targets[0].value, ast.Name)
                    and statement.targets[0].value.id == receiver
                    and statement.targets[0].attr not in state):
                return None
            value = statement.value
            empty = (isinstance(value, (ast.List, ast.Set, ast.Dict)) and not getattr(value, "elts", None)
                     and not getattr(value, "keys", None)
                     or isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                     and value.func.id in _EMPTY_CONSTRUCTORS and not value.args and not value.keywords
                     or isinstance(value, ast.Constant))
            if not empty:
                return None
            state[statement.targets[0].attr] = value
    for method in methods.values():
        receiver = method.args.args[0].arg
        for item in ast.walk(method):
            if isinstance(item, _SUMMARY_BLOCKERS) and item is not method:
                return None
            if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name) and item.value.id == receiver:
                if item.attr not in state or not isinstance(item.ctx, ast.Load):
                    return None
        uses = [n for n in ast.walk(method) if isinstance(n, ast.Name) and n.id == receiver]
        attributes = [n for n in ast.walk(method) if isinstance(n, ast.Attribute)
                      and isinstance(n.value, ast.Name) and n.value.id == receiver]
        if len(uses) != len(attributes):
            return None   # a bare receiver (returned, passed, rebound) escapes the state model
        if any(isinstance(n, ast.Name) and n.id.startswith(receiver + "__") for n in ast.walk(method)):
            return None
    return state, methods


class _StateRewriter(ast.NodeTransformer):
    """``self.attr`` -> ``self__attr`` inside a method body."""

    def __init__(self, receiver):
        self.receiver = receiver

    def visit_Attribute(self, node):
        if isinstance(node.value, ast.Name) and node.value.id == self.receiver:
            return ast.copy_location(ast.Name(id=f"self__{node.attr}", ctx=ast.Load()), node)
        return self.generic_visit(node)


def _method_function(class_name, method, state):
    """A module-level function equivalent to ``method`` with the state as parameters."""
    receiver = method.args.args[0].arg
    body = [_StateRewriter(receiver).visit(copy.deepcopy(statement)) for statement in method.body]
    params = [ast.arg(arg=f"self__{attr}") for attr in state] + [copy.deepcopy(a) for a in method.args.args[1:]]
    function = ast.FunctionDef(name=f"{class_name}__{method.name}",
                               args=ast.arguments(posonlyargs=[], args=params, vararg=None, kwonlyargs=[],
                                                  kw_defaults=[], kwarg=None, defaults=[]),
                               body=body, decorator_list=[], returns=None, type_params=[])
    ast.copy_location(function, method)
    ast.fix_missing_locations(function)
    _index_parents(function)
    function._state_params = {f"self__{attr}" for attr in state}
    function._state_growth = {index: _lazy_growth(function, f"self__{attr}") for index, attr in enumerate(state)}
    return function


def _lazy_growth(function, name):
    """Per-call growth of state parameter ``name``, evaluated at each call site."""
    def growth(ctx, call):
        return _growth_in_call(function, name, ctx, call)
    return growth


def _growth_in_call(function, name, ctx, call):
    """Entries one call adds to a state parameter, in the caller's dimensions.

    The callee body is walked in a call context whose formals are the caller's
    arguments, so growth inside the callee's loops is multiplied by their trips.
    """
    formal = [argument.arg for argument in function.args.args]
    if len(call.args) != len(formal) or call.keywords:
        return UNK(f"Call to '{function.name}' does not bind every parameter positionally")
    if function.name in ctx.active_calls or len(ctx.active_calls) >= 4:
        return UNK(f"'{function.name}' is reached recursively or too deeply to bound its state growth")
    nested = _CallContext(parameters={n: "" for n in formal}, shadowed=_locally_bound_names(function),
                          functions=ctx.functions, active_calls=(*ctx.active_calls, ctx.self_name, function.name),
                          heap_module=ctx.heap_module, self_name=function.name, node=function, caller=ctx,
                          actuals=dict(zip(formal, call.args)))
    for parameter, actual in zip(formal, call.args):
        if isinstance(actual, ast.Name) and actual.id in ctx.kinds:
            nested.kinds[parameter] = ctx.kinds[actual.id]
    _index_parents(function)
    total = []
    for item, loops in _walk_with_loops(function):
        if not (isinstance(item, ast.Name) and item.id == name and isinstance(item.ctx, ast.Load)):
            continue
        growth = _growth_of_use(item, name, nested)
        if growth is None:
            continue
        for loop in reversed(loops):
            if growth[0] == "unknown":
                break
            trips = _loop_trips(loop, nested)
            growth = MUL(trips, growth) if trips[0] != "unknown" else UNK(trips[1])
        total.append(growth)
    if nested.bindings:
        return UNK(f"State growth in '{function.name}' depends on a size no argument determines")
    return ADD(*total) if total else None


def _wrapper_function(wrapper, position, class_name, state, methods):
    """``wrapper`` with its instance parameter at ``position`` replaced by that
    instance's state, and method calls on it replaced by method functions; None
    when the parameter is used for anything but positional method calls."""
    arguments = wrapper.args
    if (wrapper.decorator_list or arguments.vararg or arguments.kwarg or arguments.kwonlyargs
            or arguments.posonlyargs or arguments.defaults or position >= len(arguments.args)):
        return None
    receiver = arguments.args[position].arg
    _index_parents(wrapper)
    for item in ast.walk(wrapper):
        if isinstance(item, _SUMMARY_BLOCKERS) and item is not wrapper:
            return None
        if isinstance(item, ast.Name) and item.id.startswith(receiver + "__"):
            return None
        if isinstance(item, ast.Name) and item.id == receiver:
            parent = getattr(item, "_parent", None)
            call = getattr(parent, "_parent", None) if isinstance(parent, ast.Attribute) else None
            if not (isinstance(item.ctx, ast.Load) and isinstance(call, ast.Call) and call.func is parent
                    and parent.attr in methods and not call.keywords
                    and not any(isinstance(a, ast.Starred) for a in call.args)
                    and len(call.args) == len(methods[parent.attr].args.args) - 1):
                return None

    class Rewriter(ast.NodeTransformer):
        def visit_Call(self, node):
            self.generic_visit(node)
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == receiver:
                state_args = [ast.Name(id=f"{receiver}__{attr}", ctx=ast.Load()) for attr in state]
                return ast.copy_location(ast.Call(func=ast.Name(id=f"{class_name}__{func.attr}", ctx=ast.Load()),
                                                  args=state_args + list(node.args), keywords=[]), node)
            return node

    body = [Rewriter().visit(copy.deepcopy(statement)) for statement in wrapper.body]
    params = ([copy.deepcopy(a) for a in arguments.args[:position]]
              + [ast.arg(arg=f"{receiver}__{attr}") for attr in state]
              + [copy.deepcopy(a) for a in arguments.args[position + 1:]])
    function = ast.FunctionDef(name=f"{wrapper.name}__{class_name}_{position}",
                               args=ast.arguments(posonlyargs=[], args=params, vararg=None, kwonlyargs=[],
                                                  kw_defaults=[], kwarg=None, defaults=[]),
                               body=body, decorator_list=[], returns=None, type_params=[])
    ast.copy_location(function, wrapper)
    ast.fix_missing_locations(function)
    for item in ast.walk(wrapper):
        if hasattr(item, "_parent"):
            del item._parent
    _index_parents(function)
    names = [f"{receiver}__{attr}" for attr in state]
    function._state_params = set(names)
    function._state_growth = {position + i: _lazy_growth(function, n) for i, n in enumerate(names)}
    return function


def _devirtualise(node, module, ctx):
    """Rewrite local instances of plain module classes into local state.

    ``q = Line()`` becomes one local per attribute (``q__items = []``) and each
    ``q.put(x)`` a call to the equivalent function ``Line__put(q__items, x)``.
    An instance is rewritten only when it is bound once at the top level with no
    constructor arguments and every other use is a positional call to a method of
    the class. Returns (node, state locals, method functions); the input is not
    modified.
    """
    classes = resolvable_classes(module) if isinstance(module, ast.Module) else {}
    if not classes or not isinstance(node, ast.FunctionDef):
        return node, [], {}
    existing = {item.id for item in ast.walk(node) if isinstance(item, ast.Name)} | _locally_bound_names(node)
    instances = {}
    for statement in node.body:
        if (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name) and isinstance(statement.value, ast.Call)
                and isinstance(statement.value.func, ast.Name) and statement.value.func.id in classes
                and statement.value.func.id not in existing - {statement.value.func.id}
                and not statement.value.args and not statement.value.keywords):
            instances.setdefault(statement.targets[0].id, []).append(statement)
    _index_parents(node)
    rewrite = {}
    wrappers = {}   # (function, position, class) -> wrapper function or None
    for name, assigns in instances.items():
        class_name = assigns[0].value.func.id
        state, methods = classes[class_name]
        uses = [item for item in ast.walk(node) if isinstance(item, ast.Name) and item.id == name]
        ok = len(assigns) == 1 and all(f"{name}__{attr}" not in existing for attr in state)
        for item in uses:
            if item is assigns[0].targets[0]:
                continue
            parent, call = getattr(item, "_parent", None), None
            if (isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id in ctx.functions
                    and not parent.keywords and not any(isinstance(a, ast.Starred) for a in parent.args)):
                position = next((i for i, a in enumerate(parent.args) if a is item), None)
                key = (parent.func.id, position, class_name)
                if position is not None and key not in wrappers:
                    wrappers[key] = _wrapper_function(ctx.functions[parent.func.id], position, class_name, state, methods)
                if position is not None and wrappers.get(key) is not None:
                    continue
                ok = False
                break
            if isinstance(parent, ast.Attribute) and parent.value is item:
                call = getattr(parent, "_parent", None)
            if not (isinstance(call, ast.Call) and call.func is parent and parent.attr in methods
                    and not call.keywords and not any(isinstance(a, ast.Starred) for a in call.args)
                    and len(call.args) == len(methods[parent.attr].args.args) - 1):
                ok = False
                break
        if ok:
            rewrite[name] = (class_name, state, methods, assigns[0])
    if not rewrite:
        return node, [], {}

    functions = {}
    state_locals = []
    for name, (class_name, state, methods, _) in rewrite.items():
        for method in methods.values():
            key = f"{class_name}__{method.name}"
            if key not in functions:
                functions[key] = _method_function(class_name, method, state)
        state_locals.extend(f"{name}__{attr}" for attr in state)
    for (wrapper, position, class_name), function in wrappers.items():
        if function is not None and any(v[0] == class_name for v in rewrite.values()):
            functions[function.name] = function

    for name, (_, _, _, assign) in rewrite.items():
        assign._instance_of = name           # survives the copy below

    class Rewriter(ast.NodeTransformer):
        def visit_Assign(self, statement):
            for name, (_, state, _, _) in rewrite.items():
                if getattr(statement, "_instance_of", None) == name:
                    return [ast.copy_location(ast.Assign(targets=[ast.Name(id=f"{name}__{attr}", ctx=ast.Store())],
                                                         value=copy.deepcopy(value)), statement)
                            for attr, value in state.items()] or [ast.copy_location(ast.Pass(), statement)]
            return self.generic_visit(statement)

        def visit_Call(self, call):
            self.generic_visit(call)
            func = call.func
            if isinstance(func, ast.Name):
                for position, argument in enumerate(call.args):
                    if isinstance(argument, ast.Name) and argument.id in rewrite:
                        class_name, state, _, _ = rewrite[argument.id]
                        wrapper = wrappers.get((func.id, position, class_name))
                        if wrapper is None:
                            continue
                        state_args = [ast.Name(id=f"{argument.id}__{attr}", ctx=ast.Load()) for attr in state]
                        return ast.copy_location(ast.Call(
                            func=ast.Name(id=wrapper.name, ctx=ast.Load()),
                            args=list(call.args[:position]) + state_args + list(call.args[position + 1:]),
                            keywords=[]), call)
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in rewrite:
                name = func.value.id
                class_name, state, _, _ = rewrite[name]
                arguments = [ast.Name(id=f"{name}__{attr}", ctx=ast.Load()) for attr in state] + list(call.args)
                return ast.copy_location(ast.Call(func=ast.Name(id=f"{class_name}__{func.attr}", ctx=ast.Load()),
                                                  args=arguments, keywords=[]), call)
            return call

    rewritten = Rewriter().visit(copy.deepcopy(node))
    for _, _, _, assign in rewrite.values():
        del assign._instance_of
    ast.fix_missing_locations(rewritten)
    for item in ast.walk(rewritten):
        if hasattr(item, "_parent"):
            del item._parent
    ctx.note("Instances of " + ", ".join(sorted({v[0] for v in rewrite.values()})) + " are analysed as local state: "
             "each method is costed from its body with the instance attributes as parameters.")
    return rewritten, state_locals, functions


def resolvable_functions(module):
    """Module-level functions a bare-name call resolves to (state ``resolved_local``).

    A function qualifies only when it is a synchronous, undecorated top-level
    definition bound exactly once in the module and never declared ``global``
    elsewhere. Any dynamic namespace write (``globals()``, ``exec``, ``setattr``)
    disables resolution for the whole module. Everything else stays unresolved.
    """
    counts = _module_binding_counts(module) if isinstance(module, ast.Module) else None
    if counts is None:
        return {}
    declared_global = {n for item in ast.walk(module) if isinstance(item, ast.Global) for n in item.names}
    return {statement.name: statement for statement in module.body
            if isinstance(statement, ast.FunctionDef) and not statement.decorator_list
            and counts.get(statement.name) == 1 and statement.name not in declared_global}


def _call_summary(node, ctx):
    """(time, space) of a call to a resolved module-level function, computed once."""
    key = id(node)
    if key not in ctx.summaries:
        ctx.summaries[key] = _summarise_call(node, ctx)
    return ctx.summaries[key]


def _summarise_call(node, ctx):
    """Cost the callee's body with each parameter bound to its argument's size.

    The summary abstains when the call does not bind every parameter positionally,
    when the callee is reached recursively or nests more than three helpers, when it
    contains a nested scope, generator, await or global declaration, when it rebinds
    or may modify a parameter (the caller's sizes would change), or when its cost
    depends on a size no argument determines.
    """
    label = node.func.id
    callee = ctx.functions[label]
    formal = [*callee.args.posonlyargs, *callee.args.args]

    def refuse(reason):
        ctx.unknown(reason)
        return UNK(reason), UNK(reason)

    if (callee.args.vararg or callee.args.kwarg or callee.args.kwonlyargs or node.keywords
            or any(isinstance(argument, ast.Starred) for argument in node.args) or len(node.args) != len(formal)):
        return refuse(f"Call to '{label}' at line {node.lineno} does not bind every parameter positionally")
    if label in ctx.active_calls or label == ctx.self_name:
        return refuse(f"'{label}' is reached recursively at line {node.lineno}; no call summary is derived")
    if len(ctx.active_calls) >= 3:
        return refuse(f"Call summaries are limited to three nested helpers (line {node.lineno})")
    if any(isinstance(item, _SUMMARY_BLOCKERS) for statement in callee.body for item in ast.walk(statement)):
        return refuse(f"'{label}' contains a nested scope, generator, await or global declaration; "
                      f"no call summary is derived")
    names = [parameter.arg for parameter in formal]
    local = _locally_bound_names(callee)
    annotations = {parameter.arg: ast.unparse(parameter.annotation) if parameter.annotation else ""
                   for parameter in formal}
    probe = Context(parameters=dict(annotations), shadowed=local)
    for parameter, actual in zip(formal, node.args):
        kind = annotation_kind(annotations[parameter.arg]) or (
            ctx.kinds.get(actual.id) if isinstance(actual, ast.Name) else None)
        if kind:
            probe.kinds[parameter.arg] = kind
    _bind_local_kinds(callee, probe)
    for statement in callee.body:
        for item in ast.walk(statement):
            if isinstance(item, ast.Name) and item.id in names and isinstance(item.ctx, (ast.Store, ast.Del)):
                return refuse(f"'{label}' rebinds its parameter '{item.id}'; no call summary is derived")
        if _may_mutate(set(names) - getattr(callee, "_state_params", set()), statement,
                       summarised=frozenset(ctx.functions) - local, collections=frozenset(probe.kinds)):
            return refuse(f"'{label}' may modify an argument, which would change the caller's sizes")
    nested = _CallContext(parameters=annotations, shadowed=local,
                          functions={k: v for k, v in ctx.functions.items() if k not in local},
                          active_calls=(*ctx.active_calls, ctx.self_name, label), heap_module=ctx.heap_module,
                          self_name=label, node=callee, caller=ctx, actuals=dict(zip(names, node.args)))
    for parameter, actual in zip(formal, node.args):
        kind = annotation_kind(annotations[parameter.arg]) or (
            ctx.kinds.get(actual.id) if isinstance(actual, ast.Name) else None)
        if kind:
            nested.kinds[parameter.arg] = kind
    try:
        _index_parents(callee)
        _bind_local_kinds(callee, nested)
        _bind_copied_sizes(callee, nested)
        time = block_cost(callee.body, nested)
        space, _ = _space(callee, nested)
    except (RecursionError, ValueError, TypeError, AttributeError):  # pragma: no cover - defensive
        return refuse(f"The body of '{label}' could not be summarised")
    if nested.bindings:
        return refuse(f"The cost of '{label}' depends on a size that none of its arguments determines")
    for assumption in nested.assumptions:
        ctx.assume(assumption)
    if time[0] == "unknown" or space[0] == "unknown":
        for reason in nested.unknown_reasons:
            ctx.unknown(f"in '{label}': {reason}")
    if time[0] != "unknown":
        for note in nested.derivation:
            ctx.note(note)
        ctx.note(f"Line {node.lineno} calls '{label}' (defined at line {callee.lineno}); its body is costed with "
                 f"each parameter bound to the size of its argument.")
    return time, space


def _operation_cost(node, ctx, depth=0):
    label = _call_label(node) or ""
    tail = label.rsplit(".", 1)[-1]
    receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
    if label in ctx.functions and receiver is None:
        return _call_summary(node, ctx)[0]
    if receiver is None and label in ctx.shadowed:
        return UNK(f"'{label}' is shadowed and cannot use a built-in cost")
    if receiver is not None and tail not in {"heapify", "heappop", "heappush"}:
        if not isinstance(receiver, ast.Name) or receiver.id not in ctx.kinds:
            return UNK(f"The receiver of '{label or ast.unparse(node.func)}' has no established built-in collection type")
    if tail in {"heapify", "heappop", "heappush"} and (label != "heapq." + tail or not ctx.heap_module):
        return UNK(f"'{label}' does not resolve to the heapq module")

    if tail == "sorted":
        return _sorted_cost(node.args[0], ctx) if node.args else UNK("sorted() without a visible argument")
    if tail == "sort" and receiver is not None:
        return _sorted_cost(receiver, ctx)
    if tail in ("heapify",):
        return collection_size(node.args[0], ctx) if node.args else UNK("heapify() without a visible argument")
    if tail in ("heappush", "heappop"):
        target = node.args[0] if node.args else receiver
        size = collection_size(target, ctx) if target is not None else UNK("heap operation target is unknown")
        return LOG(size) if size[0] != "unknown" else size
    if tail in ("remove", "discard", "pop") and receiver is not None and _hashed(receiver, ctx) and (
            tail != "pop" or node.args):
        ctx.assume(HASHING_ASSUMPTION)
        return C(1)
    if tail in _REMOVING_METHODS and receiver is not None:
        if tail == "remove" or tail == "pop" and node.args:
            size = collection_size(receiver, ctx)
            return size  # pop(0) / pop(index) shifts the remaining sequence
        return C(1)
    if tail in _GROWING_METHODS and receiver is not None:
        if tail == "insert":
            return collection_size(receiver, ctx)
        if tail in ("append", "extend") and isinstance(receiver, ast.Name) and ctx.kinds.get(receiver.id) == "sequence":
            ctx.assume(APPEND_ASSUMPTION)
        if tail in ("extend", "update"):
            argument = node.args[0] if node.args else None
            return collection_size(argument, ctx) if argument is not None else C(1)
        if tail == "add" and _hashed(receiver, ctx):
            ctx.assume(HASHING_ASSUMPTION)
        return C(1)
    if tail in ("get", "setdefault", "has_key", "contains", "index", "count") and receiver is not None:
        if tail == "index":
            return collection_size(receiver, ctx)
        if tail == "count":
            return collection_size(receiver, ctx)
        if _hashed(receiver, ctx):
            ctx.assume(HASHING_ASSUMPTION)
        return C(1)
    if tail in ("keys", "values", "items") and receiver is not None:
        return C(1)
    if tail == "add" and receiver is not None:
        if _hashed(receiver, ctx):
            ctx.assume(HASHING_ASSUMPTION)
        return C(1)
    if tail in ("difference_update", "intersection_update", "symmetric_difference_update") and receiver is not None:
        return collection_size(node.args[0], ctx) if node.args else C(1)
    if tail in ("update",) and receiver is not None:
        return collection_size(node.args[0], ctx) if node.args else C(1)
    if label in ("len", "abs", "hash", "id", "bool", "int", "float", "str", "ord", "divmod"):
        return C(1)
    if label in ("deque", "list", "set", "tuple", "frozenset", "Counter", "defaultdict", "OrderedDict",
                 "LifoQueue", "Queue", "PriorityQueue", "deque_popleft"):
        return collection_size(node.args[0], ctx) if node.args else C(1)
    if label in ("min", "max", "sum", "any", "all", "list", "set", "tuple", "dict", "frozenset", "join", "enumerate", "zip"):
        if node.args:
            return collection_size(node.args[0], ctx, allow_unknown=False) if label in (
                "min", "max", "sum", "any", "all", "list", "set", "tuple", "dict", "frozenset", "enumerate", "zip") else C(1)
        return C(1)
    if label == "range":
        return C(1)
    if receiver is not None and isinstance(receiver, ast.Name) and receiver.id in ctx.kinds:
        ctx.unknown(f"call '{label}' on a collection is not a documented operation; its cost is unknown")
        return UNK(f"cost of '{label}' is unknown")
    if label and "." not in label and label in ctx.parameters:
        ctx.unknown(f"call '{label}' targets a parameter; its cost is unknown")
        return UNK(f"cost of call '{label}' is unknown")
    if label:
        ctx.unknown(f"call target '{label}' is not statically resolvable to a documented operation")
        return UNK(f"cost of call '{label}' is unknown")
    return UNK("call target is not a lexical name")


def call_cost(node, ctx, depth=0):
    """A call costs its documented operation plus the cost of its arguments."""
    operation = _operation_cost(node, ctx, depth)
    arguments = [expression_cost(argument, ctx, depth=depth + 1)
                 for argument in (getattr(node, "args", None) or [])]
    if isinstance(node.func, ast.Attribute):
        arguments.append(expression_cost(node.func.value, ctx, depth=depth + 1))
    arguments.extend(expression_cost(keyword.value, ctx, depth=depth + 1) for keyword in node.keywords)
    return ADD(operation, *arguments)


def iteration_trips(iterable, ctx):
    """Trip count of a single iteration clause."""
    if iterable is None:
        return UNK("iterable is absent")
    if isinstance(iterable, ast.Call):
        label = _call_label(iterable) or ""
        tail = label.rsplit(".", 1)[-1]
        if tail == "range":
            return _range_trips(iterable, ctx)
        if tail in ("enumerate", "reversed", "sorted", "list", "set", "tuple", "zip", "keys", "values", "items") and iterable.args:
            if tail == "zip":
                return collection_size(iterable.args[0], ctx)
            if tail in ("keys", "values", "items") and isinstance(iterable.func, ast.Attribute):
                return collection_size(iterable.func.value, ctx)
            return collection_size(iterable.args[0], ctx)
        if tail in ("keys", "values", "items") and isinstance(iterable.func, ast.Attribute):
            return collection_size(iterable.func.value, ctx)
        return UNK(f"iterable '{label}' has no statically known trip count")
    if isinstance(iterable, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        return _literal_size(iterable)
    if isinstance(iterable, ast.Name):
        return ctx.size(iterable.id)
    if isinstance(iterable, ast.Attribute):
        return collection_size(iterable, ctx)
    if isinstance(iterable, ast.Subscript):
        return collection_size(iterable, ctx)
    return UNK("iterable form has no statically known trip count")


_UNIT_GROWING_METHODS = frozenset({"append", "add", "appendleft", "insert", "setdefault"})
_BULK_GROWING_METHODS = frozenset({"extend", "update", "extendleft"})
_SIZE_NEUTRAL_METHODS = frozenset({"sort", "reverse", "clear", "discard"})
_SIZE_NEUTRAL_PARENTS = (ast.Compare, ast.Return, ast.BoolOp, ast.UnaryOp, ast.FormattedValue, ast.IfExp, ast.If,
                         ast.While, ast.Assert)


def _derive_local_size(name, ctx):
    """Upper bound on a local collection's size, in input dimensions.

    The local must be bound exactly once, by a top-level assignment. Its size is
    the size of that value plus every growth site (append/add/insert or a keyed
    store adds one; extend/update add their argument's size) multiplied by the
    trip counts of the loops and comprehensions around it. Removals and reads add
    nothing, so the bound holds at every point. Any alias, unknown method, use as
    an argument to a call whose body is not summarised, or use inside a nested
    scope leaves the size unknown.
    """
    node = ctx.node
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return UNK(f"local '{name}' has no visible definition")
    stores = [item for item in ast.walk(node)
              if isinstance(item, ast.Name) and item.id == name and isinstance(item.ctx, (ast.Store, ast.Del))]
    assign = getattr(stores[0], "_parent", None) if len(stores) == 1 else None
    if not (isinstance(assign, ast.Assign) and len(assign.targets) == 1 and assign.targets[0] is stores[0]
            and any(statement is assign for statement in node.body)):
        return UNK(f"local '{name}' is not bound once at the top level; its size is not derived")
    for scope in ast.walk(node):
        if scope is not node and isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            if any(isinstance(item, ast.Name) and item.id == name for item in ast.walk(scope)):
                return UNK(f"local '{name}' is used in a nested scope; its size is not derived")
    value = assign.value
    empty = (isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and not value.args and not value.keywords
             and value.func.id in {"list", "set", "dict", "tuple", "frozenset", "deque"}
             and value.func.id not in ctx.shadowed and value.func.id not in ctx.parameters)
    terms = [C(1) if empty else collection_size(value, ctx)]
    for item, loops in _walk_with_loops(node):
        if not (isinstance(item, ast.Name) and item.id == name and isinstance(item.ctx, ast.Load)):
            continue
        growth = _growth_of_use(item, name, ctx)
        if growth is None:
            continue
        for loop in reversed(loops):
            if growth[0] == "unknown":
                break
            trips = _loop_trips(loop, ctx)
            growth = MUL(trips, growth) if trips[0] != "unknown" else UNK(trips[1])
        terms.append(growth)
    bound = ADD(*terms)
    if bound[0] != "unknown":
        ctx.note(f"Local '{name}' (line {assign.lineno}) holds at most {render(bound)} entries: its initial value "
                 f"plus every growth site times the trips around it.")
    return bound


def _growth_of_use(item, name, ctx):
    """Growth one execution of this use adds to ``name``; None when it adds none."""
    parent = getattr(item, "_parent", None)
    line = getattr(item, "lineno", "?")
    if isinstance(parent, ast.Attribute) and parent.value is item:
        call = getattr(parent, "_parent", None)
        if not (isinstance(call, ast.Call) and call.func is parent) or isinstance(parent.ctx, (ast.Store, ast.Del)):
            return UNK(f"attribute of local '{name}' at line {line} is not a documented method call")
        method = parent.attr
        if method in _UNIT_GROWING_METHODS:
            return C(1)
        if method in _BULK_GROWING_METHODS:
            return collection_size(call.args[0], ctx) if call.args else UNK(f"'{method}' without an argument")
        if method in _REMOVING_METHODS or method in _READ_ONLY_METHODS or method in _SIZE_NEUTRAL_METHODS:
            return None
        return UNK(f"method '{method}' on local '{name}' at line {line} has no documented effect on its size")
    if isinstance(parent, ast.Subscript) and parent.value is item:
        return C(1) if isinstance(parent.ctx, ast.Store) else None
    if isinstance(parent, (ast.For, ast.AsyncFor, ast.comprehension)) and parent.iter is item:
        return None
    if isinstance(parent, _SIZE_NEUTRAL_PARENTS):
        return None
    if (isinstance(parent, ast.Call) and _call_label(parent) in _HEAP_FUNCTIONS and parent.args
            and parent.args[0] is item and "heapq" not in ctx.shadowed and ctx.heap_module):
        return C(1) if _call_label(parent) == "heapq.heappush" else None
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and any(a is item for a in parent.args):
        callee = parent.func.id
        if callee in _READ_ONLY_BUILTINS and callee not in ctx.shadowed:
            return None
        if callee in ctx.functions:
            position = next(i for i, a in enumerate(parent.args) if a is item)
            growth = getattr(ctx.functions[callee], "_state_growth", {})
            if position in growth:
                # Entries this call adds to the instance attribute, in the caller's dimensions.
                return growth[position](ctx, parent)
            return None  # a summary refuses (cost unknown) when the callee may modify its argument
    return UNK(f"local '{name}' may be aliased or modified at line {line}; its size is not derived")


def _walk_with_loops(node):
    """Every node in the function body with the loops and comprehensions around it."""
    stack = [(child, ()) for child in reversed(node.body)]
    while stack:
        current, loops = stack.pop()
        yield current, loops
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(current, (ast.For, ast.AsyncFor)):
            inner = loops + (current,)
            stack.extend((child, loops) for child in reversed(current.orelse))
            stack.extend((child, inner) for child in reversed(current.body))
            stack.extend(((current.iter, loops), (current.target, inner)))
            continue
        if isinstance(current, ast.While):
            inner = loops + (current,)
            stack.extend((child, loops) for child in reversed(current.orelse))
            stack.extend((child, inner) for child in reversed(current.body))
            stack.append((current.test, inner))
            continue
        if isinstance(current, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            inner = loops + (current,)
            elements = [current.key, current.value] if isinstance(current, ast.DictComp) else [current.elt]
            stack.extend((child, inner) for child in reversed(elements))
            for generator in reversed(current.generators):
                stack.append((generator.iter, loops))
                stack.append((generator.target, inner))
                stack.extend((condition, inner) for condition in generator.ifs)
            continue
        stack.extend((child, loops) for child in reversed(list(ast.iter_child_nodes(current))))


def _loop_trips(loop, ctx):
    if isinstance(loop, (ast.For, ast.AsyncFor)):
        return iteration_trips(loop.iter, ctx)
    if isinstance(loop, ast.While):
        return while_trips(loop, ctx)
    cardinality = C(1)
    for generator in loop.generators:
        cardinality = MUL(cardinality, iteration_trips(generator.iter, ctx))
    return cardinality


def _magnitude(expr, ctx):
    """Numeric magnitude of a range endpoint: a bare name is its value, not a length."""
    if isinstance(expr, ast.Name):
        return ctx.size(expr.id, measure="magnitude")
    return collection_size(expr, ctx)


def _range_trips(node, ctx):
    if not node.args:
        return UNK("range() has no arguments")
    if len(node.args) == 1:
        return _magnitude(node.args[0], ctx)
    # With independent signed endpoints, |stop-start| <= |start|+|stop|.
    start = _magnitude(node.args[0], ctx)
    stop = _magnitude(node.args[1], ctx)
    if len(node.args) == 2:
        return ADD(start, stop)
    step = node.args[2]
    # range evaluates a fixed additive step once, not a multiplicative update.
    if isinstance(step, ast.BinOp) and isinstance(step.op, (ast.FloorDiv, ast.Div)):
        return UNK("range step is computed once; its positivity and magnitude are not established")
    if isinstance(step, ast.Constant) and isinstance(step.value, int) and abs(step.value) >= 1:
        return ADD(start, stop)
    return UNK("range() step does not establish a trip count")


def _bind_copied_sizes(node, ctx):
    """A nonescaping local copy subject only to permutation/removal cannot grow."""
    uses = {}
    for item in ast.walk(node):
        if isinstance(item, ast.Name):
            uses.setdefault(item.id, []).append(item)
    for stmt in node.body:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            continue
        target, value = stmt.targets[0], stmt.value
        if isinstance(value, ast.Call) and _call_label(value) == "list" and len(value.args) == 1:
            iterable = value.args[0]
        elif isinstance(value, ast.ListComp) and len(value.generators) == 1:
            iterable = value.generators[0].iter
        else:
            continue
        if not isinstance(iterable, ast.Name) or iterable.id not in ctx.parameters:
            continue
        for use in uses[target.id]:
            parent = use._parent
            if use is target or isinstance(parent, ast.While) and parent.test is use:
                continue
            if isinstance(parent, ast.Attribute) and parent.attr in {"sort", "pop", "reverse"}:
                call = parent._parent
                if isinstance(call, ast.Call) and call.func is parent:
                    continue
            if isinstance(parent, ast.Call) and _call_label(parent) in {"heapq.heapify", "heapq.heappop"}:
                continue
            break
        else:
            ctx.dims[target.id] = ctx.size(iterable.id)
            ctx.note(f"'{target.id}' is a fresh list bounded by the length of '{iterable.id}' throughout its uses.")


# --------------------------------------------------------------------------- #
# Statement / block analysis
# --------------------------------------------------------------------------- #

def _index_parents(node):
    for child in ast.walk(node):
        for field_name in ("body", "orelse", "finalbody", "handlers"):
            value = getattr(child, field_name, None)
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, ast.AST):
                        setattr(item, "_parent", child)
        for field_name, value in ast.iter_fields(child):
            if field_name in ("body", "orelse", "finalbody", "handlers"):
                continue
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, ast.AST) and not hasattr(item, "_parent"):
                        setattr(item, "_parent", child)
            elif isinstance(value, ast.AST) and not hasattr(value, "_parent"):
                setattr(value, "_parent", child)


def block_cost(statements, ctx, depth=0):
    total = C(1)
    for statement in statements or []:
        total = ADD(total, statement_cost(statement, ctx, depth))
    return total


def statement_cost(statement, ctx, depth=0):
    if depth > 32:
        return UNK("statement nesting exceeded the analysis bound")
    if statement is None:
        return C(1)
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
        return C(1)  # nested definitions are analysed as their own functions
    if isinstance(statement, (ast.For, ast.AsyncFor, ast.While)):
        return loop_cost(statement, ctx, depth)
    if isinstance(statement, ast.If):
        return ADD(expression_cost(statement.test, ctx, depth=depth + 1),
                   block_cost(statement.body, ctx, depth + 1), block_cost(statement.orelse, ctx, depth + 1))
    if isinstance(statement, _tries()):
        total = block_cost(statement.body, ctx, depth + 1)
        for handler in statement.handlers:
            total = ADD(total, block_cost(handler.body, ctx, depth + 1))
        return ADD(total, block_cost(getattr(statement, "finalbody", None), ctx, depth + 1))
    if isinstance(statement, (ast.With, ast.AsyncWith)):
        return ADD(*(expression_cost(item.context_expr, ctx, depth=depth + 1) for item in statement.items),
                   block_cost(statement.body, ctx, depth + 1))
    if _concatenation_target(statement) in ctx.string_accumulators:
        return UNK(STRING_CONCATENATION)
    if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
        value = statement.value
        _alias_size(statement, ctx)
        targets = getattr(statement, "targets", None) or [getattr(statement, "target", None)]
        if any(isinstance(t, ast.Subscript) and _hashed(t.value, ctx) for t in targets):
            ctx.assume(HASHING_ASSUMPTION)
        return expression_cost(value, ctx, depth=depth + 1) if value is not None else C(1)
    if isinstance(statement, ast.AugAssign):
        return ADD(expression_cost(statement.value, ctx, depth=depth + 1),
                   expression_cost(statement.target, ctx, depth=depth + 1))
    if isinstance(statement, ast.Return):
        return expression_cost(statement.value, ctx, depth=depth + 1)
    if isinstance(statement, ast.Expr):
        return expression_cost(statement.value, ctx, depth=depth + 1)
    if isinstance(statement, (ast.Raise, ast.Assert)):
        parts = [getattr(statement, "exc", None), getattr(statement, "cause", None)]
        if isinstance(statement, ast.Assert):
            parts = [statement.test]
        return ADD(*(expression_cost(part, ctx, depth=depth + 1) for part in parts if part is not None) or (C(1),))
    if isinstance(statement, (ast.Delete, ast.Pass, ast.Break, ast.Continue)):
        return C(1)
    if isinstance(statement, (ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom)):
        return C(1)
    if isinstance(statement, ast.Match):  # pragma: no cover - Python 3.10+
        total = C(1)
        for case in statement.cases:
            total = ADD(total, block_cost(case.body, ctx, depth + 1))
        return total
    return C(1)


def _tries():
    return (ast.Try,) + ((ast.TryStar,) if hasattr(ast, "TryStar") else ())


def _removals_inside(loop):
    """Only eager calls in the straight-line prefix can establish progress."""
    found = []
    for statement in loop.body:
        if not isinstance(statement, (ast.Expr, ast.Assign, ast.AnnAssign, ast.Pass)):
            break
        value = getattr(statement, "value", None)
        if not isinstance(value, ast.Call):
            continue
        calls = [value]
        while calls:
            child = calls.pop()
            calls.extend(arg for arg in child.args if isinstance(arg, ast.Call))
            label = _call_label(child) or ""
            receiver = child.func.value if isinstance(child.func, ast.Attribute) else None
            if label.rsplit(".", 1)[-1] in _REMOVING_METHODS and isinstance(receiver, ast.Name):
                found.append((receiver.id, child.lineno))
            elif label == "heapq.heappop" and child.args and isinstance(child.args[0], ast.Name):
                found.append((child.args[0].id, child.lineno))
    return found


def _growth_inside(loop):
    found = set()
    for child in ast.walk(loop):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and child is not loop:
            continue
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
            receiver = child.func.value
            if isinstance(receiver, ast.Name) and child.func.attr in _GROWING_METHODS:
                found.add(receiver.id)
    return found


def loop_cost(loop, ctx, depth=0):
    trips = while_trips(loop, ctx) if isinstance(loop, ast.While) else iteration_trips(loop.iter, ctx)
    target = loop.target.id if isinstance(loop, ast.For) and isinstance(loop.target, ast.Name) else None
    if target:
        previous = ctx.dims.pop(target, None)
        previous_element = ctx.elements.pop(target, None)
        iterable = loop.iter
        if any(isinstance(n, ast.Name) and n.id == target and isinstance(n.ctx, ast.Store)
               for statement in loop.body for n in ast.walk(statement)):
            ctx.dims[target] = UNK("The loop binding is reassigned in the body")
        elif isinstance(iterable, ast.Call) and _call_label(iterable) == "range" and len(iterable.args) == 1:
            ctx.dims[target] = trips
        elif isinstance(iterable, ast.Name) and iterable.id in ctx.parameters:
            ctx.elements[target] = iterable.id
    body = block_cost(loop.body, ctx, depth + 1)
    if target:
        ctx.dims.pop(target, None)
        ctx.elements.pop(target, None)
        if previous is not None:
            ctx.dims[target] = previous
        if previous_element is not None:
            ctx.elements[target] = previous_element
    trailing = block_cost(getattr(loop, "orelse", None), ctx, depth + 1)
    if trips[0] == "unknown":
        return ADD(MUL(UNK(trips[1]), body), trailing)
    return ADD(MUL(trips, body), trailing)


def _as_augmented(statement, subject):
    """``v = v op c`` as the equivalent augmented assignment, else the statement."""
    if isinstance(statement, ast.AugAssign):
        return statement if isinstance(statement.target, ast.Name) and statement.target.id == subject else None
    if (isinstance(statement, ast.Assign) and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name) and statement.targets[0].id == subject
            and isinstance(statement.value, ast.BinOp) and isinstance(statement.value.left, ast.Name)
            and statement.value.left.id == subject):
        rewritten = ast.AugAssign(target=statement.targets[0], op=statement.value.op, value=statement.value.right)
        return ast.copy_location(rewritten, statement)
    return None


_PATH_LIMIT = 64


def _paths(statements, classify, limit=_PATH_LIMIT):
    """Enumerate the update sets of every path through a loop body.

    ``classify(statement)`` returns a label for a tracked update, ``None`` for a
    statement that touches no tracked name, or ``False`` for an unsupported write.
    Each path is ``(labels, exits)``; ``exits`` is true when the path leaves the
    loop (return, raise or break). Returns ``None`` when the body is outside the
    supported shape or the path budget is exhausted, so no bound is claimed.
    """
    paths = [((), False)]
    for statement in statements:
        grown = []
        for labels, exits in paths:
            if exits:
                grown.append((labels, exits))
                continue
            if isinstance(statement, (ast.Return, ast.Raise, ast.Break)):
                grown.append((labels, True))
                continue
            if isinstance(statement, ast.Continue):
                grown.append((labels + ("continue",), True))
                continue
            if isinstance(statement, ast.If):
                label = classify(statement.test)
                if label is False:
                    return None
                branches = []
                for body in (statement.body, statement.orelse):
                    inner = _paths(body, classify, limit) if body else [((), False)]
                    if inner is None:
                        return None
                    branches.extend((labels + tuple(i), e) for i, e in inner)
                grown.extend(branches)
                continue
            label = classify(statement)
            if label is False:
                return None
            grown.append((labels + ((label,) if label else ()), False))
        paths = grown
        if len(paths) > limit:
            return None
    return paths


def _written_names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))}


_READ_ONLY_METHODS = frozenset({"get", "index", "count", "keys", "values", "items", "copy",
                                "startswith", "endswith", "find", "__len__", "__contains__"})
_READ_ONLY_BUILTINS = frozenset({"len", "abs", "min", "max", "sum", "sorted", "list", "tuple", "set",
                                 "frozenset", "enumerate", "reversed", "range", "isinstance", "bool",
                                 "int", "float", "str", "repr", "hash", "id", "any", "all", "zip"})


_HEAP_FUNCTIONS = frozenset({"heapq.heappush", "heapq.heappop", "heapq.heapify", "heapq.heapreplace",
                             "heapq.heappushpop"})
_ARGUMENT_SAFE_METHODS = frozenset({
    "append", "add", "appendleft", "insert", "setdefault", "extend", "update", "extendleft",
    "remove", "discard", "index", "count", "get", "pop"})


def _may_mutate(names, statement, summarised=frozenset(), collections=frozenset()):
    """Whether ``statement`` might change a collection named in ``names``.

    A non-read-only method on it, a keyed store or delete, an augmented store, or
    passing it to any call other than a read-only builtin all count as possible
    mutation. Nothing is assumed about a call whose body is not visible. Calls to
    ``summarised`` functions are exempt only because their own summary refuses
    (and the cost becomes unknown) when they may modify a parameter. A documented
    method of a built-in collection named in ``collections`` stores or reads its
    arguments without modifying them.
    """
    for node in ast.walk(statement):
        if isinstance(node, ast.Call):
            func = node.func
            if (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in names
                    and func.attr not in _READ_ONLY_METHODS):
                return True
            passed = {a.id for a in [*node.args, *(k.value for k in node.keywords)] if isinstance(a, ast.Name)}
            collection_method = (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                                 and func.value.id in collections and func.attr in _ARGUMENT_SAFE_METHODS)
            if _call_label(node) in _HEAP_FUNCTIONS and node.args:
                # heapq reorders or grows its first argument and only stores the others.
                first = node.args[0]
                if isinstance(first, ast.Name) and first.id in names:
                    return True
                collection_method = True
            if passed & names and not collection_method and not (
                    isinstance(func, ast.Name) and (func.id in _READ_ONLY_BUILTINS or func.id in summarised)):
                return True
        if (isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del))
                and isinstance(node.value, ast.Name) and node.value.id in names):
            return True
    return False


def _bound_size(bound, ctx):
    """Size of a loop bound: ``len(xs)``, ``xs.length``-style or a numeric parameter."""
    if isinstance(bound, ast.Call) and _call_label(bound) == "len" and len(bound.args) == 1:
        size = collection_size(bound.args[0], ctx)
    elif isinstance(bound, ast.Name):
        size = ctx.size(bound.id, measure="magnitude")
    else:
        return None
    return size if size[0] != "unknown" else None


def _ranking_trips(loop, ctx):
    """Counter loops: ``while i < B and j < C`` where each continuing path steps a counter.

    The sum of the nonnegative gaps ``B - i`` (over every conjunct) drops by at
    least one on each continuing iteration and never rises, so the trip count is
    bounded by the sum of the bounds. Bounds must not be written in the loop.
    """
    test = loop.test
    conjuncts = test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And) else [test]
    counters, bounds = [], []
    for item in conjuncts:
        if (not isinstance(item, ast.Compare) or len(item.ops) != 1 or not isinstance(item.ops[0], (ast.Lt, ast.LtE))
                or not isinstance(item.left, ast.Name)):
            return None
        counters.append(item.left.id)
        bounds.append(item.comparators[0])
    written = set()
    for statement in loop.body:
        written |= _written_names(statement)
    for bound in bounds:
        read = {n.id for n in ast.walk(bound) if isinstance(n, ast.Name)}
        if read & written or any(_may_mutate(read, statement) for statement in loop.body):
            return None
    tracked = set(counters)

    def classify(statement):
        touched = _written_names(statement) & tracked
        if not touched:
            return None
        if len(touched) != 1 or not isinstance(statement, (ast.AugAssign, ast.Assign)):
            return False
        name, = touched
        step = _as_augmented(statement, name)
        if (step is None or not isinstance(step.op, ast.Add) or not isinstance(step.value, ast.Constant)
                or type(step.value.value) is not int or step.value.value < 1):
            return False
        return "step:" + name

    paths = _paths(loop.body, classify)
    if not paths:
        return None
    for labels, exits in paths:
        steps = [label for label in labels if label.startswith("step:")]
        if not steps and (not exits or "continue" in labels):
            return None
    sizes = [_bound_size(bound, ctx) for bound in bounds]
    if any(size is None for size in sizes):
        return None
    ctx.assume("Integer counters that only increase, against bounds that do not change inside the loop.")
    ctx.note(f"Line {loop.lineno}: every continuing iteration advances one of {', '.join(sorted(tracked))} by at "
             "least one without moving another back, so the trip count is at most the sum of their bounds.")
    return ADD(*sizes)


def _interval_halving_trips(loop, ctx):
    """``while lo <= hi`` with a midpoint, where every path exits or moves one end past it.

    Each continuing iteration at least halves ``hi - lo``, so the loop runs at most
    about log of the initial width. The initial ``hi`` must be ``len(xs)`` (minus a
    constant) or a parameter, and ``lo`` a nonnegative constant, both assigned
    directly before the loop in the same block.
    """
    test = loop.test
    if (not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], (ast.Lt, ast.LtE))
            or not isinstance(test.left, ast.Name) or not isinstance(test.comparators[0], ast.Name)):
        return None
    lo, hi = test.left.id, test.comparators[0].id
    if lo == hi or not loop.body or not isinstance(loop.body[0], ast.Assign):
        return None
    first = loop.body[0]
    if len(first.targets) != 1 or not isinstance(first.targets[0], ast.Name):
        return None
    mid = first.targets[0].id
    value = first.value
    names = lambda expr: sorted(n.id for n in ast.walk(expr) if isinstance(n, ast.Name))
    midpoint = (isinstance(value, ast.BinOp) and isinstance(value.op, (ast.FloorDiv, ast.RShift))
                and isinstance(value.right, ast.Constant) and value.right.value in ((2,) if isinstance(value.op, ast.FloorDiv) else (1,))
                and isinstance(value.left, ast.BinOp) and isinstance(value.left.op, ast.Add) and names(value.left) == sorted([lo, hi]))
    if not midpoint or mid in (lo, hi):
        return None
    strict = isinstance(test.ops[0], ast.Lt)

    def classify(statement):
        touched = _written_names(statement) & {lo, hi, mid}
        if not touched:
            return None
        if len(touched) != 1 or not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            return False
        name, = touched
        if name == mid:
            return False
        moved = statement.value
        if isinstance(moved, ast.Name) and moved.id == mid:
            return "hi" if name == hi and strict else False
        if (isinstance(moved, ast.BinOp) and isinstance(moved.left, ast.Name) and moved.left.id == mid
                and isinstance(moved.right, ast.Constant) and type(moved.right.value) is int and moved.right.value >= 1):
            if name == lo and isinstance(moved.op, ast.Add):
                return "lo"
            if name == hi and isinstance(moved.op, ast.Sub):
                return "hi"
        return False

    paths = _paths(loop.body[1:], classify)
    if not paths:
        return None
    for labels, exits in paths:
        moves = [label for label in labels if label in ("lo", "hi")]
        if exits and "continue" not in labels:
            continue
        if len(moves) != 1:
            return None
    initial = _initial_assignments(loop)
    lo_value, hi_value = initial.get(lo), initial.get(hi)
    if not (isinstance(lo_value, ast.Constant) and type(lo_value.value) is int and lo_value.value >= 0):
        return None
    width = hi_value
    if isinstance(width, ast.BinOp) and isinstance(width.op, ast.Sub) and isinstance(width.right, ast.Constant):
        width = width.left
    size = _bound_size(width, ctx) if width is not None else None
    if size is None:
        return None
    ctx.assume("Integer interval ends; the midpoint lies within the interval; no other write to the ends.")
    ctx.note(f"Line {loop.lineno}: each continuing iteration moves '{lo}' or '{hi}' past the midpoint '{mid}', "
             "so the interval at least halves and the loop runs a logarithmic number of times.")
    return LOG(size)


def _initial_assignments(loop):
    """Simple ``name = value`` assignments directly before ``loop`` in its block."""
    parent = getattr(loop, "_parent", None)
    block = None
    for field_name in ("body", "orelse", "finalbody"):
        statements = getattr(parent, field_name, None)
        if isinstance(statements, list) and any(item is loop for item in statements):
            block = statements
            break
    out = {}
    if block is None:
        return out
    for statement in block:
        if statement is loop:
            break
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = statement.value
                elif (isinstance(target, ast.Tuple) and isinstance(statement.value, ast.Tuple)
                      and len(target.elts) == len(statement.value.elts)
                      and all(isinstance(t, ast.Name) for t in target.elts)):
                    for name, value in zip(target.elts, statement.value.elts):
                        out[name.id] = value
        assigned = {n.id for t in getattr(statement, "targets", []) for n in ast.walk(t) if isinstance(n, ast.Name)}             if isinstance(statement, ast.Assign) else set()
        for name in _written_names(statement) - assigned:
            out.pop(name, None)
    return out


def _emptiness_subject(test):
    """``xs``, ``len(xs)``, ``bool(xs)`` and ``len(xs) > 0`` all test the same emptiness."""
    if isinstance(test, ast.Call) and (_call_label(test) or "") in ("len", "bool") and len(test.args) == 1             and not test.keywords and isinstance(test.args[0], ast.Name):
        return test.args[0]
    if (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Gt, ast.NotEq))
            and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value == 0
            and type(test.comparators[0].value) is int):
        return _emptiness_subject(test.left) if isinstance(test.left, ast.Call) else None
    return None


def while_trips(loop, ctx):
    test = loop.test
    subject_node = _emptiness_subject(test)
    if subject_node is not None:
        test = subject_node
    if isinstance(test, ast.Name):
        subject = test.id
        removals = [line for name, line in _removals_inside(loop) if name == subject]
        if removals:
            growth = _growth_inside(loop)
            if subject not in growth:
                size = ctx.size(subject)
                ctx.note(f"while loop over '{subject}' removes an element on every iteration and never grows it, "
                         f"so its trip count is bounded by the size of '{subject}'.")
                ctx.evidence_lines.extend(("call", line) for line in removals)
                return size
            ctx.assume(f"'{subject}' is both grown and reduced inside the loop; its trip count is not bounded by "
                       "its current size alone.")
        return UNK(f"while-loop trip count over '{subject}' depends on runtime mutation")
    if isinstance(test, ast.Compare):
        if (isinstance(test.left, ast.Name) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Gt, ast.GtE))
                and isinstance(test.comparators[0], ast.Constant) and type(test.comparators[0].value) is int
                and test.comparators[0].value >= int(isinstance(test.ops[0], ast.GtE))):
            subject = test.left.id
            writes = [n for s in loop.body for n in ast.walk(s)
                      if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == subject]
            for s in loop.body:
                if not isinstance(s, (ast.AugAssign, ast.Assign, ast.Expr, ast.Pass)):
                    break
                s = _as_augmented(s, subject)
                if len(writes) != 1 or s is None or s.target is not writes[0]:
                    continue
                if not isinstance(s.value, ast.Constant) or type(s.value.value) is not int:
                    continue
                if isinstance(s.op, ast.RShift) and s.value.value >= 1:
                    ctx.assume("Nonnegative integer loop counter with constant-cost arithmetic.")
                    ctx.note(f"Line {s.lineno} shifts '{subject}' right by {s.value.value} on every continuing iteration.")
                    return LOG(ctx.size(subject, measure="magnitude"))
                if isinstance(s.op, ast.FloorDiv) and s.value.value >= 2:
                    ctx.assume("Nonnegative integer loop counter with constant-cost arithmetic.")
                    ctx.note(f"Line {s.lineno} floor-divides '{subject}' by {s.value.value} on every continuing iteration.")
                    return LOG(ctx.size(subject, measure="magnitude"))
                if isinstance(s.op, ast.Sub) and s.value.value > 0:
                    ctx.assume("Nonnegative integer loop counter with constant-cost arithmetic.")
                    return ctx.size(subject, measure="magnitude")
        interval = _interval_halving_trips(loop, ctx)
        if interval is not None:
            return interval
        ranked = _ranking_trips(loop, ctx)
        if ranked is not None:
            return ranked
        return UNK("while-loop trip count depends on a runtime comparison")
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        ranked = _ranking_trips(loop, ctx)
        if ranked is not None:
            return ranked
        return UNK("while-loop trip count depends on a runtime comparison")
    if isinstance(test, ast.Call) and (_call_label(test) or "") in ("len", "bool"):
        return UNK("while-loop progress is not established by a collection length check alone")
    if isinstance(test, ast.UnaryOp):
        return UNK("while-loop trip count depends on runtime state")
    return UNK("while-loop trip count is not statically established")


# --------------------------------------------------------------------------- #
# Recursion
# --------------------------------------------------------------------------- #

def _self_calls(node, name):
    calls = []
    for child in ast.walk(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and child is not node:
            continue
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id == name:
            calls.append(child)
    return calls


def recursion_cost(node, name, ctx):
    """A guarded one-parameter recurrence over fixed-cost integer expressions."""
    if not isinstance(node, ast.FunctionDef) or len(ctx.parameters) != 1 or len(node.body) != 2 or node.decorator_list:
        return None
    parameter, = ctx.parameters
    guard, step = node.body
    if not isinstance(guard, ast.If) or guard.orelse or len(guard.body) != 1 or not isinstance(guard.body[0], ast.Return):
        return None
    test = guard.test
    if (not isinstance(test, ast.Compare) or not isinstance(test.left, ast.Name) or test.left.id != parameter
            or len(test.ops) != 1 or not isinstance(test.ops[0], (ast.Lt, ast.LtE))
            or not isinstance(test.comparators[0], ast.Constant) or type(test.comparators[0].value) is not int):
        return None
    threshold = test.comparators[0].value - int(isinstance(test.ops[0], ast.Lt))
    if threshold < 0 or not isinstance(step, ast.Return):
        return None

    def scalar(expr):
        return ((isinstance(expr, ast.Constant) and type(expr.value) is int)
                or (isinstance(expr, ast.Name) and expr.id == parameter))

    if not scalar(guard.body[0].value):
        return None
    factors, steps = [], []
    pending = [step.value]
    while pending:
        expr = pending.pop()
        if scalar(expr):
            continue
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Add, ast.Sub, ast.Mult)):
            pending.extend([expr.left, expr.right])
            continue
        if (not isinstance(expr, ast.Call) or _call_label(expr) != name or expr.keywords or len(expr.args) != 1):
            return None
        arg = expr.args[0]
        if (not isinstance(arg, ast.BinOp) or not isinstance(arg.left, ast.Name) or arg.left.id != parameter
                or not isinstance(arg.right, ast.Constant) or type(arg.right.value) is not int):
            return None
        if isinstance(arg.op, ast.Sub) and arg.right.value >= 1:
            factors.append("decreasing")
            steps.append(arg.right.value)
        elif isinstance(arg.op, ast.FloorDiv) and arg.right.value >= 2:
            factors.append("dividing")
        else:
            return None
    if not factors:
        return None
    size = ctx.size(parameter, measure="magnitude")
    depth = LOG(size) if set(factors) == {"dividing"} else size
    if len(factors) > 1 and depth != size:
        return None
    ctx.assume("Nonnegative integer input, fixed-cost scalar arithmetic and storage, unchanged function binding.")
    ctx.note(f"The base guard terminates inputs at or below {threshold}. Each remaining frame makes "
             f"{len(factors)} shrinking call(s) with constant local work; depth is bounded by {render(depth)}.")
    if len(factors) == 1:
        return depth, depth
    if set(factors) == {"decreasing"}:
        steps.sort()
        base, exact = _recurrence_base(steps)
        shown = str(int(round(base))) if exact else f"{math.ceil(base * 1000) / 1000:.3f}"
        named = " (the golden ratio, phi)" if sorted(steps) == [1, 2] else ""
        ctx.note(f"T(n) = {' + '.join(f'T(n-{c})' for c in steps)} + O(1): the characteristic equation "
                 f"{' + '.join(f'x^-{c}' for c in steps)} = 1 has largest root x = {base:.4f}{named}, so "
                 f"T(n) = Theta(x^n){'' if exact else f'; the base is shown rounded up to {shown}, an upper bound'}.")
        return ("exponential", shown, size), depth
    ctx.note(f"Mixed decreasing and dividing calls: the call tree is bounded by {len(factors)}^n "
             "(each frame makes that many calls and depth is at most n). This is an upper bound, not a tight one.")
    return ("exponential", len(factors), size), depth


def _recurrence_base(steps):
    """Largest real root x > 1 of sum(x^-c) = 1 for T(n) = sum T(n - c) + O(1)."""
    def excess(x):
        return sum(x ** -c for c in steps) - 1
    low, high = 1.0, float(len(steps))
    if abs(excess(high)) < 1e-12:
        return high, True
    for _ in range(200):
        middle = (low + high) / 2
        if excess(middle) > 0:
            low = middle
        else:
            high = middle
    exact = abs(high - round(high)) < 1e-9 and abs(excess(round(high))) < 1e-12
    return high, exact


def _half_slice(arg, parameter, mid):
    """``p[:mid]``, ``p[0:mid]`` or ``p[mid:]``: each strictly smaller than p once len(p) >= 2."""
    if not (isinstance(arg, ast.Subscript) and isinstance(arg.value, ast.Name) and arg.value.id == parameter
            and isinstance(arg.slice, ast.Slice) and arg.slice.step is None):
        return False
    lower, upper = arg.slice.lower, arg.slice.upper
    is_mid = lambda e: isinstance(e, ast.Name) and e.id == mid
    is_zero = lambda e: e is None or isinstance(e, ast.Constant) and e.value == 0 and type(e.value) is int
    return (is_zero(lower) and is_mid(upper)) or (is_mid(lower) and upper is None)


def _midpoint_of(value, parameter):
    """``len(p) // 2`` or ``len(p) >> 1``."""
    return (isinstance(value, ast.BinOp)
            and ((isinstance(value.op, ast.FloorDiv) and isinstance(value.right, ast.Constant) and value.right.value == 2)
                 or (isinstance(value.op, ast.RShift) and isinstance(value.right, ast.Constant) and value.right.value == 1))
            and isinstance(value.left, ast.Call) and _call_label(value.left) == "len" and len(value.left.args) == 1
            and isinstance(value.left.args[0], ast.Name) and value.left.args[0].id == parameter)


class _SelfCallAsCopy(ast.NodeTransformer):
    """Replace each self-call by a copy of its argument for the local-work pass."""

    def __init__(self, name):
        self.name = name

    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Name) and node.func.id == self.name and len(node.args) == 1:
            return ast.copy_location(ast.Call(func=ast.Name(id="list", ctx=ast.Load()), args=node.args, keywords=[]), node)
        return node


def _poly_log(term):
    """(degree, logs) for n^k log^j n in one dimension, or None."""
    if term[0] == "const":
        return 0, 0
    dims = _dims(term)
    if len(dims) > 1:
        return None
    if term[0] == "add":
        forms = [_poly_log(child) for child in term[1]]
        return None if None in forms else max(forms)
    degree = sum(dims.values())
    return degree, _logs(term)


def divide_and_conquer_cost(node, name, ctx):
    """T(n) = a·T(n/2) + f(n) for recursion on half-slices of one collection parameter.

    Supported shape: a base guard ``if len(p) <= c: return <constant-size>`` with
    c >= 1, a midpoint ``mid = len(p) // 2``, and one or two self-calls on
    ``p[:mid]`` / ``p[mid:]`` outside any loop. Each argument is strictly smaller
    than ``p`` once ``len(p) >= 2``, so the recursion terminates with depth
    log2 n. The local work f(n) is costed by the ordinary engine with each
    self-call replaced by a copy of its argument, which encodes the stated
    assumption that a call returns at most as many elements as it receives.
    The master theorem then gives T(n). The result is conditional on that
    assumption and is labelled so.
    """
    if not isinstance(node, ast.FunctionDef) or node.decorator_list or len(ctx.parameters) != 1:
        return None
    parameter, = ctx.parameters
    body = list(node.body)
    if len(body) < 3:
        return None
    guard = body[0]
    if not (isinstance(guard, ast.If) and not guard.orelse and len(guard.body) == 1 and isinstance(guard.body[0], ast.Return)):
        return None
    test = guard.test
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.left, ast.Call)
            and _call_label(test.left) == "len" and len(test.left.args) == 1
            and isinstance(test.left.args[0], ast.Name) and test.left.args[0].id == parameter
            and isinstance(test.comparators[0], ast.Constant) and type(test.comparators[0].value) is int):
        return None
    limit = test.comparators[0].value - (1 if isinstance(test.ops[0], ast.Lt) else 0)
    if not isinstance(test.ops[0], (ast.Lt, ast.LtE)) or limit < 1:
        return None  # a guard below 1 lets len(p) == 1 recurse on an unshrunk p[0:]
    returned = guard.body[0].value
    if returned is not None and not (isinstance(returned, ast.Constant)
                                     or isinstance(returned, ast.Name) and returned.id == parameter):
        return None
    midpoint = body[1]
    if not (isinstance(midpoint, ast.Assign) and len(midpoint.targets) == 1 and isinstance(midpoint.targets[0], ast.Name)
            and _midpoint_of(midpoint.value, parameter)):
        return None
    mid = midpoint.targets[0].id
    calls = _self_calls(node, name)
    if not calls or len(calls) > 2 or any(not (len(c.args) == 1 and not c.keywords and _half_slice(c.args[0], parameter, mid))
                                          for c in calls):
        return None
    for call in calls:
        parent = getattr(call, "_parent", None)
        while parent is not None and parent is not node:
            if isinstance(parent, (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp,
                                   ast.GeneratorExp, ast.Lambda, ast.If)):
                return None
            parent = getattr(parent, "_parent", None)
    if any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id in (parameter, mid)
           for statement in body[2:] for n in ast.walk(statement)):
        return None
    if _locally_bound_names(node) & {name}:
        return None

    size = ctx.size(parameter)
    rest = ast.Module(body=[_SelfCallAsCopy(name).visit(ast.parse(ast.unparse(statement)).body[0])
                            for statement in body[2:]], type_ignores=[])
    work_node = ast.FunctionDef(name=name + "__local_work", args=node.args, body=rest.body, decorator_list=[], returns=None,
                                type_comment=None, type_params=[]) if "type_params" in ast.FunctionDef._fields else \
        ast.FunctionDef(name=name + "__local_work", args=node.args, body=rest.body, decorator_list=[], returns=None)
    ast.fix_missing_locations(work_node)
    _index_parents(work_node)
    for statement in work_node.body:
        if (isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name)
                and isinstance(statement.value, ast.Call) and _call_label(statement.value) == "list"):
            ctx.dims[statement.targets[0].id] = size
            ctx.kinds[statement.targets[0].id] = "sequence"
    ctx.dims[mid] = UNK("midpoint index is a scalar")
    _bind_local_kinds(work_node, ctx)
    original, ctx.node = ctx.node, work_node   # local sizes are derived over the analysed body
    try:
        local_time = block_cost(work_node.body, ctx)
        local_space, _ = _space(work_node, ctx)
    finally:
        ctx.node = original
    work = _poly_log(local_time) if local_time[0] != "unknown" else None
    storage = _poly_log(local_space) if local_space[0] != "unknown" else None
    if work is None or storage is None:
        return None
    a = len(calls)
    degree, logs = work
    critical = 1 if a == 2 else 0  # log2(a)

    def build(k, j):
        term = C(1)
        for _ in range(k):
            term = MUL(term, size)
        for _ in range(j):
            term = MUL(term, LOG(size))
        return term

    if degree < critical:
        time = build(critical, 0)
        case = "leaf-dominated"
    elif degree == critical:
        time = build(critical, logs + 1)
        case = "balanced"
    else:
        time = build(degree, logs)
        case = "root-dominated"
    depth = LOG(size)
    space = ADD(depth, local_space) if storage[0] >= 1 else depth
    ctx.assume(f"Each recursive call returns at most as many elements as its argument; slicing copies its elements.")
    ctx.note(f"Base guard at line {guard.lineno} stops at length {limit} or less; {a} recursive call(s) on half slices "
             f"of '{parameter}' (line {midpoint.lineno} midpoint), local work O({render(local_time)}). "
             f"Master theorem (a={a}, b=2, {case}): T(n) = O({render(time)}).")
    ctx.note("Auxiliary space: recursion depth log n plus per-frame storage, which halves at each level.")
    return time, space


# --------------------------------------------------------------------------- #
# Structural refinements
# --------------------------------------------------------------------------- #

def _fact_kinds(facts, kind):
    return [fact for fact in facts if fact.kind == kind]


def traversal_refinement(node, facts, ctx):
    """Discharge a worklist bound only when the complete loop is accounted for."""
    adjacency = _fact_kinds(facts, "adjacency_iteration")
    if len(adjacency) != 1 or "traversal_unresolved" in adjacency[0].arguments:
        return None
    loops = [s for s in node.body if isinstance(s, ast.While)]
    if len(loops) != 1:
        return None
    loop = loops[0]
    head = None
    if isinstance(loop.test, ast.Name):
        queue = loop.test.id
    elif (isinstance(loop.test, ast.Compare) and len(loop.test.ops) == 1 and isinstance(loop.test.ops[0], ast.Lt)
          and isinstance(loop.test.left, ast.Name) and isinstance(loop.test.comparators[0], ast.Call)
          and _call_label(loop.test.comparators[0]) == "len" and len(loop.test.comparators[0].args) == 1
          and isinstance(loop.test.comparators[0].args[0], ast.Name)):
        # Index-head worklist: ``while head < len(queue)`` reading queue[head], head += 1.
        head, queue = loop.test.left.id, loop.test.comparators[0].args[0].id
    else:
        return None
    if loop.orelse or len(loop.body) != (2 if head is None else 3):
        return None
    remove, scan = loop.body[0], loop.body[-1]
    if head is None:
        if (not isinstance(remove, ast.Assign) or not isinstance(remove.value, ast.Call)
                or _call_label(remove.value) not in {queue + ".popleft", queue + ".pop"}
                or remove.value.args or remove.value.keywords):
            return None
    else:
        step = loop.body[1]
        if (not isinstance(remove, ast.Assign) or len(remove.targets) != 1 or not isinstance(remove.targets[0], ast.Name)
                or not isinstance(remove.value, ast.Subscript) or not isinstance(remove.value.value, ast.Name)
                or remove.value.value.id != queue or not isinstance(remove.value.slice, ast.Name)
                or remove.value.slice.id != head
                or not (isinstance(step, ast.AugAssign) and isinstance(step.target, ast.Name) and step.target.id == head
                        and isinstance(step.op, ast.Add) and isinstance(step.value, ast.Constant) and step.value.value == 1)):
            return None
    if (not isinstance(scan, ast.For) or not isinstance(scan.target, ast.Name) or scan.orelse
            or len(scan.body) != 1 or not isinstance(scan.body[0], ast.If)):
        return None
    guard = scan.body[0]
    test = guard.test
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and isinstance(test.operand, ast.Compare) \
            and len(test.operand.ops) == 1 and isinstance(test.operand.ops[0], ast.In):
        test = ast.Compare(left=test.operand.left, ops=[ast.NotIn()], comparators=test.operand.comparators)
    if (not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.NotIn)
            or not isinstance(test.left, ast.Name) or test.left.id != scan.target.id
            or not isinstance(test.comparators[0], ast.Name) or guard.orelse or len(guard.body) != 2):
        return None
    seen = test.comparators[0].id
    for stmt, label in zip(guard.body, (seen + ".add", queue + ".append")):
        if (not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call)
                or _call_label(stmt.value) != label or stmt.value.keywords or len(stmt.value.args) != 1
                or not isinstance(stmt.value.args[0], ast.Name) or stmt.value.args[0].id != scan.target.id):
            return None
    # No unrelated work or subsequent mutation may be hidden by this refinement.
    initial = {}
    for stmt in node.body:
        if stmt is loop:
            continue
        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Name) and stmt.value.id == seen:
            continue
        if (not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name)
                or stmt.lineno >= loop.lineno or stmt.targets[0].id in initial):
            return None
        initial[stmt.targets[0].id] = stmt.value
    expected_names = {seen, queue} | ({head} if head else set())
    if set(initial) != expected_names:
        return None
    if head and not (isinstance(initial[head], ast.Constant) and initial[head].value == 0):
        return None
    visited = initial[seen]
    if (isinstance(visited, ast.Call) and _call_label(visited) == "set" and len(visited.args) == 1
            and not visited.keywords and isinstance(visited.args[0], ast.List) and "set" not in ctx.shadowed):
        visited = ast.Set(elts=visited.args[0].elts)
    if not isinstance(visited, ast.Set):
        return None
    initial[seen] = visited
    seed = initial[queue]
    if isinstance(seed, ast.Call) and _call_label(seed) in {"deque", "collections.deque"} and len(seed.args) == 1 and not seed.keywords:
        seed = seed.args[0]
    elif head is None and (_call_label(remove.value) or "").endswith(".popleft"):
        return None
    if (not isinstance(seed, ast.List) or len(seed.elts) != 1 or not isinstance(seed.elts[0], ast.Name)
            or len(initial[seen].elts) != 1 or not isinstance(initial[seen].elts[0], ast.Name)
            or initial[seen].elts[0].id != seed.elts[0].id):
        return None
    ctx.assume("Finite adjacency lists, constant-cost deque operations and expected constant-time hashing of fixed-size vertices.")
    ctx.note("The membership guard adds the neighbor before enqueueing it. Each reachable vertex is queued once and each outgoing adjacency entry is visited once.")
    return "V", "E"


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #

def _locally_bound_names(node):
    """Every name the function itself binds, so a rebound builtin is never trusted.

    ``sorted = lambda v: v`` or a parameter named ``sorted`` must not receive the
    built-in sort cost. Nested function names are included as well; their bodies
    are still summarized through ``Context.functions`` before this check applies.
    Bindings at module level are outside the analysed node and stay a limitation.
    """
    names = set()
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return names
    body = [node.body] if isinstance(node, ast.Lambda) else list(node.body)
    stack = list(body)
    while stack:
        current = stack.pop()
        if isinstance(current, ast.Name) and isinstance(current.ctx, (ast.Store, ast.Del)):
            names.add(current.id)
        elif isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(current.name)
            continue
        elif isinstance(current, (ast.Import, ast.ImportFrom)):
            for alias in current.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(current, (ast.Global, ast.Nonlocal)):
            names.update(current.names)
        elif isinstance(current, ast.ExceptHandler) and current.name:
            names.add(current.name)
        elif isinstance(current, (ast.MatchAs, ast.MatchStar)) and current.name:
            names.add(current.name)
        stack.extend(ast.iter_child_nodes(current))
    return names


def estimate(node, name, facts=(), parameter_annotations=None, language="python"):
    """Return a bounded, auditable complexity record for one function."""
    parameters = {arg.arg: "" for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)} if isinstance(
        node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) else {}
    parameters.update(parameter_annotations or {})
    context = Context(parameters=parameters, shadowed=_locally_bound_names(node) | set(parameters), self_name=name,
                      node=node)
    module = getattr(node, "_analysis_module", None)
    context.functions = {key: value for key, value in resolvable_functions(module).items()
                         if key not in context.shadowed and key != name and value is not node}
    original = node
    node, state_locals, methods = _devirtualise(node, module, context)
    if node is not original:
        context.functions.update(methods)
        context.shadowed = _locally_bound_names(node) | set(parameters)
        context.node = node
    for parameter, annotation in context.parameters.items():
        kind = annotation_kind(annotation)
        if kind:
            context.kinds[parameter] = kind

    if language != "python":
        return {
            "method": METHOD, "status": "unknown", "language": language,
            "time_complexity": None, "space_complexity": None,
            "dimensions": [], "dimension_bindings": {}, "derivation": [],
            "assumptions": [], "evidence_refs": [], "confidence": "none",
            "unknown_reasons": ["Static complexity estimation is implemented for Python in this milestone; "
                                "no bound is claimed for this language."],
            "limitations": list(_LIMITATIONS),
        }

    space_split = []
    try:
        _index_parents(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _bind_local_kinds(node, context)
            _bind_copied_sizes(node, context)
            context.string_accumulators = _string_accumulators(node)
        if isinstance(node, ast.Lambda):
            local_time, provenance = expression_cost(node.body, context), []
        else:
            local_time, provenance = C(1), []
            for statement in node.body:
                cost = statement_cost(statement, context)
                local_time = ADD(local_time, cost)
                provenance.append((statement, cost))
        local_space, space_notes = _space(node, context, space_split)
        for state in state_locals:
            # Instance state lives in this frame for as long as the instance.
            local_space = ADD(local_space, context.size(state))
            space_split.append((context.size(state), False))
    except (RecursionError, ValueError, TypeError, AttributeError) as error:  # pragma: no cover - defensive
        return _unknown_record(f"structural analysis could not be completed ({type(error).__name__})")

    refinement = traversal_refinement(node, facts, context)
    dimensions = list(context.bindings)
    derivation = list(context.derivation)

    if refinement:
        nodes_dim, edges_dim = refinement
        if nodes_dim not in dimensions:
            dimensions.append(nodes_dim)
            context.bindings[nodes_dim] = dict(_GRAPH_BINDINGS)[nodes_dim]
        if edges_dim not in dimensions:
            dimensions.append(edges_dim)
            context.bindings[edges_dim] = dict(_GRAPH_BINDINGS)[edges_dim]
        derivation.append("Local loop algebra leaves the worklist trip count unbounded; the structural guard "
                          "above supplies the bound instead.")
        time_term = ADD(D(nodes_dim), D(edges_dim))
        space_term = local_space if local_space[0] != "unknown" else D(nodes_dim)
        status = "estimated"
        confidence = "medium"
        unknown_reasons = []
    else:
        time_term = local_time
        space_term = local_space
        status = "estimated" if time_term[0] != "unknown" and space_term[0] != "unknown" else (
            "partial" if time_term[0] != "unknown" or space_term[0] != "unknown" else "unknown")
        confidence = ("high" if status == "estimated" and _key(time_term)[0] <= 2 else
                      "medium" if status == "estimated" else "low" if status == "partial" else "none")
        unknown_reasons = list(context.unknown_reasons)
        if time_term[0] == "unknown":
            unknown_reasons.insert(0, "time: " + time_term[1])
        if space_term[0] == "unknown":
            unknown_reasons.insert(0, "space: " + space_term[1])

    conditional = False
    if _self_calls(node, name) and not refinement:
        recurrence = recursion_cost(node, name, context)
        if not recurrence:
            recurrence = divide_and_conquer_cost(node, name, context)
            conditional = recurrence is not None
        if recurrence:
            time_term, space_term = recurrence
            unknown_reasons = []
            derivation = list(context.derivation)
            dimensions = list(context.bindings)
            space_notes = (["Recursion depth log n plus per-frame storage, halving at each level."] if conditional
                           else ["One fixed-size stack frame per active call."])
            status, confidence = "estimated", "low" if conditional else "medium"
        else:
            time_term = UNK("Recursive recurrence and termination are not established")
            space_term = UNK("Recursive stack depth and retained allocations are not established")
            status, confidence = "unknown", "none"
            unknown_reasons.extend([time_term[1], space_term[1]])

    used = _term_dims(time_term) | _term_dims(space_term)
    bindings = {dim: label for dim, label in context.bindings.items() if dim in used}
    if not refinement and not _self_calls(node, name) and time_term[0] != "unknown":
        derivation.extend(_provenance_notes(provenance, bindings, context))
    dimensions = [dim for dim in dimensions if dim in used]
    record = {
        "method": METHOD, "status": status, "language": language,
        "time_complexity": big_o(time_term), "space_complexity": big_o(space_term),
        "dimensions": dimensions, "dimension_bindings": bindings,
        "derivation": derivation, "space_derivation": space_notes,
        "assumptions": list(context.assumptions), "evidence_refs": [],
        "evidence_lines": list(dict.fromkeys(context.evidence_lines)),
        "confidence": confidence, "unknown_reasons": list(dict.fromkeys(unknown_reasons)),
        "limitations": list(_LIMITATIONS),
    }
    split_terms = space_split
    if (split_terms is not None and not refinement and not _self_calls(node, name)
            and space_term[0] != "unknown" and all(term[0] != "unknown" for term, _ in split_terms)):
        output = [term for term, is_output in split_terms if is_output]
        auxiliary = [term for term, is_output in split_terms if not is_output]
        record["space_breakdown"] = {"output": big_o(ADD(*output)) if output else "O(1)",
                                     "auxiliary": big_o(ADD(*auxiliary)) if auxiliary else "O(1)",
                                     "basis": SPACE_SPLIT_BASIS}
    if conditional:
        record["conditional"] = True
        record["conditional_on"] = ["Each recursive call returns at most as many elements as its argument."]
    if not record["time_complexity"]:
        record["time_complexity_reason"] = time_term[1] if time_term[0] == "unknown" else None
    if not record["space_complexity"]:
        record["space_complexity_reason"] = space_term[1] if space_term[0] == "unknown" else None
    return record


def _provenance_notes(provenance, bindings, ctx):
    """Which source lines contribute each non-constant part of the time bound, and
    which parameters introduce no dimension (so no term is invented for them)."""
    notes = []
    for statement, cost in provenance:
        if cost[0] == "unknown" or not _term_dims(cost):
            continue
        start, end = statement.lineno, getattr(statement, "end_lineno", statement.lineno) or statement.lineno
        where = f"Line {start} contributes" if start == end else f"Lines {start}-{end} contribute"
        notes.append(f"Term provenance: {where} {big_o(cost)}.")
    roots = {_root_name(label) for label in bindings.values()}
    for parameter in ctx.parameters:
        if parameter in ("self", "cls") or parameter in roots:
            continue
        notes.append(f"Excluded dimension: parameter '{parameter}' controls no analysed operation, "
                     f"so it introduces no term.")
    return notes


def _root_name(label):
    text = str(label)
    for index, char in enumerate(text):
        if not (char.isalnum() or char == "_"):
            return text[:index]
    return text


_GRAPH_BINDINGS = (
    ("V", "distinct elements reachable through the iterated adjacency structure"),
    ("E", "adjacency entries examined across the expanded elements"),
)


def _term_dims(term):
    """Every dimension a bound actually mentions; a binding for any other is spurious."""
    found = set()
    stack = [term]
    while stack:
        current = stack.pop()
        if isinstance(current, tuple):
            if len(current) == 2 and current[0] == "dim":
                found.add(current[1])
            else:
                stack.extend(item for item in current if isinstance(item, (tuple, list)))
        elif isinstance(current, list):
            stack.extend(current)
    return found


def _unknown_record(reason):
    return {
        "method": METHOD, "status": "unknown", "language": "python",
        "time_complexity": None, "space_complexity": None,
        "dimensions": [], "dimension_bindings": {}, "derivation": [],
        "space_derivation": [], "assumptions": [], "evidence_refs": [],
        "evidence_lines": [], "confidence": "none", "unknown_reasons": [reason],
        "limitations": list(_LIMITATIONS),
    }


SPACE_SPLIT_BASIS = ("Output space counts allocations that are returned directly or bound to a name that is "
                     "assigned once and returned; everything else, including temporary copies, is auxiliary. "
                     "Aliases of the returned value are not tracked.")


def _returned_sites(node):
    names, nodes = set(), set()
    body = list(node.body) if not isinstance(node, ast.Lambda) else []
    if isinstance(node, ast.Lambda):
        nodes.add(id(node.body))
    stores = {}
    for child in ast.walk(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)) and child is not node:
            continue
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
            stores[child.id] = stores.get(child.id, 0) + 1
    for statement in body:
        for child in ast.walk(statement):
            if isinstance(child, ast.Return) and child.value is not None:
                nodes.add(id(child.value))
                if isinstance(child.value, ast.Name):
                    names.add(child.value.id)
    return {name for name in names if stores.get(name) == 1}, nodes


def _is_output(site, names, nodes):
    if id(site) in nodes:
        return True
    # A keyed or indexed store into the returned container (``memo[k] = v``).
    stored = site.targets if isinstance(site, ast.Assign) else [site.target] if isinstance(
        site, (ast.AugAssign, ast.AnnAssign)) else []
    if any(isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in names for t in stored):
        return True
    if (isinstance(site, ast.Subscript) and isinstance(site.ctx, ast.Store) and isinstance(site.value, ast.Name)
            and site.value.id in names):
        return True
    if (isinstance(site, ast.Call) and isinstance(site.func, ast.Attribute) and isinstance(site.func.value, ast.Name)
            and site.func.value.id in names):
        return True
    parent = getattr(site, "_parent", None)
    targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target] if isinstance(
        parent, ast.AnnAssign) else []
    return any(isinstance(target, ast.Name) and target.id in names for target in targets)


def _space(node, ctx, split=None):
    """Auxiliary space: collections that grow, plus any recursion depth.

    With ``split`` (a list), each charged term is also appended as (term, is_output).
    """
    terms = []
    notes = []
    returned_names, returned_nodes = _returned_sites(node) if split is not None else (set(), set())

    def charge(term, site):
        terms.append(term)
        if split is not None:
            split.append((term, site is not None and _is_output(site, returned_names, returned_nodes)))

    body = list(node.body) if not isinstance(node, ast.Lambda) else [node.body]
    stack = [(child, ()) for child in reversed(body)]
    seen = set()
    while stack:
        current, loops = stack.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and current is not node:
            continue
        if isinstance(current, ast.Lambda) and current is not node:
            continue
        if isinstance(current, (ast.For, ast.AsyncFor, ast.While)):
            trips = while_trips(current, ctx) if isinstance(current, ast.While) else iteration_trips(current.iter, ctx)
            stack.extend((child, loops + (trips,)) for child in reversed(list(current.body)))
            stack.extend((child, loops) for child in reversed(list(getattr(current, "orelse", None) or [])))
            continue
        if isinstance(current, (ast.If, ast.Try, ast.TryStar if hasattr(ast, "TryStar") else ast.Try,
                                ast.With, ast.AsyncWith, ast.Match)):
            for field_name in ("body", "orelse", "finalbody"):
                stack.extend((child, loops) for child in reversed(list(getattr(current, field_name, None) or [])))
            for handler in getattr(current, "handlers", None) or []:
                stack.extend((child, loops) for child in reversed(handler.body))
            if isinstance(current, ast.Match):
                for case in current.cases:
                    stack.extend((child, loops) for child in reversed(case.body))
            continue
        if loops and _concatenation_target(current) in ctx.string_accumulators:
            charge(UNK(STRING_CONCATENATION), None)
            notes.append(f"String accumulation at line {current.lineno}: {STRING_CONCATENATION}")
            continue
        growth = _growth_term(current, ctx)
        if growth is not None and id(current) not in seen:
            seen.add(id(current))
            term = growth
            for trips in reversed(loops):
                term = MUL(trips, term) if trips[0] != "unknown" else UNK(trips[1])
            charge(term, current)
            notes.append(f"Collection growth at line {getattr(current, 'lineno', '?')} contributes "
                         f"{render(term) if term[0] != 'unknown' else 'an unknown amount'} of auxiliary space.")
        allocation = None
        if isinstance(current, ast.Subscript) and isinstance(current.slice, ast.Slice):
            allocation = collection_size(current.value, ctx)
            notes.append(f"Copied slice at line {current.lineno} includes storage for the resulting list.")
        if isinstance(current, ast.BinOp) and isinstance(current.op, ast.Mult):
            for value, count in ((current.left, current.right), (current.right, current.left)):
                if isinstance(value, (ast.List, ast.Tuple)):
                    allocation = MUL(collection_size(value, ctx), collection_size(count, ctx))
                    break
        if (isinstance(current, ast.Call) and isinstance(current.func, ast.Name)
                and current.func.id in ctx.functions):
            callee_space = _call_summary(current, ctx)[1]
            if callee_space != C(1):
                # A summary's allocation may be returned and retained, so it is charged per call.
                for trips in loops:
                    callee_space = MUL(trips, callee_space) if trips[0] != "unknown" else UNK(trips[1])
                charge(callee_space, current)
                notes.append(f"Call at line {current.lineno} to '{current.func.id}' allocates "
                             f"{render(callee_space) if callee_space[0] != 'unknown' else 'an unknown amount'}.")
        opaque = _opaque_callee(current, ctx)
        if opaque:
            charge(UNK(f"call to '{opaque}' at line {current.lineno} may allocate an unknown amount"), None)
        copied = _materialized_copy(current, ctx)
        if copied is not None:
            allocation = copied
            notes.append(f"Call at line {current.lineno} materializes a new collection of that size.")
        if isinstance(current, (ast.ListComp, ast.SetComp, ast.DictComp)):
            allocation = collection_size(current, ctx)
            notes.append(f"Comprehension at line {current.lineno} materializes at most one entry per generator tuple.")
        if allocation is not None:
            for trips in loops:
                allocation = MUL(trips, allocation)
            charge(allocation, current)
        if isinstance(current, (ast.List, ast.Set, ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp)):
            parent = getattr(current, "_parent", None)
            # An assigned or argument literal is already counted through its trips.
            if not (isinstance(parent, (ast.Assign, ast.AnnAssign, ast.NamedExpr))
                    or isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute)):
                charge(C(1), None)
        if isinstance(current, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            # Allocations inside the element run once per generated tuple.
            cardinality = C(1)
            for generator in current.generators:
                cardinality = MUL(cardinality, iteration_trips(generator.iter, ctx))
            inner = loops + (cardinality,)
            elements = [current.key, current.value] if isinstance(current, ast.DictComp) else [current.elt]
            stack.extend((child, inner) for child in reversed(elements))
            for generator in reversed(current.generators):
                stack.append((generator.iter, loops))
                stack.extend((condition, inner) for condition in generator.ifs)
            continue
        stack.extend((child, loops) for child in reversed(list(ast.iter_child_nodes(current)))
                     if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)))
    if not terms:
        return C(1), notes
    return ADD(*terms), notes


def _opaque_callee(current, ctx):
    """Name of a call whose body is not visible: a parameter, a rebound local, or a
    method of a parameter/local with no established built-in collection type."""
    if not isinstance(current, ast.Call):
        return None
    func = current.func
    if isinstance(func, ast.Name):
        if func.id in ctx.functions or func.id == ctx.self_name:
            return None
        if func.id in ctx.parameters or func.id in ctx.shadowed:
            return func.id
        # A free name that is not a builtin resolves to code whose body is not visible.
        return None if func.id in _BUILTIN_NAMES else func.id
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        receiver = func.value.id
        if receiver in ctx.kinds:
            return None
        if receiver in ctx.parameters or receiver in ctx.shadowed:
            return f"{receiver}.{func.attr}"
    elif isinstance(func, ast.Attribute):
        # A method on a literal or computed value ('sep'.join, f(x).items) has no
        # established collection kind or allocation model.
        return ast.unparse(func)
    return None


_BUILTIN_NAMES = frozenset(dir(builtins))
_MATERIALIZING_BUILTINS = frozenset({"list", "set", "tuple", "frozenset", "sorted", "dict"})


def _materialized_copy(current, ctx):
    """Storage for ``sorted(xs)``, ``list(xs)`` or ``xs.copy()`` of a known size.

    Lazy iterators (``reversed``, ``enumerate``) allocate nothing here. A
    rebound or parameter name is not trusted as the builtin. An unknown size
    stays out of the bound, as before, rather than being invented.
    """
    if not isinstance(current, ast.Call):
        return None
    func = current.func
    if isinstance(func, ast.Name):
        if (func.id not in _MATERIALIZING_BUILTINS or func.id in ctx.shadowed
                or func.id in ctx.parameters or not current.args):
            return None
        size = collection_size(current.args[0], ctx)
    elif isinstance(func, ast.Attribute) and func.attr == "copy" and not current.args:
        size = collection_size(func.value, ctx)
    else:
        return None
    return size if size[0] in ("dim", "mul", "pow") else None


def _growth_term(current, ctx):
    if (isinstance(current, ast.Subscript) and isinstance(current.ctx, ast.Store)
            and isinstance(current.value, ast.Name) and ctx.kinds.get(current.value.id) == "mapping"):
        return C(1)  # a keyed store adds at most one entry to a local mapping
    if not isinstance(current, ast.Call) or not isinstance(current.func, ast.Attribute):
        return None
    receiver = current.func.value
    if (current.func.attr == "heappush" and _call_label(current) == "heapq.heappush" and ctx.heap_module
            and current.args and isinstance(current.args[0], ast.Name)):
        return C(1)  # heappush adds one entry to the heap list it is given
    if not isinstance(receiver, ast.Name) or current.func.attr not in _GROWING_METHODS:
        return None
    if current.func.attr in ("extend", "update"):
        argument = current.args[0] if current.args else None
        if argument is None:
            return C(1)
        size = collection_size(argument, ctx)
        return size if size[0] != "unknown" else UNK(f"growth by '{current.func.attr}' at line {current.lineno} "
                                                       f"adds an unknown number of entries")
    return C(1)  # insert adds one entry
