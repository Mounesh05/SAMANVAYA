"""Closure W1 / AL-01, AL-10: qualified names, source ranges and language are exact.

Expected values were counted by hand from the source text: lines are 1-based and
inclusive, columns 0-based with an exclusive end. Python uses the ast parser,
JavaScript and TypeScript the TypeScript compiler's parser (never executed).
"""

import asyncio

from intelligence.algorithms.discovery.service import discover_sources

PY = ("class Shelf:\n    def put(self, item):\n        return item\n\n    async def take(self):\n        return None\n\n\n"
      "def outer(xs):\n    def inner(x):\n        return x + 1\n    return [inner(x) for x in xs]\n\n\n"
      "square = lambda v: v * v\n")
JS = ("class Shelf {\n  put(item) {\n    return item;\n  }\n}\nfunction outer(xs) {\n  const inner = (x) => x + 1;\n"
      "  return xs.map(inner);\n}\nconst square = function (v) { return v * v; };\n")
TS = ("export class Shelf {\n  put(item: number): number {\n    return item;\n  }\n}\n"
      "export async function outer(xs: number[]): Promise<number> {\n  return xs.length;\n}\n")

# (path, qualified name) -> (language, line, end_line, column, end_column, is_async)
EXPECTED = {
    ("m.py", "Shelf.put"): ("python", 2, 3, 4, 19, False),
    ("m.py", "Shelf.take"): ("python", 5, 6, 4, 19, True),
    ("m.py", "outer"): ("python", 9, 12, 0, 33, False),
    ("m.py", "outer.inner"): ("python", 10, 11, 4, 20, False),
    ("m.py", "square"): ("python", 15, 15, 9, 24, False),
    ("m.js", "Shelf.put"): ("javascript", 2, 4, 2, 3, False),
    ("m.js", "outer"): ("javascript", 6, 9, 0, 1, False),
    ("m.js", "outer.inner"): ("javascript", 7, 7, 16, 28, False),
    ("m.js", "square"): ("javascript", 10, 10, 15, 45, False),
    ("m.ts", "Shelf.put"): ("typescript", 2, 4, 2, 3, False),
    ("m.ts", "outer"): ("typescript", 6, 8, 0, 1, True),
}


def test_every_function_has_its_exact_identity_and_range():
    report = asyncio.run(discover_sources({"m.py": PY, "m.js": JS, "m.ts": TS}, "repo", "rev"))
    assert report.diagnostics == [] and report.status == "available"
    found = {(f.path, f.qualified_name): (f.language, f.line, f.end_line, f.column, f.end_column, f.is_async)
             for f in report.functions}
    assert found == EXPECTED


def test_each_range_covers_exactly_the_function_text():
    sources = {"m.py": PY, "m.js": JS, "m.ts": TS}
    report = asyncio.run(discover_sources(sources, "repo", "rev"))
    for function in report.functions:
        lines = sources[function.path].splitlines()
        text = "\n".join(lines[function.line - 1:function.end_line])
        start = function.column
        end = len(text) - len(lines[function.end_line - 1]) + function.end_column
        snippet = text[start:end]
        assert function.name in snippet or function.name in lines[function.line - 1], function.qualified_name
        assert snippet.rstrip().endswith(("}", "item", "None", "x + 1", "xs]", "v * v")), (function.qualified_name, snippet)
