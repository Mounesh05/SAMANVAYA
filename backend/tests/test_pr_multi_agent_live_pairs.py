"""Opt-in paired inference using the frozen v1 corpus and production prompt paths."""

import json
import os
import subprocess
from pathlib import Path
from time import perf_counter
from unittest.mock import AsyncMock

import httpx
import pytest

import test_pr_multi_agent as workflow_tests
from agents import code_agent, llm_provider, pr_multi_agent
from agents.supervisor import ainvoke_agent
from core.config import settings
from core.permissions import Permission
from pr_evaluation import CASES, CORPUS, PROTOCOL, digest, install_source, metrics

setup = workflow_tests.setup
MODEL = os.getenv("SAMANVAYA_PR_PAIRED_MODEL")
pytestmark = [pytest.mark.anyio, pytest.mark.skipif(not MODEL, reason="Opt-in actual paired Ollama inference")]
ACTOR = {"employee_id": "A"}
REQUEST = workflow_tests.ManualPRRequest(project_id="P1", pr_number=7)


class MeasuredOllama:
    def __init__(self, provider, calls):
        self.provider, self.calls = provider, calls

    def record(self, result, prompt, elapsed, options):
        generation = result.generations[0][0]
        info = generation.generation_info or {}
        self.calls.append({"elapsed_ms": elapsed * 1000, "prompt_bytes": len(prompt.encode()),
            "response_bytes": len(generation.text.encode()),
            "options": options,
            **{key: info.get(key) for key in ("prompt_eval_count", "eval_count", "load_duration",
                                               "total_duration", "prompt_eval_duration", "eval_duration")}})
        return generation.text

    def invoke(self, prompt, **kwargs):
        started = perf_counter()
        return self.record(self.provider.generate([prompt], **kwargs), prompt, perf_counter() - started,
                           kwargs.get("options"))

    async def ainvoke(self, prompt, **kwargs):
        started = perf_counter()
        return self.record(await self.provider.agenerate([prompt], **kwargs), prompt, perf_counter() - started,
                           kwargs.get("options"))


async def test_live_paired_graphs(setup, monkeypatch, tmp_path):
    db, api, service, _ = setup
    assert settings.OLLAMA_BASE_URL == "http://localhost:11434"
    repetitions = 1 if os.getenv("SAMANVAYA_PR_PAIRED_SMOKE") == "1" else 10
    output = Path(os.getenv("SAMANVAYA_PR_PAIRED_OUTPUT") or tmp_path / "live-pairs.jsonl")
    monkeypatch.setattr(settings, "OLLAMA_MODEL", MODEL)
    service.model_name = MODEL
    original = llm_provider.get_ollama_llm
    with httpx.Client(base_url=settings.OLLAMA_BASE_URL, timeout=10) as client:
        tags = client.get("/api/tags").raise_for_status().json()["models"]
        model = next(item for item in tags if item["name"] == MODEL)
        version = client.get("/api/version").raise_for_status().json()
    with output.open("x", encoding="utf-8") as receipt, httpx.Client(
        base_url=settings.OLLAMA_BASE_URL, timeout=40
    ) as client:
        def save(row):
            receipt.write(json.dumps(row, sort_keys=True) + "\n")
            receipt.flush()

        save({"run": {"source_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                      "model": MODEL, "model_digest": model["digest"], "ollama": version,
                      "corpus_sha256": digest(CORPUS), "protocol_sha256": digest(PROTOCOL),
                      "repetitions": repetitions, "adjudication": "legacy factual assertions require manual coding"}})
        for index, case in enumerate(CASES):
            if repetitions == 1 and any(prior["language"] == case["language"] for prior in CASES[:index]):
                continue
            install_source(api, case)
            await db.test_runs.delete_many({})  # Test-private in-memory database.
            failed = case["expected"]["ci_reported_failed_tests"]
            await workflow_tests.add_qa(db, tests_failed=failed, tests_passed=10 - failed,
                                        status="failed" if failed else "passed")
            snapshot = await service.resolver.resolve(ACTOR, REQUEST)
            with monkeypatch.context() as frozen:
                frozen.setattr(service.resolver, "resolve", AsyncMock(return_value=snapshot))
                frozen.setattr(service, "code_specialist", pr_multi_agent.code_specialist)
                frozen.setattr(service, "qa_specialist", pr_multi_agent.qa_specialist)
                for repetition in range(repetitions):
                    modes = ("legacy_single", "collaborative")
                    load_class = "cold" if repetition % 2 == 0 else "warm"
                    for mode in modes if (repetition // 2 + index) % 2 == 0 else reversed(modes):
                        if repetitions > 1:
                            client.post("/api/generate", json={
                                "model": MODEL, "keep_alive": 0 if load_class == "cold" else "5m", "stream": False,
                            }).raise_for_status()
                            processes = client.get("/api/ps").raise_for_status().json()["models"]
                            present = any(row["digest"] == model["digest"] for row in processes)
                            assert present == (load_class == "warm")
                        calls = []
                        def factory(**kwargs):
                            return MeasuredOllama(original(**kwargs), calls)
                        with monkeypatch.context() as inference:
                            inference.setattr(code_agent, "get_ollama_llm", factory)
                            inference.setattr(llm_provider, "get_ollama_llm", factory)
                            started = perf_counter()
                            if mode == "legacy_single":
                                await service.authorize_snapshot({"actor_id": "A", "request": REQUEST, "snapshot": snapshot})
                                inference.setattr(settings, "PR_MULTI_AGENT_INTERNAL_ENABLED", False)
                                response = await ainvoke_agent("code_review", {
                                    "evidence": {"evidence_summary": snapshot.model_dump_json()},
                                    "user_context": {"employee_id": "A", "role": "LEAD",
                                                     "permissions": [Permission.VIEW_AI_EVALUATION.value]}, "context": {},
                                })
                                row = {"analysis": response.get("analysis"), "recommendations": response.get("recommendations"),
                                       "errors": response.get("errors")}
                            else:
                                response = await service.run(REQUEST, ACTOR)
                                row = {"status": response.status, "claims": [claim.model_dump(mode="json") for claim in response.claims],
                                       "raw": metrics(case, [claim.draft for claim in response.claims]),
                                       "supported": metrics(case, [claim.draft for claim in response.claims
                                                                   if claim.assertion_status == "SUPPORTED"])}
                            save({**row, "case": case["id"], "language": case["language"], "mode": mode,
                                  "repetition": repetition, "snapshot_id": snapshot.snapshot_id, "expected": case["expected"],
                                  "elapsed_ms": (perf_counter() - started) * 1000, "calls": calls,
                                  "load_class": load_class if repetitions > 1 else "uncontrolled_smoke"})
