"""Closure W1 evidence: mutation controls for the AL2-UI row tests.

Usage: python run_ui_controls.py <frontend_dir> <out_json>

Each control breaks one guarded behaviour in the shipped UI source (an exact,
single-occurrence replacement), runs only the row tests that should catch it, and
restores the file whatever happens. A control passes only when the tests of every
row it names FAIL (each row is run on its own).
The working tree is checked to be unchanged afterwards.
"""

import hashlib
import io
import json
import pathlib
import subprocess
import sys

TEST = "src/tests/w1AlgorithmUiRows.test.jsx"
AR = "src/pages/algorithm-intelligence/AnalysisReport.jsx"
RS = "src/pages/algorithm-intelligence/ReportSections.jsx"
RA = "src/pages/algorithm-intelligence/RepositoryAnalysis.jsx"
ADV = "src/pages/algorithm-intelligence/AlgorithmAdvisory.jsx"
PAGE = "src/pages/algorithm-intelligence/AlgorithmIntelligencePage.jsx"
DR = "src/pages/code-quality/DecisionResults.jsx"
GUARD = "src/auth/RoleGuard.jsx"
SIDE = "src/components/layout/Sidebar.jsx"
CQ = "src/pages/code-quality/CodeQualityPage.jsx"

CONTROLS = [
    ("standalone gets a comparison table", AR,
     "{row.previous && <div className=\"ai-table-wrap\"><StaticComparison row={row} labels={revisions} /></div>}",
     "<div className=\"ai-table-wrap\"><StaticComparison row={{ ...row, previous: row.previous || {} }} labels={revisions} /></div>",
     "UI-01|UI-04"),
    ("alternatives shown with previous/current labels", RS,
     "<th>{row.mode === 'C' ? row.previous.qualified_name : labels?.[0] || 'Previous'}</th>",
     "<th>{labels?.[0] || 'Previous'}</th>", "UI-03"),
    ("unknown bound shown as a fake value", AR, "{row.complexity?.time_complexity || 'Unknown'}", "{row.complexity?.time_complexity || 'O(1)'}", "UI-05"),
    ("blocked benchmark hides the review action", AR, "{blocked && onReview && <Button", "{false && onReview && <Button", "UI-06"),
    ("retry offered without the attempt limit", ADV, "(report?.attempt || 0) < 3 &&", "", "UI-07"),
    ("first measured candidate declared the winner", DR, "Dataset winner: {comparison.winner || 'Not established'}",
     "Dataset winner: {comparison.winner || decision.candidates[0]?.candidate}", "UI-03|UI-08|UI-12"),
    ("truncation warning removed", AR, "{(run.analysis_truncated || run.input_truncated) && <p role=\"status\">", "{false && <p role=\"status\">", "UI-09"),
    ("role guard bypassed", GUARD, "if (!page || canOpenPage(user, page)) {", "if (true) {", "UI-10"),
    ("empty run invents a reason-free placeholder function", AR, "'No supported function evidence was recorded.'", "'Function: main'", "UI-11"),
    ("foreign project report accepted", RA, ".find(r=>r.run_id===runId && r.project_id===projectId)", ".find(r=>r.run_id===runId)", "UI-13"),
    ("failed benchmark request falls back to cache", AR, "const measured = !child.isError && child.data", "const measured = child.data", "UI-13"),
    ("algorithm panel nested back into Code Quality", CQ, "<Card title=\"Algorithm Intelligence\">",
     "<Card title=\"Algorithm Intelligence\"><p>Benchmark history</p>", "UI-15"),
    ("navigation item removed", SIDE, "{ page: 'algorithmIntelligence', to: '/algorithm-intelligence', icon: <Cpu size={18} />, label: 'Algorithm Intelligence' },", "", "UI-16"),
    ("refresh loses the section", PAGE, "const section = sections.find(s => s === params.get('section')) || 'Analyses';",
     "const section = 'Analyses';", "UI-16"),
    ("section and project read from the last render", PAGE, "const merged = { section: latest.current.get('section') || '', project: latest.current.get('project') || '', ...change };",
     "const merged = { section: params.get('section') || '', project: params.get('project') || '', ...change };", "UI-16"),
    ("sibling panels share a key", PAGE, "<RepositoryAnalysis key={'source:' + projectId}", "<RepositoryAnalysis key={'pr:' + projectId}", "UI-16"),
    ("raw JSON evidence restored", DR, "<EvidenceFields value={check} />", "<pre>{JSON.stringify(check, null, 2)}</pre>", "UI-17"),
]


def digest(root):
    out = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, check=True).stdout
    diff = subprocess.run(["git", "diff"], cwd=root, capture_output=True, text=True, check=True).stdout
    return hashlib.sha256((out + diff).encode()).hexdigest()


def main(frontend, out):
    root = pathlib.Path(frontend).resolve()
    before = digest(root)
    npx = "npx.cmd" if sys.platform == "win32" else "npx"
    results = []
    for name, rel, old, new, rows in CONTROLS:
        path = root / rel
        original = io.open(path, encoding="utf-8", newline="").read()
        variants = [old, old.replace("\n", "\r\n")]
        match = [v for v in variants if original.count(v) == 1]
        if not match:
            results.append({"control": name, "file": rel, "status": "ERROR", "detail": "mutation anchor not found exactly once"})
            continue
        try:
            io.open(path, "w", encoding="utf-8", newline="").write(original.replace(match[0], new.replace("\n", "\r\n") if match[0] != old else new))
            per_row = {}
            for row in rows.split("|"):  # one run per row: no shell metacharacters in the filter
                proc = subprocess.run([npx, "vitest", "run", TEST, "-t", row + " "], cwd=root, capture_output=True,
                                      text=True, encoding="utf-8", errors="replace")
                failed = [line.strip() for line in proc.stdout.splitlines() if line.strip().startswith("×")]
                per_row[row] = {"exit_code": proc.returncode, "failed_tests": failed}
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)
        caught = all(r["exit_code"] != 0 and r["failed_tests"] for r in per_row.values())
        results.append({"control": name, "file": rel, "rows": per_row, "status": "CAUGHT" if caught else "MISSED"})
    after = digest(root)
    report = {"method": "w1-ui-mutation-controls-v1", "tree_unchanged": before == after, "controls": results,
              "caught": sum(r["status"] == "CAUGHT" for r in results), "total": len(results)}
    pathlib.Path(out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    ok = report["tree_unchanged"] and report["caught"] == report["total"]
    print(f"controls caught {report['caught']}/{report['total']}; tree unchanged: {report['tree_unchanged']}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
