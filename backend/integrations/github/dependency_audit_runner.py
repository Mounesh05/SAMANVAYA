"""Run audited Git blobs in an isolated Actions job. Embedded in the generated workflow."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from integrations.github.dependency_manifest import (
        MAX_TOTAL_BYTES, dependency_format, discover_components, locked_python_pins, safe_path, validate_npm,
    )

PIP_AUDIT_VERSION = "2.10.1"
NPM_VERSION = "11.17.0"
INPUT_LIMIT = 4_000_000


def plain_env(home):
    return {"PATH": os.environ["PATH"], "HOME": str(home), "LANG": "C.UTF-8",
            "PIP_CONFIG_FILE": os.devnull, "NPM_CONFIG_USERCONFIG": str(Path(home) / "empty-user-config"),
            "NPM_CONFIG_GLOBALCONFIG": str(Path(home) / "empty-global-config"), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "CI": "true"}


def source_blob(path, revision, workspace, env):
    if not all(re.fullmatch(r"[A-Za-z0-9_@.-]{1,120}", part) and part not in {".", ".."}
               for part in path.split("/")) or not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Invalid audit source path")
    args = {"cwd": workspace, "env": env, "timeout": 10, "check": True, "capture_output": True}
    tree = subprocess.run(["git", "--literal-pathspecs", "ls-tree", "-z", revision, "--", path], **args).stdout
    match = re.fullmatch(rb"100(?:644|755) blob ([a-f0-9]{40})\t" + re.escape(path.encode()) + rb"\0", tree)
    if not match:
        raise ValueError("Audit input is missing or is not a regular Git blob")
    oid = match[1].decode()
    size = int(subprocess.run(["git", "cat-file", "-s", oid], **args).stdout)
    if not 0 <= size <= INPUT_LIMIT:
        raise ValueError("Audit input exceeds bounds")
    return subprocess.run(["git", "cat-file", "blob", oid], **args).stdout


def inventory_job():
    workspace = Path(os.environ["GITHUB_WORKSPACE"])
    revision = os.environ["GITHUB_SHA"]
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Expected an exact Git revision")
    with tempfile.TemporaryDirectory() as directory:
        env = plain_env(directory)
        output = subprocess.run(["git", "ls-tree", "-r", "-z", revision],
                                cwd=workspace, env=env, check=True, timeout=30, capture_output=True).stdout
        if output.count(b"\0") > 30_000 or len(output) > 12_000_000:
            raise ValueError("Git tree exceeds workflow inventory bounds")
        blobs, unsupported, matched, total = {}, [], set(), 0
        for row in output.split(b"\0"):
            if not row:
                continue
            entry, separator, raw_path = row.partition(b"\t")
            path = os.fsdecode(raw_path)
            if entry.startswith(b"160000 commit "):
                if not separator or not safe_path(path) or len(unsupported) >= 100:
                    raise ValueError("Unsafe Git submodule inventory")
                unsupported.append({"path": path, "reason": "Git submodule dependency inputs are not inventoried"})
                continue
            kind = dependency_format(path)
            if not kind:
                continue
            if (not separator or not safe_path(path) or not entry.startswith((b"100644 blob ", b"100755 blob "))
                    or path in matched or len(matched) >= 200):
                raise ValueError("Unsafe or incomplete dependency inventory")
            matched.add(path)
            if kind == "supported":
                raw = source_blob(path, revision, workspace, env)
                total += len(raw)
                if total > MAX_TOTAL_BYTES or len(blobs) >= 100:
                    raise ValueError("Git blobs exceed workflow inventory bounds")
                blobs[path] = raw
            else:
                unsupported.append({"path": path, "reason": kind})
    components, _ = discover_components(dict(sorted(blobs.items())), unsupported)
    matrix = [{"id": item["id"], "tool": item["tool"], "scope": item["scope"],
               "paths": sorted(item["inputs"])} for item in components]
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as result:
        result.write("components=" + json.dumps(matrix, separators=(",", ":")) + "\n")


def python_pins(raw):
    from packaging.requirements import InvalidRequirement, Requirement
    from packaging.utils import canonicalize_name
    from packaging.version import InvalidVersion, Version

    data, skipped, seen = [], [], {}
    for index, raw_line in enumerate(raw.decode("utf-8").splitlines(), 1):
        text = re.split(r"\s+#", raw_line.strip(), maxsplit=1)[0]
        if not text or text.startswith("#"):
            continue
        try:
            parsed = Requirement(text)
            pins = list(parsed.specifier)
            if parsed.marker or parsed.url or len(pins) != 1 or pins[0].operator != "==" or "*" in pins[0].version:
                raise ValueError
            key, version = canonicalize_name(parsed.name), str(Version(pins[0].version))
        except (InvalidRequirement, InvalidVersion, ValueError):
            skipped.append(index)
            continue
        if key in seen and seen[key] != version:
            raise ValueError("Conflicting Python pins")
        if key not in seen:
            data.append(f"{key}=={version}")
            seen[key] = version
    return data, skipped


def audit(component, workspace, output, meta):
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        env = plain_env(home)
        inputs = {path: source_blob(path, meta["revision"], workspace, env) for path in component["paths"]}
        meta["audit"]["inputs"] = {path: hashlib.sha256(raw).hexdigest() for path, raw in inputs.items()}
        tool = component["tool"]
        if tool == "pip-audit":
            raw = next(iter(inputs.values()))
            resolved = component["scope"] == "resolved_python_lock"
            pins, skipped = (locked_python_pins(raw), []) if resolved else python_pins(raw)
            meta["audit"]["skipped_lines"] = skipped[:100]
            meta["audit"]["skipped_count"] = len(skipped)
            if not pins and not resolved:
                meta["audit"].update(status="skipped", reason="no_exact_python_pins")
                return
            # Includes, markers, private indexes and local sources never reach the auditor.
            if not resolved and any(line.lstrip().startswith(b"-") for line in raw.splitlines()):
                meta["audit"].update(status="skipped", reason="unsupported_python_options")
                return
            (home / "pins.txt").write_text("\n".join(pins) + "\n", encoding="ascii")
            command = ["pip-audit", "--disable-pip", "--no-deps", "-r", "pins.txt",
                       "--format", "json", "--progress-spinner", "off", "--timeout", "10"]
            status = "complete" if resolved else "partial"
            workdir = home
        else:
            # Revalidate changed inputs before npm sees them or sends dependency names to the registry.
            outer = next(path for path in inputs if path.rsplit("/", 1)[-1] == "package-lock.json").removesuffix("package-lock.json")
            expected = sorted(set(inputs) - {outer + "package.json", outer + "package-lock.json"})
            if validate_npm(outer, inputs, set(inputs) - {outer + "package-lock.json"}) != expected:
                meta["audit"].update(status="skipped", reason="unsupported_npm_inputs")
                return
            for path, raw in inputs.items():
                target = home / path[len(outer):]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
            command = ["npm", "audit", "--json", "--package-lock-only", "--ignore-scripts", "--audit-level=info",
                       "--registry=https://registry.npmjs.org", "--fetch-retries=1",
                       "--fetch-timeout=15000", "--include=dev", "--include=optional", "--include=peer"]
            if expected:
                command.extend(["--workspaces", "--include-workspace-root"])
            status = "complete"
            workdir = home
        meta["audit"].update(status="failed", reason="auditor_failed")
        result = subprocess.run(command, env=env, cwd=workdir, capture_output=True, timeout=300, check=False)
        if len(result.stdout) > INPUT_LIMIT:
            return
        report = json.loads(result.stdout)
        if tool == "pip-audit":
            records = report.get("dependencies")
            if not isinstance(records, list) or any(not isinstance(item.get("vulns"), list) or item.get("skip_reason") for item in records):
                return
            findings = sum(len(item["vulns"]) for item in records)
        else:
            findings = report.get("metadata", {}).get("vulnerabilities", {}).get("total")
            if report.get("auditReportVersion") != 2 or type(findings) is not int or findings < 0:
                return
        if report.get("error") or result.returncode != int(findings > 0):
            return
        (output / f"{tool}.json").write_bytes(result.stdout)
        meta["audit"]["status"] = status
        meta["audit"].pop("reason")


def run():
    component = json.loads(os.environ["EVIDENCE_COMPONENT"])
    audit_tool = component["tool"]
    output = Path(os.environ["RUNNER_TEMP"]) / "dependency-evidence"
    output.mkdir()
    metadata = {
        "schema": "samanvaya-dependency-evidence-v1",
        "repository": os.environ["GITHUB_REPOSITORY"],
        "repository_id": int(os.environ["GITHUB_REPOSITORY_ID"]),
        "revision": os.environ["GITHUB_SHA"],
        "workflow_ref": os.environ["GITHUB_WORKFLOW_REF"],
        "event": os.environ["GITHUB_EVENT_NAME"],
        "run_id": int(os.environ["GITHUB_RUN_ID"]),
        "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        "component": component["id"],
        "artifact_name": f"dependency-advisories-{component['id']}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
        "audit": {"tool": audit_tool, "version": PIP_AUDIT_VERSION if audit_tool == "pip-audit" else NPM_VERSION,
                  "scope": component["scope"], "status": "unavailable", "inputs": {}},
    }
    try:
        audit(component, Path(os.environ["GITHUB_WORKSPACE"]), output, metadata)
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError, AttributeError):
        print("Dependency audit could not complete safely")
    metadata["timestamp"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (output / "quality-evidence.json").write_text(json.dumps(metadata, sort_keys=True), encoding="utf-8")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as result:
        result.write(f"audit_status={metadata['audit']['status']}\n")


if __name__ == "__main__":
    if os.environ.get("EVIDENCE_DISCOVERY") == "1":
        inventory_job()
    else:
        run()
