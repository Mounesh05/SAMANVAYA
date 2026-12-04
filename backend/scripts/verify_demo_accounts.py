"""Live local demo checks. Credentials stay in memory; temporary records are removed."""

import asyncio
import json
from pathlib import Path
import sys
import uuid

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.database import col, close_db

ROOT = Path(__file__).resolve().parents[2]


async def main():
    accounts = []
    for line in (ROOT / 'DEMO_CREDENTIALS.txt').read_text().splitlines():
        if line.startswith('| DEMO-'):
            cells = [item.strip() for item in line.split('|')]
            accounts.append(dict(id=cells[1], role=cells[3], org_password=cells[4], password=cells[5]))
    checks, tokens, created = [], {}, []
    project_id = None
    async with httpx.AsyncClient(base_url='http://127.0.0.1:8000', timeout=30) as client:
        async def check(label, method, path, employee=None, expected=200, **kwargs):
            response = await client.request(method, path, headers={'Authorization': 'Bearer ' + tokens[employee]} if employee else {}, **kwargs)
            if response.status_code == 429 and path.startswith('/api/auth/login'):
                print('Waiting for the existing login rate-limit window.', flush=True)
                await asyncio.sleep(61)
                response = await client.request(method, path, **kwargs)
            ok = response.status_code in (expected if isinstance(expected, tuple) else (expected,))
            checks.append({'check': label, 'status': response.status_code, 'passed': ok})
            if not ok:
                detail = response.json().get('detail', '') if response.headers.get('content-type', '').startswith('application/json') else 'Non-JSON response'
                checks[-1]['detail'] = str(detail)[:200]
            return response.json() if response.status_code < 300 else None
        try:
            for index, account in enumerate(accounts):
                if index and index % 5 == 0:
                    print('Respecting the login rate limit before the next five accounts.', flush=True)
                    await asyncio.sleep(61)
                result = await check(account['id'] + ' full login', 'POST', '/api/auth/login/full', json={
                    'employee_id': account['id'], 'organisation_password': account['org_password'], 'employee_password': account['password']})
                if not result:
                    continue
                tokens[account['id']] = result['token']
                checks.append({'check': account['id'] + ' returned identity', 'passed': result['user']['employee_id'] == account['id'] and result['user']['role'] == account['role']})
                await check(account['id'] + ' profile', 'GET', '/api/auth/me', account['id'])
                await check(account['id'] + ' permitted directory scope', 'GET', '/api/employees/', account['id'])
                await check(account['id'] + ' dashboard', 'GET', '/api/role/' + account['role'].lower() + '/dashboard', account['id'])
                projects = await check(account['id'] + ' projects', 'GET', '/api/projects/', account['id'])
                checks.append({'check': account['id'] + ' assigned demo project visible', 'passed': bool(projects)})
                await check(account['id'] + ' role restriction', 'GET', '/api/role/' + ('hr' if account['role'] == 'CEO' else 'ceo') + '/dashboard', account['id'], expected=403)
                refresh = await check(account['id'] + ' refresh', 'POST', '/api/auth/refresh', account['id'])
                if refresh:
                    tokens[account['id']] = refresh['token']
                print(account['id'] + ': login and read checks completed', flush=True)

            me = await check('PM profile for project creation', 'GET', '/api/auth/me', 'DEMO-PM')
            lead = await check('Lead profile for team assignment', 'GET', '/api/auth/me', 'DEMO-LEAD')
            label = 'Temporary verification ' + uuid.uuid4().hex[:8]
            project = await check('PM creates project', 'POST', '/api/projects/', 'DEMO-PM', 201,
                json={'name': label, 'org_id': me['org_id'], 'team_id': lead['team_id']})
            if project:
                project_id = project['id']
                created.append(('projects', project_id))
                sprint = await check('PM creates sprint', 'POST', '/api/sprints/', 'DEMO-PM', 201,
                    json={'name': label, 'project_id': project_id, 'start_date': '2026-11-03', 'end_date': '2026-11-17'})
                if sprint:
                    created.append(('sprints', sprint['id']))
                    story = await check('Assigned developer creates story', 'POST', '/api/stories/', 'DEMO-MOUNESH', 201,
                        json={'title': label, 'project_id': project_id, 'sprint_id': sprint['id'], 'assignee_id': 'DEMO-MOUNESH'})
                    if story:
                        created.append(('stories', story['id']))
                task = await check('Lead creates task', 'POST', '/api/tasks/', 'DEMO-LEAD', 201,
                    json={'title': label, 'project_id': project_id, 'assignee_id': 'DEMO-MOUNESH'})
                if task:
                    created.append(('tasks', task['id']))
                    await check('Another developer cannot change assigned task', 'PATCH', '/api/tasks/' + task['id'] + '/status', 'DEMO-SUMITH', 403, params={'status': 'in_progress'})
                    for state in ('in_progress', 'review', 'done'):
                        await check('Task owner transitions to ' + state, 'PATCH', '/api/tasks/' + task['id'] + '/status', 'DEMO-MOUNESH', params={'status': state})
                for account in accounts:
                    await check(account['id'] + ' project detail', 'GET', '/api/projects/' + project_id, account['id'])
                await check('Board reads actual tasks', 'GET', '/api/boards/project/' + project_id, 'DEMO-LEAD')
                suite = await check('QA creates suite', 'POST', '/api/qa/suites', 'DEMO-QA', 201,
                    json={'project_id': project_id, 'name': label})
                if suite:
                    created.append(('qa_test_suites', suite['id']))
                    case = await check('QA creates test case', 'POST', '/api/qa/cases', 'DEMO-QA', 201, json={
                        'project_id': project_id, 'suite_id': suite['id'], 'title': label,
                        'steps': [{'step_number': 1, 'instruction': 'Open form', 'expected_result': 'Form opens'}], 'expected_result': 'Form opens'})
                    if case:
                        created.append(('qa_test_cases', case['id']))
                        execution = await check('QA records test execution', 'POST', '/api/qa/cases/' + case['id'] + '/executions', 'DEMO-QA', 201,
                            json={'test_case_id': case['id'], 'status': 'PASSED', 'actual_result': 'Form opened during verification',
                                'step_results': [{'step_number': 1, 'actual_result': 'Form opens', 'status': 'PASSED'}]})
                        if execution:
                            created.append(('qa_test_executions', execution['id']))
                await check('Developer cannot create QA suite', 'POST', '/api/qa/suites', 'DEMO-MOUNESH', 403, json={'project_id': project_id, 'name': label})
                defect = await check('QA reports defect', 'POST', '/api/qa/defects', 'DEMO-QA', 201,
                    json={'project_id': project_id, 'title': label, 'description': 'Temporary workflow verification'})
                if defect:
                    created.append(('qa_defects', defect['id']))
                    await check('QA assigns defect', 'PATCH', '/api/qa/defects/' + defect['id'], 'DEMO-QA', json={'status': 'ASSIGNED', 'assignee_id': 'DEMO-MOUNESH'})
                    await check('Assigned engineer starts defect', 'PATCH', '/api/qa/defects/' + defect['id'], 'DEMO-MOUNESH', json={'status': 'IN_PROGRESS'})
                    await check('Assigned engineer fixes defect', 'PATCH', '/api/qa/defects/' + defect['id'], 'DEMO-MOUNESH', json={'status': 'FIXED'})
                await check('DevOps parses logs without model', 'POST', '/api/cicd-logs/analyze', 'DEMO-DEVOPS',
                    json={'log_type': 'build', 'log_content': 'error: compilation failed', 'exit_code': 1, 'use_ai': False})
                incident = await check('DevOps creates incident', 'POST', '/api/incidents', 'DEMO-DEVOPS', 201,
                    json={'project_id': project_id, 'title': label, 'description': 'Temporary verification', 'service': 'verification'})
                if incident:
                    created.append(('incidents', incident['id']))
                    for state in ('investigating', 'resolved', 'closed'):
                        await check('DevOps incident transition ' + state, 'PATCH', '/api/incidents/' + incident['id'], 'DEMO-DEVOPS', json={'status': state})
                await check('Developer incident creation denied', 'POST', '/api/incidents', 'DEMO-MOUNESH', 403,
                    json={'project_id': project_id, 'title': label, 'description': 'Temporary verification'})
            for account in accounts:
                if account['id'] in tokens:
                    await check(account['id'] + ' logout', 'POST', '/api/auth/logout', account['id'])
                    await check(account['id'] + ' revoked session rejected', 'GET', '/api/auth/me', account['id'], 401)
        finally:
            ids = [identifier for _, identifier in created]
            for collection, identifier in reversed(created):
                await col(collection).delete_one({'id': identifier})
            if ids:
                for collection in ('transitions', 'activity', 'activities', 'audit_logs', 'notifications'):
                    await col(collection).delete_many({'$or': [{'entity_id': {'$in': ids}}, {'resource_id': {'$in': ids}}, {'task_id': {'$in': ids}}]})
            if project_id:
                for collection in ('qa_test_suites', 'qa_test_cases', 'qa_test_executions', 'qa_defects', 'tasks', 'stories', 'sprints'):
                    await col(collection).delete_many({'project_id': project_id})
            await close_db()
    report = {'accounts': len(accounts), 'checks': checks, 'temporary_records_removed': len(created),
        'passed': sum(item['passed'] for item in checks), 'failed': [item for item in checks if not item['passed']]}
    (ROOT / 'ci' / 'demo-account-audit.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'checks'}, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
