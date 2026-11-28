"""Closure W1 / I-05, SEM-04: custom class methods are costed from their bodies.

A local instance of a plain module class is analysed as local state: ``q = C()``
becomes one local per attribute and each ``q.m(x)`` a call to the method body with
the attributes as parameters. Costs come from what the bodies do, never from
method names (``take`` may be O(1) or O(n); ``push`` may scan). Everything the
rewrite cannot justify keeps an explicit unknown. Cases run through real
discovery and the report path; no source is executed.
"""

import asyncio

import pytest

from domain.services.pr_algorithm_intelligence_service import static_findings
from intelligence.algorithms.discovery.service import discover_sources


def cost(source, name="f"):
    report = asyncio.run(discover_sources({"m.py": source}, "fixture", "revision"))
    function = next(f for f in report.functions if f.name == name)
    return static_findings({**function.model_dump(), "language": "python"}, source)["complexity"]


LINE = ("class Line:\n    def __init__(self):\n        self.items = []\n    def put(self, v):\n        self.items.append(v)\n"
        "    def take(self):\n        return self.items.pop(0)\n\n")
USE = ("def f(xs):\n    q = Line()\n    for x in xs:\n        q.put(x)\n    out = []\n    for x in xs:\n"
       "        out.append(q.take())\n    return out\n")
PILE = ("import heapq\n\nclass Pile:\n    def __init__(self):\n        self.h = []\n    def drop(self, v):\n"
        "        heapq.heappush(self.h, v)\n    def lift(self):\n        return heapq.heappop(self.h)\n\n"
        "def f(xs):\n    p = Pile()\n    for x in xs:\n        p.drop(x)\n    out = []\n    for x in xs:\n"
        "        out.append(p.lift())\n    return out\n")
BAG = ("class Bag:\n    def __init__(self):\n        self.data = []\n    def push(self, v):\n"
       "        if v not in self.data:\n            self.data.append(v)\n    def size(self):\n        return len(self.data)\n\n"
       "def f(xs):\n    b = Bag()\n    for x in xs:\n        b.push(x)\n    return b.size()\n")


@pytest.mark.parametrize("source,time,space", [
    (LINE + USE, "O(n²)", "O(n)"),                               # held-out H03: front pops of a list
    (LINE.replace("pop(0)", "pop()") + USE, "O(n)", "O(n)"),     # same names, constant-time removal
    (BAG, "O(n²)", "O(n)"),                                      # 'push' scans the list it grows
    (PILE, "O(n log n)", "O(n)"),                                # heap behaviour under arbitrary names
])
def test_method_costs_come_from_their_bodies(source, time, space):
    record = cost(source)
    assert (record["time_complexity"], record["space_complexity"]) == (time, space)
    assert record["dimension_bindings"] == {"n": "xs"}
    assert any("analysed as local state" in note for note in record["derivation"])


@pytest.mark.parametrize("source", [
    LINE + "Line.take = lambda self: 0\n\n" + USE,                                       # monkeypatched
    LINE + USE.replace("    return out\n", "    return q\n"),                           # instance escapes
    LINE + "class Line2(Line):\n    def take(self):\n        return 0\n\n" + USE.replace("Line()", "Line2()"),
    LINE.replace("def __init__(self):", "def __init__(self, cap):") + USE.replace("Line()", "Line(3)"),
    LINE.replace("        return self.items.pop(0)", "        self.put(0)\n        return self.items.pop(0)") + USE,
    LINE.replace("    def take(self):", "    def __len__(self):\n        return 0\n    def take(self):") + USE,
    LINE.replace("        self.items.append(v)", "        self.items = self.items + [v]") + USE,  # rebinds state
    "import functools\n\n@functools.total_ordering\n" + LINE + USE,                      # decorated class
])
def test_classes_the_rewrite_cannot_justify_stay_unknown(source):
    record = cost(source)
    assert record["time_complexity"] is None
    assert not any("analysed as local state" in note for note in record["derivation"])


SHELF = ("class Shelf:\n    def __init__(self):\n        self.items = []\n    def put(self, v):\n        self.items.append(v)\n"
         "    def sort(self):\n        return self.items[0]\n\n"
         "def f(xs):\n    s = Shelf()\n    for x in xs:\n        s.put(x)\n        s.sort()\n    return 0\n")


def test_a_method_named_sort_costs_what_its_body_does():
    # Deceptive name: 'sort' only reads the first element.
    assert cost(SHELF)["time_complexity"] == "O(n)"
    quadratic = SHELF.replace("        return self.items[0]\n",
                              "        c = 0\n        for a in self.items:\n            for b in self.items:\n"
                              "                c += 1\n        return c\n")
    # n calls, each scanning up to n² pairs of the state built so far.
    assert cost(quadratic)["time_complexity"] == "O(n³)"


WRAPPED = BAG.replace("def f(xs):\n    b = Bag()\n    for x in xs:\n        b.push(x)\n",
                      "def fill(b, xs):\n    for x in xs:\n        b.push(x)\n\ndef f(xs):\n    b = Bag()\n    fill(b, xs)\n")


def test_an_instance_passed_to_a_wrapper_is_costed_through_the_wrapper():
    # SEM-04 wrapper calls: fill pushes each of n elements, each push scanning the bag.
    record = cost(WRAPPED)
    assert (record["time_complexity"], record["space_complexity"]) == ("O(n²)", "O(n)")


@pytest.mark.parametrize("old,new", [
    ("def fill(b, xs):\n    for x in xs:\n        b.push(x)\n",
     "STORE = []\n\ndef fill(b, xs):\n    STORE.append(b)\n"),                       # instance escapes
    ("def fill(b, xs):\n    for x in xs:\n        b.push(x)\n",
     "def fill(b, xs):\n    b = Bag()\n    b.push(1)\n"),                             # parameter rebound
    ("def fill(b, xs):\n    for x in xs:\n        b.push(x)\n", "from lib import fill\n"),  # body not visible
])
def test_wrappers_that_do_not_only_call_methods_stay_unknown(old, new):
    assert cost(WRAPPED.replace(old, new))["time_complexity"] is None


def test_state_growth_inside_a_method_loop_is_bounded_by_its_trips():
    # load appends each of n values; each of m membership tests scans up to n entries.
    record = cost("class Acc:\n    def __init__(self):\n        self.items = []\n    def load(self, vs):\n"
                  "        for v in vs:\n            self.items.append(v)\n    def has(self, v):\n"
                  "        return v in self.items\n\n"
                  "def f(xs, ys):\n    a = Acc()\n    a.load(xs)\n    c = 0\n    for y in ys:\n"
                  "        if a.has(y):\n            c += 1\n    return c\n")
    assert (record["time_complexity"], record["space_complexity"]) == ("O(m·n)", "O(n)")
    assert record["dimension_bindings"] == {"n": "xs", "m": "ys"}
