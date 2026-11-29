"""Parse bounded published reports as data; never extract or execute artifacts."""
import hashlib
import io
import json
import re
from pathlib import PurePosixPath
import xml.etree.ElementTree as ET
import zipfile

MAX_ARCHIVE_BYTES = 2_000_000
MAX_REPORT_BYTES = 1_000_000


def _coverage(data):
    value = json.loads(data)
    totals, files = value.get('totals'), value.get('files')
    if not isinstance(totals, dict) or not isinstance(files, dict) or not 1 <= len(files) <= 10000:
        raise ValueError('Coverage requires measured file summaries')
    pairs = []
    for summary in [totals, *(file.get('summary') for file in files.values() if isinstance(file, dict))]:
        if not isinstance(summary, dict):
            raise ValueError('Invalid coverage summary')
        covered, statements = summary.get('covered_lines'), summary.get('num_statements')
        if type(covered) is not int or type(statements) is not int or not 0 <= covered <= statements <= 100000000:
            raise ValueError('Invalid coverage line counts')
        pairs.append((covered, statements))
    if len(pairs) != len(files) + 1 or pairs[0][1] == 0 or tuple(map(sum, zip(*pairs[1:]))) != pairs[0]:
        raise ValueError('Coverage totals conflict with files')
    return {'coverage_status': 'reported', 'coverage_percentage': 100 * pairs[0][0] / pairs[0][1],
            'covered_lines': pairs[0][0], 'statement_lines': pairs[0][1], '_paths': frozenset(files),
            '_file_counts': [{'path': path, 'covered': covered, 'statements': statements}
                             for path, (covered, statements) in zip(files, pairs[1:])]}


def _frontend_coverage(data):
    """Normalize Istanbul/Vitest line summaries without trusting rounded percentages."""
    def unique_keys(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate coverage summary key')
            result[key] = value
        return result

    value = json.loads(data, object_pairs_hook=unique_keys)
    if not isinstance(value, dict) or not 2 <= len(value) <= 10001 or 'total' not in value:
        raise ValueError('Coverage requires measured file summaries')

    def line_counts(summary):
        lines = summary.get('lines') if isinstance(summary, dict) else None
        if not isinstance(lines, dict):
            raise ValueError('Invalid frontend coverage line summary')
        return {'covered_lines': lines.get('covered'), 'num_statements': lines.get('total')}

    files = {}
    for path, summary in value.items():
        if path == 'total':
            continue
        relative = PurePosixPath(path)
        if (not path or len(path) > 500 or relative.is_absolute() or relative.as_posix() != path
                or '..' in relative.parts or relative == PurePosixPath('.')
                or '\\' in path or ':' in path or any(ord(ch) < 32 for ch in path)):
            raise ValueError('Invalid frontend coverage file path')
        files[path] = {'summary': line_counts(summary)}
    return _coverage(json.dumps({'totals': line_counts(value['total']), 'files': files}))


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
    report = json.loads(data)
    if not isinstance(report, dict) or report.get("schema") != "samanvaya-dependency-advisories-v1":
        raise ValueError("Unsupported dependency advisory report")
    manifests, findings = report.get("manifests"), report.get("findings")
    if (report.get("complete") is not True or not isinstance(manifests, dict) or not 1 <= len(manifests) <= 30
            or not isinstance(findings, list) or len(findings) > 500):
        raise ValueError("Dependency advisory report must be complete and bounded")
    for path, digest in manifests.items():
        relative = PurePosixPath(path)
        if (len(path) > 500 or relative.is_absolute() or relative.as_posix() != path or ".." in relative.parts
                or not re.fullmatch(r"[A-Za-z0-9_./-]+", path)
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
        normalized.append(dict(zip(("id", "package", "version", "manifest"), key)))
    return {"manifests": manifests, "findings": normalized}


def parse_archive(data, *, dependency_reports=None):
    if not 0 < len(data) <= MAX_ARCHIVE_BYTES:
        raise ValueError('Artifact archive exceeds bounds')
    reports, coverage = [], None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 32 or sum(e.file_size for e in entries) > MAX_ARCHIVE_BYTES:
                raise ValueError('Artifact expansion exceeds bounds')
            seen = set()
            for entry in entries:
                path = PurePosixPath(entry.filename)
                if (path.is_absolute() or '..' in path.parts or '\\' in entry.filename or ':' in entry.filename
                        or entry.filename in seen or entry.flag_bits & 1 or entry.file_size > MAX_REPORT_BYTES):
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
                elif path.name in {'coverage.json', 'coverage-summary.json'}:
                    if coverage is not None:
                        raise ValueError('Ambiguous coverage reports')
                    parser = _coverage if path.name == 'coverage.json' else _frontend_coverage
                    coverage = {**parser(content), 'report_path': entry.filename, 'report_sha256': digest}
                elif path.name == 'dependency-advisories.json' and dependency_reports is not None:
                    if dependency_reports:
                        raise ValueError("Ambiguous dependency advisory reports")
                    dependency_reports.append({**_dependency_advisories(content),
                                               "report_path": entry.filename, "report_sha256": digest})
    except (zipfile.BadZipFile, ET.ParseError, KeyError, TypeError, json.JSONDecodeError, RuntimeError) as error:
        raise ValueError('Invalid published report') from error
    return reports, coverage
