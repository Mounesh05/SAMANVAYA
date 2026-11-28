"""Held-out complexity corpus (closure W1), labels frozen before the first run.

Arbitrary names and compositions not used while developing the engine. Each label
is the tight worst-case time bound derived by hand under the unit-cost model
(hash operations expected O(1); list.pop(0)/shift and `in` on a list linear).
Labels are exponent maps per input dimension in parameter order (d1, d2, ...)
plus "log"; "exp" is exponential; "UNKNOWN_OK" means an abstention is the
correct outcome (unsupported construct or unknown callee).

Frozen: 2026-11-28, before execution. Do not edit labels after seeing results.
"""

PY = {
 "H01": ("def g(v):\n    return v * 2\n\ndef f(xs):\n    s = 0\n    for x in xs:\n        s += g(x)\n    return s\n", "f", {"d1": 1}),
 "H02": ("def g(ys):\n    t = 0\n    for y in ys:\n        t += y\n    return t\n\ndef f(xs, ys):\n    s = 0\n    for x in xs:\n        s += g(ys)\n    return s\n", "f", {"d1": 1, "d2": 1}),
 "H03": ("class Line:\n    def __init__(self):\n        self.items = []\n    def put(self, v):\n        self.items.append(v)\n    def take(self):\n        return self.items.pop(0)\n\n"
         "def f(xs):\n    q = Line()\n    for x in xs:\n        q.put(x)\n    out = []\n    for x in xs:\n        out.append(q.take())\n    return out\n", "f", {"d1": 2}),
 "H04": ("def f(xs, ys):\n    return [[a * b for b in ys] for a in xs]\n", "f", {"d1": 1, "d2": 1}),
 "H06": ("def f(xs):\n    for x in list(xs):\n        xs.append(x)\n    return xs\n", "f", {"d1": 1}),
 "H07": ("def f(words):\n    tally = {}\n    for w in words:\n        tally[w] = tally.get(w, 0) + 1\n    return tally\n", "f", {"d1": 1}),
 "H08": ("def f(xs, ys):\n    hits = 0\n    for x in xs:\n        for y in ys:\n            if y == x:\n                hits += 1\n                break\n    return hits\n", "f", {"d1": 1, "d2": 1}),
 "H09": ("def f(xs):\n    c = 0\n    for i in range(len(xs)):\n        for j in range(i, len(xs)):\n            c += 1\n    return c\n", "f", {"d1": 2}),
 "H10": ("def f(k):\n    steps = 0\n    while k > 0:\n        k -= 3\n        steps += 1\n    return steps\n", "f", {"d1": 1}),
 "H11": ("def zz(k):\n    if k <= 1:\n        return 1\n    return zz(k // 3) + 1\n", "zz", {"log": 1}),
 "H12": ("def tri(k):\n    if k <= 2:\n        return 1\n    return tri(k - 1) + tri(k - 2) + tri(k - 3)\n", "tri", "exp"),
 "H13": ('def f(parts):\n    return "".join(parts)\n', "f", "UNKNOWN_OK"),
 "H14": ("def f(a, b):\n    return set(a) & set(b)\n", "f", "sum:1+1"),
 "H16": ("def f(xs, ys):\n    out = []\n    for x in xs:\n        out.append(sorted(ys))\n    return out\n", "f", {"d1": 1, "d2": 1, "log": 1}),
 "H17": ("def f(xs, ys: list):\n    c = 0\n    for x in xs:\n        if x in ys:\n            c += 1\n    return c\n", "f", {"d1": 1, "d2": 1}),
 "H18": ("def f(xs):\n    for x in xs:\n        if x > 0:\n            return x\n    return None\n", "f", {"d1": 1}),
 "H19": ("def f(k):\n    t = 0\n    for i in range(k):\n        for j in range(k):\n            for m in range(k):\n                t += 1\n    return t\n", "f", {"d1": 3}),
 "H20": ("def f(xs):\n    for x in xs:\n        x.process()\n", "f", "UNKNOWN_OK"),
 "H21": ("def f(xs):\n    best = None\n    lo, hi = 0, len(xs)\n    while lo < hi:\n        mid = (lo + hi) // 2\n        if xs[mid] < 0:\n            lo = mid + 1\n        else:\n            hi = mid\n    return lo\n", "f", {"log": 1}),
 "H22": ("def f(grid):\n    total = 0\n    for row in grid:\n        for cell in row:\n            total += cell\n    return total\n", "f", "UNKNOWN_OK"),
}

JS = {
 "J01": ("function f(words) { const tally = new Map(); for (const w of words) { tally.set(w, (tally.get(w) || 0) + 1); } return tally; }", "f", {"d1": 1}),
 "J02": ("function f(n, m) { let t = 0; for (let i = 0; i < n; i++) { for (let j = 0; j < m; j++) { t += 1; } } return t; }", "f", {"d1": 1, "d2": 1}),
 "J03": ("function f(xs) { return xs.map(x => x + 1); }", "f", "UNKNOWN_OK"),
 "J04": ("function f(q) { let c = 0; while (q.length) { q.shift(); c += 1; } return c; }", "f", {"d1": 2}),
 "J05": ("function f(xs) { let c = 0; for (const x of xs) { if (xs.indexOf(x) >= 0) c += 1; } return c; }", "f", {"d1": 2}),
}
