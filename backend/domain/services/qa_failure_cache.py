"""Durable, project-scoped AI results for exact GitHub Actions attempts."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from core.database import col
from core.permissions import Permission
from domain.services.ai_run_access import permissions
from integrations.github.qa_failure_details import get_qa_failure_details
from intelligence.analyzers.common.secrets_scanner import _redact_all_secrets


COLLECTION = 'qa_failure_analyses'
LEASE_SECONDS = 120


def can_analyze_qa_failure(user: dict) -> bool:
    return user.get('role', '').upper() != 'HR' and {
        Permission.ANALYZE_CICD_LOGS, Permission.VIEW_AI_EVALUATION,
    } <= permissions(user)


def _key(run: dict, organization_id: str) -> str:
    identity = [organization_id, run.get('project_id'), str(run.get('repository') or '').casefold(),
                str(run.get('workflow_run_id')), str(run.get('run_attempt')), str(run.get('commit_sha') or '').lower()]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


async def read_qa_failure_analysis(run: dict, organization_id: str) -> dict | None:
    record = await col(COLLECTION).find_one({'_id': _key(run, organization_id)})
    if not record:
        return None
    details = record.get('details')
    if record.get('lease_until', '') > datetime.now(timezone.utc).isoformat():
        return {**(details or {'status': 'pending', 'jobs': []}), 'analysis': {'status': 'running'}}
    return details


async def analyze_or_reuse_qa_failure(run: dict, organization_id: str) -> dict:
    collection = col(COLLECTION)
    identity = {'_id': _key(run, organization_id)}
    now = datetime.now(timezone.utc)
    lease = uuid4().hex
    # Mongo's unique _id ensures only one caller can create or reclaim the lease.
    try:
        await collection.update_one(
            {**identity, '$nor': [{'details.analysis.status': 'explained',
                                  'details.analysis.recommendation': {'$exists': True, '$nin': [None, '']}}],
             '$or': [{'lease_until': {'$exists': False}}, {'lease_until': {'$lte': now.isoformat()}}]},
            {'$set': {'lease': lease, 'lease_until': (now + timedelta(seconds=LEASE_SECONDS)).isoformat()}},
            upsert=True,
        )
    except DuplicateKeyError:
        current = await read_qa_failure_analysis(run, organization_id)
        if current:
            return current['analysis']
        # The other request released a retryable attempt's lease before this read.
        return {'status': 'unavailable'}

    claim = {**identity, 'lease': lease}
    published = False
    try:
        current = await collection.find_one(claim, {'details.analysis': 1}) or {}
        prior = current.get('details', {}).get('analysis') or {}
        if prior.get('status') == 'explained':
            from agents.qa_failure_analysis import recommend_from_saved_failure

            recommendation = await recommend_from_saved_failure(prior)
            if recommendation:
                update = await collection.update_one(claim, {
                    '$set': {'details.analysis.recommendation': recommendation},
                    '$unset': {'lease': '', 'lease_until': ''},
                })
                published = bool(update.matched_count)
                if published:
                    return {**prior, 'recommendation': recommendation}
            return prior

        details = await get_qa_failure_details(run, analyze=True)
        analysis = details.get('analysis', {'status': 'unavailable'})
        complete_logs = details.pop('complete_logs', False)
        if analysis['status'] == 'explained' or (analysis['status'] == 'insufficient_evidence' and complete_logs):
            saved = {**analysis, 'saved_at': datetime.now(timezone.utc).isoformat()}
            jobs = [{**job, 'name': _redact_all_secrets(job['name']),
                     'failed_steps': [_redact_all_secrets(step) for step in job['failed_steps']]} for job in details['jobs']]
            record = {**details, 'analysis': saved, 'jobs': jobs}
            update = await collection.update_one(claim, {'$set': {'details': record}, '$unset': {'lease': '', 'lease_until': ''}})
            published = bool(update.matched_count)
            if published:
                return saved
            current = await read_qa_failure_analysis(run, organization_id)
            return current['analysis'] if current else {'status': 'unavailable'}
        return analysis
    finally:
        # Retain the last result when a retry has a transient error. Release only our own lease.
        if not published:
            await collection.update_one(claim, {'$unset': {'lease': '', 'lease_until': ''}})
