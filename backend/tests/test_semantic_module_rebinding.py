"""A statically lowered declaration is not proof of the active runtime binding."""
import pytest

from intelligence.algorithms import semantic


@pytest.mark.parametrize('source', [
    '''def helper(xs): return 0

def subject(xs): return helper(xs)

def helper(xs):
    for x in xs: pass
''',
    '''def helper(xs): return 0

def subject(xs): return helper(xs)

helper = external
''',
    '''from math import sqrt

def subject(n): return sqrt(n)

sqrt = external
''',
    '''def helper(xs): return 0

def subject(xs): return helper(xs)

if flag:
    helper = external
''',
])
def test_ambiguous_module_binding_does_not_get_a_static_cost(source):
    module = semantic.lower(source, 'sample.py', 'python')
    record = semantic.analyze(module, 'subject')
    assert record['time_complexity'] is None
    assert any(c['resolution'] == 'UNRESOLVED' for c in record['call_resolution'])


def test_unambiguous_module_function_remains_resolvable():
    source = '''def helper(xs):
    for x in xs: pass

def subject(xs): return helper(xs)
'''
    module = semantic.lower(source, 'sample.py', 'python')
    record = semantic.analyze(module, 'subject')
    assert record['time_complexity'] == 'O(n)'
    assert any(c['resolution'] == 'RESOLVED_STATIC' for c in record['call_resolution'])
