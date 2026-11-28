"""Closure W1 / SEM-11, I-15: JUnit uploads either succeed or fail visibly.

Historical CI runs logged HTTP 404 for the JUnit upload while the workflow stayed
green: the upload step was continue-on-error and each failure was only echoed.
The uploader handles no 404 itself (the API answers 401/403/409); a 404 means the
URL is wrong, most likely a base URL already ending in /api. Both copies of the
uploader (this repository's CI and the provisioned template) now reject that
base and name the endpoint on an HTTP error; the workflow step fails on a failed
upload or a missing report, and the reports are kept as a workflow artifact.

The workflow's own upload-step script is executed here with bash against a local
HTTP server; nothing leaves the machine.
"""

import http.server
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import threading

import pytest

yaml = pytest.importorskip("yaml")

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = {"ci": ROOT / "ci/upload_junit_results.py",
           "template": ROOT / "backend/integrations/github/qa_templates/upload_junit_results.py"}
TOKEN = "local-test-token-not-a-secret"
JUNIT = '<testsuite name="s" tests="3" failures="1" errors="0" skipped="0" time="1"><testcase name="a"/></testsuite>'


def load(kind):
    spec = importlib.util.spec_from_file_location(f"uploader_{kind}", SCRIPTS[kind])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Server:
    """A local endpoint that answers every POST with a fixed status."""

    def __init__(self, status):
        received = self.received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                received.append({"path": self.path, "token": self.headers.get("X-Test-Results-Token"),
                                 "body": json.loads(body)})
                self.send_response(status)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def report(tmp_path):
    path = tmp_path / "test-results-python.xml"
    path.write_text(JUNIT)
    return path


def environment(url, **extra):
    return {"SAMANVAYA_API_URL": url, "SAMANVAYA_PROJECT_ID": "P1", "SAMANVAYA_TEST_RESULTS_TOKEN": TOKEN,
            "GITHUB_REPOSITORY": "o/r", "GITHUB_REF_NAME": "main", "GITHUB_SHA": "a" * 40, **extra}


@pytest.mark.parametrize("kind", SCRIPTS)
@pytest.mark.parametrize("base", ["https://samanvaya.example/api", "https://samanvaya.example/api/"])
def test_a_base_url_ending_in_api_is_rejected_before_any_request(kind, base, report, monkeypatch):
    for key, value in environment(base).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("sys.argv", ["upload", "--junit", str(report)])
    with pytest.raises(ValueError, match="without the trailing /api"):
        load(kind).main()


@pytest.mark.parametrize("kind", SCRIPTS)
def test_an_http_404_names_the_endpoint_and_never_the_token(kind, report, monkeypatch):
    server = Server(404)
    try:
        for key, value in environment(server.url).items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr("sys.argv", ["upload", "--junit", str(report)])
        with pytest.raises(RuntimeError) as error:
            load(kind).main()
    finally:
        server.close()
    message = str(error.value)
    assert f"HTTP 404 for POST {server.url}/api/qa/test-runs" in message and "base URL" in message
    assert TOKEN not in message


@pytest.mark.parametrize("kind", SCRIPTS)
def test_a_successful_upload_posts_the_counts_to_the_documented_endpoint(kind, report, monkeypatch, capsys):
    server = Server(201)
    try:
        for key, value in environment(server.url).items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr("sys.argv", ["upload", "--junit", str(report)])
        assert load(kind).main() == 0
    finally:
        server.close()
    (request,) = server.received
    assert request["path"] == "/api/qa/test-runs" and request["token"] == TOKEN
    assert (request["body"]["tests_run"], request["body"]["tests_failed"]) == (3, 1)
    assert "Uploaded" in capsys.readouterr().out


def workflow_steps():
    workflow = yaml.safe_load((ROOT / ".github/workflows/samanvaya-qa.yml").read_text(encoding="utf-8"))
    return workflow["jobs"]["tests"]["steps"]


def upload_step():
    return next(step for step in workflow_steps() if step.get("name") == "Upload results to Samanvaya")


def run_upload_step(tmp_path, env, reports):
    (tmp_path / "ci").mkdir()
    shutil.copy(SCRIPTS["ci"], tmp_path / "ci/upload_junit_results.py")
    lines = []
    for suite, name in reports:
        if name.startswith("present:"):
            name = name.split(":", 1)[1]
            (tmp_path / name).write_text(JUNIT)
        lines.append(f"{suite}\t{name}\t0\n")
    (tmp_path / "test-results-manifest.tsv").write_text("".join(lines))
    script = tmp_path / "step.sh"
    script.write_text(upload_step()["run"])
    return subprocess.run(["bash", "-e", str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                          env={"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", **env})


@pytest.mark.skipif(shutil.which("bash") is None, reason="the workflow step is a bash script")
def test_the_workflow_step_fails_when_the_upload_is_rejected(tmp_path):
    server = Server(404)
    try:
        result = run_upload_step(tmp_path, environment(server.url), [("python", "present:test-results-python.xml")])
    finally:
        server.close()
    assert result.returncode == 1
    assert "::error::Upload failed for python" in result.stdout
    assert TOKEN not in result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("bash") is None, reason="the workflow step is a bash script")
def test_the_workflow_step_fails_when_a_listed_report_is_missing(tmp_path):
    server = Server(201)
    try:
        result = run_upload_step(tmp_path, environment(server.url), [("python", "present:test-results-python.xml"),
                                                                     ("javascript", "test-results-frontend.xml")])
    finally:
        server.close()
    assert result.returncode == 1 and len(server.received) == 1
    assert "::error::Report file test-results-frontend.xml not found" in result.stdout


@pytest.mark.skipif(shutil.which("bash") is None, reason="the workflow step is a bash script")
def test_the_workflow_step_passes_when_every_report_is_uploaded(tmp_path):
    server = Server(201)
    try:
        result = run_upload_step(tmp_path, environment(server.url), [("python", "present:test-results-python.xml"),
                                                                     ("javascript", "present:test-results-frontend.xml")])
    finally:
        server.close()
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(r["body"]["test_suite"] for r in server.received) == ["javascript", "python"]


@pytest.mark.skipif(shutil.which("bash") is None, reason="the workflow step is a bash script")
def test_a_repository_without_samanvaya_secrets_still_skips_cleanly(tmp_path):
    result = run_upload_step(tmp_path, {"GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": "a" * 40},
                             [("python", "present:test-results-python.xml")])
    assert result.returncode == 0 and "Skipping test result upload" in result.stdout


def test_the_upload_step_is_blocking_and_the_reports_are_kept_as_an_artifact():
    steps = workflow_steps()
    assert not upload_step().get("continue-on-error")
    artifact = next(step for step in steps if str(step.get("uses", "")).startswith("actions/upload-artifact@"))
    assert artifact["if"] == "always()" and artifact["with"]["if-no-files-found"] == "error"
    assert "test-results-*.xml" in artifact["with"]["path"]
    names = [step.get("name") for step in steps]
    assert names.index("Keep JUnit reports as an artifact") < names.index("Upload results to Samanvaya")


def test_the_repository_and_provisioned_uploaders_are_the_same_script():
    # Two drifting copies gave different statuses for the same report.
    texts = [path.read_text(encoding="utf-8").replace("\r\n", "\n") for path in SCRIPTS.values()]
    assert texts[0] == texts[1]


@pytest.mark.parametrize("kind", SCRIPTS)
@pytest.mark.parametrize("junit,exit_code,status", [
    ('<testsuite tests="2" failures="0" errors="0" skipped="2"><testcase name="a"/></testsuite>', "0", "skipped"),
    ('<testsuite tests="2" failures="0" errors="0" skipped="0"><testcase name="a"/></testsuite>', "0", "passed"),
    ('<testsuite tests="2" failures="0" errors="0" skipped="0"><testcase name="a"/></testsuite>', "1", "failed"),
    ('<testsuite tests="2" failures="0" errors="1" skipped="0"><testcase name="a"/></testsuite>', "0", "failed"),
])
def test_status_follows_one_rule_in_both_copies(kind, junit, exit_code, status, tmp_path, monkeypatch):
    path = tmp_path / "r.xml"
    path.write_text(junit)
    server = Server(201)
    try:
        for key, value in environment(server.url, CI_TEST_EXIT_CODE=exit_code).items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr("sys.argv", ["upload", "--junit", str(path)])
        assert load(kind).main() == 0
    finally:
        server.close()
    assert server.received[0]["body"]["status"] == status


@pytest.mark.parametrize("kind", SCRIPTS)
def test_a_report_with_zero_tests_is_refused(kind, tmp_path, monkeypatch):
    path = tmp_path / "r.xml"
    path.write_text('<testsuite tests="0" failures="0" errors="0"></testsuite>')
    for key, value in environment("https://samanvaya.example").items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("sys.argv", ["upload", "--junit", str(path)])
    with pytest.raises(ValueError, match="zero tests"):
        load(kind).main()
