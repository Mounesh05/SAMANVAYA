"""Independent golden programs (written for this check, not taken from the analyzer).

Each entry: golden id -> {lang: (source, function name)}. Expected bounds come from
the package's complexity_goldens.json, adjudicated by hand in EXPECTED below.
"""

PY = {
 "G-01": ("def f(a, b):\n    c = a + b\n    return c * 2\n", "f"),
 "G-02": ("def f(xs, ys):\n    s = 0\n    for x in xs:\n        s += x\n    for y in ys:\n        s += y\n    return s\n", "f"),
 "G-03": ("def f(xs, ys):\n    s = 0\n    for x in xs:\n        for y in ys:\n            s += 1\n    return s\n", "f"),
 "G-04": ("def f(n):\n    s = 0\n    for i in range(n):\n        for j in range(i):\n            s += 1\n    return s\n", "f"),
 "G-05": ("def f(n):\n    c = 0\n    while n > 1:\n        n = n // 2\n        c += 1\n    return c\n", "f"),
 "G-06": ("def f(xs, t):\n    lo = 0\n    hi = len(xs) - 1\n    while lo <= hi:\n        mid = (lo + hi) // 2\n        if xs[mid] == t:\n            return mid\n        if xs[mid] < t:\n            lo = mid + 1\n        else:\n            hi = mid - 1\n    return -1\n", "f"),
 "G-07": ("def f(tasks):\n    remaining = list(tasks)\n    out = []\n    while remaining:\n        remaining.sort()\n        out.append(remaining.pop(0))\n    return out\n", "f"),
 "G-08": ("def fib(n):\n    if n <= 1:\n        return n\n    return fib(n - 1) + fib(n - 2)\n", "fib"),
 "G-09": ("def h(n):\n    if n <= 1:\n        return 0\n    return h(n // 2) + 1\n", "h"),
 "G-10": ("def ms(xs):\n    if len(xs) <= 1:\n        return xs\n    mid = len(xs) // 2\n    left = ms(xs[:mid])\n    right = ms(xs[mid:])\n    out = []\n    i = j = 0\n    while i < len(left) and j < len(right):\n        if left[i] <= right[j]:\n            out.append(left[i]); i += 1\n        else:\n            out.append(right[j]); j += 1\n    out.extend(left[i:])\n    out.extend(right[j:])\n    return out\n", "ms"),
 "G-11": ("from collections import deque\ndef bfs(graph, start):\n    seen = {start}\n    q = deque([start])\n    while q:\n        v = q.popleft()\n        for w in graph[v]:\n            if w not in seen:\n                seen.add(w)\n                q.append(w)\n    return seen\n", "bfs"),
 "G-12": ("def f(xs, cb):\n    for x in xs:\n        cb(x)\n", "f"),
 "G-13": ("def f(xs):\n    sorted = lambda v: v\n    return sorted(xs)\n", "f"),
 "G-14": ("def f(xs):\n    c = 0\n    for x in xs:\n        if x in xs:\n            c += 1\n    return c\n", "f"),
 "G-15": ("def f(xs, flag):\n    while xs:\n        if flag:\n            xs.pop()\n", "f"),
 "G-16": ("def f(n):\n    while n > 1:\n        n = n / 1\n    return n\n", "f"),
 "G-17": ("def f(xs):\n    return xs[:]\n", "f"),
 "G-18": ("def f(n):\n    memo = {}\n    for i in range(n):\n        memo[i] = memo.get(i - 1, 0) + 1\n    return memo\n", "f"),
}

JS = {
 "G-01": ("function f(a, b) { const c = a + b; return c * 2; }", "f"),
 "G-02": ("function f(xs, ys) { let s = 0; for (const x of xs) { s += x; } for (const y of ys) { s += y; } return s; }", "f"),
 "G-03": ("function f(xs, ys) { let s = 0; for (const x of xs) { for (const y of ys) { s += 1; } } return s; }", "f"),
 "G-04": ("function f(n) { let s = 0; for (let i = 0; i < n; i++) { for (let j = 0; j < i; j++) { s += 1; } } return s; }", "f"),
 "G-05": ("function f(n) { let c = 0; while (n > 1) { n = Math.floor(n / 2); c += 1; } return c; }", "f"),
 "G-06": ("function f(xs, t) { let lo = 0; let hi = xs.length - 1; while (lo <= hi) { const mid = (lo + hi) >> 1; if (xs[mid] === t) return mid; if (xs[mid] < t) lo = mid + 1; else hi = mid - 1; } return -1; }", "f"),
 "G-07": ("function f(tasks) { const remaining = [...tasks]; const out = []; while (remaining.length) { remaining.sort((a, b) => a - b); out.push(remaining.shift()); } return out; }", "f"),
 "G-08": ("function fib(n) { if (n <= 1) return n; return fib(n - 1) + fib(n - 2); }", "fib"),
 "G-09": ("function h(n) { if (n <= 1) return 0; return h(Math.floor(n / 2)) + 1; }", "h"),
 "G-10": ("function ms(xs) { if (xs.length <= 1) return xs; const mid = xs.length >> 1; const left = ms(xs.slice(0, mid)); const right = ms(xs.slice(mid)); const out = []; let i = 0, j = 0; while (i < left.length && j < right.length) { if (left[i] <= right[j]) out.push(left[i++]); else out.push(right[j++]); } return out.concat(left.slice(i), right.slice(j)); }", "ms"),
 "G-11": ("function bfs(graph, start) { const seen = new Set([start]); const q = [start]; let head = 0; while (head < q.length) { const v = q[head++]; for (const w of graph.get(v)) { if (!seen.has(w)) { seen.add(w); q.push(w); } } } return seen; }", "bfs"),
 "G-12": ("function f(xs, cb) { for (const x of xs) { cb(x); } }", "f"),
 "G-13": ("function f(xs) { const sort = v => v; return sort(xs); }", "f"),
 "G-14": ("function f(xs) { let c = 0; for (const x of xs) { if (xs.includes(x)) c += 1; } return c; }", "f"),
 "G-15": ("function f(xs, flag) { while (xs.length) { if (flag) xs.pop(); } }", "f"),
 "G-16": ("function f(n) { while (n > 1) { n = n / 1; } return n; }", "f"),
 "G-17": ("function f(xs) { return xs.slice(); }", "f"),
 "G-18": ("function f(n) { const memo = new Map(); for (let i = 0; i < n; i++) { memo.set(i, (memo.get(i - 1) || 0) + 1); } return memo; }", "f"),
}

TS = {k: (src.replace("function f(a, b)", "function f(a: number, b: number)")
          .replace("(xs, ys)", "(xs: number[], ys: number[])").replace("(xs, t)", "(xs: number[], t: number)")
          .replace("(n)", "(n: number)").replace("(tasks)", "(tasks: number[])").replace("(xs)", "(xs: number[])")
          .replace("(graph, start)", "(graph: Map<number, number[]>, start: number)")
          .replace("(xs, cb)", "(xs: number[], cb: (x: number) => void)").replace("(xs, flag)", "(xs: number[], flag: boolean)"), name)
      for k, (src, name) in JS.items()}

# Expected time bound as {dimension-slot: exponent, "log": count}; dimension slots are
# positional (first input dimension, second ...). None = must abstain (unknown /
# conditional). "exp" = exponential. The analyzer passes only on an equivalent bound
# or, for None, an explicit unknown/partial.
EXPECTED_TIME = {
 "G-01": {}, "G-02": "sum:1+1", "G-03": {"d1": 1, "d2": 1}, "G-04": {"d1": 2},
 "G-05": {"log": 1}, "G-06": {"log": 1}, "G-07": {"d1": 2, "log": 1}, "G-08": "exp",
 "G-09": {"log": 1}, "G-10": {"d1": 1, "log": 1}, "G-11": "sum:1+1", "G-12": None,
 "G-13": "derive-or-unknown", "G-14": {"d1": 2}, "G-15": None, "G-16": None,
 "G-17": {"d1": 1}, "G-18": {"d1": 1},
}
