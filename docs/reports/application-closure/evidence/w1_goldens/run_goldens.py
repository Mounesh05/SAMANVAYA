"""Run the independent golden programs through the real Python and JS/TS engines.

Usage (inside samanvaya-test image, backend on PYTHONPATH, typescript in NODE_PATH):
    python run_goldens.py <backend_dir> <out_json>
"""
import ast
import json
import re
import subprocess
import sys

sys.path.insert(0, sys.argv[1])
sys.path.insert(0, "/probe")
from golden_sources import EXPECTED_TIME, JS, PY, TS  # noqa: E402
from intelligence.algorithms.discovery import complexity  # noqa: E402

NODE = r"""
const ts = require('typescript');
const {estimate} = require(process.argv[1] + '/benchmark_worker/static_cost.cjs');
const {lower} = require(process.argv[1] + '/benchmark_worker/lower_to_ir.cjs');
const cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = {};
for (const [key, [text, name, lang]] of Object.entries(cases)) {
  const sf = ts.createSourceFile('f.' + (lang === 'typescript' ? 'ts' : 'js'), text, ts.ScriptTarget.ES2022, true);
  let fn = null;
  (function visit(n) { if (!fn && ts.isFunctionDeclaration(n) && n.name && n.name.text === name) fn = n; ts.forEachChild(n, visit); })(sf);
  try { out[key] = fn ? {legacy: estimate(ts, fn, sf), ir: lower(ts, fn, sf)} : {legacy: {status: 'missing'}, ir: null}; } catch (e) { out[key] = {legacy: {status: 'error', error: String(e).slice(0, 200)}, ir: null}; }
}
process.stdout.write(JSON.stringify(out));
"""


def parse_bound(text):
    """'O(n² log n)' -> list of terms, each {dim: exp, 'log': k}; None if absent."""
    if not text:
        return None
    m = re.fullmatch(r"O\((.*)\)", text.strip())
    if not m:
        return "unparsed:" + text
    body = m.group(1)
    if re.search(r"\^|φ|phi", body) and re.search(r"\d\^|\^n|φ", body):
        return "exp"
    terms = []
    for raw in re.split(r"\s\+\s", body):
        term = {}
        raw = raw.replace("(", "").replace(")", "")
        logs = re.findall(r"log\s+(\w)", raw)
        if logs:
            term["log"] = len(logs)
        raw = re.sub(r"log\s+\w", " ", raw)
        sup = {"²": 2, "³": 3, "⁴": 4}
        for token in re.findall(r"[A-Za-z](?:[²³⁴]|\^\d+)?", raw):
            base, exp = token[0], 1
            if len(token) > 1:
                exp = sup.get(token[1], None) or int(token[2:])
            term[base] = term.get(base, 0) + exp
        if raw.strip() == "1":
            term = {}
        terms.append(term)
    return terms


def verdict(gid, record):
    expected = EXPECTED_TIME[gid]
    status = (record or {}).get("status")
    bound = parse_bound((record or {}).get("time_complexity"))
    abstained = bound is None or status in ("unknown", "partial", "unsupported", "missing", "error")
    if expected is None:
        return "PASS(abstain)" if abstained else f"WRONG(claimed {record.get('time_complexity')})"
    if expected == "derive-or-unknown":
        return "PASS(abstain)" if abstained else f"CHECK({record.get('time_complexity')})"
    if abstained:
        return "UNKNOWN"
    if expected == "exp":
        return "PASS" if bound == "exp" else f"WRONG({record.get('time_complexity')})"
    if isinstance(bound, str):
        return f"WRONG({record.get('time_complexity')})"
    if isinstance(expected, str) and expected.startswith("sum:"):
        ok = len(bound) == 2 and all(sum(v for k, v in t.items() if k != "log") == 1 and "log" not in t for t in bound) \
            and len({k for t in bound for k in t}) == 2
        return "PASS" if ok else f"WRONG({record.get('time_complexity')})"
    if len(bound) != 1:
        return f"WRONG({record.get('time_complexity')})"
    got = bound[0]
    got_shape = sorted(v for k, v in got.items() if k != "log")
    exp_shape = sorted(v for k, v in expected.items() if k != "log")
    if got_shape == exp_shape and got.get("log", 0) == expected.get("log", 0):
        return "PASS"
    return f"WRONG({record.get('time_complexity')})"


def py_record(src, name):
    """Same path as production: discovery facts feed the estimator."""
    import asyncio
    from intelligence.algorithms.discovery.service import discover_sources
    report = asyncio.run(discover_sources({"module.py": src}, "golden-repository", "golden-revision"))
    function = next((f for f in report.functions if f.name == name), None)
    tree = ast.parse(src)
    node = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    facts = list(function.evidence) if function else []
    return complexity.estimate(node, name, facts=facts, parameter_annotations={})


def main():
    results = {}
    for gid, (src, name) in PY.items():
        rec = py_record(src, name)
        results.setdefault(gid, {})["python"] = {"record": {k: rec.get(k) for k in ("status", "time_complexity", "space_complexity", "dimension_bindings", "unknown_reasons")}, "verdict": verdict(gid, rec)}
    payload = {}
    for gid, (src, name) in JS.items():
        payload[gid + "|javascript"] = [src, name, "javascript"]
    for gid, (src, name) in TS.items():
        payload[gid + "|typescript"] = [src, name, "typescript"]
    proc = subprocess.run(["node", "-e", NODE, sys.argv[1]], input=json.dumps(payload), capture_output=True, text=True, timeout=120)
    if proc.returncode:
        print(proc.stderr[:2000])
        raise SystemExit(1)
    from intelligence.algorithms.discovery.lowered import estimate_lowered
    mode = sys.argv[3] if len(sys.argv) > 3 else "shared"
    for key, both in json.loads(proc.stdout).items():
        gid, lang = key.split("|")
        rec = both["legacy"] if mode == "legacy" else estimate_lowered(both["ir"], lang)
        if mode != "legacy":
            rec["error"] = (both["ir"] or {}).get("reason")
        results[gid][lang] = {"record": {k: rec.get(k) for k in ("status", "time_complexity", "space_complexity", "dimension_bindings", "unknown_reasons", "error")}, "verdict": verdict(gid, rec)}
    summary = {}
    for gid in PY:
        row = [gid]
        for lang in ("python", "javascript", "typescript"):
            v = results[gid][lang]["verdict"]
            summary.setdefault(lang, {}).setdefault(v.split("(")[0], 0)
            summary[lang][v.split("(")[0]] += 1
            row.append(f"{lang[:2]}={v} [{results[gid][lang]['record'].get('time_complexity')} / {results[gid][lang]['record'].get('space_complexity')}]")
        print(" | ".join(row))
    print(json.dumps(summary))
    json.dump({"results": results, "summary": summary}, open(sys.argv[2], "w"), indent=1, ensure_ascii=False)


main()
