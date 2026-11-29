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
    MONGO_URI=mongodb://localhost:27017 \
        python -m scripts.cq48_scale_benchmark --seed 4848 --repeats 3 --out receipt.json
"""
import argparse
import asyncio
import hashlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import time
import uuid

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
    # Synthetic Git-shaped fixture identity, not an integrity or security digest.
    revision = hashlib.sha1(f"cq48:{seed}:{files}".encode(), usedforsecurity=False).hexdigest()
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


async def measure(seed, repeats, page_size):
    # Configure a fresh database before route modules bind their collections.
    from core import database
    name = "samanvaya_cq48_" + uuid.uuid4().hex
    database.settings.DB_NAME = name
    db = database.get_db()
    if name in await db.client.list_database_names():
        raise RuntimeError("Disposable database already exists")
    await db.create_collection("cq48_owner")
    try:
        version = (await db.client.server_info())["version"]
        tiers, over, bound = await measure_tiers(db, seed, repeats, page_size)
        return tiers, over, bound, version
    finally:
        await db.client.drop_database(name)
        await database.close_db()


async def measure_tiers(db, seed, repeats, page_size):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from api.routes import code_quality
    from core import authorization
    from core.dependencies import get_current_user
    from domain.services.quality_run_results import FINDINGS_STORAGE_LIMIT, quality_findings, store_findings
    from intelligence.analyzers.isolated import DockerQualityRunner, snapshot_payload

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
            runs, repeat_checks = [], []
            for _ in range(repeats):
                started = time.perf_counter()
                evidence = await DockerQualityRunner().analyze(list(sources), context)
                runs.append(round((time.perf_counter() - started) * 1000, 1))
                findings = quality_findings(evidence)
                expected_locations = {(path, line + 1) for path, m in manifest.items()
                                      for line in range(len(m["unused_imports"]))}
                observed = [f for f in findings if f.rule_id == "RUFF-F401"]
                repeat_checks.append(
                    evidence.files_analyzed == files and
                    len(observed) == len(expected_locations) and
                    {(f.file_path, f.line_number) for f in observed} == expected_locations and
                    all(f.severity.value == "low" and f.category == "maintainability" for f in observed) and
                    {f.file_path for f in findings if f.rule_id == "BANDIT-B105"} ==
                    {path for path, m in manifest.items() if m["hardcoded_password"]}
                )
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
                "worker_images": evidence.execution_provenance["images"],
                "oracle": {"all_repeat_checks": repeat_checks, "expected_f401": expected_f401, "observed_f401": len(f401),
                           "expected_b105_files": sum(m["hardcoded_password"] for m in manifest.values())},
                "pagination": {
                    "page_size": page_size, "pages": len(page_ms), "total": total,
                    "page_ms_median": round(statistics.median(page_ms), 2), "page_ms_max": round(max(page_ms), 2),
                    "all_ids_unique": len(ids) == len(set(ids)),
                    "retained_highest_priority": ids == oracle_order([f.model_dump(mode="json") for f in findings])[:FINDINGS_STORAGE_LIMIT],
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
        real = findings
        multiplied = [f.model_copy(update={"id": f"{f.id}-{k}"}) for k in range(3) for f in real]
        summary = await store_findings(db.code_quality_findings, "RUN-CQ48-BOUND", "P-CQ48", "ORG-CQ48", multiplied)
        await db.code_quality_runs.insert_one({"run_id": "RUN-CQ48-BOUND", "repository_id": "P-CQ48",
                                               "org_id": "ORG-CQ48", "status": "completed", **summary})
        bound_ids, bound_total, _, bound_last = await page_all(client, "RUN-CQ48-BOUND", {}, page_size)
        severities_stored = await db.code_quality_findings.distinct("severity", {"run_id": "RUN-CQ48-BOUND"})
        storage_bound = {"limit": FINDINGS_STORAGE_LIMIT, "input_findings": len(multiplied), **summary,
                         "retained_highest_priority": bound_ids == oracle_order([f.model_dump(mode="json") for f in multiplied])[:FINDINGS_STORAGE_LIMIT],
                         "paged_total": bound_total, "api_detected_total": bound_last["detected_total"],
                         "api_truncated": bound_last["truncated"], "severities_stored": sorted(severities_stored),
                         "high_or_critical_input": sum(f.severity.value in ("critical", "high") for f in multiplied)}
    return tiers, over, storage_bound


def environment(mongo, images):
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip())
    return {"source_head": sha, "worktree_dirty": dirty, "python": sys.version.split()[0],
            "platform": platform.platform(), "cpus": os.cpu_count(), "worker_images": images, "mongod": mongo,
            "worker_limits": {"memory": "768m", "cpus": 1, "pids": 64, "network": "none", "timeout_s": 120},
            "snapshot_limits": {"files": 100, "file_bytes": 200_000, "total_bytes": 2_000_000,
                                "payload_bytes": 4_000_000}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=4848)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--page-size", type=int, default=50)
    parser.add_argument("--out", required=True)
    from intelligence.analyzers import isolated
    parser.add_argument("--worker-image", default=isolated.IMAGE)
    args = parser.parse_args()
    if args.repeats < 1 or not 1 <= args.page_size <= 100:
        parser.error("Require positive repeats and page size 1 through 100")
    isolated.IMAGE = args.worker_image
    started = time.time()
    tiers, over, bound, mongo = asyncio.run(measure(args.seed, args.repeats, args.page_size))
    passed = all(
        all(t["oracle"]["all_repeat_checks"]) and
        all(t["pagination"][k] for k in ("covers_all_stored", "retained_highest_priority", "all_ids_unique",
                                         "order_matches_oracle", "stable_across_repeat")) and
        t["pagination"]["total"] == min(t["findings_detected"], bound["limit"]) and
        t["pagination"]["detected_total"] == t["findings_detected"] and
        t["pagination"]["truncated_flag"] == (t["findings_detected"] > bound["limit"]) and
        t["folder_filter"]["order_matches_oracle"] and
        t["folder_filter"]["total"] == t["folder_filter"]["expected"] and
        t["worker_images"] == tiers[0]["worker_images"] for t in tiers
    ) and (over["rejected"] and bound["retained_highest_priority"] and
           bound["input_findings"] == bound["api_detected_total"] > bound["limit"] and
           bound["paged_total"] == bound["limit"] and bound["api_truncated"])
    receipt = {"check": "CQ-48", "seed": args.seed, "repeats": args.repeats,
               "environment": environment(mongo, tiers[0]["worker_images"]),
               "classification": "RUNTIME_LIMITS_ENFORCED", "oracles_passed": passed,
               "tiers": tiers, "over_limit": over, "storage_bound": bound,
               "wall_seconds": round(time.time() - started, 1),
               "limitations": ["Worker container memory is bounded at 768m but per-run peak is not sampled",
                               "Timings describe this host; process and container peak memory were not sampled",
                               "Storage-bound tier multiplies real analyzer findings to exceed the bound"]}
    with open(args.out, "w") as handle:
        json.dump(receipt, handle, indent=2, sort_keys=True)
    print(json.dumps({k: receipt[k] for k in ("oracles_passed", "over_limit", "storage_bound", "wall_seconds")}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
