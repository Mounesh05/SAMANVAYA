"""Import repository-published JUnit reports for the QA dashboard."""

import asyncio
import hashlib
import json
import re
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from core.database import col
from domain.services.ai_evidence_service import _repository
from domain.services.qa_service import QAService
from domain.models.webhook_event import WebhookEvent
from domain.services.release_discovery import artifact_inventory
from integrations.github.client import GitHubClient
from integrations.github.test_artifacts import parse_archive


async def _import_run(client, owner, repo, project_id, org, run):
    repository = f'{owner}/{repo}'
    sha = run.get('head_sha') or ''
    repository_id = (run.get('repository') or {}).get('id')
    run_id, attempt = run.get('id'), run.get('run_attempt')
    if (run.get('path') == '.github/workflows/samanvaya-qa.yml' or run.get('status') != 'completed'
            or run.get('conclusion') not in {'success', 'failure'}
            or not all(type(value) is int and value > 0 for value in (run_id, attempt, repository_id))
            or not re.fullmatch(r'[a-f0-9]{40}', sha)
            or (run['repository'].get('full_name') or '').casefold() != repository.casefold()
            or (run.get('head_repository') or {}).get('id') != repository_id):
        return 0

    listing = await client.get_workflow_artifacts(owner, repo, run_id)
    items = listing.get('artifacts')
    if not isinstance(items, list) or listing.get('total_count') != len(items) or len(items) > 20:
        raise ValueError('Complete bounded artifact listing required')
    # Use the provider's attempt window for native workflows with fixed artifact names.
    candidates = [item for item in items if item.get('expired') is False
                  and isinstance(item.get('name'), str) and 'test-results' in item['name'].lower()]
    if not candidates:
        return 0
    artifacts = await artifact_inventory(
        client, owner, repo, repository_id, sha, run,
        listing={**listing, 'artifacts': candidates, 'total_count': len(candidates)},
        attempt_window_names={item['name'] for item in candidates},
    )
    records = []
    for item in artifacts:
        identity = hashlib.sha256(json.dumps([org, project_id, repository.casefold(), run_id, attempt, item['id']]).encode()).hexdigest()
        if await col('test_runs').find_one({'_id': identity + ':0'}, {'_id': 1}):
            continue
        raw = await client.download_workflow_artifact(owner, repo, item['id'])
        if len(raw) != item['size_bytes'] or hashlib.sha256(raw).hexdigest() != item['digest']:
            raise ValueError('Artifact integrity verification failed')
        reports, _ = parse_archive(raw)
        for index, report in enumerate(reports):
            key = f'{identity}:{index}'
            records.append({**report, '_id': key, 'id': key, 'project_id': project_id, 'organization_id': org,
                            'repository': repository, 'commit_sha': sha, 'branch': run['head_branch'],
                            'source': 'github_actions', 'workflow_run_id': str(run_id), 'run_attempt': attempt,
                            'workflow_name': run.get('name'), 'test_suite': item['name'] + '/' + report['report_path'],
                            'received_at': datetime.now(timezone.utc).isoformat(),
                            'ingestion_provenance': 'project_workflow_artifact'})
    if records:
        current = await client.get_workflow_run(owner, repo, run_id)
        if any(current.get(field) != run.get(field) for field in ('id', 'head_sha', 'run_attempt', 'status', 'updated_at')):
            raise ValueError('Workflow changed while importing reports')
        if tuple(await _repository(project_id, org)) != (owner, repo):
            raise ValueError('Project repository changed while importing reports')
    imported = 0
    # Write index zero last so an interrupted multi-report import can be retried.
    for record in reversed(records):
        try:
            result = await col('test_runs').update_one({'_id': record['_id']}, {'$setOnInsert': record}, upsert=True)
        except DuplicateKeyError:
            if await col('test_runs').find_one({'_id': record['_id']}, {'_id': 1}):
                continue
            raise
        imported += result.upserted_id is not None
    return imported


async def import_completed_workflow(event: WebhookEvent) -> int:
    run = event.payload.get('workflow_run') or {}
    if (not event.verified_delivery or event.source != 'github' or event.event_type != 'workflow_run'
            or event.event_action != 'completed' or not event.project_id
            or run.get('path') == '.github/workflows/samanvaya-qa.yml'
            or run.get('conclusion') not in {'success', 'failure'}
            or not all(type(run.get(field)) is int and run[field] > 0 for field in ('id', 'run_attempt'))):
        return 0

    project = await col('projects').find_one({'id': event.project_id}, {'org_id': 1, 'organization_id': 1}) or {}
    org = project.get('org_id')
    if not isinstance(org, str) or not org or project.get('organization_id', org) != org:
        return 0
    owner, repo = await _repository(event.project_id, org)
    if event.repository.casefold() != f'{owner}/{repo}'.casefold():
        return 0

    async with asyncio.timeout(65):
        client = GitHubClient()
        current = await client.get_workflow_run(owner, repo, run['id'])
        if any(current.get(field) != run.get(field) for field in ('id', 'run_attempt', 'head_sha', 'conclusion')):
            return 0
        return await _import_run(client, owner, repo, event.project_id, org, current)


async def sync_project_test_results(project_id, user):
    await QAService().accessible_project(user, project_id)
    org = QAService._org_id(user)
    owner, repo = await _repository(project_id, org)
    client = GitHubClient()
    try:
        async with asyncio.timeout(15):
            runs = await client.recent_completed_workflows(owner, repo)
    except (httpx.HTTPError, TimeoutError) as error:
        raise HTTPException(503, 'GitHub Actions reports unavailable. Check the GitHub connection and Actions read access.') from error
    imported = skipped = 0
    try:
        async with asyncio.timeout(65):
            for run in runs[:20]:
                try:
                    imported += await _import_run(client, owner, repo, project_id, org, run)
                except (ValueError, KeyError, httpx.HTTPError):
                    skipped += 1
    except TimeoutError:
        return {'imported': imported, 'skipped': skipped, 'timed_out': True}
    return {'imported': imported, 'skipped': skipped, 'timed_out': False}
