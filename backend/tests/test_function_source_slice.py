"""The experiment pre-fill returns exactly the analysed function, or refuses."""
import hashlib

import pytest
from fastapi import HTTPException

from api.routes.algorithms import function_slice

TEXT = "import os\n\ndef add(a, b):\n    return a + b\n"
FN = {"source_hash": hashlib.sha256(TEXT.encode()).hexdigest(), "line": 3, "end_line": 4}


def test_slices_the_recorded_lines():
    assert function_slice(TEXT, FN) == "def add(a, b):\n    return a + b\n"


@pytest.mark.parametrize("text, fn", [(TEXT + "# edited\n", FN), (TEXT, {**FN, "end_line": 9})])
def test_refuses_changed_source_or_bad_lines(text, fn):
    with pytest.raises(HTTPException) as error:
        function_slice(text, fn)
    assert error.value.status_code == 409


MODULE = '''import heapq
from collections import deque as dq
from .models import Task

LIMIT = 3


def helper(xs):
    return heapq.nsmallest(LIMIT, xs)


@staticmethod
def unrelated():
    return dq()


def linear_search(tasks: list[Task], keyword: str) -> list[Task]:
    return helper([t for t in tasks if keyword in t])
'''


def test_python_candidate_bundles_same_file_dependencies_and_reports_relative_imports():
    from api.routes.algorithms import candidate_source
    fn = {"language": "python", "name": "linear_search", "line": 17, "end_line": 18,
          "source_hash": hashlib.sha256(MODULE.encode()).hexdigest()}
    result = candidate_source(MODULE, fn)
    source = result["source"]
    assert source.startswith("from __future__ import annotations")
    assert "import heapq" in source and "LIMIT = 3" in source and "def helper" in source
    assert "unrelated" not in source and "deque" not in source
    assert result["omitted_imports"] == ["from .models import Task"]
    namespace = {}
    exec(compile(source, "candidate.py", "exec"), namespace)  # defines despite the missing Task
    assert namespace["linear_search"](["ab", "b", "abc"], "b") == ["ab", "abc", "b"]
