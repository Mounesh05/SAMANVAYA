import json
from pathlib import Path
import runpy
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from domain.services.qa_workflow_provisioning_service import TEMPLATE_DIR


@pytest.fixture
def ci_input_file():
    with NamedTemporaryFile(delete=False) as handle:
        path = Path(handle.name)
    try:
        yield path
    finally:
        path.unlink()


@pytest.mark.parametrize('generated', [False, True])
def test_uploader_preserves_exact_pr_head_and_workflow_identity(monkeypatch, ci_input_file, generated):
    directory = TEMPLATE_DIR if generated else Path(__file__).parents[2] / 'ci'
    namespace = runpy.run_path(str(directory / 'upload_junit_results.py'))
    event = ci_input_file
    event.write_text(json.dumps({'number': 4, 'pull_request': {'number': 4, 'head': {'sha': 'a' * 40, 'ref': 'feature'}, 'base': {'repo': {'full_name': 'owner/repo'}}}}))
    for key, value in {'GITHUB_REPOSITORY': 'owner/repo', 'GITHUB_SHA': 'b' * 40, 'GITHUB_REF_NAME': '4/merge',
                       'GITHUB_EVENT_NAME': 'pull_request', 'GITHUB_EVENT_PATH': str(event),
                       'GITHUB_RUN_ID': '10', 'GITHUB_RUN_ATTEMPT': '2', 'GITHUB_WORKFLOW': 'Unit tests'}.items():
        monkeypatch.setenv(key, value)
    metadata = namespace['_github_metadata']()
    assert metadata['commit_sha'] == 'a' * 40 and metadata['pr_number'] == 4
    assert metadata['workflow_run_id'] == '10' and metadata['run_attempt'] == 2
    assert metadata['branch'] == 'feature' and metadata['source'] == 'github_actions'


@pytest.mark.parametrize('generated', [False, True])
def test_uploader_sends_failed_names_without_parameters_or_error_messages(monkeypatch, ci_input_file, generated):
    directory = TEMPLATE_DIR if generated else Path(__file__).parents[2] / 'ci'
    namespace = runpy.run_path(str(directory / 'upload_junit_results.py'))
    report = ci_input_file
    report.write_text('<testsuite tests="2" failures="1"><testcase name="test_ok"/>'
                      '<testcase name="test_error[private parameter]">'
                      '<failure message="private failure message"/></testcase></testsuite>', encoding='utf-8')
    for key, value in {'SAMANVAYA_API_URL': 'https://example.test', 'SAMANVAYA_PROJECT_ID': 'P',
                       'SAMANVAYA_TEST_RESULTS_TOKEN': 'fixture', 'SAMANVAYA_TEST_SUITE': 'python',
                       'GITHUB_REPOSITORY': 'owner/repo', 'GITHUB_SHA': 'a' * 40}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr('sys.argv', ['uploader', '--junit', str(report)])
    opener = MagicMock()
    opener.return_value.__enter__.return_value = SimpleNamespace(status=201)
    monkeypatch.setattr('urllib.request.urlopen', opener)

    assert namespace['main']() == 0
    body = opener.call_args.args[0].data
    assert json.loads(body)['failed_test_names'] == ['test_error']
    assert b'private' not in body
