"""Trusted library cost models (documented assumptions, not algorithm rules).

Each model describes a *language runtime operation* (``list.sort``, ``Set.has``)
with its documented bound. A model applies only when the receiver kind or the
builtin binding has been resolved; an unresolved receiver never matches by name.

Entry fields:
  cost:    "1" | "k" (receiver size) | "a0" (first arg size) | "klogk" | "logk"
           | "k+a0" | "a0loga0" | "cb" (k × callback cost)
  alloc:   None | "k" | "a0" | "result"   (auxiliary memory created)
  grows:   receiver grows by one element ("one") or by first arg size ("a0")
  shrinks: receiver loses one element
  case:    "worst" | "expected" | "amortized"
  result:  kind of returned value
  note:    assumption text shown in the report
"""

HASH = "Hash-based containers are assumed to have expected O(1) operations (worst case is linear under collisions)."
SORT = "Comparison sort uses O(k log k) comparisons in the worst case (CPython/V8 TimSort); auxiliary memory is implementation-dependent, up to O(k)."
HEAP = "Binary-heap push/pop on k elements cost O(log k)."

PY_BUILTINS = {
    "len": {"cost": "1", "result": "int_size"},
    "range": {"cost": "1", "result": "range"},
    "enumerate": {"cost": "1", "result": "lazy_a0"},
    "zip": {"cost": "1", "result": "lazy_a0"},
    "reversed": {"cost": "1", "result": "lazy_a0"},
    "iter": {"cost": "1", "result": "lazy_a0"},
    "sorted": {"cost": "a0loga0", "alloc": "a0", "result": "list_a0", "case": "worst", "note": SORT},
    "list": {"cost": "a0", "alloc": "a0", "result": "list_a0"},
    "tuple": {"cost": "a0", "alloc": "a0", "result": "tuple_a0"},
    "set": {"cost": "a0", "alloc": "a0", "result": "set_a0", "case": "expected", "note": HASH},
    "frozenset": {"cost": "a0", "alloc": "a0", "result": "set_a0", "case": "expected", "note": HASH},
    "dict": {"cost": "a0", "alloc": "a0", "result": "dict_a0", "case": "expected", "note": HASH},
    "sum": {"cost": "a0", "result": "scalar"},
    "min": {"cost": "a0", "result": "scalar_elem"},
    "max": {"cost": "a0", "result": "scalar_elem"},
    "any": {"cost": "a0", "result": "scalar"},
    "all": {"cost": "a0", "result": "scalar"},
    "abs": {"cost": "1", "result": "scalar"},
    "int": {"cost": "1", "result": "scalar"},
    "float": {"cost": "1", "result": "scalar"},
    "bool": {"cost": "1", "result": "scalar"},
    "isinstance": {"cost": "1", "result": "scalar"},
    "divmod": {"cost": "1", "result": "scalar"},
    "pow": {"cost": "1", "result": "scalar"},
    "round": {"cost": "1", "result": "scalar"},
    "print": {"cost": "1", "result": "scalar"},
}

PY_MODULES = {
    "heapq.heappush": {"cost": "logk0", "grows0": "one", "case": "worst", "note": HEAP, "result": "scalar"},
    "heapq.heappop": {"cost": "logk0", "shrinks0": True, "case": "worst", "note": HEAP, "result": "scalar_elem0"},
    "heapq.heapreplace": {"cost": "logk0", "case": "worst", "note": HEAP, "result": "scalar_elem0"},
    "heapq.heappushpop": {"cost": "logk0", "case": "worst", "note": HEAP, "result": "scalar_elem0"},
    "heapq.heapify": {"cost": "a0", "case": "worst", "note": HEAP, "result": "scalar"},
    "bisect.bisect_left": {"cost": "logk0", "result": "scalar"},
    "bisect.bisect_right": {"cost": "logk0", "result": "scalar"},
    "bisect.bisect": {"cost": "logk0", "result": "scalar"},
    "bisect.insort": {"cost": "a0", "grows0": "one", "result": "scalar"},
    "math.floor": {"cost": "1", "result": "scalar"},
    "math.ceil": {"cost": "1", "result": "scalar"},
    "math.sqrt": {"cost": "1", "result": "scalar"},
    "math.log": {"cost": "1", "result": "scalar"},
    "math.log2": {"cost": "1", "result": "scalar"},
    "math.inf": {"cost": "1", "result": "scalar"},
    "collections.deque": {"cost": "a0", "alloc": "a0", "result": "deque_a0"},
    "collections.defaultdict": {"cost": "1", "result": "dict_empty", "case": "expected", "note": HASH},
    "collections.Counter": {"cost": "a0", "alloc": "a0", "result": "dict_a0", "case": "expected", "note": HASH},
    "collections.OrderedDict": {"cost": "a0", "alloc": "a0", "result": "dict_a0", "case": "expected", "note": HASH},
}

PY_METHODS = {
    "list": {
        "append": {"cost": "1", "grows": "one", "case": "amortized", "note": "list.append is amortized O(1)."},
        "pop": {"cost": "pop", "shrinks": True, "result": "elem"},
        "insert": {"cost": "k", "grows": "one"},
        "extend": {"cost": "a0", "grows": "a0"},
        "sort": {"cost": "klogk", "alloc": "k", "case": "worst", "note": SORT, "space_conditional": True},
        "copy": {"cost": "k", "alloc": "k", "result": "same_k"},
        "index": {"cost": "k"}, "count": {"cost": "k"}, "remove": {"cost": "k", "shrinks": True},
        "reverse": {"cost": "k"}, "clear": {"cost": "k", "shrinks": True},
    },
    "set": {
        "add": {"cost": "1", "grows": "one", "case": "expected", "note": HASH},
        "discard": {"cost": "1", "shrinks": True, "case": "expected", "note": HASH},
        "remove": {"cost": "1", "shrinks": True, "case": "expected", "note": HASH},
        "pop": {"cost": "1", "shrinks": True, "result": "elem"},
        "update": {"cost": "a0", "grows": "a0", "case": "expected", "note": HASH},
        "union": {"cost": "k+a0", "alloc": "k+a0", "result": "set_k"},
        "intersection": {"cost": "k+a0", "alloc": "k", "result": "set_k"},
        "difference": {"cost": "k+a0", "alloc": "k", "result": "set_k"},
        "copy": {"cost": "k", "alloc": "k", "result": "same_k"},
        "issubset": {"cost": "k"}, "clear": {"cost": "k", "shrinks": True},
    },
    "dict": {
        "get": {"cost": "1", "case": "expected", "note": HASH, "result": "value"},
        "setdefault": {"cost": "1", "grows": "one", "case": "expected", "note": HASH, "result": "value"},
        "pop": {"cost": "1", "shrinks": True, "case": "expected", "note": HASH, "result": "value"},
        "keys": {"cost": "1", "result": "view_keys"}, "values": {"cost": "1", "result": "view_values"},
        "items": {"cost": "1", "result": "view_items"},
        "update": {"cost": "a0", "grows": "a0", "case": "expected", "note": HASH},
        "copy": {"cost": "k", "alloc": "k", "result": "same_k"}, "clear": {"cost": "k", "shrinks": True},
        "popitem": {"cost": "1", "shrinks": True},
    },
    "deque": {
        "append": {"cost": "1", "grows": "one"}, "appendleft": {"cost": "1", "grows": "one"},
        "pop": {"cost": "1", "shrinks": True, "result": "elem"},
        "popleft": {"cost": "1", "shrinks": True, "result": "elem"},
        "extend": {"cost": "a0", "grows": "a0"}, "clear": {"cost": "k", "shrinks": True},
    },
    "str": {
        "join": {"cost": "a0", "alloc": "a0", "result": "str"}, "split": {"cost": "k", "alloc": "k", "result": "list_k"},
        "strip": {"cost": "k", "result": "str"}, "lower": {"cost": "k", "result": "str"},
        "upper": {"cost": "k", "result": "str"}, "startswith": {"cost": "a0", "result": "scalar"},
        "casefold": {"cost": "k", "result": "str"}, "title": {"cost": "k", "result": "str"},
        "capitalize": {"cost": "k", "result": "str"}, "swapcase": {"cost": "k", "result": "str"},
        "lstrip": {"cost": "k", "result": "str"}, "rstrip": {"cost": "k", "result": "str"},
        "endswith": {"cost": "a0", "result": "scalar"},
    },
}
PY_METHODS["tuple"] = {"index": {"cost": "k"}, "count": {"cost": "k"}}

JS_GLOBALS = {
    "Math.floor": {"cost": "1", "result": "scalar_arg"}, "Math.ceil": {"cost": "1", "result": "scalar_arg"},
    "Math.trunc": {"cost": "1", "result": "scalar_arg"}, "Math.abs": {"cost": "1", "result": "scalar"},
    "Math.sqrt": {"cost": "1", "result": "scalar"}, "Math.max": {"cost": "args", "result": "scalar"},
    "Math.min": {"cost": "args", "result": "scalar"}, "Math.log2": {"cost": "1", "result": "scalar"},
    "Math.random": {"cost": "1", "result": "scalar"},
    "Array.from": {"cost": "a0", "alloc": "a0", "result": "array_a0"},
    "Array.isArray": {"cost": "1", "result": "scalar"},
    "Object.keys": {"cost": "a0", "alloc": "a0", "result": "array_a0"},
    "Object.values": {"cost": "a0", "alloc": "a0", "result": "array_a0"},
    "Object.entries": {"cost": "a0", "alloc": "a0", "result": "array_a0"},
    "Number": {"cost": "1", "result": "scalar"}, "parseInt": {"cost": "1", "result": "scalar"},
    "String": {"cost": "1", "result": "str"}, "Boolean": {"cost": "1", "result": "scalar"},
    "console.log": {"cost": "1", "result": "scalar"},
}
JS_CONSTRUCTORS = {
    "Set": {"cost": "a0", "alloc": "a0", "result": "jsset_a0", "case": "expected", "note": HASH},
    "Map": {"cost": "a0", "alloc": "a0", "result": "map_a0", "case": "expected", "note": HASH},
    "Array": {"cost": "mag0", "alloc": "mag0", "result": "array_mag0"},
}
CB = "Callback cost multiplies each visited element; an unresolved callback leaves the bound conditional."
JS_METHODS = {
    "array": {
        "push": {"cost": "1", "grows": "one", "case": "amortized", "note": "Array.prototype.push is amortized O(1)."},
        "pop": {"cost": "1", "shrinks": True, "result": "elem"},
        "shift": {"cost": "k", "shrinks": True, "result": "elem", "note": "Array.prototype.shift re-indexes the array (O(k) worst case)."},
        "unshift": {"cost": "k", "grows": "one"},
        "sort": {"cost": "klogk_cb", "alloc": "k", "case": "worst", "note": SORT, "space_conditional": True, "result": "self"},
        "slice": {"cost": "k", "alloc": "k", "result": "same_k"},
        "concat": {"cost": "k+a0", "alloc": "k+a0", "result": "same_k"},
        "includes": {"cost": "k"}, "indexOf": {"cost": "k"}, "lastIndexOf": {"cost": "k"},
        "join": {"cost": "k", "result": "str"}, "reverse": {"cost": "k", "result": "self"},
        "fill": {"cost": "k", "result": "self"}, "splice": {"cost": "k", "result": "same_k"},
        "map": {"cost": "cb", "alloc": "k", "result": "same_k", "note": CB},
        "filter": {"cost": "cb", "alloc": "k", "result": "same_k", "note": CB},
        "forEach": {"cost": "cb", "note": CB}, "some": {"cost": "cb", "note": CB},
        "every": {"cost": "cb", "note": CB}, "find": {"cost": "cb", "note": CB, "result": "elem"},
        "findIndex": {"cost": "cb", "note": CB}, "reduce": {"cost": "cb", "note": CB},
    },
    "jsset": {
        "add": {"cost": "1", "grows": "one", "case": "expected", "note": HASH},
        "has": {"cost": "1", "case": "expected", "note": HASH},
        "delete": {"cost": "1", "shrinks": True, "case": "expected", "note": HASH},
        "clear": {"cost": "k", "shrinks": True},
    },
    "map": {
        "set": {"cost": "1", "grows": "one", "case": "expected", "note": HASH},
        "get": {"cost": "1", "case": "expected", "note": HASH, "result": "value"},
        "has": {"cost": "1", "case": "expected", "note": HASH},
        "delete": {"cost": "1", "shrinks": True, "case": "expected", "note": HASH},
        "keys": {"cost": "1", "result": "view_keys"}, "values": {"cost": "1", "result": "view_values"},
        "entries": {"cost": "1", "result": "view_items"},
    },
    "str": {"slice": {"cost": "k", "result": "str"}, "includes": {"cost": "k"}, "split": {"cost": "k", "result": "array_k"}},
}
JS_PROPERTIES = {"length": ("array", "str"), "size": ("jsset", "map")}

REMOVAL_KINDS = {"pop", "popleft", "shift", "heappop", "delete", "remove", "popitem"}


def method_model(language, kind, method):
    table = PY_METHODS if language == "python" else JS_METHODS
    return (table.get(kind) or {}).get(method)
