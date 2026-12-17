import base64
import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

from domain.services import dependency_collection as collector
from domain.services.quality_advisory import advisory_v1
from integrations.github.dependency_audit_runner import NPM_VERSION, PIP_AUDIT_VERSION, python_pins
from integrations.github.dependency_inventory import WORKFLOW, inventory
from integrations.github.dependency_manifest import locked_python_pins
from integrations.github.dependency_workflow import SCHEMA, generate_workflow, workflow_settings
from integrations.github.test_artifacts import parse_archive
from intelligence.evidence.models import CodeQualityEvidence

REV = "a" * 40
TREE = "b" * 40
REPOSITORY = "owner/repo"
TIMESTAMP = "2026-11-29T12:01:00Z"
SCOPE = {"project_id": "project", "organization_id": "org", "repository_id": 42, "repository": REPOSITORY}


class Tree:
    def __init__(self, files):
        self.blobs = {}
        self.entries = []
        for path, content in files.items():
            raw = content if isinstance(content, bytes) else json.dumps(content).encode()
            oid = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
            self.blobs[oid] = raw
            self.entries.append({"path": path, "sha": oid, "size": len(raw), "type": "blob", "mode": "100644"})
        self.truncated = False

    async def get_commit(self, *_):
        return {"sha": REV, "commit": {"tree": {"sha": TREE}}}

    async def get_source_tree(self, *_):
        return {"sha": TREE, "tree": self.entries, "truncated": self.truncated}

    async def dependency_blob(self, owner, repo, oid):
        return {"sha": oid, "encoding": "base64", "content": base64.b64encode(self.blobs[oid]).decode()}


def npm_files(workspaces=False):
    package = {"name": "demo", "version": "1.0.0", "dependencies": {"lodash": "^4.17.20"}}
    child = {"name": "child", "version": "1.0.0", "dependencies": {"lodash": "^4.17.20"}}
    if workspaces:
        package["workspaces"] = ["packages/*"]
    entries = {"": package, "node_modules/lodash": {"version": "4.17.20",
               "resolved": "https://registry.npmjs.org/lodash/-/lodash-4.17.20.tgz"}}
    files = {"package.json": package, "package-lock.json": {"lockfileVersion": 3, "packages": entries}}
    if workspaces:
        files["packages/demo/package.json"] = child
        entries.update({"packages/demo": child, "node_modules/child": {"link": True, "resolved": "packages/demo"}})
    return files


@pytest.mark.asyncio
@pytest.mark.parametrize("files,tools,unsupported", [
    ({"requirements.txt": b"urllib3==1.26.5\n"}, ["pip-audit"], []),
    (npm_files(), ["npm-audit"], []),
    ({**npm_files(True), "backend/requirements.txt": b"idna==3.10\n", "frontend/yarn.lock": b""},
     ["pip-audit", "npm-audit"], ["frontend/yarn.lock"]),
    ({"packages/a/package.json": {"name": "a"}}, [], ["packages/a/package.json"]),
])
async def test_inventory_and_deterministic_yaml(files, tools, unsupported):
    found = await inventory(Tree(files), "owner", "repo", "main")
    assert found["revision"] == REV and found["tree"] == TREE
    assert [item["tool"] for item in found["components"]] == tools
    assert [item["path"] for item in found["unsupported"]] == unsupported
    if not tools:
        return
    policy = workflow_settings(["main", "testing"], "0 4 * * 1", 21)
    first = generate_workflow(found["components"], policy)
    reversed_found = await inventory(Tree(dict(reversed(list(files.items())))), "owner", "repo", "main")
    assert generate_workflow(reversed_found["components"], policy) == first
    workflow = yaml.safe_load(first)
    assert workflow[True]["schedule"] == [{"cron": "0 4 * * 1"}]
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["dependency-audit"]
    assert not job["strategy"]["fail-fast"]
    upload = next(step for step in job["steps"] if "upload-artifact@" in step.get("uses", ""))
    assert upload["with"]["name"].endswith("${{ github.run_id }}-${{ github.run_attempt }}")
    runner = next(step["run"] for step in job["steps"] if step.get("name") == "Audit repository dependency inputs")
    assert len(runner) < 21_000
    compile("\n".join(runner.splitlines()[1:-1]), "generated", "exec")
    if "packages/demo/package.json" in files:
        assert "packages/demo/package.json" in found["components"][-1]["inputs"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["truncated", "link", "path", "duplicate", "blob"])
async def test_rejects_unsafe_or_incomplete_git_inventory(case):
    tree = Tree({"requirements.txt": b"idna==3.10\n"})
    if case == "truncated":
        tree.truncated = True
    elif case == "link":
        tree.entries[0]["mode"] = "120000"
    elif case == "path":
        tree.entries[0]["path"] = "${{evil}}/requirements.txt"
    elif case == "duplicate":
        tree.entries.append(tree.entries[0])
    else:
        tree.blobs[tree.entries[0]["sha"]] = b"idna==3.11\n"
    with pytest.raises(ValueError):
        await inventory(tree, "owner", "repo", REV)


@pytest.mark.asyncio
async def test_rejects_nonregistry_lock_source_and_ambiguous_manifests():
    files = npm_files()
    lock = files["package-lock.json"]
    lock["packages"]["node_modules/lodash"]["resolved"] = "https://private.invalid/lodash.tgz"
    found = await inventory(Tree(files), "owner", "repo", REV)
    assert not found["components"]
    assert found["unsupported"]


def python_lock():
    return (b'lock-version = "1.0"\n[[packages]]\nname = "idna"\nversion = "3.10"\n[[packages.wheels]]\n'
            b'url = "https://files.pythonhosted.org/example/idna-3.10-py3-none-any.whl"\n'
            b'[packages.wheels.hashes]\nsha256 = "' + b'a' * 64 + b'"\n')


@pytest.mark.asyncio
async def test_python_scope_is_conservative():
    pins, unsupported = python_pins(b"idna==3.10\nrequests>=1\nurllib3==1.0; os_name == 'x'\n-r other.txt")
    assert pins == ["idna==3.10"]
    assert unsupported == [2, 3, 4]
    with pytest.raises(ValueError, match="Conflicting"):
        python_pins(b"idna==3.10\nIDNA==1\n")
    assert locked_python_pins(python_lock()) == ["idna==3.10"]
    with pytest.raises(ValueError):
        locked_python_pins(python_lock().replace(b"files.pythonhosted.org", b"private.invalid"))
    discovery = await inventory(Tree({"pyproject.toml": b"", "pylock.toml": python_lock()}), "owner", "repo", REV)
    assert discovery["components"][0]["scope"] == "resolved_python_lock"
    assert not discovery["unsupported"]


def run_metadata(component, *, status="complete", event="push"):
    run = {"head_sha": REV, "event": event, "head_branch": "main", "id": 123, "run_attempt": 1,
           "run_started_at": "2026-11-29T12:00:00Z"}
    artifact = {"name": f"dependency-advisories-{component['id']}-123-1", "created_at": "2026-11-29T12:02:00Z"}
    metadata = {"schema": SCHEMA, "repository": REPOSITORY, "repository_id": 42, "revision": REV,
                "workflow_ref": f"{REPOSITORY}/{WORKFLOW}@refs/heads/main", "event": event,
                "run_id": 123, "attempt": 1, "component": component["id"], "artifact_name": artifact["name"],
                "timestamp": TIMESTAMP, "audit": {"tool": component["tool"], "scope": component["scope"],
                "inputs": component["inputs"], "status": status,
                "version": NPM_VERSION if component["tool"] == "npm-audit" else PIP_AUDIT_VERSION}}
    return run, artifact, metadata


def archive(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as output:
        for path, value in entries.items():
            output.writestr(path, json.dumps(value))
    return buffer.getvalue()


def zero_npm():
    return {"auditReportVersion": 2, "vulnerabilities": {},
            "metadata": {"vulnerabilities": dict.fromkeys(("critical", "high", "moderate", "low", "info", "total"), 0)}}


@pytest.mark.asyncio
async def test_retained_npm_remediation_requires_exact_artifact_and_report_bytes():
    found = await inventory(Tree(npm_files()), "owner", "repo", REV)
    component = found["components"][0]
    _, _, metadata = run_metadata(component)
    native = zero_npm()
    native["vulnerabilities"]["lodash"] = {
        "name": "lodash", "severity": "high", "isDirect": True, "nodes": ["node_modules/lodash"],
        "via": [{"source": 1}], "fixAvailable": {"name": "lodash", "version": "5.0.0", "isSemVerMajor": True},
    }
    native["metadata"]["vulnerabilities"].update(high=1, total=1)
    raw = archive({"quality-evidence.json": metadata, "npm-audit.json": native})
    reports = []
    parse_archive(raw, dependency_reports=reports, dependency_metadata={})
    parsed = reports[0]
    fix = {"package": "lodash", "version": "5.0.0", "major": True}
    assert parsed["findings"][0]["npm_fix"] == fix
    older = {**parsed, "findings": [{"package": "lodash"}],
             "artifact_provenance": {"artifact_id": 1, "artifact_sha256": collector.digest(raw)}}
    older.pop("remediation_checked")
    client = SimpleNamespace(download_workflow_artifact=AsyncMock(return_value=raw))
    enriched = await collector.retained_npm_remediation(client, "owner", "repo", older)
    assert enriched["findings"][0]["npm_fix"] == fix
    assert "npm_fix" not in older["findings"][0]
    client.download_workflow_artifact.return_value = raw + b"changed"
    assert await collector.retained_npm_remediation(client, "owner", "repo", older) == older


@pytest.mark.asyncio
@pytest.mark.parametrize("status,mutate,expect", [
    ("complete", None, "complete"),
    ("unavailable", None, "unavailable"),
    ("failed", None, "failed"),
    ("skipped", None, "skipped"),
    ("complete", ("revision", "c" * 40), None),
    ("complete", ("repository_id", 43), None),
    ("complete", ("attempt", 2), None),
    ("complete", ("workflow_ref", "owner/repo/foreign.yml@refs/heads/main"), None),
])
async def test_archive_outcomes_and_exact_metadata(status, mutate, expect):
    found = await inventory(Tree(npm_files()), "owner", "repo", REV)
    component = found["components"][0]
    run, artifact, published = run_metadata(component, status=status)
    if mutate:
        published[mutate[0]] = mutate[1]
    files = {"quality-evidence.json": published}
    if status == "complete":
        files["npm-audit.json"] = zero_npm()
    reports, meta = [], {}
    parse_archive(archive(files), dependency_reports=reports, dependency_metadata=meta)
    if expect:
        assert collector.validate_metadata(meta, reports, artifact, run, SCOPE, component, WORKFLOW) == expect
    else:
        with pytest.raises(ValueError):
            collector.validate_metadata(meta, reports, artifact, run, SCOPE, component, WORKFLOW)
    with pytest.raises(ValueError):
        parse_archive(archive({"../quality-evidence.json": published}), dependency_metadata={})


@pytest.fixture
def collection_db(monkeypatch):
    database = AsyncMongoMockClient()["dependency_test"]
    monkeypatch.setattr(collector, "col", lambda name: database[name])
    return database


@pytest.mark.asyncio
async def test_concurrency_and_download_idempotency(collection_db, monkeypatch):
    client = SimpleNamespace()
    run = {"id": 24, "run_attempt": 1, "head_branch": "main", "head_sha": REV, "event": "push",
           "status": "completed", "updated_at": TIMESTAMP}
    pr = {**run, "id": 25, "event": "pull_request"}
    client.dependency_actions = AsyncMock(return_value=({"total_count": 2, "workflow_runs": [run, pr]}, False))
    service = collector.DependencyCollection(client=client)
    key = {"_id": service.key("project", "org")}
    await collection_db[collector.CONFIGS].insert_one({**key, **SCOPE})
    lease = await service.acquire(key)
    with pytest.raises(HTTPException) as busy:
        await service.acquire(key)
    assert busy.value.status_code == 409
    await service.release(key, lease)
    lease = await service.acquire(key)
    await service.release(key, lease)
    policy = {"identity": "policy", "branches": ["main"], "retention": 30}
    service.receipt = AsyncMock(return_value={"status": "available", "completed_at": datetime.now(timezone.utc)})
    for _ in range(2):
        assert (await service.reconcile_runs(key["_id"], "owner", "repo", SCOPE, policy, 3))["status"] == "available"
    assert service.receipt.await_count == 1
    assert await collection_db[collector.RECEIPTS].count_documents({}) == 1
    run["run_attempt"] = 2
    await service.reconcile_runs(key["_id"], "owner", "repo", SCOPE, policy, 3)
    assert service.receipt.await_count == 2
    assert await collection_db[collector.RECEIPTS].count_documents({"run_attempt": 2}) == 1


@pytest.mark.asyncio
async def test_attaches_only_exact_revision_and_deduplicates_partial_findings(collection_db, monkeypatch):
    monkeypatch.setattr(collector, "_repository", AsyncMock(return_value=("owner", "repo")))
    key = collector.DependencyCollection.key("project", "org")
    await collection_db[collector.CONFIGS].insert_one({"_id": key, **SCOPE,
        "installation_status": "installed", "policy": {"identity": "policy"}})
    items = [{"component_id": component, "tool": "pip-audit", "report_path": "pip-audit.json",
              "status": "partial", "report_sha256": "d" * 64,
              "manifests": {f"{component}/requirements.txt": "e" * 64},
              "artifact_provenance": {"workflow_run_id": 1, "run_attempt": 1},
              "findings": [{"id": "PYSEC-1", "package": "idna", "version": "3.10"}]} for component in ("one", "two")]
    await collection_db[collector.RECEIPTS].insert_one({**SCOPE, "config_id": key, "policy_identity": "policy",
        "revision": REV, "status": "partial", "reports": items, "completed_at": datetime.now(timezone.utc)})
    context = {"project_id": "project", "organization_id": "org", "commit_sha": REV, "source_provenance": {
        "repository": REPOSITORY, "method": "github-contents-v1", "revision": REV,
        "project_id": "project", "organization_id": "org",
    }}
    client = SimpleNamespace(get_repository=AsyncMock(return_value={"id": 42, "full_name": REPOSITORY}))
    evidence = CodeQualityEvidence(repository_id="project", primary_language="python",
                                   tools_skipped=["dependency-advisories-offline"])
    await collector.attach_collected_dependencies(evidence, context, client=client)
    assert len(evidence.security.dependency_vulnerabilities) == 1
    assert evidence.security.dependency_vulnerabilities[0]["components"] == ["one", "two"]
    assert evidence.security.dependency_advisory_provenance["scope"] == "partial"
    assert "dependency-advisories-offline" in evidence.tools_skipped
    mismatch = CodeQualityEvidence(repository_id="project", primary_language="python")
    await collector.attach_collected_dependencies(mismatch, {**context, "commit_sha": "b" * 40}, client=client)
    assert not mismatch.security.dependency_vulnerabilities
    client.get_repository.return_value["id"] = 43
    await collector.attach_collected_dependencies(mismatch, context, client=client)
    assert not mismatch.security.dependency_vulnerabilities


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["valid", "digest", "expired", "modified"])
async def test_receipt_checks_workflow_and_artifact_bytes(case, monkeypatch):
    client = Tree(npm_files())
    found = await inventory(client, "owner", "repo", REV)
    component = found["components"][0]
    run, artifact, metadata = run_metadata(component)
    run.update({"conclusion": "success", "workflow_id": 8, "status": "completed", "updated_at": "2026-11-29T12:04:00Z"})
    payload = archive({"quality-evidence.json": metadata, "npm-audit.json": zero_npm()})
    artifact.update({
        "id": 200, "expired": case == "expired", "digest": "sha256:" + collector.digest(payload),
        "size_in_bytes": len(payload), "workflow_run": {
            "id": 123, "head_sha": REV, "repository_id": 42, "head_repository_id": 42, "head_branch": "main",
        },
    })
    client.dependency_actions = AsyncMock(return_value=(run, False))
    client.get_workflow_artifacts = AsyncMock(return_value={"total_count": 1, "artifacts": [artifact]})
    client.get_workflow_run = AsyncMock(return_value=run)
    client.download_workflow_artifact = AsyncMock(return_value=payload if case != "digest" else b"a" * len(payload))
    trusted = AsyncMock(return_value=(run, "d" * 64))
    if case == "modified":
        trusted.side_effect = HTTPException(409, "Pinned workflow digest mismatch")
    monkeypatch.setattr(collector, "verify_trusted_run", trusted)
    service = collector.DependencyCollection(client=client)
    call = service.receipt("owner", "repo", SCOPE, {"path": WORKFLOW, "digest": "d" * 64}, run, 8)
    if case in {"digest", "modified"}:
        with pytest.raises((ValueError, HTTPException)):
            await call
    else:
        result = await call
        assert result["status"] == ("available" if case == "valid" else "evidence_expired")
        assert len(result["reports"]) == int(case == "valid")
    assert client.download_workflow_artifact.await_count == int(case in {"valid", "digest"})


@pytest.mark.asyncio
async def test_installation_never_adopts_mismatched_owner_or_fingerprint():
    client = SimpleNamespace()
    sha = "d" * 40
    pr = {"number": 4, "state": "open", "merged": False, "head": {"repo": {"id": 42}, "sha": sha},
          "base": {"repo": {"id": 42}, "ref": "main"}, "merged_by": {"login": "contributor"},
          "merge_commit_sha": REV}
    client.get_pull_request = AsyncMock(return_value=pr)
    client.dependency_repository_admin = AsyncMock(return_value=False)
    client.dependency_pr_files = AsyncMock(return_value=[{"filename": WORKFLOW, "status": "added"}])
    client.get_commit = AsyncMock(return_value={"sha": REV})
    client.dependency_actions = AsyncMock(return_value=({"total_count": 1, "workflows": [
        {"path": WORKFLOW, "state": "active", "id": 8},
    ]}, False))
    service = collector.DependencyCollection(client=client)
    service.workflow_file = AsyncMock(return_value="reviewed")
    policy = {"path": WORKFLOW, "digest": collector.digest(b"reviewed"), "default_branch": "main",
              "adopted": False, "pr": 4, "setup_head": sha}
    assert await service.installed(SCOPE, "owner", "repo", "main", policy) == ("awaiting_owner_approval", None)
    pr["merged"] = True
    assert await service.installed(SCOPE, "owner", "repo", "main", policy) == ("awaiting_owner_approval", None)
    pr["merged_by"]["login"] = "owner"
    assert await service.installed(SCOPE, "owner", "repo", "main", policy) == ("installed", 8)
    service.workflow_file.return_value = "modified"
    assert await service.installed(SCOPE, "owner", "repo", "main", policy) == ("workflow_trust_mismatch", None)


@pytest.mark.asyncio
@pytest.mark.parametrize("can_write", [True, False])
async def test_setup_pr_is_explicit_and_idempotent(collection_db, can_write):
    client = SimpleNamespace()
    writer = SimpleNamespace(
        get_repository=AsyncMock(return_value={"id": 42, "default_branch": "main"}),
        create_dependency_setup_pr=AsyncMock(return_value={"number": 9, "head": {"sha": REV}}),
    ) if can_write else None
    service = collector.DependencyCollection(client=client, writer=writer)
    service.writer = writer
    service.scope = AsyncMock(return_value=(SCOPE, "owner", "repo", "main"))
    service.check_default = AsyncMock()
    service.preview = AsyncMock(return_value={
        **SCOPE, "revision": REV, "workflow_sha256": collector.digest(b"workflow"), "path": WORKFLOW,
        "settings": {"branches": ["main"], "schedule": "", "retention": 30}, "already_present": False,
        "default_branch": "main", "owner": "owner", "repo": "repo", "yaml": "workflow",
    })
    request = SimpleNamespace(branches=None, schedule="", retention=30, existing=None, revision=REV,
                              workflow_sha256=collector.digest(b"wrong"), create_pr=True, manual_pr=None)
    with pytest.raises(HTTPException) as mismatched:
        await service.approve("project", "org", "owner", request)
    assert mismatched.value.status_code == 409
    request.workflow_sha256 = collector.digest(b"workflow")
    for _ in range(2):
        status = await service.approve("project", "org", "owner", request)
        assert status["status"] == ("installation_pr_created" if can_write else "manual_installation_required")
    if writer:
        assert writer.create_dependency_setup_pr.await_count == 1
        arguments = writer.create_dependency_setup_pr.await_args.args
        assert arguments[2:4] == ("main", REV)
        assert arguments[4].startswith("samanvaya/dependency-evidence-")
        assert arguments[5] == WORKFLOW


def test_dependency_recommendation_uses_verified_remediation_when_model_omits_citations():
    verified = {
        "dependency_audit": "partial",
        "dependency_advisories": [{"ref": "dependency:1", "package": "fixture", "ids": ["GHSA-known"],
                                   "components": ["requirements.txt"], "fix_versions": ["1.2.3"]}],
    }
    result = advisory_v1({"status": "completed", "recommendations": ["Install invented 99.0.0"]}, verified)
    assert len(result["suggestions"]) == 1
    assert "GHSA-known" in result["suggestions"][0]["why"]
    assert "1.2.3" in result["suggestions"][0]["action"]
    assert "99.0.0" not in json.dumps(result)


def test_cross_project_and_read_only_writes_are_rejected(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import dependency_collection as routes
    from core.dependencies import get_current_user

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_current_user] = lambda: {"role": "DEVELOPER", "org_id": "org", "employee_id": "worker"}
    access = AsyncMock(side_effect=HTTPException(403, "Project unavailable"))
    monkeypatch.setattr(routes, "verify_project_access", access)
    with TestClient(app) as client:
        base = "/projects/foreign/dependency-evidence"
        assert client.get(base).status_code == 403
        assert client.post(base + "/preview", json={}).status_code == 403
        assert client.post(base + "/sync").status_code == 403
        assert client.post(base + "/approve", json={"revision": REV, "workflow_sha256": "a" * 64}).status_code == 403
    assert access.await_count == 2


@pytest.mark.parametrize("setup, read, expected", [
    ("setup-token", "read-token", "setup-token"),
    ("", "read-token", "read-token"),
    ("", "", None),
])
def test_setup_pr_writer_uses_dedicated_token_or_falls_back_to_github_token(monkeypatch, setup, read, expected):
    monkeypatch.setattr(collector.settings, "GITHUB_EVIDENCE_SETUP_TOKEN", setup)
    monkeypatch.setattr(collector.settings, "GITHUB_TOKEN", read)
    monkeypatch.setattr(collector, "GitHubClient", lambda token=None: SimpleNamespace(token=token))
    writer = collector.DependencyCollection(client=object()).writer
    assert (writer.token if writer else None) == expected
