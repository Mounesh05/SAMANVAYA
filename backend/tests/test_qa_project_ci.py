import hashlib
import io
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from domain.services import qa_project_ci as sync
from domain.models.webhook_event import WebhookEvent


@pytest.mark.asyncio
async def test_imports_native_junit_once_and_keeps_its_test_status_separate(mock_db, monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('pytest-results.xml', '<testsuite tests="1"><testcase name="test_project"/></testsuite>')
    raw = buffer.getvalue()
    run = {'id': 12, 'run_attempt': 1, 'name': 'TaskFlow CI', 'path': '.github/workflows/ci.yml',
           'head_sha': 'a' * 40, 'head_branch': 'main', 'repository': {'id': 4, 'full_name': 'acme/taskflow'},
           'head_repository': {'id': 4}, 'status': 'completed', 'conclusion': 'failure',
           'run_started_at': '2026-12-07T13:00:00Z', 'updated_at': '2026-12-07T13:05:00Z'}
    artifact = {'id': 8, 'name': 'backend-test-results', 'expired': False, 'size_in_bytes': len(raw),
                'digest': 'sha256:' + hashlib.sha256(raw).hexdigest(), 'created_at': '2026-12-07T13:02:00Z',
                'workflow_run': {'id': 12, 'head_sha': 'a' * 40, 'repository_id': 4,
                                 'head_repository_id': 4, 'head_branch': 'main'}}
    client = SimpleNamespace(
        recent_completed_workflows=AsyncMock(return_value=[run, {**run, 'path': '.github/workflows/samanvaya-qa.yml'}]),
        get_workflow_artifacts=AsyncMock(return_value={'total_count': 1, 'artifacts': [artifact]}),
        download_workflow_artifact=AsyncMock(return_value=raw), get_workflow_run=AsyncMock(return_value=run),
    )
    monkeypatch.setattr(sync, 'GitHubClient', lambda: client)
    monkeypatch.setattr(sync, 'col', lambda name: mock_db[name])
    monkeypatch.setattr(sync, '_repository', AsyncMock(return_value=('acme', 'taskflow')))
    monkeypatch.setattr(sync.QAService, 'accessible_project', AsyncMock())
    qa = {'role': 'QA', 'org_id': 'org'}

    assert await sync.sync_project_test_results('project', qa) == {'imported': 1, 'skipped': 0, 'timed_out': False}
    row = await mock_db.test_runs.find_one({'project_id': 'project'})
    assert row['workflow_name'] == 'TaskFlow CI'
    assert row['status'] == 'passed' and row['tests_passed'] == 1
    assert row['ingestion_provenance'] == 'project_workflow_artifact'
    assert row['run_attempt'] == 1 and row['commit_sha'] == 'a' * 40
    assert (await sync.sync_project_test_results('project', qa))['imported'] == 0
    client.download_workflow_artifact.assert_awaited_once_with('acme', 'taskflow', 8)

    client.recent_completed_workflows.return_value = [{**run, 'run_attempt': 2, 'run_started_at': '2026-12-07T13:04:00Z'}]
    assert (await sync.sync_project_test_results('project', qa))['imported'] == 0
    assert await mock_db.test_runs.count_documents({}) == 1

    await mock_db.projects.insert_one({'id': 'project', 'org_id': 'org'})
    rerun = client.recent_completed_workflows.return_value[0]
    client.get_workflow_run.return_value = rerun
    new_artifact = {**artifact, 'id': 9, 'created_at': '2026-12-07T13:04:30Z'}
    client.get_workflow_artifacts.return_value = {'total_count': 2, 'artifacts': [artifact, new_artifact]}
    event = WebhookEvent(id='delivery', event_type='workflow_run', event_action='completed',
                         repository='Acme/TaskFlow', project_id='project', payload={'workflow_run': rerun})
    assert await sync.import_completed_workflow(event) == 0
    event.verified_delivery = True
    assert await sync.import_completed_workflow(event) == 1
    assert await sync.import_completed_workflow(event) == 0
    assert await mock_db.test_runs.count_documents({'run_attempt': 2}) == 1
    assert client.download_workflow_artifact.await_args.args == ('acme', 'taskflow', 9)


@pytest.mark.asyncio
async def test_workflow_handler_imports_results_and_preserves_task_tracking(monkeypatch):
    from domain.services import webhook_event_processor as webhook

    importer = AsyncMock(return_value=1)
    verify = AsyncMock(return_value=True)
    monkeypatch.setattr(webhook, 'import_completed_workflow', importer)
    monkeypatch.setattr(webhook, 'apply_verification', verify)
    event = WebhookEvent(id='delivery', event_type='workflow_run', event_action='completed', verified_delivery=True,
                         repository='acme/taskflow', project_id='project',
                         payload={'workflow_run': {'conclusion': 'failure', 'name': 'TaskFlow CI'}})
    processor = webhook.WebhookEventProcessor.__new__(webhook.WebhookEventProcessor)
    result = await processor._handle_workflow_run_event(event)
    assert result['triggers_executed'] == ['ci_tracking', 'qa_test_results_imported', 'task_progress']
    importer.assert_awaited_once_with(event)
    verify.assert_awaited_once()
