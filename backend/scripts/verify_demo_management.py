"""Verify HR employee/team lifecycle using temporary local records."""
import asyncio
import json
from pathlib import Path
import secrets
import sys
import uuid

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.database import col, close_db


async def main():
    root = Path(__file__).resolve().parents[2]
    row = next(line for line in (root / 'DEMO_CREDENTIALS.txt').read_text().splitlines() if line.startswith('| DEMO-HR |'))
    cells = [item.strip() for item in row.split('|')]
    suffix = uuid.uuid4().hex[:10]
    employee_id, team_id = 'VERIFY-EMP-' + suffix, 'VERIFY-TEAM-' + suffix
    org_password, emp_password = 'Org-Aa9!' + secrets.token_urlsafe(24), 'Emp-Bb8!' + secrets.token_urlsafe(24)
    checks = []
    async with httpx.AsyncClient(base_url='http://127.0.0.1:8000', timeout=30) as client:
        login = await client.post('/api/auth/login/full', json={'employee_id': cells[1], 'organisation_password': cells[4], 'employee_password': cells[5]})
        login.raise_for_status()
        token = login.json()['token']
        async def check(name, method, path, expected=200, authorization=token, **kwargs):
            response = await client.request(method, path, headers={'Authorization': 'Bearer ' + authorization}, **kwargs)
            checks.append({'check': name, 'status': response.status_code, 'passed': response.status_code == expected})
            if response.status_code != expected:
                checks[-1]['detail'] = str(response.json().get('detail', ''))[:200]
            return response.json()
        try:
            await check('HR creates employee', 'POST', '/api/employees/', 201, json={
                'employee_id': employee_id, 'name': 'Temporary Verification Employee', 'email': suffix + '@example.com',
                'role': 'DEVELOPER', 'dept': 'Verification', 'organisation_password': org_password, 'employee_password': emp_password})
            await check('HR creates team', 'POST', '/api/teams/', 201, json={'team_id': team_id, 'name': 'Temporary Verification Team'})
            await check('HR assigns employee to team', 'POST', '/api/employees/' + employee_id + '/assign-team', json={'team_id': team_id})
            await check('HR updates employee', 'PUT', '/api/employees/' + employee_id, json={'dept': 'Verification updated'})
            employee = await check('Created employee can log in', 'POST', '/api/auth/login/full', json={
                'employee_id': employee_id, 'organisation_password': org_password, 'employee_password': emp_password})
            await check('Employee cannot create teams', 'POST', '/api/teams/', 403, authorization=employee['token'],
                json={'team_id': team_id + '-DENIED', 'name': 'Must be rejected'})
            await check('HR deactivates employee', 'PUT', '/api/employees/' + employee_id, json={'is_active': False})
            await check('Inactive employee cannot log in', 'POST', '/api/auth/login/full', 401, json={
                'employee_id': employee_id, 'organisation_password': org_password, 'employee_password': emp_password})
            await check('Inactive employee session rejected', 'GET', '/api/auth/me', 401, authorization=employee['token'])
            await check('HR logout', 'POST', '/api/auth/logout')
        finally:
            await col('users').delete_one({'employee_id': employee_id})
            await col('teams').delete_many({'team_id': {'$in': [team_id, team_id + '-DENIED']}})
            await col('audit_logs').delete_many({'resource_id': {'$in': [employee_id, team_id]}})
            await close_db()
    report = {'checks': checks, 'passed': sum(item['passed'] for item in checks), 'failed': [item for item in checks if not item['passed']]}
    (root / 'ci/demo-management-audit.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
