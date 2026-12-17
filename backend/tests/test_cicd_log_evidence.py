"""The CI/CD agent must see the analyzer's real evidence, and file upload must keep the endpoint's permission."""
import inspect
import json
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from agents import cicd_agent
from api.routes import cicd_logs
from intelligence.log_analyzer import LogAnalyzer

PYTEST_LOG = """tests/test_billing.py F
tests/test_auth.py F
FAILED tests/test_billing.py::test_invoice_total_with_tax - AssertionError: 10.5 != 10.50000001
FAILED tests/test_auth.py::test_token_expiry - KeyError: 'exp'
========= 2 failed, 10 passed in 1.20s =========
"""


def _prompt_for(evidence):
    model = Mock()
    model.invoke.return_value = json.dumps({'root_cause': 'x', 'affected_component': 'y', 'fix_recommendations': ['z'],
                                            'prevention': 'p', 'urgency': 'high', 'confidence': 0.5})
    original = cicd_agent.get_ollama_llm
    cicd_agent.get_ollama_llm = lambda **kwargs: model
    try:
        cicd_agent.cicd_analysis_node({'evidence': evidence, 'context': {'log_type': 'test'}, 'agent_history': [], 'errors': []})
    finally:
        cicd_agent.get_ollama_llm = original
    return model.invoke.call_args.args[0]


def test_prompt_carries_analyzer_evidence_and_no_invented_history():
    evidence = LogAnalyzer.analyze_test_log(PYTEST_LOG, 0, 0, 0, 1.2)
    prompt = _prompt_for(evidence)
    assert 'test_invoice_total_with_tax' in prompt and 'test_token_expiry' in prompt
    assert 'in last 10 runs' not in prompt
    build = LogAnalyzer.analyze_build_log("ERROR: Missing export 'x'\nERROR: build failed", 1, 3.0, 'vite build')
    prompt = _prompt_for(build)
    assert '**Exit Code:** 1' in prompt and '**Failed Step:** vite build' in prompt
    assert f"**Error Count:** {build['error_count']}" in prompt and build['error_count'] > 0


def test_test_counts_come_from_the_log_summary_when_not_supplied():
    evidence = LogAnalyzer.analyze_test_log(PYTEST_LOG, 0, 0, 0, 1.2)
    assert (evidence['tests_run'], evidence['tests_passed'], evidence['tests_failed']) == (12, 10, 2)
    supplied = LogAnalyzer.analyze_test_log(PYTEST_LOG, 12, 10, 2, 1.2)
    assert evidence['risk_level'] == supplied['risk_level'] == 'HIGH'


def test_unknown_counts_do_not_count_as_a_zero_pass_rate():
    evidence = LogAnalyzer.analyze_test_log("FAILED test_a - boom\n", 0, 0, 0, 1.0)
    assert evidence['test_pass_rate'] is None


@pytest.mark.parametrize('status,environment,log,level', [
    ('failed', 'production', '', 'CRITICAL'), ('failed', 'staging', '', 'HIGH'),
    ('rolled_back', 'production', '', 'HIGH'), ('rolled_back', 'staging', '', 'MEDIUM'),
    ('success', 'production', '', 'LOW'), ('success', 'staging', 'health check failed', 'MEDIUM'),
    ('unknown', 'production', '', 'UNKNOWN'),
])
def test_deployment_priority_is_impact_times_urgency(status, environment, log, level):
    assert LogAnalyzer.analyze_deployment_log(log, status, environment, 1.0)['risk_level'] == level


@pytest.mark.parametrize('exit_code,log,level', [
    (1, '', 'HIGH'), (None, 'ERROR: boom', 'HIGH'), (0, 'ERROR: retried', 'MEDIUM'), (0, 'done', 'LOW'), (None, 'done', 'UNKNOWN'),
])
def test_a_build_log_without_an_exit_code_is_not_a_success(exit_code, log, level):
    assert LogAnalyzer.analyze_build_log(log, exit_code, 1.0)['risk_level'] == level


@pytest.mark.asyncio
async def test_file_upload_requires_the_analyze_permission():
    dependency = inspect.signature(cicd_logs.analyze_log_file).parameters['current_user'].default.dependency
    with pytest.raises(HTTPException) as caught:
        await dependency(user={'employee_id': 'C', 'role': 'CEO', 'organizational_role': 'CEO'})
    assert caught.value.status_code == 403


def test_several_affected_components_are_accepted_as_one_label():
    reply = json.dumps({'root_cause': 'Float precision and a missing exp claim.',
                        'affected_component': ['billing module', 'authentication module'],
                        'fix_recommendations': ['Use Decimal for currency.'], 'prevention': 'Add precision tests.',
                        'urgency': 'medium', 'confidence': 0.8})
    assert cicd_agent._parse_cicd_response(reply)['affected_component'] == 'billing module, authentication module'
