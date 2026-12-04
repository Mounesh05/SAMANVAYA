"""String methods on a str-annotated parameter have a known linear cost."""
import pytest

from intelligence.algorithms import semantic


@pytest.mark.parametrize("method", ["casefold", "lower", "title", "rstrip", "endswith(suffix)"])
def test_str_method_on_annotated_parameter_is_bounded(method):
    call = method if "(" in method else method + "()"
    module = semantic.lower(f"def subject(keyword: str, suffix: str):\n    return keyword.{call}\n", "sample.py", "python")
    record = semantic.analyze(module, "subject")
    assert record["time_complexity"] is not None, record["unknown_reasons"]


def test_unmodelled_method_on_known_type_names_the_type():
    module = semantic.lower("def subject(keyword: str):\n    return keyword.zfill(3)\n", "sample.py", "python")
    record = semantic.analyze(module, "subject")
    assert record["time_complexity"] is None
    assert any("'str.zfill()' has no cost model" in r for r in record["unknown_reasons"])
