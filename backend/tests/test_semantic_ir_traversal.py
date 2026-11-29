"""Regression controls for shared IR traversal and JS/TS sequence lowering."""
import pytest

from intelligence.algorithms import semantic
from intelligence.algorithms.semantic import ir


def test_walk_reaches_exception_handlers_and_spread_values():
    source = '''def subject(xs):
    try:
        return [*produce(xs)]
    except ValueError:
        recover(xs)
'''
    module = semantic.lower(source, 'sample.py', 'python')
    visited = []
    ir.walk(module['functions']['subject']['body'], visited.append)
    assert [n['callee']['name'] for n in visited if n.get('k') == 'call'] == [
        'produce', 'recover',
    ]


@pytest.mark.parametrize('hidden', ['handler', 'spread'])
def test_ir_validation_rejects_invalid_nested_node(hidden):
    module = semantic.lower('def subject():\n    return 0\n', 'sample.py', 'python')
    bad = {'k': 'foreign_expression', 'line': 2}
    if hidden == 'handler':
        body = [{'s': 'try', 'line': 2, 'body': [], 'handlers': [[
            {'s': 'expr', 'line': 2, 'value': bad},
        ]], 'else': [], 'finally': []}]
    else:
        body = [{'s': 'return', 'line': 2, 'value': {'k': 'spread', 'line': 2, 'value': bad}}]
    module['functions']['subject']['body'] = body
    with pytest.raises(ir.IRValidationError, match='unknown expression kind'):
        ir.validate_module(module)


def test_ir_node_budget_includes_nested_handler_and_spread(monkeypatch):
    module = semantic.lower('def subject():\n    return 0\n', 'sample.py', 'python')
    module['functions']['subject']['body'] = [{
        's': 'try', 'line': 2, 'body': [], 'else': [], 'finally': [],
        'handlers': [[{'s': 'expr', 'line': 3, 'value': {
            'k': 'spread', 'line': 3, 'value': {'k': 'const', 'line': 3, 'value': 0},
        }}]],
    }]
    monkeypatch.setattr(ir, 'MAX_NODES', 3)
    with pytest.raises(ir.IRValidationError, match='node bound exceeded'):
        ir.validate_module(module)


@pytest.mark.parametrize('language,extension', [('javascript', 'js'), ('typescript', 'ts')])
def test_sequence_expression_retains_left_operand_cost_and_right_value(language, extension):
    source = '''function expensive(xs) { for (const x of xs) {} }
function subject(xs) { return (expensive(xs), 0); }'''
    module = semantic.lower(source, 'sample.' + extension, language)
    assert not module['diagnostics']
    expression = module['functions']['subject']['body'][0]['value']
    assert expression['op'] == ','
    assert expression['left']['callee']['name'] == 'expensive'
    assert expression['right']['value'] == 0
    record = semantic.analyze(module, 'subject')
    assert record['time_complexity'] == 'O(n)'


@pytest.mark.parametrize('language,extension', [('javascript', 'js'), ('typescript', 'ts')])
def test_sequence_statement_and_nested_loop_updates_lower_in_order(language, extension):
    source = '''function subject(xs) {
  let i = 0, j = 0, k = 0;
  i++, j++, k++;
  for (; i < xs.length; i++, j++, k++) {}
  return k;
}'''
    module = semantic.lower(source, 'sample.' + extension, language)
    assert not module['diagnostics']
    body = module['functions']['subject']['body']
    assert [s['targets'][0]['name'] for s in body[3:6]] == ['i', 'j', 'k']
    assert [s['targets'][0]['name'] for s in body[6]['update']] == ['i', 'j', 'k']
