"""Generate a bounded, reviewable GitHub Actions evidence workflow; no writes."""

import hashlib
import json
import re

WORKFLOW_PATH = ".github/workflows/samanvaya-evidence.yml"
CHECKOUT = "actions/checkout@11d5960a326750d5838078e36cf38b85af677262"
PYTHON = "actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065"
NODE = "actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020"
UPLOAD = "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02"
SCHEDULES = {"off": None, "daily": "17 2 * * *", "weekly": "17 2 * * 1", "monthly": "17 2 1 * *"}
MAX_COMPONENTS = 8


def safe_path(path):
    return (isinstance(path, str) and len(path) <= 300
            and bool(re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", path))
            and not any(p in {".", "..", ".git", "node_modules", ".venv", "venv"} for p in path.split("/")))


def discover(tree):
    """Only regular tracked manifests from a complete, bounded Git tree."""
    entries = tree.get("tree")
    if tree.get("truncated") is not False or not isinstance(entries, list) or len(entries) > 20000:
        raise ValueError("Complete bounded Git tree required")
    paths = {item["path"] for item in entries if item.get("type") == "blob"
             and item.get("mode") in {"100644", "100755"} and safe_path(item.get("path"))}
    components = []
    unsupported = []
    for path in sorted(paths):
        root, _, name = path.rpartition("/")
        if name == "requirements.txt":
            components.append({"id": "python:" + path, "kind": "python", "root": root or ".", "inputs": [path]})
        elif name == "package-lock.json":
            package = path.removesuffix("package-lock.json") + "package.json"
            if package in paths:
                components.append({"id": "npm:" + path, "kind": "npm", "root": root or ".", "inputs": [package, path]})
            else:
                unsupported.append(path)
        elif name in {"poetry.lock", "uv.lock", "Pipfile.lock", "yarn.lock", "pnpm-lock.yaml"}:
            unsupported.append(path)
        elif name == "package.json" and path.removesuffix("package.json") + "package-lock.json" not in paths:
            unsupported.append(path)
    return {"components": components, "unsupported": unsupported,
            "existing_workflows": sorted(p for p in paths if p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml")))}


# Fixed, reviewed script; repository input is data, never interpolated as shell code.
AUDIT_SCRIPT = r'''python -I - <<'PYCODE'
import hashlib, json, os, re, subprocess
from pathlib import Path
root = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
out = Path(os.environ["RUNNER_TEMP"]) / "samanvaya-evidence"
out.mkdir(exist_ok=False)
inputs = json.loads(os.environ["EVIDENCE_INPUTS"])
for path in inputs:
    file = root / path
    if not file.is_file() or file.resolve() != file or file.stat().st_size > 1000000:
        raise SystemExit("Unsafe or unavailable dependency input")
digests = {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in inputs}
kind = os.environ["EVIDENCE_KIND"]
if kind == "python":
    # Only audit exact, simple declared pins. Do not execute resolution/build hooks.
    expected = {}
    for line in (root / inputs[0]).read_text().splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)", line)
        if not match:
            raise SystemExit("Unresolved requirements: exact simple pins required")
        name = re.sub(r"[-_.]+", "-", match[1]).lower()
        if name in expected:
            raise SystemExit("Duplicate requirement")
        expected[name] = match[2]
    if not expected:
        raise SystemExit("No dependency pins to audit")
    tool = "pip-audit"
    target = out / (tool + ".json")
    result = subprocess.run([tool, "--strict", "--no-deps", "--disable-pip", "-r", str(root / inputs[0]), "-f", "json", "-o", str(target)], check=False, timeout=300)
else:
    tool = "npm-audit"
    target = out / (tool + ".json")
    lock = json.loads((root / inputs[1]).read_text())
    if lock.get("lockfileVersion") not in (2, 3) or not isinstance(lock.get("packages"), dict):
        raise SystemExit("Unsupported npm lockfile")
    with target.open("wb") as stream:
        result = subprocess.run(["npm", "audit", "--package-lock-only", "--ignore-scripts", "--json", "--registry=https://registry.npmjs.org"], cwd=(root / inputs[1]).parent, stdout=stream, check=False, timeout=300)
if result.returncode not in (0, 1) or not target.is_file() or target.stat().st_size > 1000000:
    raise SystemExit("Dependency audit failed or exceeded bounds")
report = json.loads(target.read_text())
if not isinstance(report, dict) or report.get("error"):
    raise SystemExit("Incomplete audit")
if kind == "python":
    deps = report.get("dependencies")
    if not isinstance(deps, list) or any(not isinstance(d, dict) or d.get("skip_reason") or not isinstance(d.get("vulns"), list) for d in deps):
        raise SystemExit("Incomplete Python audit")
    observed = {re.sub(r"[-_.]+", "-", d["name"]).lower(): d["version"] for d in deps}
    if observed != expected or len(deps) != len(expected):
        raise SystemExit("Audit did not measure exact declared pins")
    vulnerable = any(d["vulns"] for d in deps)
else:
    if report.get("auditReportVersion") != 2 or not isinstance(report.get("vulnerabilities"), dict):
        raise SystemExit("Incomplete npm audit")
    vulnerable = bool(report["vulnerabilities"])
if (result.returncode == 1) != vulnerable:
    raise SystemExit("Audit exit and findings disagree")
if any(hashlib.sha256((root / p).read_bytes()).hexdigest() != digest for p, digest in digests.items()):
    raise SystemExit("Audit inputs changed during execution")
(out / "quality-evidence.json").write_text(json.dumps({"audit": {"tool": tool, "inputs": digests, "scope": "declared_exact_pins" if kind == "python" else "npm_lockfile"}, "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()}))
PYCODE'''

NORMALIZE_SCRIPT = r'''python -I - <<'PYCODE'
import json, os
from pathlib import Path
root = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
out = Path(os.environ["RUNNER_TEMP"]) / "samanvaya-evidence"
for name in ("coverage.json", "coverage-summary.json"):
    path = out / name
    if not path.exists():
        continue
    if path.stat().st_size > 1000000:
        raise SystemExit("Coverage report exceeds bounds")
    report = json.loads(path.read_text())
    files = report["files"] if name == "coverage.json" else {k: v for k, v in report.items() if k != "total"}
    normalized = {}
    for source, data in files.items():
        key = (Path.cwd() / source).resolve().relative_to(root).as_posix()
        if key in normalized:
            raise SystemExit("Ambiguous coverage paths")
        normalized[key] = data
    if name == "coverage.json":
        report["files"] = normalized
    else:
        report = {"total": report["total"], **normalized}
    path.write_text(json.dumps(report))
PYCODE'''


def _job(component, test=False, coverage=False):
    kind = component["kind"]
    steps = [{"uses": CHECKOUT, "with": {"persist-credentials": False,
              "ref": "${{ github.event.pull_request.head.sha || github.sha }}"}}]
    # Python is also used for safe report path normalization and metadata.
    steps.append({"uses": PYTHON, "with": {"python-version": "3.12"}})
    if kind == "npm":
        steps.append({"uses": NODE, "with": {"node-version": "22"}})
    if test:
        steps.append({"name": "Prepare report directory", "run": 'mkdir "$RUNNER_TEMP/samanvaya-evidence"'})
        if kind == "python":
            install = "python -m pip install -r requirements.txt"
            run = 'python -m pytest --junitxml="$RUNNER_TEMP/samanvaya-evidence/test-results.xml"'
            if coverage:
                run += ' --cov=. --cov-report=json:"$RUNNER_TEMP/samanvaya-evidence/coverage.json"'
        else:
            install = "npm ci --ignore-scripts --no-audit --no-fund"
            run = './node_modules/.bin/vitest run --reporter=junit --outputFile="$RUNNER_TEMP/samanvaya-evidence/test-results.xml"'
            if coverage:
                run += ' --coverage --coverage.reporter=json-summary --coverage.reportsDirectory="$RUNNER_TEMP/samanvaya-evidence"'
        steps.extend([{"name": "Install project dependencies", "working-directory": component["root"], "run": install},
                      {"name": "Run approved test preset", "working-directory": component["root"], "run": run}])
        if coverage:
            steps.append({"name": "Normalize coverage paths", "if": "always()", "working-directory": component["root"], "run": NORMALIZE_SCRIPT})
    else:
        if kind == "python":
            steps.append({"name": "Install pinned auditor", "run": "python -m pip install pip-audit==2.10.1", "working-directory": "${{ runner.temp }}"})
        steps.append({"name": "Audit exact dependency inputs", "working-directory": "${{ runner.temp }}", "env": {"EVIDENCE_KIND": kind, "EVIDENCE_INPUTS": json.dumps(component["inputs"])}, "run": AUDIT_SCRIPT})
    return {"runs-on": "ubuntu-latest", "timeout-minutes": 20, "steps": steps}


def generate(tree, branch, component_ids, *, audit=True, tests=False, coverage=False, schedule="off"):
    """Render JSON-form YAML (YAML 1.2 subset), deterministic and preview-only."""
    if (not safe_path(branch) or branch.startswith("-") or ".." in branch or branch.endswith((".lock", "."))
            or schedule not in SCHEDULES or any(type(v) is not bool for v in (audit, tests, coverage))):
        raise ValueError("Invalid workflow options")
    if coverage and not tests or schedule != "off" and not audit or not (audit or tests):
        raise ValueError("Coverage needs tests; scheduled scans need audits")
    if not isinstance(component_ids, list) or not 1 <= len(component_ids) <= MAX_COMPONENTS or not all(isinstance(v, str) for v in component_ids) or len(set(component_ids)) != len(component_ids):
        raise ValueError("Select one to eight distinct detected components")
    inventory = discover(tree)
    available = {c["id"]: c for c in inventory["components"]}
    if any(cid not in available for cid in component_ids):
        raise ValueError("Select only detected regular manifests")
    triggers = {"push": {"branches": [branch]}, "pull_request": {"branches": [branch]}, "workflow_dispatch": {}}
    if SCHEDULES[schedule]:
        triggers["schedule"] = [{"cron": SCHEDULES[schedule]}]
    workflow = {"name": "SAMANVAYA Evidence Collection", "on": triggers, "permissions": {"contents": "read"}, "defaults": {"run": {"shell": "bash"}}, "jobs": {}}
    for index, cid in enumerate(sorted(component_ids), 1):
        for is_test in (False, True):
            if not (tests if is_test else audit):
                continue
            job_id = ("tests" if is_test else "audit") + f"-{index}"
            job = _job(available[cid], is_test, coverage)
            if is_test:
                job["if"] = "github.event_name != 'schedule'"
            artifact = ("test-results" if is_test else "dependency-advisories") + f"-{index}-" + "${{ github.run_id }}-${{ github.run_attempt }}"
            job["steps"].append({"uses": UPLOAD, "if": "always()" if is_test else "success()", "with": {"name": artifact, "path": "\n".join("${{ runner.temp }}/samanvaya-evidence/" + name for name in (("test-results.xml", "coverage.json", "coverage-summary.json") if is_test else ("quality-evidence.json", "pip-audit.json", "npm-audit.json"))), "if-no-files-found": "error", "retention-days": 30}})
            workflow["jobs"][job_id] = job
    content = json.dumps(workflow, indent=2, ensure_ascii=True) + "\n"
    return {"path": WORKFLOW_PATH, "content": content, "sha256": hashlib.sha256(content.encode()).hexdigest(), "inventory": inventory,
            "limitations": ["Preview only; no workflow is installed", "pytest and Vitest presets require repository-owner review", "Python audit measures exact declared pins only, not a resolved transitive graph", "Scheduled scans run on the default branch; audit-only ingestion requires separate qualification", "PR-produced evidence is not automatically trusted"]}


async def read_inventory(client, owner, repo):
    repository = await client.get_repository(owner, repo)
    if str(repository.get("full_name", "")).casefold() != f"{owner}/{repo}".casefold():
        raise ValueError("Repository identity mismatch")
    branch = repository.get("default_branch")
    if not safe_path(branch):
        raise ValueError("Unsupported default branch name")
    commit = await client.get_commit(owner, repo, branch)
    revision = commit.get("sha")
    tree_sha = (commit.get("commit") or {}).get("tree", {}).get("sha")
    if not all(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value) for value in (revision, tree_sha)):
        raise ValueError("Pinned repository commit and tree required")
    tree = await client.get_source_tree(owner, repo, tree_sha)
    if tree.get("sha") != tree_sha:
        raise ValueError("Repository tree identity mismatch")
    inventory = discover(tree)
    return {"repository": f"{owner}/{repo}", "branch": branch, "revision": revision, **inventory}, tree
