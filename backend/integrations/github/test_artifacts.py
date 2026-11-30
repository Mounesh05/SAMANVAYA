"""Parse bounded published reports as data; never extract or execute artifacts."""
import hashlib
import io
import json
import re
import stat
from pathlib import PurePosixPath
import xml.etree.ElementTree as ET
import zipfile

MAX_ARCHIVE_BYTES = 2_000_000
MAX_REPORT_BYTES = 1_000_000


def _unique_object(items):
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("Duplicate JSON field")
    return value


def _relative_path(path):
    return (isinstance(path, str) and 0 < len(path) <= 500
            and not re.search(r"[\\:\x00-\x1f\x7f]", path)
            and all(part not in {"", ".", "..", ".git"} for part in path.split("/")))


def _coverage(data, *, istanbul=False):
    value = json.loads(data, object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError('Coverage requires an object')
    if istanbul:
        totals = value.pop('total', None)
        files = value
        field, covered_key, total_key = 'lines', 'covered', 'total'
    else:
        totals, files = value.get('totals'), value.get('files')
        field, covered_key, total_key = 'summary', 'covered_lines', 'num_statements'
    if not isinstance(totals, dict) or not isinstance(files, dict) or not 1 <= len(files) <= 10000:
        raise ValueError('Coverage requires measured file summaries')
    canonical = {path.replace('\\', '/'): file for path, file in files.items()}
    if len(canonical) != len(files) or any(not _relative_path(path) or not isinstance(file, dict)
                                          for path, file in canonical.items()):
        raise ValueError('Coverage requires canonical repository-relative file paths')
    files = canonical
    pairs = []
    for summary in [totals.get(field) if istanbul else totals, *(file.get(field) for file in files.values())]:
        if not isinstance(summary, dict):
            raise ValueError('Invalid coverage summary')
        covered, statements = summary.get(covered_key), summary.get(total_key)
        if type(covered) is not int or type(statements) is not int or not 0 <= covered <= statements <= 100000000:
            raise ValueError('Invalid coverage line counts')
        pairs.append((covered, statements))
    if len(pairs) != len(files) + 1 or pairs[0][1] == 0 or tuple(map(sum, zip(*pairs[1:]))) != pairs[0]:
        raise ValueError('Coverage totals conflict with files')
    return {'coverage_status': 'reported', 'coverage_percentage': 100 * pairs[0][0] / pairs[0][1],
            'measurement_unit': 'executable_lines' if istanbul else 'executable_statements',
            'covered_count': pairs[0][0], 'measured_count': pairs[0][1],
            'covered_lines': pairs[0][0], 'statement_lines': pairs[0][1], '_paths': frozenset(files),
            '_file_counts': [{'path': path, 'covered': covered, 'statements': statements}
                             for path, (covered, statements) in zip(files, pairs[1:])]}


def _junit(data):
    if b'\x00' in data or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('XML declarations/entities are unsupported')
    # Bandit B314: DOCTYPE/ENTITY declarations rejected above.
    root = ET.fromstring(data)  # nosec B314
    if root.tag not in {'testsuite', 'testsuites'}:
        raise ValueError('Expected JUnit root')
    suites = list(root.iter('testsuite'))
    cases = list(root.iter('testcase'))
    if not suites or not 1 <= len(cases) <= 100000:
        raise ValueError('Actual test cases are required')
    failed = skipped = 0
    for case in cases:
        bad = case.find('failure') is not None or case.find('error') is not None
        skip = case.find('skipped') is not None
        if bad and skip or case.find('failure') is not None and case.find('error') is not None:
            raise ValueError('Contradictory test outcome')
        failed += bad
        skipped += skip
    # Validate leaf suite declarations without double-counting nested totals.
    leaves = [s for s in suites if s.find('testsuite') is None]
    for suite in leaves:
        actual = list(suite.iter('testcase'))
        counts = {'tests': len(actual), 'failures': sum(c.find('failure') is not None for c in actual),
                  'errors': sum(c.find('error') is not None for c in actual),
                  'skipped': sum(c.find('skipped') is not None for c in actual)}
        if any(key in suite.attrib and (not suite.attrib[key].isdigit() or int(suite.attrib[key]) != value)
               for key, value in counts.items()):
            raise ValueError('JUnit summary conflicts with actual cases')
    return {'tests_run': len(cases), 'tests_passed': len(cases) - failed - skipped,
            'tests_failed': failed, 'tests_skipped': skipped, 'status': 'failed' if failed else ('passed' if len(cases) - skipped else 'skipped')}  # v4 CI-09


def _dependency_advisories(data):
    report = json.loads(data, object_pairs_hook=_unique_object)
    if not isinstance(report, dict) or report.get("schema") != "samanvaya-dependency-advisories-v1":
        raise ValueError("Unsupported dependency advisory report")
    manifests, findings = report.get("manifests"), report.get("findings")
    if (report.get("complete") is not True or not isinstance(manifests, dict) or not 1 <= len(manifests) <= 30
            or not isinstance(findings, list) or len(findings) > 500):
        raise ValueError("Dependency advisory report must be complete and bounded")
    for path, digest in manifests.items():
        if (not _relative_path(path)
                or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise ValueError("Invalid dependency manifest provenance")
    normalized = []
    observed = set()
    for finding in findings:
        if not isinstance(finding, dict):
            raise ValueError("Invalid dependency finding")
        identifier, package, version, manifest = (finding.get(key) for key in ("id", "package", "version", "manifest"))
        if (not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_@./+:-]{1,180}", value)
                    for value in (identifier, package, version, manifest)) or manifest not in manifests):
            raise ValueError("Invalid dependency finding identity")
        key = (identifier, package, version, manifest)
        if key in observed:
            raise ValueError("Duplicate dependency advisory")
        observed.add(key)
        item = dict(zip(("id", "package", "version", "manifest"), key))
        if "severity" in finding:
            severity = finding["severity"]
            if not isinstance(severity, str):
                raise ValueError("Invalid dependency finding severity")
            severity = {"moderate": "medium", "informational": "info"}.get(severity.lower(), severity.lower())
            if severity not in {"critical", "high", "medium", "low", "info", "unknown"}:
                raise ValueError("Invalid dependency finding severity")
            item["severity"] = severity
        if "direct" in finding:
            if type(finding["direct"]) is not bool:
                raise ValueError("Invalid dependency relationship")
            item["direct"] = finding["direct"]
        normalized.append(item)
    return {"manifests": manifests, "findings": normalized}



def _native_advisories(entries, *, collection=False):
    metadata = json.loads(entries["quality-evidence.json"][0], object_pairs_hook=_unique_object)
    generated = collection and metadata.get("schema") == "samanvaya-dependency-evidence-v1"
    audit = metadata["audit"]
    tool = audit["tool"]
    if tool not in {"npm-audit", "pip-audit"}:
        raise ValueError("Unsupported dependency audit tool")
    manifests = audit["inputs"]
    if (not isinstance(manifests, dict) or not 1 <= len(manifests) <= 30
            or any(not _relative_path(path) or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                   for path, digest in manifests.items())):
        raise ValueError("Invalid dependency audit input digests")
    raw, path, sha = entries[tool + ".json"]
    report = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(report, dict) or report.get("error"):
        raise ValueError("Incomplete dependency audit")
    if tool == "pip-audit":
        dependencies = report.get("dependencies")
        if not isinstance(dependencies, list) or len(dependencies) > 2000:
            raise ValueError("Incomplete Python dependency audit")
        allowed = {"requirements.txt", "requirements-dev.txt"}
        if generated:
            allowed |= {"requirements.lock", "pylock.toml"}
        if any(manifest.rsplit("/", 1)[-1] not in allowed for manifest in manifests):
            raise ValueError("Unexpected Python audit inputs")
        from packaging.utils import canonicalize_name
        packages, findings = {}, []
        for item in dependencies:
            package, version, vulns = item.get("name"), item.get("version"), item.get("vulns")
            if (item.get("skip_reason") or not _package_token(package) or not _package_token(version)
                    or not isinstance(vulns, list) or canonicalize_name(package) in packages):
                raise ValueError("Incomplete or duplicate Python dependency record")
            packages[canonicalize_name(package)] = version
            seen = {}
            for vuln in vulns:
                identifier = vuln.get("id")
                if not _package_token(identifier) or identifier in seen and not generated:
                    raise ValueError("Invalid or duplicate Python advisory identity")
                finding = {"id": identifier, "package": package, "version": version,
                           "audit_inputs": sorted(manifests)}
                if generated:
                    from packaging.version import InvalidVersion, Version

                    fixes = vuln.get("fix_versions", [])
                    if not isinstance(fixes, list) or len(fixes) > 50:
                        raise ValueError("Invalid Python remediation evidence")
                    try:
                        finding["fix_versions"] = sorted({str(Version(version)) for version in fixes}, key=Version)
                    except (InvalidVersion, TypeError):
                        raise ValueError("Invalid Python remediation version") from None
                if identifier in seen:
                    previous = seen[identifier]["fix_versions"]
                    seen[identifier]["fix_versions"] = [version for version in previous if version in finding["fix_versions"]]
                else:
                    seen[identifier] = finding
                    findings.append(finding)
    else:
        vulnerabilities = report.get("vulnerabilities")
        if report.get("auditReportVersion") != 2 or not isinstance(vulnerabilities, dict) or len(vulnerabilities) > 500:
            raise ValueError("Expected bounded npm audit v2")
        locks = [path for path in manifests if path.rsplit("/", 1)[-1] == "package-lock.json"]
        lock_root = locks[0].removesuffix("package-lock.json") if len(locks) == 1 else None
        required = {locks[0], lock_root + "package.json"} if lock_root is not None else set()
        workspaces = set(manifests) - required
        if (len(locks) != 1 or not required <= set(manifests)
                or workspaces and (not generated or any(
                    not path.startswith(lock_root) or not path.endswith("/package.json") for path in workspaces))):
            raise ValueError("An npm audit requires its package and lock file")
        workspace_nodes = tuple(path[len(lock_root):].removesuffix("package.json") + "node_modules/"
                                for path in sorted(workspaces))
        findings, linked = [], {}
        observed = dict.fromkeys(("critical", "high", "moderate", "low", "info"), 0)
        for package, item in vulnerabilities.items():
            severity, direct, nodes, via = (item.get(key) for key in ("severity", "isDirect", "nodes", "via"))
            if (not _package_token(package) or item.get("name") != package or not isinstance(severity, str)
                    or severity not in observed or type(direct) is not bool or not isinstance(nodes, list)
                    or not 1 <= len(nodes) <= 200 or any(not _relative_path(node) or not node.startswith(("node_modules/", *workspace_nodes))
                                                          for node in nodes) or len(set(nodes)) != len(nodes)
                    or not isinstance(via, list) or not 1 <= len(via) <= 100):
                raise ValueError("Invalid npm advisory measurement")
            observed[severity] += 1
            identifiers, dependencies = set(), set()
            for advisory in via:
                if isinstance(advisory, str) and advisory in vulnerabilities:
                    dependencies.add(advisory)
                elif isinstance(advisory, dict) and type(advisory.get("source")) is int and advisory["source"] > 0:
                    url = advisory.get("url")
                    match = re.fullmatch(r"https://github\.com/advisories/(GHSA-[a-z0-9-]+)", url) if isinstance(url, str) else None
                    identifiers.add(match[1] if match else str(advisory["source"]))
                else:
                    raise ValueError("Unknown npm advisory identity")
            linked[package] = (identifiers, dependencies)
            findings.append({"package": package, "severity": "medium" if severity == "moderate" else severity,
                             "direct": direct, "manifest": locks[0], "nodes": nodes})
            fix = item.get("fixAvailable")
            if generated and isinstance(fix, dict):
                target, version = fix.get("name"), fix.get("version")
                if (isinstance(target, str) and target in vulnerabilities
                        and (target == package or vulnerabilities[target].get("isDirect") is True)
                        and isinstance(version, str)
                        and re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}(?:-[A-Za-z0-9.-]+)?", version)
                        and len(version) <= 80 and type(fix.get("isSemVerMajor")) is bool):
                    findings[-1]["npm_fix"] = {"package": target, "version": version, "major": fix["isSemVerMajor"]}
        expected = {**observed, "total": sum(observed.values())}
        totals = (report.get("metadata") or {}).get("vulnerabilities")
        if not isinstance(totals, dict) or any(type(totals.get(k)) is not int or totals[k] != v for k, v in expected.items()):
            raise ValueError("npm advisory totals conflict with package records")
        for finding in findings:
            scanned, pending, ids = set(), [finding["package"]], set()
            while pending:
                package = pending.pop()
                if package in scanned:
                    continue
                scanned.add(package)
                direct_ids, packages = linked[package]
                ids.update(direct_ids)
                pending.extend(packages - scanned)
            if not ids or len(ids) > 100:
                raise ValueError("npm package advisory has no bounded source identities")
            finding["advisory_ids"] = sorted(ids)
    if len(findings) > 500:
        raise ValueError("Too many dependency advisory findings")
    result = {"manifests": manifests, "findings": findings, "tool": tool, "report_path": path, "report_sha256": sha,
              "audit_metadata_sha256": entries["quality-evidence.json"][2]}
    if tool == "pip-audit":
        result["audited_versions"] = packages
    elif generated:
        result["remediation_checked"] = True
    return result


def _package_token(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_@./+!:-]{1,180}", value)


def parse_archive(data, *, dependency_reports=None, allow_istanbul=False, dependency_metadata=None):
    if not 0 < len(data) <= MAX_ARCHIVE_BYTES:
        raise ValueError('Artifact archive exceeds bounds')
    reports, coverage, native_audit = [], None, {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 32 or sum(e.file_size for e in entries) > MAX_ARCHIVE_BYTES:
                raise ValueError('Artifact expansion exceeds bounds')
            seen = set()
            for entry in entries:
                path = PurePosixPath(entry.filename)
                if (path.is_absolute() or '..' in path.parts or '\\' in entry.filename or ':' in entry.filename
                        or entry.filename in seen or entry.flag_bits & 1 or entry.file_size > MAX_REPORT_BYTES
                        or stat.S_ISLNK(entry.external_attr >> 16)):
                    raise ValueError('Unsupported artifact member')
                seen.add(entry.filename)
                if entry.is_dir():
                    continue
                if path.suffix not in {'.xml', '.json'}:
                    continue
                content = archive.read(entry)
                digest = hashlib.sha256(content).hexdigest()
                if path.suffix == '.xml':
                    reports.append({**_junit(content), 'report_path': entry.filename, 'report_sha256': digest})
                elif path.name == 'coverage.json' or allow_istanbul and path.name == 'coverage-summary.json':
                    if coverage is not None:
                        raise ValueError('Ambiguous coverage reports')
                    coverage = {**_coverage(content, istanbul=path.name == 'coverage-summary.json'),
                                'report_path': entry.filename, 'report_sha256': digest}
                elif path.name == 'dependency-advisories.json' and dependency_reports is not None:
                    if dependency_reports:
                        raise ValueError("Ambiguous dependency advisory reports")
                    dependency_reports.append({**_dependency_advisories(content),
                                               "report_path": entry.filename, "report_sha256": digest})
                elif (dependency_reports is not None or dependency_metadata is not None) and path.name in {
                    "quality-evidence.json", "pip-audit.json", "npm-audit.json"
                }:
                    if path.name in native_audit:
                        raise ValueError("Ambiguous native audit input")
                    native_audit[path.name] = (content, entry.filename, digest)
            if dependency_metadata is not None:
                if "quality-evidence.json" not in native_audit:
                    raise ValueError("Missing dependency evidence metadata")
                dependency_metadata.update(json.loads(native_audit["quality-evidence.json"][0], object_pairs_hook=_unique_object))
            if (dependency_reports is not None and "quality-evidence.json" in native_audit
                    and {"pip-audit.json", "npm-audit.json"}.intersection(native_audit)):
                if dependency_reports or len(native_audit) != 2:
                    raise ValueError("Ambiguous dependency advisory reports")
                dependency_reports.append(_native_advisories(native_audit, collection=dependency_metadata is not None))
    except (zipfile.BadZipFile, ET.ParseError, AttributeError, KeyError, TypeError, UnicodeError, json.JSONDecodeError, RuntimeError) as error:
        raise ValueError('Invalid published report') from error
    return reports, coverage
