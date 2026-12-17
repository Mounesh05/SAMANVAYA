"""Pull-request review priority: OWASP likelihood x impact matrix, with CI kept as a separate gate.

Size limits: 400 lines (SmartBear/Cisco review study), 1,000 lines and 50 files (Google "Small CLs").
The 10-file limit and the path lists are Samanvaya defaults, not published or locally validated values.
"""

import re

# shortcut: limits are fixed for every project, make them configurable once PR outcomes exist to calibrate them
LINES_MEDIUM, LINES_HIGH = 400, 1000
FILES_MEDIUM, FILES_HIGH = 10, 50

# (likelihood, impact) -> level. OWASP's lowest cell is "Note"; the app's lowest level is LOW.
MATRIX = {
    ("LOW", "LOW"): "LOW", ("LOW", "MEDIUM"): "LOW", ("LOW", "HIGH"): "MEDIUM",
    ("MEDIUM", "LOW"): "LOW", ("MEDIUM", "MEDIUM"): "MEDIUM", ("MEDIUM", "HIGH"): "HIGH",
    ("HIGH", "LOW"): "MEDIUM", ("HIGH", "MEDIUM"): "HIGH", ("HIGH", "HIGH"): "CRITICAL",
}

SENSITIVE_AREAS = {
    "access control": {"auth", "authentication", "authorization", "oauth", "login", "jwt", "password", "passwords",
                       "permission", "permissions", "rbac", "acl", "security"},
    "secrets or cryptography": {"secret", "secrets", "credential", "credentials", "crypto", "encryption"},
    "database migration": {"migration", "migrations"},
    "payments": {"payment", "payments", "billing"},
    "deployment or CI": {"dockerfile", "terraform", "helm", "kubernetes", "k8s"},
}

_GENERATED = re.compile(r"(^|/)(package-lock\.json|pnpm-lock\.yaml|go\.sum|(yarn|poetry|uv|cargo|composer|gemfile)\.lock)$"
                        r"|\.min\.(js|css)$|\.(js|css)\.map$|\.snap$|_pb2(_grpc)?\.py$", re.I)
# A bare "tests" folder is not enough: product code can live in one (frontend/src/pages/tests).
_DOCS_OR_TESTS = re.compile(r"\.(md|rst)$|(^|/)(__tests__|e2e)/|(^|/)(test_[^/]*|[^/]*_test|conftest)\.\w+$"
                            r"|\.(test|spec)\.\w+$", re.I)


def is_generated(path: str) -> bool:
    return bool(_GENERATED.search(path))


def sensitive_areas(paths: list[str]) -> list[str]:
    words = set()
    for path in paths:
        if not _DOCS_OR_TESTS.search(path):
            spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", path)
            words.update(re.split(r"[^a-z0-9]+", spaced.lower()))
    if any(path.startswith(".github/workflows/") for path in paths):
        words.add("dockerfile")  # CI workflows hold deployment secrets
    return [area for area, terms in SENSITIVE_AREAS.items() if words & terms]


def merge_gate(ci_status: str | None) -> str:
    """Missing or inconclusive CI is never a pass and never a failure."""
    return {"failing": "blocked", "pending": "waiting", "passing": "passed"}.get(ci_status, "unverified")


def assess(files: int | None, lines: int | None, paths: list[str], ci_status: str | None = None,
           coverage_known: bool = False, files_truncated: bool = False) -> dict:
    factors, missing = [], []

    likelihood = "LOW"
    if files_truncated or (lines or 0) > LINES_HIGH or (files or 0) >= FILES_HIGH:
        likelihood = "HIGH"
    elif (lines or 0) > LINES_MEDIUM or (files or 0) > FILES_MEDIUM or files is None or lines is None:
        likelihood = "MEDIUM"
    if files is None or lines is None:
        missing.append("Change size")
    if likelihood != "LOW":
        size = f"{files if files is not None else 'unknown'} {'file' if files == 1 else 'files'}, {lines if lines is not None else 'unknown'} lines"
        factors.append(f"{'Very large' if likelihood == 'HIGH' else 'Large'} change to review ({size})"
                       if files is not None and lines is not None else f"Change size not fully known ({size})")

    areas = sensitive_areas(paths)
    if areas:
        impact = "HIGH"
        factors.extend(f"Touches {area}" for area in areas)
    elif paths and not files_truncated and all(_DOCS_OR_TESTS.search(path) for path in paths):
        impact = "LOW"
    else:
        impact = "MEDIUM"
    if not paths or files_truncated:
        missing.append("Complete changed-file list")

    gate = merge_gate(ci_status)
    if gate in ("waiting", "unverified"):
        missing.append("CI result")
    if not coverage_known:
        missing.append("Test coverage")

    return {
        "risk_level": MATRIX[likelihood, impact],
        "risk_score": None,  # a matrix gives a level; a 0-100 number would claim precision nobody measured
        "likelihood": likelihood,
        "impact": impact,
        "risk_factors": factors,
        "merge_gate": gate,
        "missing_evidence": missing,
    }
