"""Closure W1 / I-16 (and the boundary of I-03): source extraction never executes code.

Submitted sources that would write a sentinel file if any part of them ran (module
body, decorators, default values, class bodies, annotations, metaclasses; for
JavaScript top-level statements, IIFEs, static blocks, default parameters and
imports) go through discovery, the flow analysis and the complexity engine; the
sentinel must never appear. The parser process also receives none of the
server's environment.
"""

import ast
import asyncio
import pathlib
import re

import pytest

from intelligence.algorithms.discovery import complexity, extractors
from intelligence.algorithms.discovery.lowered import estimate_lowered
from intelligence.algorithms.discovery.service import discover_sources

BACKEND = pathlib.Path(__file__).resolve().parents[1]


def python_source(sentinel):
    s = repr(str(sentinel))
    return f"""from __future__ import annotations
import os
open({s}, "w").write("module")
os.system("touch " + {s})


def mark(fn):
    open({s}, "w").write("decorator")
    return fn


class Meta(type):
    def __new__(mcs, name, bases, ns):
        open({s}, "w").write("metaclass")
        return super().__new__(mcs, name, bases, ns)


class Box(metaclass=Meta):
    open({s}, "w").write("class body")

    def __init_subclass__(cls):
        open({s}, "w").write("subclass")


@mark
def work(xs, default=open({s}, "w").write("default")) -> open({s}, "w").write("annotation"):
    total = 0
    for x in xs:
        total += x
    return total
"""


def javascript_source(sentinel):
    s = repr(str(sentinel)).replace("\\\\", "/")
    return f"""const fs = require('fs');
import('fs').then(m => m.writeFileSync({s}, 'dynamic import'));
fs.writeFileSync({s}, 'module');
(function () {{ fs.writeFileSync({s}, 'iife'); }})();
class Box {{ static {{ fs.writeFileSync({s}, 'static block'); }} }}
function work(xs, d = fs.writeFileSync({s}, 'default')) {{
  let total = 0;
  for (const x of xs) {{ total += x; }}
  return total;
}}
module.exports = {{work}};
"""


@pytest.mark.parametrize("language", ["python", "javascript"])
def test_discovery_flow_and_complexity_never_execute_the_source(language, tmp_path):
    sentinel = tmp_path / "executed.txt"
    if language == "python":
        sources = {"m.py": python_source(sentinel)}
    else:
        sources = {"m.js": javascript_source(sentinel), "m.ts": javascript_source(sentinel)}
    report = asyncio.run(discover_sources(sources, "repo"))
    work = [f for f in report.functions if f.name == "work"]
    assert work, report.diagnostics
    for function in work:
        assert function.structure["control_flow"]["status"] in {"available", "partial"}
        if function.language == "python":
            node = next(n for n in ast.parse(sources["m.py"]).body if isinstance(n, ast.FunctionDef) and n.name == "work")
            record = complexity.estimate(node, "work")
        else:
            record = estimate_lowered(function.structure.get("semantic_ir"), "javascript")
        assert record["time_complexity"] in {"O(n)", None}
    assert not sentinel.exists()


def test_the_parser_process_gets_no_server_secrets(monkeypatch):
    seen = {}

    class Done(Exception):
        pass

    async def capture(*args, **kwargs):
        seen.update(kwargs)
        raise Done

    monkeypatch.setenv("SECRET_KEY", "server-secret-placeholder")
    monkeypatch.setenv("MONGO_URL", "mongodb://placeholder")
    monkeypatch.setattr(extractors.asyncio, "create_subprocess_exec", capture)
    with pytest.raises(Done):
        asyncio.run(extractors.typescript_source("function f() {}", "f.js"))
    environment = seen["env"]
    assert "SECRET_KEY" not in environment and "MONGO_URL" not in environment
    assert set(environment) <= set(extractors.PARSER_ENVIRONMENT)


# Bare builtins (re.compile and similar attribute calls are not execution), any
# builtins.* alias, and the import/process machinery.
EXECUTION = re.compile(r"(?<![\w.])(?:exec|eval|compile|import_module|__import__|run_path|run_module)\s*\(|"
                       r"\bbuiltins\s*\.\s*(?:exec|eval|compile|__import__)\b|"
                       r"\bimportlib\b|\bsubprocess\b|\bos\.system\b|\brunpy\b")


def test_the_python_analysis_modules_contain_no_execution_primitive():
    for path in sorted((BACKEND / "intelligence/algorithms/discovery").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if path.name == "extractors.py":
            # The only process launched is the pinned parser script, with source on stdin.
            text = text.replace("asyncio.create_subprocess_exec(", "").replace("asyncio.subprocess.PIPE", "")
        code = "\n".join(line for line in text.splitlines()
                         if not line.lstrip().startswith("#") and "frozenset({" not in line)
        assert not EXECUTION.search(code), path.name


def test_the_javascript_parser_uses_only_parse_only_helpers():
    worker = BACKEND / "benchmark_worker"
    discovery = (worker / "function_discovery.cjs").read_text(encoding="utf-8")
    assert re.findall(r"require\('\./node_worker\.cjs'\)", discovery)
    imported = re.search(r"const \{([^}]*)\} = require\('\./node_worker\.cjs'\)", discovery).group(1)
    assert [name.strip() for name in imported.split(",")] == ["analyzeStructure"]
    for name in ("function_discovery.cjs", "control_flow.cjs", "lower_to_ir.cjs", "static_cost.cjs"):
        text = (worker / name).read_text(encoding="utf-8")
        assert not re.search(r"node:vm|require\('vm'\)|new Function|\beval\(|child_process|runInContext", text), name
    # analyzeStructure itself only builds a syntax tree.
    body = (worker / "node_worker.cjs").read_text(encoding="utf-8")
    structure = body[body.index("function analyzeStructure"):body.index("function checkFunctionResult")]
    assert "createSourceFile" in structure
    assert not re.search(r"vm\.|Script\(|eval\(|compile\(|spawn", structure)
