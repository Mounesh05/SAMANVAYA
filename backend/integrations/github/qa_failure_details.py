"""Read failure evidence for the exact GitHub Actions attempt attached to a QA row."""

import asyncio
import re
from datetime import datetime

import httpx

from integrations.github.client import GitHubClient


FAILED_CONCLUSIONS = {'failure', 'timed_out', 'startup_failure', 'action_required'}


def _log_second(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        return None
    try:
        return datetime.fromisoformat(value).replace(microsecond=0)
    except ValueError:
        return None


def _failed_step_log(log: str, job: dict) -> str:
    intervals = []
    for step in job.get('steps') or []:
        if step.get('conclusion') not in FAILED_CONCLUSIONS:
            continue
        started, completed = _log_second(step.get('started_at')), _log_second(step.get('completed_at'))
        if not started or not completed or started > completed:
            return log
        intervals.append((started, completed))
    if not intervals:
        return log

    focused = []
    for line in log.splitlines():
        timestamp = _log_second(line.partition(' ')[0])
        if timestamp and any(start <= timestamp <= end for start, end in intervals):
            focused.append(line)
    return '\n'.join(focused) or log


async def _job_log(client, owner, repo, job):
    try:
        async with asyncio.timeout(6):
            log = await client.download_workflow_job_log(owner, repo, job['id'])
    except (httpx.HTTPError, ValueError, TimeoutError):
        return ''
    return _failed_step_log(log, job)


async def get_qa_failure_details(run: dict, *, analyze: bool = False) -> dict:
    unavailable = {'status': 'unavailable', 'jobs': []}
    repository = run.get('repository') or ''
    run_id, attempt = str(run.get('workflow_run_id', '')), str(run.get('run_attempt', ''))
    sha = run.get('commit_sha') or ''
    if (not isinstance(repository, str) or not isinstance(sha, str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}/[A-Za-z0-9_.-]{1,100}', repository)
            or not all(re.fullmatch(r'[1-9][0-9]{0,18}', value) for value in (run_id, attempt))
            or not re.fullmatch(r'[a-fA-F0-9]{40}', sha)):
        return unavailable

    owner, repo = repository.split('/')
    if repo in {'.', '..'}:
        return unavailable
    client = GitHubClient()
    try:
        async with asyncio.timeout(8):
            payload = await client.list_workflow_jobs(owner, repo, int(run_id), int(attempt))
    except (httpx.HTTPError, ValueError, TimeoutError):
        return unavailable

    expected_run_url = f'{client.base_url}/repos/{repository}/actions/runs/{run_id}'
    matching_jobs = [job for job in payload.get('jobs', [])
                     if job.get('conclusion') in FAILED_CONCLUSIONS
                     and job.get('run_id') == int(run_id) and job.get('run_attempt', int(attempt)) == int(attempt)
                     and str(job.get('head_sha', '')).lower() == sha.lower()
                     and str(job.get('run_url', '')).casefold() == expected_run_url.casefold()
                     and type(job.get('id')) is int and job['id'] > 0 and isinstance(job.get('name'), str)]
    if not matching_jobs:
        return unavailable

    selected_jobs = matching_jobs[:3]
    jobs = [{
        'name': job['name'][:200],
        'conclusion': job['conclusion'],
        'failed_steps': [step['name'][:200] for step in (job.get('steps') or [])
                         if step.get('conclusion') in FAILED_CONCLUSIONS and isinstance(step.get('name'), str)][:10],
    } for job in selected_jobs]
    result = {'status': 'available', 'jobs': jobs, 'limited': len(matching_jobs) > 3 or payload.get('total_count', 0) > 100}
    if analyze:
        from agents.qa_failure_analysis import explain_qa_failure

        logs = await asyncio.gather(*(_job_log(client, owner, repo, job) for job in selected_jobs))
        result['analysis'] = await explain_qa_failure(jobs, logs, run.get('failed_test_names') or [])
        result['complete_logs'] = not result['limited'] and all(log.strip() for log in logs)
    return result
