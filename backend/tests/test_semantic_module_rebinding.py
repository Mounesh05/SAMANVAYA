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


@pytest.mark.parametrize('source', [
    '''def subject(xs):
    def helper(xs): return 0
    def helper(xs):
        for x in xs: pass
    return helper(xs)
''',
    '''def helper(xs): return 0

def replacement(xs):
    for x in xs: pass

def setup():
    global helper
    helper = replacement

def subject(xs): return helper(xs)
''',
    '''def helper(xs): return 0

from other import *

def subject(xs): return helper(xs)
''',
    '''from other import *

def subject(xs): return len(xs)
''',
    '''def subject(xs):
    def helper(xs): return 0
    def setup():
        nonlocal helper
        helper = external
    setup()
    return helper(xs)
''',
])
def test_dynamic_callable_identity_is_not_assumed(source):
    record = semantic.analyze(semantic.lower(source, 'sample.py', 'python'), 'subject')
    assert record['time_complexity'] is None


def test_comprehension_iteration_target_does_not_rebind_module_function():
    source = '''def helper(xs):
    for x in xs: pass

values = [helper for helper in range(2)]

def subject(xs): return helper(xs)
'''
    record = semantic.analyze(semantic.lower(source, 'sample.py', 'python'), 'subject')
    assert record['time_complexity'] == 'O(n)'


def test_comprehension_walrus_can_rebind_module_function():
    source = '''def helper(xs): return 0

values = [(helper := external) for x in range(2)]

def subject(xs): return helper(xs)
'''
    record = semantic.analyze(semantic.lower(source, 'sample.py', 'python'), 'subject')
    assert record['time_complexity'] is None


def test_wildcard_does_not_hide_unambiguous_local_function():
    source = '''from other import *

def subject(xs):
    def helper(xs):
        for x in xs: pass
    return helper(xs)
'''
    record = semantic.analyze(semantic.lower(source, 'sample.py', 'python'), 'subject')
    assert record['time_complexity'] == 'O(n)'
