"""Closure W1 evidence: run the frontend gates and map tests to AL2-UI rows and AL2-REG-01.

Usage: python run_ui_rows.py <frontend_dir> <out_json>

Runs the whole vitest suite once with the JSON reporter, then oxlint and the
production build. Each row lists (file, exact test title) pairs: every pair must
resolve to exactly one test, and every test must have run and passed. A skipped,
todo, failed or missing test fails its row. The suite as a whole must have no
failures and no skips. AL2-UI-14 is a browser row (browser_observations.json) and
is not mapped here.
"""

import json
import re
import pathlib
import subprocess
import sys
import tempfile

T = "src/tests/"
NEW = T + "w1AlgorithmUiRows.test.jsx"
PR = T + "prAlgorithmIntelligence.test.jsx"
WS = T + "algorithmWorkspace.test.jsx"
CQ = T + "codeQualityScope.test.jsx"
ACC = T + "algorithmIntelligenceAccess.test.js"


def new(*titles):
    return [(NEW, t) for t in titles]


ROWS = {
    "AL2-UI-01": new("UI-01 a single new function shows one standalone card with no comparison vocabulary") + [
        (PR, "does not render an artificial comparison table for a standalone algorithm"),
        (PR, "does not show measured comparison for a standalone candidate")],
    "AL2-UI-02": new("UI-02 a genuine base/head replacement names both revisions and keeps the validated comparison in scope") + [
        (PR, "shows previous and current findings side by side when a predecessor exists"),
        (PR, "shows measured deltas only with eligible comparable metrics")],
    "AL2-UI-03": new("UI-03 same-revision alternatives use their real names and declare no winner before eligibility"),
    "AL2-UI-04": new("UI-04 two unrelated algorithms are independent cards without a competitor table"),
    "AL2-UI-05": new("UI-05 no recognised pattern and unresolved costs are stated as unknown, with no invented metric") + [
        (PR, "states plainly when no bound could be established instead of showing an empty value")],
    "AL2-UI-06": new("UI-06 a missing approved contract keeps static and AI findings and blocks the benchmark with a review action") + [
        (PR, "marks superseded revisions as historical and retains missing-contract evidence")],
    "AL2-UI-07": new("UI-07 an unavailable model leaves static results intact, marks the report incomplete and offers an AI-only retry",
                     "UI-07 the retry is withheld after three attempts and for historical reports"),
    "AL2-UI-08": new("UI-08 a fast candidate with wrong output is ineligible and is never the speed winner"),
    "AL2-UI-09": new("UI-09 truncated source retrieval carries a coverage warning and no full-coverage claim",
                     "UI-09 the PR list states partial coverage for the same run"),
    "AL2-UI-10": new("UI-10 a Code Quality discovery links to its authorised Algorithm Intelligence report with only the recorded data",
                     "UI-10 the same deep link sends a role without engineering access to its own dashboard"),
    "AL2-UI-11": new("UI-11 no supported source gives an empty reason and no invented function"),
    "AL2-UI-12": new("UI-12 missing or incompatible measurements give a neutral verdict and no comparison delta") + [
        (PR, "does not compute deltas when the decision reports incomparable methodologies"),
        (PR, "does not compare tradeoff-only measurements from different runtimes")],
    "AL2-UI-13": new("UI-13 a foreign or missing run shows the same refusal and nothing about the run",
                     "UI-13 a refused benchmark request shows no cached measurement") + [
        (PR, "does not display cached successful findings after project access is refused"),
        (PR, "does not show a cached comparison after its evidence request is refused"),
        (WS, "never offers self-approval and never displays another project record")],
    "AL2-UI-15": new("UI-15 the Code Quality page keeps its findings and offers Algorithm Intelligence as a link only",
                     "UI-15 Code Quality function discovery has no nested algorithm panel or algorithm request",
                     "UI-15 behavioural validation history moved to the report, loads on request and stays project scoped") + [
        (CQ, "shows partial tools and unavailable coverage with recorded findings"),
        (CQ, "does not replace retrieval failures with zero findings")],
    "AL2-UI-16": new("UI-16 Algorithm Intelligence is its own navigation item and route, separate from Code Quality",
                     "UI-16 a refreshed workspace URL restores the section and project, and history is scoped to it",
                     "UI-16 choosing a section and project is recorded in the URL and Back returns to the previous view",
                     "UI-16 a section and a project chosen in quick succession are both kept",
                     "UI-16 the analyses view for one project renders its source and PR panels without a key collision") + [
        (ACC, "does not depend on the Code Quality permission")],
    "AL2-UI-17": new("UI-17 a fully populated report is a concise overview with expandable evidence and no raw JSON",
                     "UI-17 separators render as middle dots, not question marks"),
}


def run(cmd, cwd):
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout + proc.stderr)


def main(frontend, out):
    root = pathlib.Path(frontend).resolve()
    npx = "npx.cmd" if sys.platform == "win32" else "npx"
    with tempfile.TemporaryDirectory() as tmp:
        report_path = pathlib.Path(tmp) / "vitest.json"
        code, _ = run([npx, "vitest", "run", "--reporter=json", "--outputFile=" + str(report_path)], root)
        report = json.loads(report_path.read_text(encoding="utf-8"))
    tests = {}
    for suite in report["testResults"]:
        rel = pathlib.Path(suite["name"]).resolve().relative_to(root).as_posix()
        for case in suite["assertionResults"]:
            tests.setdefault((rel, case["title"]), []).append(case["status"])
    rows = {}
    for row, pairs in ROWS.items():
        found, problems = [], []
        for pair in pairs:
            statuses = tests.get(pair, [])
            if len(statuses) != 1:
                problems.append(f"{pair[0]} :: {pair[1]} resolved {len(statuses)} times")
            elif statuses[0] != "passed":
                problems.append(f"{pair[0]} :: {pair[1]} {statuses[0]}")
            else:
                found.append(f"{pair[0]} :: {pair[1]}")
        rows[row] = {"status": "FAIL" if problems else "PASS", "passed": len(found), "tests": found, "problems": problems}
    lint_code, lint_out = run([npx, "oxlint"], root)
    build_code, build_out = run([npx, "vite", "build"], root)
    totals = {k: report[k] for k in ("numTotalTests", "numPassedTests", "numFailedTests", "numPendingTests", "numTodoTests",
                                     "numTotalTestSuites", "numFailedTestSuites")}
    ansi = re.compile(r"\x1b\[[0-9;]*m")
    lint_warnings = sorted(ansi.sub("", line).split(" warning ")[0] + " " + line.split(" warning ")[1].split(":")[0]
                           for line in lint_out.splitlines() if ": warning " in line)
    lint_errors = [line for line in lint_out.splitlines() if ": error " in line]
    suite_ok = code == 0 and totals["numFailedTests"] == 0 and totals["numPendingTests"] == 0 and totals["numTodoTests"] == 0
    rows["AL2-REG-01 (frontend part)"] = {
        "status": "PASS" if suite_ok and lint_code == 0 and not lint_errors and build_code == 0 else "FAIL",
        "vitest_exit": code, "vitest": totals, "oxlint_exit": lint_code, "oxlint_errors": len(lint_errors), "oxlint_warnings": lint_warnings,
        "build_exit": build_code, "build_lines": [ansi.sub("", line).strip() for line in build_out.splitlines()
                                                   if "built in" in line or "error" in line.lower()]}
    result = {"method": "w1-ui-row-runner-v1", "rows": rows}
    pathlib.Path(out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for name, value in rows.items():
        print(name, value["status"], value.get("passed", ""), "; ".join(value.get("problems", [])))
    return 0 if all(v["status"] == "PASS" for v in rows.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
