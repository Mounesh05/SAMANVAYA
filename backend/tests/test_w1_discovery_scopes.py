"""Closure W1 / AL2-CORE-03: every discovery scope is pinned and fully accounted for.

Whole repository, a selected directory (its files passed as the changed scope) and
a truncated snapshot each record the pinned revision and the exact source hash per
function, and the coverage record says what was and was not analysed. A bound that
drops anything makes coverage incomplete; nothing is silently omitted.
"""

import asyncio
import hashlib

import pytest

from intelligence.algorithms.discovery import service
from intelligence.algorithms.discovery.service import discover_repository

REVISION = "0123456789abcdef0123456789abcdef01234567"
FILES = {
    "app/core/sum.py": "def total(xs):\n    s = 0\n    for x in xs:\n        s += x\n    return s\n",
    "app/core/find.py": "def find(xs, t):\n    for i, x in enumerate(xs):\n        if x == t:\n            return i\n    return -1\n",
    "app/web/view.js": "function view(xs) { return xs.map(x => x * 2); }\n",
    "lib/util.py": "def first(xs):\n    return xs[0]\n",
}


def repository(tmp_path, files=FILES):
    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.encode())
    return tmp_path


def discover(root, changed=()):
    return asyncio.run(discover_repository(str(root), "repo", REVISION, list(changed)))


def test_a_whole_repository_scope_is_pinned_and_complete(tmp_path):
    report = discover(repository(tmp_path))
    assert report.source_revision == REVISION and report.coverage["complete"] is True
    assert report.coverage["files_received"] == report.coverage["files_analysed"] == len(FILES)
    assert {f.path for f in report.functions} == set(FILES)
    for function in report.functions:
        assert function.source_revision == REVISION
        assert function.source_hash == hashlib.sha256(FILES[function.path].encode()).hexdigest()


def test_a_selected_directory_is_analysed_first_and_reported(tmp_path):
    selected = sorted(p for p in FILES if p.startswith("app/core/"))
    report = discover(repository(tmp_path), selected)
    coverage = report.coverage
    assert coverage["changed_files"] == coverage["changed_files_analysed"] == len(selected)
    assert coverage["changed_files_not_analysed"] == [] and coverage["complete"] is True
    assert [f.path for f in report.functions][:len(selected)] == selected


def test_a_file_bound_truncation_is_reported_and_marks_coverage_incomplete(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_FILES", 2)
    report = discover(repository(tmp_path), ["lib/util.py"])
    assert report.coverage["complete"] is False
    assert any(d["kind"] == "file_bound" for d in report.diagnostics)
    assert report.coverage["files_analysed"] <= 2
    assert "lib/util.py" in {f.path for f in report.functions}  # the selected file survives the bound
    assert report.status == "partial"


def test_an_oversized_source_is_reported_not_silently_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_SOURCE_BYTES", 60)
    report = discover(repository(tmp_path))
    bounded = {d["path"] for d in report.diagnostics if d["kind"] == "source_bound"}
    assert bounded and report.coverage["complete"] is False
    assert bounded.isdisjoint({f.path for f in report.functions})
    assert bounded | {f.path for f in report.functions} == set(FILES)  # every file is accounted for


def test_a_changed_source_gets_a_new_hash_under_the_same_revision_label(tmp_path):
    first = {f.path: f.source_hash for f in discover(repository(tmp_path)).functions}
    (tmp_path / "lib/util.py").write_bytes(b"def first(xs):\n    return xs[-1]\n")
    second = {f.path: f.source_hash for f in discover(tmp_path).functions}
    assert first["lib/util.py"] != second["lib/util.py"]
    assert {p: h for p, h in first.items() if p != "lib/util.py"} == {p: h for p, h in second.items() if p != "lib/util.py"}


def test_a_missing_snapshot_is_unavailable_with_its_revision(tmp_path):
    report = discover(tmp_path / "absent")
    assert report.status == "unavailable" and report.source_revision == REVISION
    assert report.diagnostics[0]["kind"] == "source_unavailable" and not report.functions
