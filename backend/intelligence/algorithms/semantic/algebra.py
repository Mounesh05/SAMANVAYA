"""Shared symbolic cost algebra for asymptotic upper bounds.

A ``Sym`` is a sum of monomials. A monomial maps each *dimension identity*
(never a variable name) to a growth vector ``(base, poly, log)`` meaning
``base^d · d^poly · log^log d``. Products add exponents per dimension; sums keep
every monomial that is not dominated in **every** dimension by another one, so
independent dimensions (``n`` and ``m``) are never merged or dropped (I-07).

Each monomial carries the set of evidence IDs that introduced it, which is the
term provenance required by the specification.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

ONE_VEC = (1.0, 0, 0)
MAX_MONOMIALS = 24


def _vec(mono, dim):
    for d, base, poly, lg in mono:
        if d == dim:
            return (base, poly, lg)
    return ONE_VEC


def _dims(mono):
    return {entry[0] for entry in mono}


def dominated(a, b):
    """True when monomial ``a`` grows no faster than ``b`` in every dimension."""
    if a == b:
        return False
    for dim in _dims(a) | _dims(b):
        va, vb = _vec(a, dim), _vec(b, dim)
        if va > vb:
            return False
    return True


def mono_mul(a, b):
    merged = {}
    for d, base, poly, lg in (*a, *b):
        cb, cp, cl = merged.get(d, ONE_VEC)
        merged[d] = (round(cb * base, 6), cp + poly, cl + lg)
    return tuple(sorted((d, *v) for d, v in merged.items() if v != ONE_VEC))


@dataclass
class Sym:
    monos: dict = field(default_factory=dict)          # monomial -> frozenset(evidence ids)
    unknown: tuple = ()                                # reasons; non-empty means not bounded
    tight: bool = True                                 # True when the bound is also a lower bound

    # ------------------------------------------------------------ builders
    @staticmethod
    def one(evidence=()):
        return Sym({(): frozenset(evidence)})

    @staticmethod
    def zero():
        return Sym({})

    @staticmethod
    def dim(identity, evidence=(), poly=1, log=0, base=1.0):
        return Sym({((identity, float(base), poly, log),): frozenset(evidence)})

    @staticmethod
    def unk(reason, evidence=()):
        return Sym({}, (str(reason)[:240],), False)

    # ------------------------------------------------------------- queries
    @property
    def is_unknown(self):
        return bool(self.unknown)

    @property
    def is_zero(self):
        return not self.monos and not self.unknown

    def dimensions(self):
        out = set()
        for mono in self.monos:
            out |= _dims(mono)
        return out

    def evidence(self):
        out = set()
        for ev in self.monos.values():
            out |= ev
        return out

    def with_evidence(self, evidence):
        return Sym({m: e | frozenset(evidence) for m, e in self.monos.items()}, self.unknown, self.tight)

    def loose(self):
        return Sym(dict(self.monos), self.unknown, False)

    def is_constant(self):
        return not self.unknown and all(m == () for m in self.monos)


def _prune(monos):
    keys = list(monos)
    kept = {}
    for index, mono in enumerate(keys):
        if any(dominated(mono, other) for other in keys if other != mono):
            continue
        kept[mono] = monos[mono]
    if len(kept) > MAX_MONOMIALS:
        return None
    return kept


def add(*terms):
    monos, unknown, tight = {}, [], True
    for term in terms:
        if term is None:
            continue
        unknown.extend(r for r in term.unknown if r not in unknown)
        tight = tight and term.tight
        for mono, ev in term.monos.items():
            monos[mono] = monos.get(mono, frozenset()) | ev
    pruned = _prune(monos)
    if pruned is None:
        return Sym({}, tuple(unknown) + ("symbolic term limit reached",), False)
    return Sym(pruned, tuple(unknown), tight)


def mul(a, b):
    if a is None or b is None:
        return None
    unknown = tuple(dict.fromkeys(a.unknown + b.unknown))
    monos = {}
    for ma, ea in a.monos.items():
        for mb, eb in b.monos.items():
            product = mono_mul(ma, mb)
            monos[product] = monos.get(product, frozenset()) | ea | eb
    if not a.monos or not b.monos:
        monos = {} if not unknown else monos
    pruned = _prune(monos)
    if pruned is None:
        return Sym({}, unknown + ("symbolic term limit reached",), False)
    return Sym(pruned, unknown, a.tight and b.tight)


def max_(*terms):
    """Upper bound of alternative paths; tight only if all alternatives agree."""
    present = [t for t in terms if t is not None]
    result = add(*present)
    keys = {frozenset(t.monos) for t in present if not t.is_zero}
    if len(keys) > 1:
        result.tight = False
    return result


def log_of(term, evidence=()):
    """log of a symbolic magnitude (upper bound): log(n^k m) = O(log n + log m)."""
    if term.unknown:
        return Sym({}, term.unknown, False)
    out = Sym.zero()
    for mono in term.monos:
        for d, base, poly, lg in mono:
            if base > 1.0:
                out = add(out, Sym.dim(d, evidence))  # log(b^n) = Θ(n)
            elif poly > 0:
                out = add(out, Sym.dim(d, evidence, poly=0, log=1))
    if out.is_zero:
        return Sym.one(evidence)
    out.tight = term.tight
    return out


def substitute(term, dim, replacement):
    """Replace a dimension by an upper-bounding expression (poly exponents only)."""
    result = Sym.zero()
    result.unknown = term.unknown
    for mono, ev in term.monos.items():
        rest = tuple(e for e in mono if e[0] != dim)
        base_term = Sym({rest: ev})
        for d, base, poly, lg in mono:
            if d != dim:
                continue
            if base > 1.0 or lg:
                return Sym({}, term.unknown + ("cannot substitute into exponential/log factor",), False)
            for _ in range(poly):
                base_term = mul(base_term, replacement)
        result = add(result, base_term)
    result.tight = False
    return result


# --------------------------------------------------------------------- render
_SUPERS = {2: "²", 3: "³", 4: "⁴", 5: "⁵", 6: "⁶", 7: "⁷", 8: "⁸", 9: "⁹"}
PHI = (1 + math.sqrt(5)) / 2


def _base_label(base):
    if abs(base - PHI) < 1e-6:
        return "φ"
    if abs(base - round(base)) < 1e-9:
        return str(int(round(base)))
    return f"{base:.3f}"


def _poly_label(letter, poly):
    if poly == 1:
        return letter
    if isinstance(poly, int) or float(poly).is_integer():
        poly = int(poly)
        return letter + _SUPERS.get(poly, f"^{poly}")
    return f"{letter}^{poly:.3f}"


def render_mono(mono, letters):
    if not mono:
        return "1"
    ordered = sorted(mono, key=lambda e: list(letters).index(e[0]) if e[0] in letters else len(letters))
    head, logs, exps = [], [], []
    for d, base, poly, lg in ordered:
        letter = letters.get(d, d)
        if base > 1.0:
            exps.append(f"{_base_label(base)}^{letter}")
        if poly:
            head.append(_poly_label(letter, poly))
        if lg:
            logs.append("log " + letter if lg == 1 else f"log^{lg} {letter}")
    parts = []
    if exps:
        parts.append("·".join(exps))
    if head:
        parts.append("·".join(head))
    out = "·".join(parts) if parts else ""
    if logs:
        out = (out + " " if out else "") + " ".join(logs)
    return out


def _mono_order(mono, letters):
    degree = sum(e[2] for e in mono) + sum(1 for e in mono if e[1] > 1.0) * 100
    return (min((list(letters).index(e[0]) for e in mono if e[0] in letters), default=len(letters)), -degree, render_mono(mono, letters))


def render(term, letters):
    if term.unknown:
        return None
    if not term.monos:
        return "1"
    monos = [m for m in term.monos if m] or [()]
    return " + ".join(render_mono(m, letters) for m in sorted(monos, key=lambda m: _mono_order(m, letters)))


def big_o(term, letters):
    body = render(term, letters)
    return None if body is None else f"O({body})"


def canonical(term, describe):
    """Formatting-independent form: frozenset of monomials over dimension descriptions."""
    if term.unknown:
        return None
    out = set()
    for mono in term.monos:
        out.add(tuple(sorted((describe(d), round(base, 3), poly, lg) for d, base, poly, lg in mono)))
    return frozenset(out)
