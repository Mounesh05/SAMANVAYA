// Closure W1 / AL2-UI-14, AL2-UI-16: stand-in backend for the real frontend in a real browser.
//
// Usage: node browser_stub.mjs <frontend_dir> <stub_port> <vite_port> <request_log>
//
// Starts a local HTTP stub on 127.0.0.1:<stub_port> and the project's own Vite dev
// server on <vite_port> with /api proxied to the stub (both forced by environment,
// so no local env file can point the page at another backend). The stub does NOT check
// credentials: any non-empty sign-in returns a QA profile whose permissions are the
// frontend's backend-parity fixture. It serves fixed algorithm fixtures and records
// every request, so route, refresh and back behaviour can be checked from the log.
import { spawn } from 'node:child_process';
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';

const [frontend, stubPort, vitePort, log] = process.argv.slice(2);
const permissions = JSON.parse(readFileSync(path.join(frontend, 'src/tests/fixtures/rolePermissions.json'), 'utf8')).QA;
const user = { employee_id: 'QA-1', name: 'QA Reviewer', role: 'QA', org_id: 'O1', is_admin: false, permissions };
const fn = (name, extra) => ({ function_id: name, qualified_name: name, path: 'backend/app/' + name + '.py', language: 'python', line: 12, end_line: 40, ...extra });
const complexity = { status: 'estimated', confidence: 'medium', time_complexity: 'O(V + E)', space_complexity: 'O(V)',
  dimension_bindings: { V: 'distinct elements', E: 'adjacency entries' }, derivation: ['A membership guard precedes insertion.'],
  limitations: ['Static syntax-derived bound: it is not a measurement.'] };
const analyses = [{
  run_id: 'PRI-4', project_id: 'P1', repository: 'acme/taskflow-dependency-scheduler', pr_number: 4, status: 'completed', report_status: 'incomplete',
  head_sha: '9f8e7d6c5b4a39281706', base_sha: '1a2b3c4d5e6f70819203', limitations: ['Tested workloads only'],
  algorithm_advisory: { status: 'failed', error: 'Model unavailable', attempt: 1 },
  functions: [
    { current: fn('resolve_dependency_order_with_cycle_detection', { detected_patterns: [{ kind: 'fifo_graph_traversal' }] }),
      previous: fn('resolve_dependency_order_with_cycle_detection'), mode: 'B', status: 'insufficient_evidence', static_status: 'analyzed',
      comparison_status: 'blocked', benchmark_status: 'blocked', benchmark_reason: 'Approved functional contract missing', complexity,
      static_previous: { status: 'analyzed', patterns: ['visited_set_tracking'], complexity: { status: 'estimated', time_complexity: 'O(n m)', space_complexity: 'O(n)' } },
      static: { test_expectations: [{ path: 'backend/tests/test_scheduler.py', line: 21, detail: 'Static assert references this call.' }] },
      evidence_refs: ['head:backend/app/scheduler.py#L12'] },
    { current: fn('parse_config', { detected_patterns: [{ kind: 'linear_scan' }] }), mode: 'A', status: 'analyzed', static_status: 'analyzed',
      comparison_status: 'not_applicable', complexity: { status: 'estimated', confidence: 'high', time_complexity: 'O(n)', space_complexity: 'O(1)' } },
  ],
}];
const routes = {
  'GET /api/auth/me': () => user,
  'GET /api/projects/': () => [{ id: 'P1', name: 'TaskFlow' }, { id: 'P2', name: 'Billing' }],
  'GET /api/algorithms/pr-intelligence': () => ({ analyses }),
  'GET /api/algorithms/projects/P1/history': () => ({ history: [{ run_id: 'ALG-P1-1', status: 'completed', created_at: '2026-11-20' }] }),
  'GET /api/algorithms/projects/P2/history': () => ({ history: [{ run_id: 'ALG-P2-1', status: 'completed', created_at: '2026-11-21' }] }),
};
writeFileSync(log, '');
createServer((req, res) => {
  const url = new URL(req.url, 'http://stub');
  const key = req.method + ' ' + url.pathname;
  let body = '';
  req.on('data', chunk => { body += chunk; });
  req.on('end', () => {
    appendFileSync(log, JSON.stringify({ method: req.method, path: url.pathname, query: url.search }) + '\n');
    let status = 200;
    let payload;
    if (key === 'POST /api/auth/login') {
      const sent = JSON.parse(body || '{}');
      if (!sent.identifier || !sent.organisation_password || !sent.employee_password) { status = 401; payload = { detail: 'Sign-in failed' }; }
      else payload = { token: 'stub-session', user };
    } else if (routes[key]) payload = routes[key]();
    else if (req.method === 'GET') payload = [];
    else { status = 404; payload = { detail: 'Not found' }; }
    res.writeHead(status, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(payload));
  });
}).listen(Number(stubPort), '127.0.0.1');

const vite = spawn(process.execPath, [path.join(frontend, 'node_modules/vite/bin/vite.js'), '--port', vitePort, '--strictPort', '--host', '127.0.0.1'],
  { cwd: frontend, stdio: 'inherit', env: { ...process.env, VITE_API_BASE_URL: '/api', VITE_PROXY_TARGET: 'http://127.0.0.1:' + stubPort } });
const stop = () => { vite.kill(); process.exit(0); };
process.on('SIGINT', stop);
process.on('SIGTERM', stop);
vite.on('exit', code => process.exit(code ?? 0));
