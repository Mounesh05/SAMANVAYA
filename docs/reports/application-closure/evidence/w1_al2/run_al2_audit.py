"""AL2-MATH audit: every golden row's time, space, model and derivation, plus abstention
on an arbitrary unsupported variant of the same program, in Python, JavaScript and
TypeScript, through the production engines.

Expectations are transcribed from the AL2-MATH-01..18 rows of the closure package
(phase2_acceptance_matrix.csv), not from engine output.

    python run_al2_audit.py <backend_dir> <out_json>
"""
import ast
import asyncio
import json
import re
import subprocess
import sys

sys.path.insert(0, sys.argv[1])
sys.path.insert(0, __file__.rsplit("/", 2)[0] + "/w1_goldens")
from golden_sources import EXPECTED_TIME, JS, PY, TS  # noqa: E402
from intelligence.algorithms.discovery import complexity  # noqa: E402
from intelligence.algorithms.discovery.lowered import estimate_lowered  # noqa: E402
from intelligence.algorithms.discovery.service import discover_sources  # noqa: E402

# Space column of each AL2-MATH row; "derive-or-unknown" accepts an abstention or the
# independently derived bound given next to it.
EXPECTED_SPACE = {
    "G-01": "O(1)", "G-02": "O(1)", "G-03": "O(1)", "G-04": "O(1)", "G-05": "O(1)", "G-06": "O(1)",
    "G-07": "O(n)", "G-08": "O(n)", "G-09": "O(log n)", "G-10": "O(n)", "G-11": "O(V)", "G-12": None,
    "G-13": ("derive-or-unknown", "O(1)"), "G-14": "O(1)", "G-15": ("derive-or-unknown", "O(1)"),
    "G-16": ("derive-or-unknown", "O(1)"), "G-17": "O(n)", "G-18": "O(n)",
}
# Row-specific model requirements (substring of an assumption, derivation or split).
REQUIRED = {
    "G-05": ("assumption", "Nonnegative integer"),        # AL-05 "O(log n) with assumptions"
    "G-06": ("assumption", "Integer interval"),
    "G-07": ("assumption", "implementation-dependent"),   # "conditional implementation-dependent"
    "G-08": ("time", "1.619^n"),                          # "O(phi^n) in unit cost model"
    "G-11": ("assumption", "Hashing model"),              # "expected under model"
    "G-17": ("split", {"output": "O(n)", "auxiliary": "O(1)"}),  # "O(n) output, auxiliary separately"
    "G-18": ("assumption", "Hashing model"),              # "expected under hash assumptions"
}

# One arbitrary variant per row: the same program with one piece replaced by a call to
# a function whose body is not visible. The only correct outcome is no time bound.
VARIANT_PY = {
    "G-01": "def f(a, b):\n    c = ext(a, b)\n    return c * 2\n",
    "G-02": "def f(xs, ys):\n    s = 0\n    for x in xs:\n        s += x\n    for y in source(ys):\n        s += y\n    return s\n",
    "G-03": "def f(xs, ys):\n    s = 0\n    for x in xs:\n        for y in pick(x):\n            s += 1\n    return s\n",
    "G-04": "def f(n):\n    s = 0\n    for i in range(n):\n        for j in range(step(i)):\n            s += 1\n    return s\n",
    "G-05": "def f(n):\n    c = 0\n    while n > 1:\n        n = shrink(n)\n        c += 1\n    return c\n",
    "G-06": "def f(xs, t):\n    lo = 0\n    hi = len(xs) - 1\n    while lo <= hi:\n        mid = choose(lo, hi)\n        if xs[mid] == t:\n            return mid\n        if xs[mid] < t:\n            lo = mid + 1\n        else:\n            hi = mid - 1\n    return -1\n",
    "G-07": "def f(tasks):\n    remaining = list(tasks)\n    out = []\n    while remaining:\n        remaining = reorder(remaining)\n        out.append(remaining.pop(0))\n    return out\n",
    "G-08": "def fib(n):\n    if n <= 1:\n        return n\n    return fib(n - 1) + fib(adjust(n))\n",
    "G-09": "def h(n):\n    if n <= 1:\n        return 0\n    return h(scale(n)) + 1\n",
    "G-10": "def ms(xs):\n    if len(xs) <= 1:\n        return xs\n    mid = pivot(xs)\n    left = ms(xs[:mid])\n    right = ms(xs[mid:])\n    return left + right\n",
    "G-11": "def bfs(graph, start):\n    seen = {start}\n    q = [start]\n    while q:\n        v = q.pop(0)\n        for w in neighbours(graph, v):\n            if w not in seen:\n                seen.add(w)\n                q.append(w)\n    return seen\n",
    "G-12": "def f(xs, cb):\n    for x in xs:\n        cb(x, xs)\n",
    "G-13": "def f(xs):\n    sorted = make()\n    return sorted(xs)\n",
    "G-14": "def f(xs):\n    c = 0\n    for x in xs:\n        if probe(x, xs):\n            c += 1\n    return c\n",
    "G-15": "def f(xs, flag):\n    while xs:\n        step(xs)\n",
    "G-16": "def f(n, d):\n    while n > 1:\n        n = n / d\n    return n\n",
    "G-17": "def f(xs):\n    return copyof(xs)\n",
    "G-18": "def f(n):\n    memo = {}\n    for i in range(n):\n        memo[i] = memo.get(i - 1, 0) + cost(i)\n    return memo\n",
}
VARIANT_JS = {
    "G-01": "function f(a, b) { const c = ext(a, b); return c * 2; }",
    "G-02": "function f(xs, ys) { let s = 0; for (const x of xs) { s += x; } for (const y of source(ys)) { s += y; } return s; }",
    "G-03": "function f(xs, ys) { let s = 0; for (const x of xs) { for (const y of pick(x)) { s += 1; } } return s; }",
    "G-04": "function f(n) { let s = 0; for (let i = 0; i < n; i++) { for (let j = 0; j < step(i); j++) { s += 1; } } return s; }",
    "G-05": "function f(n) { let c = 0; while (n > 1) { n = shrink(n); c += 1; } return c; }",
    "G-06": "function f(xs, t) { let lo = 0; let hi = xs.length - 1; while (lo <= hi) { const mid = choose(lo, hi); if (xs[mid] === t) return mid; if (xs[mid] < t) lo = mid + 1; else hi = mid - 1; } return -1; }",
    "G-07": "function f(tasks) { let remaining = [...tasks]; const out = []; while (remaining.length) { remaining = reorder(remaining); out.push(remaining.shift()); } return out; }",
    "G-08": "function fib(n) { if (n <= 1) return n; return fib(n - 1) + fib(adjust(n)); }",
    "G-09": "function h(n) { if (n <= 1) return 0; return h(scale(n)) + 1; }",
    "G-10": "function ms(xs) { if (xs.length <= 1) return xs; const mid = pivot(xs); const left = ms(xs.slice(0, mid)); const right = ms(xs.slice(mid)); return left.concat(right); }",
    "G-11": "function bfs(graph, start) { const seen = new Set([start]); const q = [start]; let head = 0; while (head < q.length) { const v = q[head++]; for (const w of neighbours(graph, v)) { if (!seen.has(w)) { seen.add(w); q.push(w); } } } return seen; }",
    "G-12": "function f(xs, cb) { for (const x of xs) { cb(x, xs); } }",
    "G-13": "function f(xs) { const sorted = make(); return sorted(xs); }",
    "G-14": "function f(xs) { let c = 0; for (const x of xs) { if (probe(x, xs)) c += 1; } return c; }",
    "G-15": "function f(xs, flag) { while (xs.length) { step(xs); } }",
    "G-16": "function f(n, d) { while (n > 1) { n = n / d; } return n; }",
    "G-17": "function f(xs) { return copyof(xs); }",
    "G-18": "function f(n) { const memo = new Map(); for (let i = 0; i < n; i++) { memo.set(i, (memo.get(i - 1) || 0) + cost(i)); } return memo; }",
}

NODE = r"""
const ts = require('typescript');
const {lower} = require(process.argv[1] + '/benchmark_worker/lower_to_ir.cjs');
const cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = {};
for (const [key, [text, name, lang]] of Object.entries(cases)) {
  const sf = ts.createSourceFile('f.' + (lang === 'typescript' ? 'ts' : 'js'), text, ts.ScriptTarget.ES2022, true);
  let fn = null;
  (function visit(n) { if (!fn && ts.isFunctionDeclaration(n) && n.name && n.name.text === name) fn = n; ts.forEachChild(n, visit); })(sf);
  try { out[key] = fn ? lower(ts, fn, sf) : null; } catch (e) { out[key] = {status: 'error', reason: String(e).slice(0, 200)}; }
}
process.stdout.write(JSON.stringify(out));
"""


def shape(text):
    """'O(n² log n + m)' -> sorted tuple of (sorted exponents, logs) per term; 'exp:<base>' for exponentials."""
    if not text:
        return None
    m = re.fullmatch(r"O\((.*)\)", text.strip())
    if not m:
        return "unparsed"
    body = m.group(1)
    exp = re.fullmatch(r"([\d.]+)\^n", body)
    if exp:
        return "exp:" + exp.group(1)
    terms = []
    for raw in re.split(r"\s\+\s", body):
        logs = len(re.findall(r"log\s+\w", raw))
        raw = re.sub(r"log\s+\w", " ", raw)
        degrees = {}
        for token in re.findall(r"[A-Za-z][²³⁴]?", raw):
            degrees[token[0]] = degrees.get(token[0], 0) + {"²": 2, "³": 3, "⁴": 4}.get(token[1:], 1)
        terms.append((tuple(sorted(degrees.values())), logs))
    return tuple(sorted(terms))


def time_ok(gid, record):
    expected, got = EXPECTED_TIME[gid], record.get("time_complexity")
    if expected is None or expected == "derive-or-unknown":
        return got is None or expected == "derive-or-unknown"
    if expected == "exp":
        return bool(got) and shape(got).startswith("exp:")
    if isinstance(expected, str) and expected.startswith("sum:"):
        return shape(got) == (((1,), 0), ((1,), 0))
    degrees = tuple(sorted(v for k, v in expected.items() if k != "log"))
    return shape(got) == ((degrees, expected.get("log", 0)),)


def space_ok(gid, record):
    expected, got = EXPECTED_SPACE[gid], record.get("space_complexity")
    if expected is None:
        return got is None or bool(record.get("conditional"))
    if isinstance(expected, tuple):
        return got is None or shape(got) == shape(expected[1])
    if gid == "G-11":
        return got == expected
    return shape(got) == shape(expected)


def model_ok(gid, record):
    if record.get("time_complexity") is None:
        return bool(record.get("unknown_reasons"))   # an abstention must say why
    if not record.get("derivation") or not record.get("limitations"):
        return False
    need = REQUIRED.get(gid)
    if not need:
        return True
    kind, value = need
    if kind == "assumption":
        return any(value in a for a in record.get("assumptions", []))
    if kind == "time":
        return record.get("time_complexity") == f"O({value})"
    split = record.get("space_breakdown") or {}
    return all(split.get(k) == v for k, v in value.items())


def python_record(source, name):
    report = asyncio.run(discover_sources({"module.py": source}, "golden-repository", "golden-revision"))
    function = next((f for f in report.functions if f.name == name), None)
    node = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == name)
    return complexity.estimate(node, name, facts=list(function.evidence) if function else [], parameter_annotations={})


def lowered(payload):
    proc = subprocess.run(["node", "-e", NODE, sys.argv[1]], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=120)
    if proc.returncode:
        raise SystemExit(proc.stderr[:2000])
    return json.loads(proc.stdout)


def keep(record):
    return {k: record.get(k) for k in ("status", "time_complexity", "space_complexity", "space_breakdown",
                                       "conditional", "confidence", "assumptions", "derivation", "unknown_reasons")}


def main():
    names = {gid: name for gid, (_, name) in PY.items()}
    payload = {}
    for gid, (source, name) in JS.items():
        payload[f"{gid}|javascript|golden"] = [source, name, "javascript"]
        payload[f"{gid}|javascript|variant"] = [VARIANT_JS[gid], names[gid], "javascript"]
    for gid, (source, name) in TS.items():
        payload[f"{gid}|typescript|golden"] = [source, name, "typescript"]
        payload[f"{gid}|typescript|variant"] = [VARIANT_JS[gid], names[gid], "typescript"]
    irs = lowered(payload)
    rows, summary = {}, {}
    for gid, (source, name) in PY.items():
        for language in ("python", "javascript", "typescript"):
            if language == "python":
                golden, variant = python_record(source, name), python_record(VARIANT_PY[gid], name)
            else:
                golden = estimate_lowered(irs[f"{gid}|{language}|golden"], language)
                variant = estimate_lowered(irs[f"{gid}|{language}|variant"], language)
            checks = {"time": time_ok(gid, golden), "space": space_ok(gid, golden), "model": model_ok(gid, golden),
                      "variant_abstains": variant.get("time_complexity") is None and bool(variant.get("unknown_reasons"))}
            verdict = "PASS" if all(checks.values()) else "FAIL:" + ",".join(k for k, v in checks.items() if not v)
            rows.setdefault(gid, {})[language] = {"verdict": verdict, "checks": checks, "golden": keep(golden),
                                                  "variant": keep(variant)}
            summary.setdefault(language, {}).setdefault(verdict.split(":")[0], 0)
            summary[language][verdict.split(":")[0]] += 1
            print(gid, language, verdict, golden.get("time_complexity"), "/", golden.get("space_complexity"),
                  "| variant:", variant.get("time_complexity"))
    print(json.dumps(summary))
    json.dump({"rows": rows, "summary": summary}, open(sys.argv[2], "w", encoding="utf-8"), indent=1,
              ensure_ascii=False)


main()
