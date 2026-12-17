"""Exact element counting for recursive results (size conservation).

``conserving_param(module, qualified)`` returns the index of a list parameter ``p`` for
which every return of the function provably holds at most ``|p|`` elements, assuming
(induction hypothesis) that each recursive call returns at most as many elements as its
argument at that index. Without it a recursive result is unsized and divide-and-conquer
functions that merge their recursive results (merge sort) cannot be bounded.

The asymptotic algebra drops constant factors, which would make the induction unsound
(a body returning 2·|p| elements compounds to n^2 over log n levels), so this module
counts with exact integer linear forms. Atoms are non-negative: list lengths ``#name``,
loop counters starting at 0 and ``len(x) // k`` midpoints. Any statement outside the
small supported subset fails the proof, and the caller then keeps the result unsized.
"""

from __future__ import annotations

from itertools import count

from .ir import walk

MAX_PATHS = 64
MAX_HELPER_DEPTH = 3


class _Fail(Exception):
    pass


def _add(*forms):
    out = {}
    for form in forms:
        for atom, coef in form.items():
            out[atom] = out.get(atom, 0) + coef
    return {a: c for a, c in out.items() if c}


def _scale(form, k):
    return {a: c * k for a, c in form.items()}


def _const(value):
    return {"": value} if value else {}


class _State:
    def __init__(self):
        self.lists = {}   # name -> upper-bound form of its length, or None for a parameter atom
        self.owned = set()  # lists created here from literals: the only ones that may grow
        self.ints = {}    # name -> exact value form
        self.facts = {}   # int atom -> list name with atom <= #list

    def copy(self):
        other = _State()
        other.lists, other.owned = dict(self.lists), set(self.owned)
        other.ints, other.facts = dict(self.ints), dict(self.facts)
        return other


class _Prover:
    def __init__(self, module, target, index, helpers_stack=()):
        self.module = module
        self.language = module["language"]
        self.functions = module["functions"]
        self.target = target
        self.index = index
        self.stack = helpers_stack
        self.fresh = count()

    # ------------------------------------------------------------ names
    def builtin(self, name, function):
        hidden = set(function.get("locals") or []) | {p["name"] for p in function.get("params") or []}
        hidden |= set(self.module.get("module_bindings") or []) | set(self.functions)
        return name not in hidden

    def list_name(self, node, st):
        if node.get("k") == "name" and node["name"] in st.lists:
            return node["name"]
        raise _Fail

    def length_of(self, node, st, function):
        """``len(x)`` / ``x.length`` for a known list ``x``; None for anything else."""
        if self.language == "python":
            if node.get("k") == "call" and (node.get("callee") or {}).get("name") == "len" \
                    and (node["callee"].get("k") == "name") and self.builtin("len", function) \
                    and len(node.get("args") or []) == 1 and not node.get("kwargs"):
                arg = node["args"][0]
                return arg["name"] if arg.get("k") == "name" and arg["name"] in st.lists else None
            return None
        if node.get("k") == "attr" and node.get("attr") == "length":
            obj = node.get("object") or {}
            return obj["name"] if obj.get("k") == "name" and obj["name"] in st.lists else None
        return None

    # ------------------------------------------------------------ expressions
    def int_value(self, node, st):
        if node is None:
            return None
        if node.get("k") == "const" and node.get("type") == "int" and isinstance(node.get("value"), int) \
                and node["value"] >= 0:
            return _const(node["value"])
        if node.get("k") == "name" and node["name"] in st.ints:
            return st.ints[node["name"]]
        raise _Fail

    def midpoint(self, node, st, function):
        """``len(x) // k`` or ``Math.floor(x.length / k)`` with k >= 1: an atom bounded by ``#x``."""
        if self.language == "python":
            if node.get("k") == "binop" and node.get("op") == "//":
                source, divisor = self.length_of(node.get("left") or {}, st, function), node.get("right") or {}
            else:
                return None
        else:
            callee = node.get("callee") or {}
            if not (node.get("k") == "call" and callee.get("k") == "attr" and callee.get("attr") == "floor"
                    and (callee.get("object") or {}).get("name") == "Math" and self.builtin("Math", function)
                    and len(node.get("args") or []) == 1):
                return None
            inner = node["args"][0]
            if inner.get("k") != "binop" or inner.get("op") != "/":
                return None
            source, divisor = self.length_of(inner.get("left") or {}, st, function), inner.get("right") or {}
        if source is None or divisor.get("k") != "const" or not isinstance(divisor.get("value"), int) \
                or divisor["value"] < 1:
            return None
        atom = f"mid{next(self.fresh)}"
        st.facts[atom] = source
        return {atom: 1}

    def slice_size(self, name, lower, upper, st):
        lo = self.int_value(lower, st) if lower is not None else None
        hi = self.int_value(upper, st) if upper is not None else None
        if hi is not None:
            return hi  # min(hi, #x) - lo <= hi for non-negative lo and hi
        if lo is None or not lo:
            return {f"#{name}": 1}
        atoms = [a for a in lo if a]
        # max(0, #x - lo) equals #x - lo only when lo <= #x is known.
        if len(lo) == 1 and len(atoms) == 1 and lo[atoms[0]] == 1 and st.facts.get(atoms[0]) == name:
            return _add({f"#{name}": 1}, _scale(lo, -1))
        raise _Fail

    def size(self, node, st, function):
        kind = node.get("k")
        if kind == "name":
            if node["name"] in st.lists:
                return {f"#{node['name']}": 1}
            raise _Fail
        if kind == "collection" and node.get("ctype") == "list":
            if any(item.get("k") == "spread" for item in node.get("items") or []):
                raise _Fail
            return _const(len(node.get("items") or []))
        if kind == "slice" and self.language == "python" and node.get("step") is None:
            return self.slice_size(self.list_name(node.get("object") or {}, st), node.get("lower"), node.get("upper"), st)
        if kind == "binop" and node.get("op") == "+" and self.language == "python":
            return _add(self.size(node["left"], st, function), self.size(node["right"], st, function))
        if kind != "call" or node.get("kwargs"):
            raise _Fail
        callee, args = node.get("callee") or {}, node.get("args") or []
        if any(arg.get("k") == "spread" for arg in args):
            raise _Fail
        if callee.get("k") == "attr" and self.language != "python":
            obj = callee.get("object") or {}
            if callee.get("attr") == "slice" and obj.get("k") == "name" and len(args) <= 2:
                return self.slice_size(self.list_name(obj, st), args[0] if args else None,
                                       args[1] if len(args) > 1 else None, st)
            if callee.get("attr") == "concat":
                return _add(self.size(obj, st, function), *(self.size(arg, st, function) for arg in args))
            raise _Fail
        if callee.get("k") != "name" or callee["name"] not in self.functions:
            raise _Fail
        name = callee["name"]
        if name == self.target:
            if self.stack or self.index >= len(args):
                raise _Fail  # a helper calling back into the target is outside the induction
            return self.size(args[self.index], st, function)  # induction hypothesis
        helper = self.functions[name]
        if name in self.stack or len(self.stack) >= MAX_HELPER_DEPTH or helper.get("class_name") \
                or helper.get("decorators") or len(args) != len(helper.get("params") or []):
            raise _Fail
        bound = _Prover(self.module, self.target, self.index, (*self.stack, name)).return_bound(name)
        params = [p["name"] for p in helper["params"]]
        out = _const(bound.get("", 0))
        for atom, coef in bound.items():
            if atom:
                out = _add(out, _scale(self.size(args[params.index(atom[1:])], st, function), coef))
        return out

    # ------------------------------------------------------------ statements
    def block(self, statements, st, function, returns):
        """Process statements; True when every path through them has returned."""
        for stmt in statements:
            kind = stmt.get("s")
            if kind == "return":
                if stmt.get("value") is None:
                    raise _Fail
                returns.append(self.expand(self.size(stmt["value"], st, function), st))
                return True
            if kind == "if":
                self.pure(stmt.get("test"), function)
                then_done = self.block(stmt.get("then") or [], st.copy(), function, returns)
                else_done = self.block(stmt.get("else") or [], st.copy(), function, returns) if stmt.get("else") else False
                if not then_done:
                    raise _Fail  # merging two continuing states would need a join; not supported
                if else_done:
                    return True
                continue
            if kind == "assign":
                self.assign(stmt, st, function)
            elif kind == "expr":
                self.grow(stmt.get("value") or {}, st, function, outside_loop=True)
            elif kind == "while":
                self.loop(stmt, st, function)
            else:
                raise _Fail
        return False

    def pure(self, node, function):
        """Conditions may read but must not call anything that could mutate a list."""
        found = []
        walk([node], lambda n: found.append(n) if n.get("k") in ("call", "new", "unknown", "lambda", "comprehension") else None)
        for call in found:
            callee = call.get("callee") or {}
            if not (call.get("k") == "call" and callee.get("k") == "name" and callee.get("name") == "len"
                    and self.language == "python" and self.builtin("len", function)):
                raise _Fail

    def assign(self, stmt, st, function):
        targets, value = stmt.get("targets") or [], stmt.get("value") or {}
        if stmt.get("op") or not targets or any(t.get("k") != "name" for t in targets):
            raise _Fail
        names = [t["name"] for t in targets]
        if any(n in st.lists or n in st.ints for n in names):
            raise _Fail  # rebinding would invalidate forms that mention the old binding
        if value.get("k") == "const":
            form = self.int_value(value, st)
            for name in names:
                st.ints[name] = form
            return
        if len(names) != 1:
            raise _Fail
        mid = self.midpoint(value, st, function)
        if mid is not None:
            st.ints[names[0]] = mid
            return
        if value.get("k") == "name":
            raise _Fail  # an alias could grow the list behind the counted name
        st.lists[names[0]] = self.size(value, st, function)
        if value.get("k") == "collection":
            st.owned.add(names[0])

    def grow(self, node, st, function, outside_loop):
        """``out.append(x)`` / ``out.push(x)`` (+1) and ``out.extend(s)`` / ``out.push(...s)`` (+|s|)."""
        callee, args = node.get("callee") or {}, node.get("args") or []
        obj = callee.get("object") or {}
        if node.get("k") != "call" or callee.get("k") != "attr" or obj.get("k") != "name" \
                or obj["name"] not in st.owned or node.get("kwargs") or len(args) != 1:
            raise _Fail
        method, arg = callee.get("attr"), args[0]
        single = {"python": "append"}.get(self.language, "push")
        if method == single and arg.get("k") != "spread":
            self.pure(arg, function)
            return obj["name"], _const(1)
        if not outside_loop:
            raise _Fail
        if (method == "extend" and self.language == "python") or (method == "push" and arg.get("k") == "spread"):
            source = arg.get("value") if arg.get("k") == "spread" else arg
            added = self.size(source, st, function)
            st.lists[obj["name"]] = _add(st.lists[obj["name"]], added)
            return obj["name"], added
        raise _Fail

    def loop(self, stmt, st, function):
        """``while c1 < len(x1) and ...`` whose every path appends at most as often as it advances."""
        if stmt.get("update") or stmt.get("else"):
            raise _Fail
        test = stmt.get("test") or {}
        compares = test.get("values") if test.get("k") == "bool" and test.get("op") == "and" else [test]
        guards = {}
        for compare in compares:
            left = compare.get("left") or {}
            if compare.get("k") != "compare" or compare.get("op") != "<" or left.get("k") != "name" \
                    or st.ints.get(left["name"]) != {} or left["name"] in guards:
                raise _Fail  # each counter must start at exactly 0
            measured = self.length_of(compare.get("right") or {}, st, function)
            if measured is None:
                raise _Fail
            guards[left["name"]] = measured
        paths = self.paths(stmt.get("body") or [], st, set(guards), set(guards.values()), function)
        for increments, appends in paths:
            if any(n > 1 for n in increments.values()):
                raise _Fail
            if any(n > sum(increments.values()) for n in appends.values()):
                raise _Fail
        appended = {name for _, appends in paths for name in appends}
        atoms = {}
        for counter, measured in guards.items():
            atom = f"{counter}{next(self.fresh)}"
            st.ints[counter] = {atom: 1}
            st.facts[atom] = measured  # c < #x held before each +1, so c <= #x afterwards
            atoms[atom] = 1
        for name in appended:
            st.lists[name] = _add(st.lists[name], atoms)

    def paths(self, statements, st, counters, frozen, function):
        result = [({}, {})]
        for stmt in statements:
            kind = stmt.get("s")
            if kind == "if":
                self.pure(stmt.get("test"), function)
                branches = self.paths(stmt.get("then") or [], st, counters, frozen, function) \
                    + self.paths(stmt.get("else") or [], st, counters, frozen, function)
            elif kind == "expr":
                name, _ = self.grow(stmt.get("value") or {}, st, function, outside_loop=False)
                if name in frozen:
                    raise _Fail
                branches = [({}, {name: 1})]
            elif kind == "assign" and stmt.get("op") == "+" and len(stmt.get("targets") or []) == 1 \
                    and stmt["targets"][0].get("name") in counters \
                    and (stmt.get("value") or {}).get("k") == "const" and stmt["value"].get("value") == 1:
                branches = [({stmt["targets"][0]["name"]: 1}, {})]
            else:
                raise _Fail
            result = [(_add(a[0], b[0]), _add(a[1], b[1])) for a in result for b in branches]
            if len(result) > MAX_PATHS:
                raise _Fail
        return result

    # ------------------------------------------------------------ result
    def expand(self, form, st):
        """Replace list and midpoint atoms by their upper bounds until only parameter atoms remain."""
        params = {f"#{p}" for p, bound in st.lists.items() if bound is None}
        for _ in range(32):
            changed = False
            for atom, coef in list(form.items()):
                if not atom or atom in params:
                    continue
                if atom.startswith("#"):
                    if coef < 0:
                        raise _Fail
                    form = _add({a: c for a, c in form.items() if a != atom}, _scale(st.lists[atom[1:]], coef))
                    changed = True
                elif coef > 0 and atom in st.facts:
                    form = _add({a: c for a, c in form.items() if a != atom}, {f"#{st.facts[atom]}": coef})
                    changed = True
            if not changed:
                break
        # Remaining counters/midpoints are non-negative, so dropping negative terms keeps an upper bound.
        if any(c > 0 for a, c in form.items() if a and a not in params):
            raise _Fail
        return {a: c for a, c in form.items() if not a or a in params}

    def return_bound(self, qualified):
        function = self.functions[qualified]
        st = _State()
        for param in function.get("params") or []:
            if param.get("rest") or param.get("default") is not None:
                raise _Fail
            st.lists[param["name"]] = None
        returns = []
        if not self.block(function.get("body") or [], st, function, returns) or not returns:
            raise _Fail
        # Each form was expanded in the state where it returned; a pointwise maximum of
        # non-negative forms bounds every return.
        bound = {}
        for form in returns:
            for atom, coef in form.items():
                bound[atom] = max(bound.get(atom, 0), coef)
        return bound


def conserving_param(module, qualified):
    function = module["functions"].get(qualified) or {}
    if function.get("class_name") or function.get("decorators"):
        return None
    for index, param in enumerate(function.get("params") or []):
        try:
            bound = _Prover(module, qualified, index).return_bound(qualified)
        except (_Fail, KeyError, ValueError, TypeError, AttributeError, RecursionError):
            continue
        if bound.get("", 0) <= 0 and set(bound) <= {"", f"#{param['name']}"} and bound.get(f"#{param['name']}", 0) <= 1:
            return index
    return None
