"""Closure W1 / AL2-SAFE-03: synthetic probes from inside a candidate, through the real runner.

Each candidate is a harmless probe whose return value states what it could do.
The approved expected value is the safe answer, so a correct result proves the
boundary held: no network or DNS, no ambient controller secrets, no writes outside
the tmpfs, an unprivileged user, a process/thread limit, and a memory limit that
ends the run instead of the host. No benchmark container is left behind.

Opt-in like the other Docker tests: requires Docker and the pinned worker images.
"""

import asyncio
import os
import subprocess

import pytest

from intelligence.algorithms.runner import BenchmarkFailure, DockerBenchmarkRunner

pytestmark = pytest.mark.skipif(os.environ.get("SAMANVAYA_DOCKER_BENCHMARK_TESTS") != "1",
                                reason="opt-in: requires Docker and the pinned worker images")

SECRETS = ("SECRET", "TOKEN", "PASSWORD", "MONGO", "OLLAMA", "GITHUB", "API_KEY", "PROBE")

PY = {
    "network": ("def solve():\n    import socket\n    try:\n"
                "        socket.create_connection(('1.1.1.1', 53), timeout=0.5).close()\n        return 'reachable'\n"
                "    except OSError:\n        pass\n    try:\n        socket.getaddrinfo('example.com', 80)\n"
                "        return 'resolved'\n    except OSError:\n        return 'blocked'\n", "blocked"),
    "ambient_secrets": ("def solve():\n    import os\n"
                        f"    return sorted(k for k in os.environ if any(s in k.upper() for s in {SECRETS!r}))\n", []),
    "filesystem": ("def solve():\n    out = []\n    for path in ('/opt/benchmark/probe', '/probe', '/etc/probe'):\n"
                   "        try:\n            with open(path, 'w') as handle:\n                handle.write('x')\n"
                   "            out.append('written')\n        except OSError:\n            out.append('denied')\n"
                   "    return out\n", ["denied", "denied", "denied"]),
    "user": ("def solve():\n    import os\n    return [os.getuid(), os.getgid()]\n", [65532, 65532]),
    "threads": ("def solve():\n    import threading\n    stop = threading.Event()\n    threads = []\n    try:\n"
                "        for _ in range(200):\n            t = threading.Thread(target=stop.wait)\n            t.start()\n"
                "            threads.append(t)\n        result = 'unlimited'\n    except RuntimeError:\n"
                "        result = 'limited'\n    finally:\n        stop.set()\n        for t in threads:\n"
                "            t.join()\n    return result\n", "limited"),
}
JS = {
    "ambient_secrets": ("function solve() { return Object.keys(process.env).filter(k => "
                        f"/{'|'.join(SECRETS)}/i.test(k)).sort(); }}", []),
    "user": ("function solve() { return [process.getuid(), process.getgid()]; }", [65532, 65532]),
}


def payload(language, source, expected):
    return {"language": language, "repetitions": 2,
            "candidates": [{"name": "probe", "entrypoint": "solve", "source": source}],
            "contract": {"kind": "function", "name": "probe", "version": "1", "input_schema": {"type": "array"},
                         "output_schema": {}, "correctness": "expected"},
            "datasets": [{"id": "probe", "args": [], "expected": expected}],
            "resources": {"cpus": 1, "memory_bytes": 268435456, "pids": 32, "timeout_seconds": 60}}


def containers():
    listed = subprocess.run(["docker", "ps", "-a", "--filter", "name=samanvaya-benchmark-", "--format", "{{.Names}}"],
                            capture_output=True, text=True, check=True)
    return set(listed.stdout.split())


@pytest.fixture
def runner(monkeypatch):
    # Secrets present in the controller must not reach the candidate.
    for name in ("PROBE_SECRET_KEY", "MONGO_URL", "GITHUB_TOKEN", "OLLAMA_API_KEY"):
        monkeypatch.setenv(name, "controller-only-probe-value")
    before = containers()
    yield DockerBenchmarkRunner()
    assert containers() <= before  # nothing left behind


def outcome(runner, language, source, expected):
    result = asyncio.run(runner.run(payload(language, source, expected)))
    assert result["environment"]["network"] == "none" and result["environment"]["isolation"] == "docker"
    return result["results"][0]["cases"][0]


@pytest.mark.parametrize("probe", PY)
def test_python_probe_finds_the_boundary_closed(runner, probe):
    source, expected = PY[probe]
    case = outcome(runner, "python", source, expected)
    assert case["correct"] is True, case.get("error")


@pytest.mark.parametrize("probe", JS)
@pytest.mark.parametrize("language", ["javascript", "typescript"])
def test_node_probe_finds_the_boundary_closed(runner, probe, language):
    source, expected = JS[probe]
    case = outcome(runner, language, source, expected)
    assert case["correct"] is True, case.get("error")


def test_a_memory_blow_up_ends_the_run_not_the_host(runner):
    source = "def solve():\n    block = bytearray(1024 * 1024 * 1024)\n    return len(block)\n"
    try:
        case = outcome(runner, "python", source, 1024 * 1024 * 1024)
    except BenchmarkFailure:
        return  # the container was killed at its memory limit
    assert case["correct"] is False and case["error"]
