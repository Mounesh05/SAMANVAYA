"""Analyzer remediation comes from the pinned tools' own output (captured from samanvaya-quality:3)."""
import json

from intelligence.analyzers.base import trusted_docs_url
from intelligence.analyzers.javascript.analyzer import JavaScriptAnalyzer
from intelligence.analyzers.python.analyzer import PythonAnalyzer

RUFF = [
    {"code": "F401", "filename": "/tmp/a.py", "location": {"row": 1, "column": 8}, "message": "`os` imported but unused",
     "fix": {"applicability": "safe", "message": "Remove unused import: `os`", "edits": []},
     "url": "https://docs.astral.sh/ruff/rules/unused-import"},
    {"code": "F841", "filename": "/tmp/a.py", "location": {"row": 4, "column": 5},
     "message": "Local variable `x` is assigned to but never used",
     "fix": {"applicability": "unsafe", "message": "Remove assignment to unused variable `x`", "edits": []},
     "url": "https://docs.astral.sh/ruff/rules/unused-variable"},
    {"code": "E501", "filename": "/tmp/a.py", "location": {"row": 5, "column": 1}, "message": "Line too long",
     "fix": None, "url": "https://evil.example/phish"},
]


def test_ruff_fix_and_docs_are_kept():
    unused, variable, long_line = PythonAnalyzer._parse_ruff(json.dumps(RUFF), ["a.py"])
    assert unused.suggested_fix == "Remove unused import: `os`. Ruff can apply this with `ruff check --fix`."
    assert unused.docs_url == "https://docs.astral.sh/ruff/rules/unused-import"
    assert variable.suggested_fix.endswith("`ruff check --fix --unsafe-fixes`.")
    assert long_line.suggested_fix is None and long_line.docs_url is None  # untrusted host dropped


def test_eslint_suggestion_and_core_rule_docs_are_kept():
    report = [{"filePath": "/repo/a.js", "messages": [
        {"ruleId": "no-unused-vars", "severity": 1, "line": 1, "message": "'a' is assigned a value but never used.",
         "suggestions": [{"desc": "Remove unused variable 'a'.", "fix": {}}]},
        {"ruleId": "react/jsx-key", "severity": 2, "line": 2, "message": "Missing key", "fix": {"range": [0, 1], "text": ""}},
    ]}]
    unused, plugin = JavaScriptAnalyzer._parse_eslint(json.dumps(report), ["a.js"], "/repo")
    assert unused.suggested_fix == "Remove unused variable 'a'."
    assert unused.docs_url == "https://eslint.org/docs/latest/rules/no-unused-vars"
    assert plugin.suggested_fix == "ESLint can apply this with `eslint --fix`." and plugin.docs_url is None


def test_only_known_documentation_hosts_are_trusted():
    assert trusted_docs_url("https://bandit.readthedocs.io/en/1.7.10/plugins/b101.html")
    assert trusted_docs_url("http://docs.astral.sh/ruff/rules/x") is None
    assert trusted_docs_url("https://docs.astral.sh.evil.example/ruff/") is None
    assert trusted_docs_url(None) is None
