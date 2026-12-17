"""Pure validation shared by hosted auditing and GitHub discovery."""

import fnmatch
import hashlib
import json
import re
import tomllib
from urllib.parse import urlsplit

MAX_COMPONENTS = 16
MAX_INPUT_BYTES = 4_000_000
MAX_TOTAL_BYTES = 16_000_000

PYTHON_INPUTS = {"requirements.txt", "requirements-dev.txt", "requirements.lock", "pylock.toml"}
OTHER_FORMATS = {
    "pyproject.toml": "Python project declaration", "setup.py": "Python executable declaration",
    "setup.cfg": "Python project declaration", "Pipfile": "Pipenv", "Pipfile.lock": "Pipenv",
    "poetry.lock": "Poetry", "uv.lock": "uv", "pdm.lock": "PDM",
    "yarn.lock": "Yarn", "pnpm-lock.yaml": "pnpm", "pnpm-workspace.yaml": "pnpm",
    "bun.lock": "Bun", "bun.lockb": "Bun", "npm-shrinkwrap.json": "npm shrinkwrap",
}
PATH_SEGMENT = re.compile(r"[A-Za-z0-9_@.-]{1,120}")


def safe_path(path):
    return (isinstance(path, str) and 0 < len(path) <= 300
            and all(PATH_SEGMENT.fullmatch(part) and part not in {".", ".."} and not part.endswith(".")
                    for part in path.split("/")))


def dependency_format(path):
    name = path.rsplit("/", 1)[-1]
    if name in OTHER_FORMATS or name == ".npmrc":
        return OTHER_FORMATS.get(name, "Repository npm configuration is excluded")
    if name in PYTHON_INPUTS | {"package.json", "package-lock.json"}:
        return "supported"
    if re.fullmatch(r"(?:requirements[-_.].*\.txt|pylock\..*\.toml)", name):
        return "Unsupported Python dependency declaration or lock format"
    return ""


def object_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys in a dependency input")
    return result


def json_object(raw):
    result = json.loads(raw, object_pairs_hook=object_pairs)
    if not isinstance(result, dict):
        raise ValueError("Expected a dependency object")
    return result


def locked_python_pins(raw):
    from packaging.utils import canonicalize_name
    from packaging.version import Version

    lock = tomllib.loads(raw.decode("utf-8"))
    packages = lock.get("packages", [])
    if (lock.get("lock-version") != "1.0" or any(lock.get(field) for field in ("environments", "dependency-groups", "extras"))
            or not isinstance(packages, list) or len(packages) > 2000):
        raise ValueError("Unsupported Python lock scope")
    checked = {}
    for package in packages:
        name = package.get("name")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,179}", name)
                or any(field in package for field in ("marker", "vcs", "directory", "archive"))
                or package.get("index") not in {None, "https://pypi.org/simple", "https://pypi.org/simple/"}):
            raise ValueError("Unsupported Python lock package or environment")
        key, version = canonicalize_name(name), str(Version(package["version"]))
        files = [*package.get("wheels", []), *([package["sdist"]] if "sdist" in package else [])]
        if (key in checked or not files or any(not public_python_distribution(file, key, version) for file in files)):
            raise ValueError("Ambiguous or non-PyPI Python lock package")
        checked[key] = version
    return [f"{name}=={version}" for name, version in sorted(checked.items())]


def public_python_distribution(file, package, version):
    from packaging.utils import parse_sdist_filename, parse_wheel_filename

    if not isinstance(file, dict) or "path" in file or not isinstance(file.get("url"), str):
        return False
    url = urlsplit(file["url"])
    filename = file.get("name") or url.path.rsplit("/", 1)[-1]
    if (url.scheme != "https" or url.netloc != "files.pythonhosted.org" or url.query or url.fragment
            or not re.fullmatch(r"[a-f0-9]{64}", str(file.get("hashes", {}).get("sha256")))
            or not isinstance(filename, str)):
        return False
    parsed = parse_wheel_filename(filename) if filename.endswith(".whl") else parse_sdist_filename(filename)
    return parsed[0] == package and str(parsed[1]) == version


def workspace_paths(outer, config, lock, manifests):
    patterns = config.get("workspaces", [])
    if not isinstance(patterns, list) or len(patterns) > 20:
        raise ValueError("Unsupported npm workspace declaration")
    if patterns != lock.get("", {}).get("workspaces", []):
        raise ValueError("npm workspace definitions differ from the lock")
    result = set()
    for pattern in patterns:
        if not isinstance(pattern, str) or not safe_path(pattern.replace("*", "x")) or "**" in pattern:
            raise ValueError("Only literal or single-segment npm workspace globs are supported")
        segments = pattern.split("/")
        matches = [path for path in manifests if path.startswith(outer)
                   and len(parts := path[len(outer):].split("/")[:-1]) == len(segments)
                   and all(fnmatch.fnmatchcase(part, glob) for part, glob in zip(parts, segments))]
        if not matches:
            raise ValueError("npm workspace pattern matches no manifest")
        result.update(matches)
    if len(result) > 20:
        raise ValueError("npm workspace scope exceeds bounds")
    return sorted(result)


def validate_npm(outer, files, manifests):
    package = json_object(files[outer + "package.json"])
    lock = json_object(files[outer + "package-lock.json"])
    entries = lock.get("packages")
    if (lock.get("lockfileVersion") not in {2, 3} or not isinstance(entries, dict)
            or not 1 <= len(entries) <= 20_000 or not isinstance(entries.get(""), dict)):
        raise ValueError("A bounded npm lockfile v2 or v3 is required")
    workspaces = workspace_paths(outer, package, entries, manifests)
    workspace_dirs = {path[len(outer):].removesuffix("/package.json") for path in workspaces}
    checked = {"name", "version", "dependencies", "devDependencies", "optionalDependencies", "peerDependencies"}
    for path in [outer + "package.json", *workspaces]:
        source = json_object(files[path])
        key = path[len(outer):].removesuffix("package.json").rstrip("/")
        stored = entries.get(key)
        if (not isinstance(stored, dict) or any(source.get(field) != stored.get(field) for field in checked
                                               if field != "name" or "name" in stored)
                or source.get("overrides") or source.get("publishConfig", {}).get("registry")
                or ("packageManager" in source and not re.fullmatch(r"npm@[0-9.]+", source["packageManager"]))):
            raise ValueError("npm manifest and lock disagree or npm configuration is unsupported")
        for field in checked - {"name", "version"}:
            dependencies = source.get(field, {})
            if (not isinstance(dependencies, dict) or any(
                    not isinstance(spec, str) or not re.fullmatch(r"[A-Za-z0-9._*~^<>=| +!-]{1,180}", spec)
                    for spec in dependencies.values())):
                raise ValueError("Non-registry npm dependency specification")
    linked_dirs = set()
    for path, value in entries.items():
        if not isinstance(value, dict) or path and not safe_path(path):
            raise ValueError("Invalid npm lock entry")
        resolved = value.get("resolved")
        if value.get("link") is True:
            if (not isinstance(resolved, str) or resolved not in workspace_dirs
                    or not path.startswith("node_modules/")):
                raise ValueError("Unsupported npm lock link")
            linked_dirs.add(resolved)
        elif path and path not in workspace_dirs and resolved is not None:
            url = urlsplit(resolved) if isinstance(resolved, str) else urlsplit("")
            if (url.scheme != "https" or url.netloc != "registry.npmjs.org"
                    or not url.path.endswith(".tgz") or url.query or url.fragment):
                raise ValueError("npm lock references an unauthorized registry or source")
    if linked_dirs != workspace_dirs:
        raise ValueError("npm lock does not link every discovered workspace")
    return workspaces


def component(tool, paths, blobs, scope):
    inputs = {path: hashlib.sha256(blobs[path]).hexdigest() for path in sorted(paths)}
    identity = hashlib.sha256(json.dumps([tool, sorted(inputs)]).encode()).hexdigest()[:20]
    return {"id": identity, "tool": tool, "inputs": inputs, "scope": scope}


def discover_components(blobs, unsupported):
    components = []
    locked_dirs = {path.removesuffix("pylock.toml") for path in blobs if path.rsplit("/", 1)[-1] == "pylock.toml"}
    for path, raw in blobs.items():
        filename = path.rsplit("/", 1)[-1]
        if filename not in PYTHON_INPUTS:
            continue
        if filename == "pylock.toml":
            try:
                locked_python_pins(raw)
            except (ValueError, TypeError, KeyError, AttributeError):
                unsupported.append({"path": path, "reason": "Unsupported Python lock source or environment"})
                continue
            components.append(component("pip-audit", [path], blobs, "resolved_python_lock"))
        elif path.removesuffix(filename) not in locked_dirs:
            components.append(component("pip-audit", [path], blobs, "exact_python_pins"))
    unsupported = [entry for entry in unsupported if not (
        entry["path"].rsplit("/", 1)[-1] == "pyproject.toml"
        and entry["path"].removesuffix("pyproject.toml") in locked_dirs
    )]
    packages = {path for path in blobs if path.rsplit("/", 1)[-1] == "package.json"}
    covered, workspace_members = set(), set()
    for path in sorted(blobs):
        if path.rsplit("/", 1)[-1] != "package-lock.json":
            continue
        outer = path.removesuffix("package-lock.json")
        package = outer + "package.json"
        if package not in packages or any(item["path"].removesuffix(item["path"].rsplit("/", 1)[-1]) == outer
                                          and item["reason"] in {"Yarn", "pnpm", "Bun", "npm shrinkwrap"}
                                          for item in unsupported):
            unsupported.append({"path": path, "reason": "Ambiguous npm manifest or package manager"})
            continue
        try:
            members = validate_npm(outer, blobs, packages)
        except (ValueError, AttributeError, TypeError, KeyError, RecursionError):
            unsupported.append({"path": path, "reason": "Unsupported or inconsistent npm lock and workspace inputs"})
            continue
        if workspace_members.intersection([package, *members]) or covered.intersection(members):
            raise ValueError("Overlapping npm dependency components")
        workspace_members.update(members)
        covered.add(package)
        components.append(component("npm-audit", [package, path, *members], blobs, "npm_lock_inventory"))
    unsupported.extend({"path": path, "reason": "npm package has no supported lockfile"}
                       for path in sorted(packages - covered - workspace_members))
    if len(components) > MAX_COMPONENTS:
        raise ValueError("Dependency component count exceeds workflow limits")
    return components, unsupported
