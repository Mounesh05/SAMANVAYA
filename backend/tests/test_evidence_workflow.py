import asyncio
import hashlib
import json
import re

import pytest

from domain.services.evidence_workflow import discover, generate, read_inventory


def tree(*paths):
    return {"truncated": False, "tree": [{"path": p, "type": "blob", "mode": "100644"} for p in paths]}


MIXED = tree("backend/requirements.txt", "frontend/package.json", "frontend/package-lock.json", ".github/workflows/ci.yml", "other/pnpm-lock.yaml")
IDS = ["python:backend/requirements.txt", "npm:frontend/package-lock.json"]


def test_discovery_and_workflow_are_deterministic():
    inv = discover(MIXED)
    assert [c["id"] for c in inv["components"]] == IDS
    assert inv["unsupported"] == ["other/pnpm-lock.yaml"]
    assert inv["existing_workflows"] == [".github/workflows/ci.yml"]
    first = generate(MIXED, "main", IDS, tests=True, coverage=True, schedule="daily")
    second = generate(MIXED, "main", IDS[::-1], tests=True, coverage=True, schedule="daily")
    assert first == second
    assert first["sha256"] == hashlib.sha256(first["content"].encode()).hexdigest()
    workflow = json.loads(first["content"])
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["on"]["schedule"] == [{"cron": "17 2 * * *"}]
    assert len(workflow["jobs"]) == 4
    assert all(j["runs-on"] == "ubuntu-latest" for j in workflow["jobs"].values())
    for name, job in workflow["jobs"].items():
        assert job["steps"][0]["with"]["persist-credentials"] is False
        assert all(re.search(r"@[a-f0-9]{40}$", s["uses"]) for s in job["steps"] if "uses" in s)
        assert job["steps"][-1]["with"]["name"].endswith("${{ github.run_id }}-${{ github.run_attempt }}")
        if name.startswith("tests-"):
            assert job["if"] == "github.event_name != 'schedule'"
    assert "secrets." not in first["content"]
    assert "pull_request_target" not in workflow["on"]


@pytest.mark.parametrize("branch", ["*", "../main", "main\n", "${{ secrets.TOKEN }}", "-x"])
def test_invalid_branch(branch):
    with pytest.raises(ValueError):
        generate(MIXED, branch, IDS)


@pytest.mark.parametrize("ids", [[], IDS + IDS, ["python:unknown/requirements.txt"], [42]])
def test_invalid_selection(ids):
    with pytest.raises(ValueError):
        generate(MIXED, "main", ids)


@pytest.mark.parametrize("options", [{"coverage": True}, {"audit": False, "tests": True, "schedule": "daily"}, {"audit": False}, {"schedule": "random"}])
def test_invalid_options(options):
    with pytest.raises(ValueError):
        generate(MIXED, "main", IDS, **options)


def test_discovery_rejects_truncated_tree_and_ignores_symlinks():
    with pytest.raises(ValueError):
        discover({**MIXED, "truncated": True})
    entries = tree("../requirements.txt", "node_modules/x/requirements.txt", "normal/requirements.txt")
    entries["tree"].append({"path": "linked/requirements.txt", "type": "blob", "mode": "120000"})
    assert [c["id"] for c in discover(entries)["components"]] == ["python:normal/requirements.txt"]


class Client:
    async def get_repository(self, owner, repo):
        return {"full_name": "Owner/Repo", "default_branch": "main"}

    async def get_commit(self, owner, repo, branch):
        assert branch == "main"
        return {"sha": "a" * 40, "commit": {"tree": {"sha": "b" * 40}}}

    async def get_source_tree(self, owner, repo, ref):
        assert ref == "b" * 40
        return {**MIXED, "sha": ref}


def test_exact_tree_read():
    inventory, source = asyncio.run(read_inventory(Client(), "owner", "repo"))
    assert inventory["revision"] == "a" * 40
    assert source["sha"] == "b" * 40
    with pytest.raises(ValueError, match="identity"):
        asyncio.run(read_inventory(Client(), "other", "repo"))
