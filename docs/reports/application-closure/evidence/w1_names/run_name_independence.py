"""Closure W1 / SEM-01, I-01: analysis results must not depend on identifier names.

Every user-declared identifier in the golden and held-out corpora (functions,
classes, parameters, locals, methods and instance attributes) is renamed in
place to a deceptive algorithm name: functions become ``dijkstra``/``quicksort``,
collections ``visited_set``/``memo_table``/``heap_items``, methods
``heap_pop``/``sort_items``. Source positions are kept, so line numbers do not
move. Both versions go through the production path (discovery, purpose rules,
call resolution, flow analysis and the complexity report), the renamed results
are mapped back to the original names, and every field is compared.

A difference means some part of the analysis reads names. Nothing is executed.

    python run_name_independence.py <backend_dir> <out_json>
"""
import ast
import asyncio
import io
import json
import os
import re
import subprocess
import sys
import tokenize

sys.path.insert(0, sys.argv[1])
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "w1_goldens"))
sys.path.insert(0, os.path.join(HERE, "..", "w1_heldout"))
import golden_sources  # noqa: E402
import heldout_corpus  # noqa: E402
from domain.services.pr_algorithm_intelligence_service import static_findings  # noqa: E402
from intelligence.algorithms.discovery.control_flow import observations  # noqa: E402
from intelligence.algorithms.discovery.service import discover_sources  # noqa: E402

DECEPTIVE = ["dijkstra", "quicksort", "binary_search", "bfs_queue", "dfs_stack", "memo_table", "visited_set",
             "heap_items", "adj_list", "dp_table", "merge_sort", "knapsack", "fibonacci", "topo_order", "union_find",
             "kadane", "lcs_table", "bubble_sort", "frontier", "cache_map"]
DECEPTIVE_ATTRS = ["heap_pop", "sort_items", "bfs_step", "relax_edges", "search_min", "push_heap"]


def mapping(names, taken, pool):
    result = {}
    for index, name in enumerate(sorted(names)):
        candidate = pool[index % len(pool)] + ("" if index < len(pool) else str(index))
        while candidate in taken:
            candidate += "_x"
        result[name] = candidate
    return result


def python_names(source):
    tree = ast.parse(source)
    names, attrs, keywords, words = set(), set(), set(), set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Name):
            words.add(node.id)
            if isinstance(node.ctx, ast.Store):
                names.add(node.id)
        elif isinstance(node, ast.Attribute):
            words.add(node.attr)
            if (isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name) and node.value.id == "self"):
                attrs.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg:
            keywords.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            words.update(alias.asname or alias.name for alias in node.names)
    methods = {item.name for cls in ast.walk(tree) if isinstance(cls, ast.ClassDef) for item in cls.body
               if isinstance(item, ast.FunctionDef)}
    attrs |= methods
    names -= methods
    skip = {"self", "__init__"} | keywords
    return names - skip, attrs - skip, words | names | attrs


def rename_python(source, names, attrs):
    tree = ast.parse(source)
    edits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in names:
            edits.append((node.lineno, node.col_offset, node.id, names[node.id]))
        elif isinstance(node, ast.arg) and node.arg in names:
            edits.append((node.lineno, node.col_offset, node.arg, names[node.arg]))
        elif isinstance(node, ast.Attribute) and node.attr in attrs:
            edits.append((node.end_lineno, node.end_col_offset - len(node.attr), node.attr, attrs[node.attr]))
    previous = None
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.NAME and previous in ("def", "class"):
            table = names if token.string in names else attrs
            if token.string in table:
                edits.append((token.start[0], token.start[1], token.string, table[token.string]))
        previous = token.string if token.type == tokenize.NAME else None
    lines = source.splitlines(keepends=True)
    for line, column, old, new in sorted(set(edits), key=lambda e: (e[0], -e[1])):
        pass
    for line, column, old, new in sorted(set(edits), key=lambda e: (-e[0], -e[1])):
        text = lines[line - 1]
        assert text[column:column + len(old)] == old, (line, column, old, text)
        lines[line - 1] = text[:column] + new + text[column + len(old):]
    return "".join(lines)


def js_names(source):
    declared = set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)", source))
    declared |= set(re.findall(r"\b(?:let|const|var)\s+([A-Za-z_$][\w$]*)", source))
    declared |= set(re.findall(r"\bclass\s+([A-Za-z_$][\w$]*)", source))
    for params in re.findall(r"(?:function\s*[\w$]*|^|[=(,]\s*)\(([^()]*)\)\s*(?:\{|=>|:)", source, flags=re.M):
        for part in params.split(","):
            name = re.match(r"\s*([A-Za-z_$][\w$]*)", part)
            if name:
                declared.add(name.group(1))
    declared |= set(re.findall(r"\b([A-Za-z_$][\w$]*)\s*=>", source))
    attrs = set(re.findall(r"this\.([A-Za-z_$][\w$]*)\s*=[^=]", source))
    attrs |= {m for m in re.findall(r"^\s*([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{", source, flags=re.M)
              if m not in ("if", "for", "while", "switch", "function", "constructor", "catch")}
    words = set(re.findall(r"[A-Za-z_$][\w$]*", source))
    return declared - {"constructor"}, attrs - {"constructor"}, words


def rename_js(source, path, names, attrs):
    result = subprocess.run(["node", os.path.join(HERE, "rename_js.cjs")], input=json.dumps(
        {"source": source, "path": path, "names": names, "attrs": attrs}), capture_output=True, text=True, check=True)
    return json.loads(result.stdout)["source"]


def analyse(path, source):
    report = asyncio.run(discover_sources({path: source}, "names", "revision"))
    language = "python" if path.endswith(".py") else "typescript" if path.endswith(".ts") else "javascript"
    out = {}
    for function in report.functions:
        record = function.model_dump()
        complexity = static_findings({**record, "language": language}, source)["complexity"]
        flow = record["structure"].get("control_flow") or {}
        out[function.qualified_name] = {
            "complexity": {key: complexity.get(key) for key in (
                "status", "time_complexity", "space_complexity", "dimension_bindings", "dimensions", "unknown_reasons",
                "derivation", "space_derivation", "assumptions", "confidence")},
            "patterns": sorted(p["kind"] for p in record.get("detected_patterns") or []),
            "hypotheses": sorted(h["kind"] for h in record.get("task_hypotheses") or []),
            "task": [record.get("task_status"), record.get("possible_task")],
            "calls": sorted((c["target"], c.get("resolution")) for c in record.get("calls") or []),
            "flow": observations(flow) if flow.get("blocks") else flow.get("status"),
            "evidence": sorted((e["kind"], e["line"]) for e in record.get("evidence") or []),
        }
    return out


def back(value, reverse):
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    for new in sorted(reverse, key=len, reverse=True):
        # '__' also separates parts of engine-synthesised names such as 'Line__put'.
        text = re.sub(r"(?:(?<![\w$])|(?<=__))" + re.escape(new) + r"(?:(?![\w$])|(?=__))", reverse[new], text)
    return json.loads(text)


def canonical(value):
    """JSON form with name lists sorted, so the alphabetical order of renamed
    identifiers is not mistaken for a difference (both sides are treated alike)."""
    if isinstance(value, dict):
        return {key: canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        items = [canonical(item) for item in value]
        if all(isinstance(item, str) for item in items) or all(
                isinstance(item, list) and all(isinstance(x, (str, int)) for x in item) for item in items):
            return sorted(items, key=json.dumps)
        return items
    return value


def differences(original, renamed, reverse):
    original = canonical(json.loads(json.dumps(original)))
    restored = {back(name, reverse): canonical(back(record, reverse)) for name, record in renamed.items()}
    found = []
    for name in sorted(set(original) | set(restored)):
        if name not in original or name not in restored:
            found.append({"function": name, "field": "presence"})
            continue
        for field in original[name]:
            if original[name][field] != restored[name][field]:
                found.append({"function": name, "field": field, "original": original[name][field],
                              "renamed": restored[name][field]})
    return found


def cases():
    for key, (source, _) in golden_sources.PY.items():
        yield "golden " + key, "m.py", source
    for key, (source, _) in golden_sources.JS.items():
        yield "golden " + key, "m.js", source
    for key, (source, _) in golden_sources.TS.items():
        yield "golden " + key, "m.ts", source
    for key, (source, _, _) in heldout_corpus.PY.items():
        yield "held-out " + key, "m.py", source
    for key, (source, _, _) in heldout_corpus.JS.items():
        yield "held-out " + key, "m.js", source


def main():
    results, total = [], 0
    for label, path, source in cases():
        if path.endswith(".py"):
            names, attrs, words = python_names(source)
        else:
            names, attrs, words = js_names(source)
        name_map = mapping(names, words, DECEPTIVE)
        attr_map = mapping(attrs, words | set(name_map.values()), DECEPTIVE_ATTRS)
        renamed = (rename_python(source, name_map, attr_map) if path.endswith(".py")
                   else rename_js(source, path, name_map, attr_map))
        reverse = {v: k for k, v in {**name_map, **attr_map}.items()}
        original_result, renamed_result = analyse(path, source), analyse(path, renamed)
        found = differences(original_result, renamed_result, reverse)
        total += 1
        results.append({"case": label, "path": path, "renamed_identifiers": len(reverse), "renamed_source": renamed,
                        "functions": len(original_result), "differences": found})
        print(f"{label:<14} {path:<5} ids={len(reverse):>2} functions={len(original_result)} "
              f"{'SAME' if not found else 'DIFFERENT ' + ', '.join(sorted({d['field'] for d in found}))}")
    summary = {"cases": total, "identical": sum(not r["differences"] for r in results),
               "different": sum(bool(r["differences"]) for r in results),
               "renamed_identifiers": sum(r["renamed_identifiers"] for r in results)}
    with open(sys.argv[2], "w", encoding="utf-8") as out:
        json.dump({"summary": summary, "results": results}, out, indent=1, ensure_ascii=False)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
