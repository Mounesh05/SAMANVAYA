"""Run the frozen held-out corpus through the production paths.

Python: real discovery facts + complexity.estimate. JS: real discovery (TypeScript
parser) + shared IR lowering + the same engine. Verdicts:
CORRECT, ABSTAINED (no bound; correct only for UNKNOWN_OK), OVERESTIMATE (sound
but loose), UNDERESTIMATE (unsafe), CLAIMED_ON_UNKNOWN_OK (needs adjudication).

    python run_heldout.py <backend_dir> <out_json>
"""
import ast
import asyncio
import json
import re
import sys

sys.path.insert(0, sys.argv[1])
sys.path.insert(0, __file__.rsplit("/", 1)[0])
from heldout_corpus import JS, PY  # noqa: E402
from intelligence.algorithms.discovery import complexity  # noqa: E402
from intelligence.algorithms.discovery.lowered import estimate_lowered  # noqa: E402
from intelligence.algorithms.discovery.service import discover_sources  # noqa: E402


def degrees(text):
    """'O(n² log n + m)' -> list of {dim: exp, 'log': k}; 'exp' for exponentials."""
    m = re.fullmatch(r"O\((.*)\)", text or "")
    if not m:
        return None
    if "^" in m.group(1):
        return "exp"
    terms = []
    for raw in re.split(r"\s\+\s", m.group(1)):
        term = {}
        logs = re.findall(r"log\s+(\w)", raw)
        if logs:
            term["log"] = len(logs)
        raw = re.sub(r"log\s+\w", " ", raw)
        for token in re.findall(r"[A-Za-z][²³⁴]?", raw):
            term[token[0]] = term.get(token[0], 0) + {"²": 2, "³": 3, "⁴": 4}.get(token[1:], 1)
        terms.append(term)
    return terms


def positional(record, label_dims):
    """Map the analyzer's dimension letters to parameter order d1, d2 ... via bindings."""
    return record.get("dimension_bindings") or {}


def judge(label, record, params):
    bound = record.get("time_complexity")
    if not bound:
        return "ABSTAINED"
    if label == "UNKNOWN_OK":
        return "CLAIMED_ON_UNKNOWN_OK"
    got = degrees(bound)
    if label == "exp":
        return "CORRECT" if got == "exp" else "UNDERESTIMATE"
    if got == "exp":
        return "OVERESTIMATE"
    if isinstance(label, str) and label.startswith("sum:"):
        ok = len(got) == 2 and all("log" not in t and sum(t.values()) == 1 for t in got)
        return "CORRECT" if ok else "OVERESTIMATE" if all(sum(v for k, v in t.items() if k != "log") >= 1 for t in got) else "UNDERESTIMATE"
    # Translate the analyzer's letters to parameter positions through the bindings.
    bindings = record.get("dimension_bindings") or {}
    def position(letter):
        source = str(bindings.get(letter, ""))
        root = source.split(":")[0]
        return f"d{params.index(root) + 1}" if root in params else letter
    want_poly = {k: v for k, v in label.items() if k != "log"}
    want_log = label.get("log", 0)
    # Highest term of the reported sum.
    best = None
    for term in got:
        mapped = {}
        for k, v in term.items():
            if k == "log":
                continue
            mapped[position(k)] = mapped.get(position(k), 0) + v
        key = (sum(mapped.values()), term.get("log", 0))
        if best is None or key > best[0]:
            best = (key, mapped, term.get("log", 0))
    _, mapped, logs = best
    if mapped == want_poly and logs == want_log and len(got) == 1:
        return "CORRECT"
    if all(mapped.get(k, 0) >= v for k, v in want_poly.items()) and (mapped, logs) != (want_poly, want_log):
        if sum(mapped.values()) > sum(want_poly.values()) or logs > want_log or len(got) > 1:
            return "OVERESTIMATE"
    return "UNDERESTIMATE"


def python_record(src, name):
    report = asyncio.run(discover_sources({"held.py": src}, "heldout", "frozen"))
    function = next((f for f in report.functions if f.name == name), None)
    from domain.services.pr_algorithm_intelligence_service import static_findings
    return static_findings({**function.model_dump(), "language": "python"}, src)["complexity"]


def js_record(src, name):
    report = asyncio.run(discover_sources({"held.js": src}, "heldout", "frozen"))
    function = next(f for f in report.functions if f.name == name)
    return estimate_lowered(function.structure.get("semantic_ir"), "javascript")


def params_of(src, name, js=False):
    if js:
        m = re.search(r"function\s+" + name + r"\s*\(([^)]*)\)", src)
        return [p.strip().split(":")[0] for p in m.group(1).split(",") if p.strip()]
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    return [a.arg for a in fn.args.args]


def main():
    rows, summary = [], {}
    for lang, corpus, fn in (("python", PY, python_record), ("javascript", JS, js_record)):
        for cid, (src, name, label) in corpus.items():
            record = fn(src, name)
            verdict = judge(label, record, params_of(src, name, js=lang == "javascript"))
            if verdict == "ABSTAINED" and label == "UNKNOWN_OK":
                verdict = "CORRECT_ABSTENTION"
            rows.append({"id": cid, "language": lang, "label": label, "verdict": verdict,
                         "time": record.get("time_complexity"), "space": record.get("space_complexity"),
                         "bindings": record.get("dimension_bindings"), "conditional": record.get("conditional", False),
                         "reason": (record.get("unknown_reasons") or [None])[0]})
            summary.setdefault(lang, {}).setdefault(verdict, 0)
            summary[lang][verdict] += 1
    for row in rows:
        print(f"{row['id']} {row['language'][:2]} {row['verdict']:<24} {row['time']} | {row['space']} | {str(row['reason'])[:90]}")
    print(json.dumps(summary))
    json.dump({"rows": rows, "summary": summary}, open(sys.argv[2], "w"), indent=1, ensure_ascii=False)


main()
