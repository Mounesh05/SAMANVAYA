"""CQ-48: bounded large synthetic repository scale receipt.

Generates a deterministic synthetic repository per size tier, analyzes it in
the real isolated quality worker (samanvaya-quality:3, --network=none), stores
findings in a real MongoDB, then pages every finding through the real
``GET /runs/{id}/findings`` route and checks ordering, totals, filters and
truncation against an independent oracle computed from the generator manifest.

Limits are the ones already enforced in code (isolated.snapshot_payload,
DockerQualityRunner, quality_run_results.FINDINGS_STORAGE_LIMIT). No SLA is
asserted; timings are recorded, not judged.

Usage (disposable database only):
    MONGO_URL=mongodb://localhost:27017 DB_NAME=samanvaya_cq48 \
        python -m scripts.cq48_scale_benchmark --seed 4848 --repeats 3 --out receipt.json
"""
import argparse
import asyncio
import hashlib
import json
import os
import platform
import random
import resource
import statistics
import subprocess
import sys
import time

TIERS = (("t010", 10), ("t050", 50), ("t100", 100))
OVER_LIMIT_FILES = 101
UNUSED_IMPORTS_PER_FILE = 6  # ruff F401 per module, the independent oracle for counts
SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")
REPOSITORY = "synthetic/cq48"


def generate(seed, files):
    """Deterministic modules with a known manifest of injected issues."""
    rng = random.Random(f"{seed}:{files}")
    stdlib = ["os", "sys", "json", "re", "math", "time", "uuid", "glob", "csv", "heapq", "bisect", "string"]
    sources, manifest = {}, {}
    for index in range(files):
        folder = f"pkg{index % 7}"
        path = f"src/{folder}/mod_{index:03d}.py"
        imports = rng.sample(stdlib, UNUSED_IMPORTS_PER_FILE)
        body = [f"import {name}" for name in imports]
        body += ["", "", f"def compute_{index}(values):",
                 "    total = 0",
                 "    for value in values:",
                 f"        total += value * {rng.randint(2, 9)}",
                 "    return total", ""]
        if index % 10 == 0:
            body += [f'API_PASSWORD = "synthetic-not-a-secret-{index}"', ""]  # bandit B105 marker
        sources[path] = "\n".join(body)
        manifest[path] = {"unused_imports": sorted(imports), "hardcoded_password": index % 10 == 0}
    digest = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
    return sources, manifest, digest


def context_for(sources, seed, files):
    from intelligence.analyzers.isolated import source_provenance
    revision = hashlib.sha1(f"cq48:{seed}:{files}".encode()).hexdigest()
    return {"project_id": "P-CQ48", "organization_id": "ORG-CQ48", "commit_sha": revision,
            "source_files": sources,
            "source_provenance": source_provenance("P-CQ48", REPOSITORY, revision, sources, "ORG-CQ48")}


def oracle_order(rows):
    def key(f):
        sev = f["severity"]
        return (SEVERITY_ORDER.index(sev) if sev in SEVERITY_ORDER else len(SEVERITY_ORDER),
                f["file_path"], f.get("line_number") or 0, f["rule_id"], f["id"])
    return [f["id"] for f in sorted(rows, key=key)]


async def page_all(client, run_id, params, page_size):
    ids, timings, skip, total, body = [], [], 0, None, None
    while True:
        started = time.perf_counter()
        response = await client.get(f"/api/code-quality/runs/{run_id}/findings",
                                    params={**params, "limit": page_size, "skip": skip})
        timings.append((time.perf_counter() - started) * 1000)
        response.raise_for_status()
        body = response.json()
        total = body["total"] if total is None else total
        if body["total"] != total:
            raise AssertionError("total changed between pages")
        ids += [f["id"] for f in body["findings"]]
        skip += page_size
        if skip >= total:
            return ids, total, timings, body


CGROUP_FLAGS = ("--memory=768m", "--memory-swap=768m", "--cpus=1", "--pids-limit=64")


def allow_unenforced_cgroup_limits():
    """Supplementary mode for hosts that cannot delegate the cgroup v2 memory controller.

    Only the container resource-limit flags are removed; network isolation,
    read-only root, dropped capabilities and the non-root user are unchanged.
    A receipt produced this way can never pass CQ-48: it is labelled supplementary.
    """
    from intelligence.algorithms.runner import DockerBenchmarkRunner
    original = DockerBenchmarkRunner._command

    async def command(self, *args, **kwargs):
        if args and args[0] == "run":
            args = tuple(a for a in args if a not in CGROUP_FLAGS)
        return await original(self, *args, **kwargs)

    DockerBenchmarkRunner._command = command


async def measure(seed, repeats, page_size):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from api.routes import code_quality
    from core import authorization, database
    from core.dependencies import get_current_user
    from domain.services.quality_run_results import FINDINGS_STORAGE_LIMIT, quality_findings, store_findings
    from intelligence.analyzers.isolated import DockerQualityRunner, snapshot_payload

    db = database.get_db()
    if not db.name.startswith("samanvaya_cq48"):
        raise SystemExit("Refusing to run outside a disposable samanvaya_cq48* database")
    await db.client.drop_database(db.name)
    authorization._project_repo.col = db.projects
    await db.projects.insert_one({"id": "P-CQ48", "org_id": "ORG-CQ48"})
    app = FastAPI()
    app.include_router(code_quality.router, prefix="/api/code-quality")
    app.dependency_overrides[get_current_user] = lambda: {
        "role": "QA", "org_id": "ORG-CQ48", "employee_id": "QA-CQ48", "project_ids": ["P-CQ48"]}

    tiers = []
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://cq48") as client:
        for name, files in TIERS:
            sources, manifest, digest = generate(seed, files)
            context = context_for(sources, seed, files)
            payload_bytes = len(json.dumps(snapshot_payload(list(sources), context), ensure_ascii=False).encode())
            runs, evidence = [], None
            for _ in range(repeats):
                started = time.perf_counter()
                evidence = await DockerQualityRunner().analyze(list(sources), context)
                runs.append(round((time.perf_counter() - started) * 1000, 1))
            findings = quality_findings(evidence)
            f401 = [f for f in findings if f.rule_id.upper().endswith("F401")]
            expected_f401 = sum(len(m["unused_imports"]) for m in manifest.values())

            run_id = f"RUN-CQ48-{name.upper()}"
            stored_started = time.perf_counter()
            summary = await store_findings(db.code_quality_findings, run_id, "P-CQ48", "ORG-CQ48", findings)
            store_ms = round((time.perf_counter() - stored_started) * 1000, 1)
            await db.code_quality_runs.insert_one({"run_id": run_id, "repository_id": "P-CQ48", "org_id": "ORG-CQ48",
                                                   "status": "completed", **summary})
            stored_rows = await db.code_quality_findings.find({"run_id": run_id}, {"_id": 0}).to_list(None)

            ids, total, page_ms, last = await page_all(client, run_id, {}, page_size)
            folder = "src/pkg3"
            folder_ids, folder_total, _, _ = await page_all(client, run_id, {"file": folder}, page_size)
            expected_folder = [i for i in oracle_order(stored_rows)
                               if next(r for r in stored_rows if r["id"] == i)["file_path"].startswith(folder + "/")]
            repeat_ids, _, _, _ = await page_all(client, run_id, {}, page_size)

            tiers.append({
                "tier": name, "files": files, "source_bytes": sum(len(s.encode()) for s in sources.values()),
                "payload_bytes": payload_bytes, "generator_sha256": digest,
                "analysis_ms": runs, "analysis_ms_median": statistics.median(runs),
                "files_analyzed": evidence.files_analyzed, "tools_executed": sorted(evidence.tools_executed or []),
                "findings_detected": summary["findings_detected"], "findings_stored": summary["findings_count"],
                "findings_truncated": summary["findings_truncated"], "store_ms": store_ms,
                "oracle": {"expected_f401": expected_f401, "observed_f401": len(f401),
                           "expected_b105_files": sum(m["hardcoded_password"] for m in manifest.values())},
                "pagination": {
                    "page_size": page_size, "pages": len(page_ms), "total": total,
                    "page_ms_median": round(statistics.median(page_ms), 2), "page_ms_max": round(max(page_ms), 2),
                    "all_ids_unique": len(ids) == len(set(ids)),
                    "covers_all_stored": sorted(ids) == sorted(r["id"] for r in stored_rows),
                    "order_matches_oracle": ids == oracle_order(stored_rows),
                    "stable_across_repeat": ids == repeat_ids,
                    "detected_total": last["detected_total"], "truncated_flag": last["truncated"]},
                "folder_filter": {"folder": folder, "total": folder_total, "expected": len(expected_folder),
                                  "order_matches_oracle": folder_ids == expected_folder},
            })

        sources, _, digest = generate(seed, OVER_LIMIT_FILES)
        try:
            snapshot_payload(list(sources), context_for(sources, seed, OVER_LIMIT_FILES))
            over = {"rejected": False}
        except ValueError as error:
            over = {"rejected": True, "reason": str(error)}
        over.update(files=OVER_LIMIT_FILES, generator_sha256=digest)

        # Storage bound exercised with real analyzer findings: concatenate three
        # tiers' worth of findings into one run and confirm explicit truncation.
        big_sources, _, _ = generate(seed, 100)
        big_evidence = await DockerQualityRunner().analyze(list(big_sources), context_for(big_sources, seed, 100))
        real = quality_findings(big_evidence)
        multiplied = [f.model_copy(update={"id": f"{f.id}-{k}"}) for k in range(3) for f in real]
        summary = await store_findings(db.code_quality_findings, "RUN-CQ48-BOUND", "P-CQ48", "ORG-CQ48", multiplied)
        await db.code_quality_runs.insert_one({"run_id": "RUN-CQ48-BOUND", "repository_id": "P-CQ48",
                                               "org_id": "ORG-CQ48", "status": "completed", **summary})
        _, bound_total, _, bound_last = await page_all(client, "RUN-CQ48-BOUND", {}, page_size)
        severities_stored = await db.code_quality_findings.distinct("severity", {"run_id": "RUN-CQ48-BOUND"})
        storage_bound = {"limit": FINDINGS_STORAGE_LIMIT, "input_findings": len(multiplied), **summary,
                         "paged_total": bound_total, "api_detected_total": bound_last["detected_total"],
                         "api_truncated": bound_last["truncated"], "severities_stored": sorted(severities_stored),
                         "high_or_critical_input": sum(f.severity.value in ("critical", "high") for f in multiplied)}
    await db.client.drop_database(db.name)
    return tiers, over, storage_bound


def environment():
    image = subprocess.run(["docker", "image", "inspect", "samanvaya-quality:3", "--format", "{{.Id}}"],
                           capture_output=True, text=True).stdout.strip()
    mongo = subprocess.run(["docker", "exec", "sv-mongo", "mongod", "--version"], capture_output=True,
                           text=True).stdout.splitlines()[:1]
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip())
    return {"source_head": sha, "worktree_dirty": dirty, "python": sys.version.split()[0],
            "platform": platform.platform(), "cpus": os.cpu_count(), "worker_image": image, "mongod": mongo,
            "worker_limits": {"memory": "768m", "cpus": 1, "pids": 64, "network": "none", "timeout_s": 120},
            "snapshot_limits": {"files": 100, "file_bytes": 200_000, "total_bytes": 2_000_000,
                                "payload_bytes": 4_000_000}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=4848)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--page-size", type=int, default=50)
    parser.add_argument("--out", required=True)
    parser.add_argument("--supplementary-unenforced-limits", action="store_true",
                        help="Host cannot enforce worker cgroup limits; receipt is supplementary, not a CQ-48 pass")
    args = parser.parse_args()
    if args.supplementary_unenforced_limits:
        allow_unenforced_cgroup_limits()
    started = time.time()
    tiers, over, bound = asyncio.run(measure(args.seed, args.repeats, args.page_size))
    receipt = {"check": "CQ-48", "seed": args.seed, "repeats": args.repeats, "environment": environment(),
               "classification": ("SUPPLEMENTARY_CGROUP_LIMITS_NOT_ENFORCED" if args.supplementary_unenforced_limits
                                  else "RUNTIME_LIMITS_ENFORCED"),
               "tiers": tiers, "over_limit": over, "storage_bound": bound,
               "host_max_rss_kb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
               "wall_seconds": round(time.time() - started, 1),
               "limitations": ["Worker container memory is bounded at 768m but per-run peak is not sampled",
                               "Timings are from a 2-CPU sandbox and are not an SLA",
                               "Storage-bound tier multiplies real analyzer findings to exceed the bound"]}
    with open(args.out, "w") as handle:
        json.dump(receipt, handle, indent=2, sort_keys=True)
    print(json.dumps({k: receipt[k] for k in ("over_limit", "storage_bound", "wall_seconds")}, indent=2))


if __name__ == "__main__":
    main()
