import asyncio
from unittest.mock import AsyncMock

import pytest

from api.routes import qa_test_runs
from domain.services import qa_failure_cache as cache
from integrations.github import qa_failure_details


RUN = {'id': 'row-1', 'project_id': 'project', 'repository': 'Owner/Repo', 'workflow_run_id': '731',
       'run_attempt': 2, 'commit_sha': 'a' * 40}
DETAILS = {'status': 'available', 'jobs': [{'name': 'Unit tests', 'conclusion': 'failure', 'failed_steps': ['Run tests']}],
           'analysis': {'status': 'explained', 'explanation': 'The cache uses an old schema.',
                        'recommendation': 'Invalidate the cache.', 'evidence': []}, 'complete_logs': True}


@pytest.fixture
def analyze(monkeypatch, mock_db):
    job = AsyncMock(side_effect=lambda *_args, **_kwargs: dict(DETAILS))
    monkeypatch.setattr(cache, 'col', lambda name: mock_db[name])
    monkeypatch.setattr(cache, 'get_qa_failure_details', job)
    return job


@pytest.mark.asyncio
async def test_results_are_saved_and_shared_by_suite_rows_for_the_same_attempt(analyze, mock_db):
    first = await cache.analyze_or_reuse_qa_failure(RUN, 'org')
    other_suite = {**RUN, 'id': 'row-2', 'test_suite': 'second', 'repository': 'owner/repo', 'workflow_run_id': 731}
    second = await cache.analyze_or_reuse_qa_failure(other_suite, 'org')

    assert first == second
    assert first['saved_at']
    persisted = await cache.read_qa_failure_analysis(other_suite, 'org')
    assert persisted['analysis'] == first
    assert persisted['jobs'] == DETAILS['jobs']
    assert await mock_db[cache.COLLECTION].count_documents({}) == 1
    analyze.assert_awaited_once_with(RUN, analyze=True)


@pytest.mark.asyncio
async def test_fills_missing_recommendation_using_only_saved_evidence(analyze, mock_db, monkeypatch):
    from agents import qa_failure_analysis

    prior = {**DETAILS['analysis'], 'recommendation': None, 'saved_at': '2026-12-07T12:00:00Z',
             'evidence': [{'job': 'Tests', 'line': 'No module named pytest'}]}
    await mock_db[cache.COLLECTION].insert_one({'_id': cache._key(RUN, 'org'), 'details': {**DETAILS, 'analysis': prior}})
    recommend = AsyncMock(return_value='Install pytest in the test environment.')
    monkeypatch.setattr(qa_failure_analysis, 'recommend_from_saved_failure', recommend)

    result = await cache.analyze_or_reuse_qa_failure(RUN, 'org')
    assert result == {**prior, 'recommendation': 'Install pytest in the test environment.'}
    assert await cache.analyze_or_reuse_qa_failure(RUN, 'org') == result
    assert (await cache.read_qa_failure_analysis(RUN, 'org'))['analysis'] == result
    recommend.assert_awaited_once_with(prior)
    analyze.assert_not_called()


@pytest.mark.asyncio
async def test_concurrent_requests_share_one_ai_call(analyze):
    started, finish = asyncio.Event(), asyncio.Event()

    async def in_progress(*_args, **_kwargs):
        started.set()
        await finish.wait()
        return dict(DETAILS)

    analyze.side_effect = in_progress
    task = asyncio.create_task(cache.analyze_or_reuse_qa_failure(RUN, 'org'))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        assert await cache.analyze_or_reuse_qa_failure(RUN, 'org') == {'status': 'running'}
        assert (await cache.read_qa_failure_analysis(RUN, 'org'))['analysis'] == {'status': 'running'}
    finally:
        finish.set()
        saved = await task
    assert saved['status'] == 'explained'
    assert analyze.await_count == 1


@pytest.mark.asyncio
async def test_saved_attempts_are_scoped_by_organization_project_commit_and_rerun(analyze):
    await cache.analyze_or_reuse_qa_failure(RUN, 'org')
    assert await cache.read_qa_failure_analysis(RUN, 'other-org') is None
    assert await cache.read_qa_failure_analysis({**RUN, 'project_id': 'other-project'}, 'org') is None
    assert await cache.read_qa_failure_analysis({**RUN, 'commit_sha': 'b' * 40}, 'org') is None
    assert await cache.read_qa_failure_analysis({**RUN, 'run_attempt': 3}, 'org') is None


@pytest.mark.asyncio
async def test_reclaims_an_expired_lease_after_a_worker_stops(analyze, mock_db):
    await mock_db[cache.COLLECTION].insert_one({
        '_id': cache._key(RUN, 'org'), 'lease': 'abandoned', 'lease_until': '2020-01-01T00:00:00+00:00',
    })
    assert await cache.read_qa_failure_analysis(RUN, 'org') is None
    assert (await cache.analyze_or_reuse_qa_failure(RUN, 'org'))['saved_at']
    analyze.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_logs_are_retryable_and_inconclusive_results_can_be_reopened_without_ai(analyze):
    unavailable = {**DETAILS, 'analysis': {'status': 'insufficient_evidence'}, 'complete_logs': False}
    analyze.side_effect = [unavailable, {**unavailable, 'complete_logs': True}]
    assert await cache.analyze_or_reuse_qa_failure(RUN, 'org') == {'status': 'insufficient_evidence'}
    assert await cache.read_qa_failure_analysis(RUN, 'org') is None

    saved = await cache.analyze_or_reuse_qa_failure(RUN, 'org')
    assert saved['status'] == 'insufficient_evidence' and saved['saved_at']
    assert (await cache.read_qa_failure_analysis(RUN, 'org'))['analysis'] == saved
    assert analyze.await_count == 2


@pytest.mark.asyncio
async def test_old_saved_insufficient_result_allows_one_explicit_retry(analyze, mock_db):
    old = {**DETAILS, 'analysis': {'status': 'insufficient_evidence', 'saved_at': '2026-12-07T12:00:00Z'}}
    await mock_db[cache.COLLECTION].insert_one({'_id': cache._key(RUN, 'org'), 'details': old})
    assert (await cache.read_qa_failure_analysis(RUN, 'org'))['analysis'] == old['analysis']
    analyze.assert_not_called()

    started, finish = asyncio.Event(), asyncio.Event()

    async def retry(*_args, **_kwargs):
        started.set()
        await finish.wait()
        return dict(DETAILS)

    analyze.side_effect = retry
    task = asyncio.create_task(cache.analyze_or_reuse_qa_failure(RUN, 'org'))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        pending = await cache.read_qa_failure_analysis(RUN, 'org')
        assert pending['jobs'] == old['jobs']
        assert pending['analysis'] == {'status': 'running'}
        assert await cache.analyze_or_reuse_qa_failure(RUN, 'org') == {'status': 'running'}
    finally:
        finish.set()
        result = await task
    assert result['status'] == 'explained'
    assert await cache.analyze_or_reuse_qa_failure(RUN, 'org') == result
    assert analyze.await_count == 1


@pytest.mark.asyncio
async def test_read_endpoint_only_loads_saved_results_for_ai_authorized_roles(analyze, monkeypatch):
    saved = await cache.analyze_or_reuse_qa_failure(RUN, 'org')
    monkeypatch.setattr(qa_test_runs, '_failed_github_run', AsyncMock(return_value=(RUN, 'org')))
    browse_jobs = AsyncMock(return_value={'status': 'available', 'jobs': DETAILS['jobs']})
    monkeypatch.setattr(qa_failure_details, 'get_qa_failure_details', browse_jobs)

    authorized = await qa_test_runs.test_run_failure_details('row-1', 'project', {'role': 'QA'})
    assert authorized['analysis'] == saved
    browse_jobs.assert_not_called()

    restricted = await qa_test_runs.test_run_failure_details('row-1', 'project', {'role': 'HR'})
    assert 'analysis' not in restricted
    browse_jobs.assert_awaited_once_with(RUN)
