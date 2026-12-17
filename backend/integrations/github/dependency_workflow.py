"""Render the owner-reviewed workflow with a self-contained audit runner."""

import json
import re
from pathlib import Path
from textwrap import indent

from integrations.github.dependency_audit_runner import NPM_VERSION, PIP_AUDIT_VERSION

BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,119}")
SCHEMA = "samanvaya-dependency-evidence-v1"
MAX_WORKFLOW_BYTES = 64_000


def workflow_settings(branches, schedule, retention):
    if (not 1 <= len(branches) <= 10 or len(set(branches)) != len(branches)
            or any(not BRANCH.fullmatch(branch) or any(
                part in {"", ".", ".."} or part.startswith(".") or part.endswith((".", ".lock"))
                for part in branch.split("/")) or ".." in branch for branch in branches)):
        raise ValueError("Select one to ten distinct literal GitHub branches")
    if schedule:
        parts = schedule.split()
        if len(parts) != 5 or any(
            item != "*" and (not re.fullmatch(r"[0-9]{1,2}", item) or not lo <= int(item) <= hi)
            for item, (lo, hi) in zip(parts, ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6)))
        ) or parts[0] == "*":
            raise ValueError("Use five cron fields with a fixed minute and literal values or asterisks")
        schedule = " ".join(parts)
    if type(retention) is not int or not 1 <= retention <= 90:
        raise ValueError("Artifact retention must be between 1 and 90 days")
    return {"branches": sorted(branches), "schedule": schedule or "", "retention": retention}


def generate_workflow(components, settings):
    if not components:
        raise ValueError("No supported dependency input is available")
    source_dir = Path(__file__).parent
    manifest = (source_dir / "dependency_manifest.py").read_text(encoding="utf-8")
    runner = (source_dir / "dependency_audit_runner.py").read_text(encoding="utf-8")
    bridge = """from os import environ
from pathlib import Path
from runpy import run_path
validators = run_path(str(Path(environ["RUNNER_TEMP"]) / "dependency-manifest.py"))
MAX_TOTAL_BYTES = validators["MAX_TOTAL_BYTES"]
dependency_format = validators["dependency_format"]
discover_components = validators["discover_components"]
locked_python_pins = validators["locked_python_pins"]
safe_path = validators["safe_path"]
validate_npm = validators["validate_npm"]
"""
    runner_step = f"""        run: |
          python -I - <<'SAMANVAYA_AUDIT'
{indent(bridge + runner, '          ')}
          SAMANVAYA_AUDIT"""
    shared_steps = f"""      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683
        with:
          persist-credentials: false
          submodules: false
          lfs: false
      - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065
        with:
          python-version: "3.12.10"
      - name: Load reviewed dependency validation
        working-directory: ${{{{ runner.temp }}}}
        run: |
          cat > dependency-manifest.py <<'SAMANVAYA_MANIFEST'
{indent(manifest, '          ')}
          SAMANVAYA_MANIFEST"""
    branches = json.dumps(settings["branches"])
    schedule = f"\n  schedule:\n    - cron: {json.dumps(settings['schedule'])}" if settings["schedule"] else ""
    workflow = f"""# Evidence contract: {SCHEMA}
name: Samanvaya Dependency Evidence
on:
  push:
    branches: {branches}
  pull_request:
    branches: {branches}
  workflow_dispatch:{schedule}
permissions:
  contents: read
jobs:
  discover:
    runs-on: ubuntu-24.04
    timeout-minutes: 8
    outputs:
      components: ${{{{ steps.inventory.outputs.components }}}}
    steps:
{shared_steps}
      - name: Install input validator
        working-directory: ${{{{ runner.temp }}}}
        run: |
          python -I -m pip --isolated install --disable-pip-version-check --only-binary=:all: --index-url https://pypi.org/simple packaging==25.0
      - name: Discover dependency components at the exact Git revision
        id: inventory
        working-directory: ${{{{ runner.temp }}}}
        env:
          EVIDENCE_DISCOVERY: "1"
{runner_step}
  dependency-audit:
    needs: discover
    if: needs.discover.outputs.components != '[]'
    runs-on: ubuntu-24.04
    timeout-minutes: 12
    strategy:
      fail-fast: false
      max-parallel: 4
      matrix:
        include: ${{{{ fromJSON(needs.discover.outputs.components) }}}}
    steps:
{shared_steps}
      - if: matrix.tool == 'npm-audit'
        uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020
        with:
          node-version: "24.19.0"
      - if: matrix.tool == 'npm-audit'
        working-directory: ${{{{ runner.temp }}}}
        run: test "$(npm --version)" = {NPM_VERSION}
      - if: matrix.tool == 'pip-audit'
        working-directory: ${{{{ runner.temp }}}}
        run: |
          python -I -m pip --isolated install --disable-pip-version-check --only-binary=:all: --index-url https://pypi.org/simple pip-audit=={PIP_AUDIT_VERSION}
      - name: Audit repository dependency inputs
        id: audit
        working-directory: ${{{{ runner.temp }}}}
        env:
          EVIDENCE_COMPONENT: ${{{{ toJSON(matrix) }}}}
{runner_step}
      - uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02
        with:
          name: dependency-advisories-${{{{ matrix.id }}}}-${{{{ github.run_id }}}}-${{{{ github.run_attempt }}}}
          path: ${{{{ runner.temp }}}}/dependency-evidence/*.json
          retention-days: {settings["retention"]}
          if-no-files-found: error
      - name: Report auditor failure
        if: steps.audit.outputs.audit_status == 'failed'
        run: exit 1
"""
    if len(workflow.encode()) > MAX_WORKFLOW_BYTES:
        raise ValueError("Generated workflow exceeds the evidence verification limit")
    return workflow
