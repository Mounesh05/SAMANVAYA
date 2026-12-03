"""Which verified dependency components govern an analysed source scope.

Rule ``nearest-manifest-v1`` (deterministic, no repository-specific paths):

* A dependency component belongs to one ecosystem: ``pip-audit`` governs Python
  sources and ``npm-audit`` governs JavaScript and TypeScript sources.
* A component's roots are the directories of its declaring manifests
  (``requirements*.txt``/``pylock.toml`` for Python; the outer ``package.json`` and
  every verified npm workspace ``package.json`` for npm). The repository root is ``""``.
* A source file is governed by the deepest root of its ecosystem that contains it.
  Every component and every unsupported or ambiguous manifest at that depth applies,
  so a supported and an unsupported declaration side by side make the file partial.
* Whole-repository analysis applies every component. Other scopes apply the union of
  the components governing their analysed files.

A component finding is exposure of the component, not proof that a file imports or
reaches the vulnerable package.
"""
from pathlib import PurePosixPath

RULE = "nearest-manifest-v1"
TOOL_ECOSYSTEM = {"pip-audit": "python", "npm-audit": "npm"}
LANGUAGE_ECOSYSTEM = {"python": "python", "javascript": "npm", "typescript": "npm"}
ROOT_MANIFESTS = {"requirements.txt", "requirements-dev.txt", "requirements.lock", "pylock.toml", "package.json"}
_NPM_INPUTS = {"package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "pnpm-workspace.yaml",
               "bun.lock", "bun.lockb", "npm-shrinkwrap.json", ".npmrc"}
_PYTHON_INPUTS = {"pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "Pipfile.lock", "poetry.lock", "uv.lock",
                  "pdm.lock", "requirements.txt", "requirements-dev.txt", "requirements.lock", "pylock.toml"}


def _directory(path):
    parent = str(PurePosixPath(path).parent)
    return "" if parent == "." else parent


def _contains(root, path):
    return root == "" or path.startswith(root + "/")


def _depth(root):
    return 0 if root == "" else root.count("/") + 1


def input_ecosystem(path):
    name = path.rsplit("/", 1)[-1]
    if name in _NPM_INPUTS:
        return "npm"
    if name in _PYTHON_INPUTS or (name.startswith("requirements") and name.endswith(".txt")) or (
            name.startswith("pylock.") and name.endswith(".toml")):
        return "python"
    return None


def component_roots(component):
    inputs = component.get("inputs") or component.get("manifests") or {}
    roots = {_directory(path) for path in inputs if path.rsplit("/", 1)[-1] in ROOT_MANIFESTS}
    return sorted(roots or {_directory(path) for path in inputs})


def path_ecosystem(path):
    from intelligence.algorithms.discovery.service import source_language
    return LANGUAGE_ECOSYSTEM.get(source_language(path))


def applicable_components(components, unsupported, paths, repository_scope=False, *, include_inputs=False):
    """Map analysed paths to the dependency evidence that governs them."""
    anchors = []  # (ecosystem, root, kind, reference)
    for component in components:
        ecosystem = TOOL_ECOSYSTEM.get(component.get("tool"))
        if ecosystem:
            anchors.extend((ecosystem, root, "component", component["id"]) for root in component_roots(component))
    for entry in unsupported or []:
        ecosystem = input_ecosystem(entry.get("path", ""))
        if ecosystem:
            anchors.append((ecosystem, _directory(entry["path"]), "unsupported", entry["path"]))
    governing, ungoverned, unsupported_paths = {}, [], set()
    for path in sorted(set(paths)):
        ecosystem = path_ecosystem(path) or (input_ecosystem(path) if include_inputs else None)
        matches = [anchor for anchor in anchors if anchor[0] == ecosystem and _contains(anchor[1], path)]
        if not matches:
            ungoverned.append(path)
            continue
        deepest = max(_depth(anchor[1]) for anchor in matches)
        for _, root, kind, reference in matches:
            if _depth(root) != deepest:
                continue
            if kind == "component":
                governing.setdefault(reference, set()).add(path)
            else:
                unsupported_paths.add(reference)
    known = [component["id"] for component in components]
    if repository_scope:
        applicable = known
        unsupported_paths = {entry["path"] for entry in unsupported or [] if entry.get("path")}
    else:
        applicable = [identity for identity in known if identity in governing]
    return {
        "rule": RULE, "scope": "repository" if repository_scope else "selection",
        "applicable_components": applicable,
        "excluded_components": [identity for identity in known if identity not in applicable],
        "governed_files": {identity: len(governing.get(identity, ())) for identity in applicable},
        "unsupported_inputs": sorted(unsupported_paths),
        "ungoverned_paths": ungoverned[:50], "ungoverned_count": len(ungoverned),
    }


def measurement_state(applicability, components, reports):
    """complete | partial | unmeasured for the applicable components only.

    Files with no governing manifest stay unmeasured: their third-party imports are
    undeclared, which is not evidence of having no vulnerable dependency.
    """
    applicable = set(applicability["applicable_components"])
    if not applicable:
        return "unmeasured"
    statuses = {item["id"]: item.get("status") for item in components if item["id"] in applicable}
    measured = {report["component_id"] for report in reports if report["component_id"] in applicable}
    if not measured:
        return "unmeasured"
    complete = (set(statuses.values()) == {"complete"} and measured == applicable
                and not applicability["unsupported_inputs"] and not applicability["ungoverned_count"]
                and all(report["artifact_provenance"].get("workflow_conclusion") == "success"
                        for report in reports if report["component_id"] in applicable))
    return "complete" if complete else "partial"
