"""Repository discovery and context linking, with explicit partial-analysis bounds."""

import builtins
import hashlib
import json
import os
import posixpath
from pathlib import Path

from intelligence.analyzers.base import EXCLUDED_DIRS
from intelligence.analyzers.registry import get_function_extractor
from intelligence.algorithms.discovery.rules import resolve
from intelligence.algorithms.discovery.control_flow import analyze as analyze_flow
from intelligence.evidence.function_purpose import DiscoveredFunction, FunctionDiscovery, PurposeEvidence

MAX_FILES = 100
MAX_SOURCE_BYTES = 200_000
MAX_TOTAL_BYTES = 2_000_000
MAX_FUNCTIONS = 256
MAX_REPORT_BYTES = 4_000_000
QUALITY_CONTEXT_MANIFESTS = frozenset({
    "requirements.txt", "requirements-dev.txt", "package.json", "package-lock.json", "tsconfig.json",
})
EXTENSIONS = {".py": "python", ".pyi": "python", ".js": "javascript", ".jsx": "javascript",
              ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript", ".tsx": "typescript"}


def identifier(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()[:24]


def source_language(path):
    return EXTENSIONS.get(Path(path).suffix.lower())


def safe_relative_path(path):
    normalized = posixpath.normpath(path.replace("\\", "/"))
    return bool(normalized and not normalized.startswith(("/", "../")) and ":" not in normalized
                and normalized != ".." and not any(p.lower() in EXCLUDED_DIRS for p in normalized.split("/")[:-1]))


def _module(path):
    return path.rsplit(".", 1)[0].replace("/", ".").removesuffix(".__init__")


# Call-resolution states (SEM-06). Only RESOLVED_STATIC names a single target;
# POSSIBLE_TARGETS lists candidates; neither is runtime proof.
RESOLVED_STATIC = "RESOLVED_STATIC"
POSSIBLE_TARGETS = "POSSIBLE_TARGETS"
UNRESOLVED = "UNRESOLVED"
EXTERNAL = "EXTERNAL"
_PYTHON_BUILTINS = frozenset(dir(builtins))
_JS_GLOBALS = frozenset({
    "Array", "Boolean", "Date", "Error", "JSON", "Map", "Math", "Number", "Object", "Promise", "Reflect", "RegExp",
    "Set", "String", "Symbol", "WeakMap", "WeakSet", "BigInt", "console", "isFinite", "isNaN", "parseFloat",
    "parseInt", "structuredClone", "setTimeout", "clearTimeout", "setInterval", "clearInterval", "queueMicrotask",
    "encodeURIComponent", "decodeURIComponent", "require", "expect", "describe", "it", "test"})


def _resolve_calls(records, raw_records, source_paths=()):
    by_location = {}
    for function in records:
        by_location.setdefault((function.path, function.qualified_name), []).append(function)
    by_module = {}
    # Package markers establish possible import roots without assuming directory
    # names such as backend/src. Conflicting candidates remain unresolved.
    package_roots = {posixpath.dirname(posixpath.dirname(p)) for p in source_paths
                     if p.endswith("/__init__.py") and safe_relative_path(p)}
    for function in records:
        if "." not in function.qualified_name:
            by_module.setdefault((_module(function.path), function.qualified_name), []).append(function)
            if function.language == "python":
                for root in package_roots:
                    if root and function.path.startswith(root + "/"):
                        alias = _module(function.path[len(root) + 1:])
                        bucket = by_module.setdefault((alias, function.qualified_name), [])
                        if function not in bucket:
                            bucket.append(function)

    snapshot_modules = set()
    for path in source_paths:
        snapshot_modules.add(_module(path))
        for root in package_roots:
            if root and path.startswith(root + "/"):
                snapshot_modules.add(_module(path[len(root) + 1:]))

    def imported(caller, label, imports):
        """(module, name, candidates) for a label whose root is an import."""
        root, _, suffix = label.partition(".")
        target = imports[root] + ("." + suffix if suffix else "")
        module, _, name = target.rpartition(".")
        if caller.language == "python":
            if module.startswith("."):
                level = len(module) - len(module.lstrip("."))
                base = _module(caller.path).split(".")[:-level]
                module = ".".join(base + [module.lstrip(".")]).strip(".")
        elif module.startswith("."):
            module = _module(posixpath.normpath(posixpath.join(posixpath.dirname(caller.path), module)) + ".js")
        candidates = [f for f in by_module.get((module, name), [])
                      if f.repository_id == caller.repository_id
                      and (f.language == "python") == (caller.language == "python")]
        return module, name, candidates

    def bindings_of(function):
        return raw_records.get(function.function_id, {}).get("bindings")

    def enclosing_function(function):
        parts = function.qualified_name.split(".")[:-1]
        while parts:
            found = by_location.get((function.path, ".".join(parts)), [])
            if len(found) == 1:
                return found[0]
            parts.pop()   # a class scope is not visible to the functions inside it
        return None

    def result(state, reason, targets=(), external=None):
        return {"resolution": state, "resolution_reason": reason, "targets": list(targets), "external_module": external}

    def method_dispatch(caller, receiver, method, bindings):
        classes = bindings.get("classes") or {}
        owner = caller.qualified_name.rpartition(".")[0]
        if owner not in classes:
            return result(UNRESOLVED, f"'{receiver}' is not the receiver of a class method here")
        simple = {}
        for name in classes:
            simple.setdefault(name.rsplit(".", 1)[-1], []).append(name)

        def resolve_base(text):
            if text in classes:
                return text
            matches = simple.get(text, [])
            return matches[0] if len(matches) == 1 else None

        family, pending = {owner}, [owner]
        while pending:
            current = pending.pop()
            for name, bases in classes.items():
                if name not in family and any(resolve_base(b) == current for b in bases):
                    family.add(name)
                    pending.append(name)
        candidates = [f for name in sorted(family) for f in by_location.get((caller.path, name + "." + method), [])]
        outside = False
        if not by_location.get((caller.path, owner + "." + method)):
            seen, pending = set(), list(classes.get(owner, []))
            while pending:
                base = pending.pop(0)
                resolved = resolve_base(base)
                if resolved is None:
                    outside = outside or base != "object"
                    continue
                if resolved in seen:
                    continue
                seen.add(resolved)
                inherited = by_location.get((caller.path, resolved + "." + method), [])
                if inherited:
                    candidates.extend(inherited)
                else:
                    pending.extend(classes.get(resolved, []))
        if candidates:
            reason = (f"Dynamic dispatch on '{receiver}': '{method}' and its overrides in this file's class hierarchy; "
                      f"a subclass outside the snapshot may override it")
            if outside:
                reason += "; part of the hierarchy is outside the snapshot"
            return result(POSSIBLE_TARGETS, reason, candidates)
        return result(UNRESOLVED, f"'{method}' is not defined in this file's class hierarchy"
                      + (" (a base class is outside the snapshot)" if outside else ""))

    def classify(caller, label):
        """Call-resolution state for one call site (SEM-06). A lexical match is never
        presented as more than it proves."""
        bindings = bindings_of(caller)
        if bindings is None:
            return result(UNRESOLVED, "No binding facts were extracted for this function")
        root, _, rest = label.partition(".")
        if not root:
            return result(UNRESOLVED, "The callee is a computed expression")
        if root in {"self", "this"} and rest and "." not in rest:
            return method_dispatch(caller, root, rest, bindings)
        if root in {p["name"] for p in caller.parameters}:
            return result(UNRESOLVED, f"The callee is reached through parameter '{root}'")
        scope = caller
        while scope is not None:
            local = (bindings_of(scope) or {}).get("local") or {}
            if root in local:
                if scope is not caller and root in {p["name"] for p in scope.parameters}:
                    return result(UNRESOLVED, f"The callee is reached through parameter '{root}' of '{scope.qualified_name}'")
                nested = by_location.get((caller.path, scope.qualified_name + "." + root), [])
                if not rest and local[root] == 1 and len(nested) == 1:
                    return result(RESOLVED_STATIC, f"Closure '{root}' is defined once in '{scope.qualified_name}'", nested)
                return result(UNRESOLVED, f"'{root}' is a local value of '{scope.qualified_name}'")
            scope = enclosing_function(scope)
        module_counts = bindings.get("module")
        if module_counts is None:
            return result(UNRESOLVED, "The module namespace is modified dynamically (eval/exec/globals/with)")
        imports = raw_records[caller.function_id].get("imports", {})
        if root in imports:
            module, name, candidates = imported(caller, label, imports)
            if len({c.path for c in candidates}) > 1:
                return result(UNRESOLVED, f"'{module}.{name}' matches modules under several package roots")
            if candidates:
                target_counts = (bindings_of(candidates[0]) or {}).get("module")
                bound = target_counts.get(name, 0) if target_counts is not None else None
                if bound == 1 and len(candidates) == 1:
                    return result(RESOLVED_STATIC, f"Import of '{module}.{name}', bound once in its module", candidates)
                if bound == len(candidates):
                    return result(POSSIBLE_TARGETS, f"Import of '{module}.{name}', defined {bound} times in its module",
                                  candidates)
                return result(UNRESOLVED, f"'{module}.{name}' is rebound in its module to a value that is not a "
                              f"discovered function, or its namespace is dynamic")
            if module in snapshot_modules:
                return result(UNRESOLVED, f"'{module}.{name}' is not a uniquely discovered function in the snapshot")
            return result(EXTERNAL, f"Imported from '{module}', outside the snapshot", external=module)
        count = module_counts.get(root, 0)
        classes = bindings.get("classes") or {}
        if count:
            if rest:
                found = by_location.get((caller.path, label), [])
                if root in classes and found:
                    return result(POSSIBLE_TARGETS, f"Class attribute '{label}' can be reassigned at run time", found)
                return result(UNRESOLVED, f"Attribute of module value '{root}'")
            found = by_location.get((caller.path, root), [])
            if count == 1 and len(found) == 1:
                return result(RESOLVED_STATIC, f"'{root}' is a function bound once in the module", found)
            if root in classes:
                constructor = [f for suffix in ("__init__", "constructor")
                               for f in by_location.get((caller.path, root + "." + suffix), [])]
                if count == 1 and len(constructor) == 1:
                    return result(RESOLVED_STATIC, f"Constructor of class '{root}', bound once in the module", constructor)
                return result(UNRESOLVED, f"Class '{root}' has no single discovered constructor")
            if found and count == len(found):
                return result(POSSIBLE_TARGETS, f"'{root}' is defined {count} times in the module", found)
            return result(UNRESOLVED, f"'{root}' is rebound at module level to a value that is not a discovered function")
        builtins_for = _PYTHON_BUILTINS if caller.language == "python" else _JS_GLOBALS
        if root in builtins_for:
            return result(EXTERNAL, f"Built-in '{root}'", external="builtins" if caller.language == "python" else "globals")
        return result(UNRESOLVED, f"'{root}' has no binding in the inspected snapshot")

    for caller in records:
        raw = raw_records[caller.function_id]
        for call in caller.calls:
            state = classify(caller, call["target"])
            targets = state.pop("targets")
            call.update(state)
            call["resolved_function_id"] = targets[0].function_id if state["resolution"] == RESOLVED_STATIC else None
            call["possible_function_ids"] = ([t.function_id for t in targets][:16]
                                             if state["resolution"] == POSSIBLE_TARGETS else [])
            for target in targets if state["resolution"] in (RESOLVED_STATIC, POSSIBLE_TARGETS) else []:
                if len(target.callers) < 64:
                    target.callers.append({"function_id": caller.function_id, "path": caller.path,
                                           "line": call["line"], "resolution": state["resolution"]})

        def static_target(label):
            state = classify(caller, label)
            return state["targets"][0] if state["resolution"] == RESOLVED_STATIC else None

        for assertion in raw.get("assertions", []):
            # Test evidence is linked only through a statically resolved call.
            target = static_target(assertion["target"])
            if not target or len(target.evidence) >= 144:
                continue
            # v4 AL-16: the function this call is compared with as an equal, when resolvable.
            peer = static_target(assertion["peer"]) if assertion.get("peer") else None
            evidence = PurposeEvidence(
                id=identifier(target.function_id, caller.source_hash, assertion["line"], "test_expectation"),
                kind="test_expectation", path=caller.path, line=assertion["line"], end_line=assertion["line"],
                source_revision=caller.source_revision, source_hash=caller.source_hash,
                subject=target.qualified_name, related=peer.function_id if peer else "", detail=assertion["detail"],
                literal_fixture=assertion.get("fixture") if caller.path != target.path else None,
            )
            if any(existing.id == evidence.id for existing in target.evidence):
                continue
            target.evidence.append(evidence)
            target.requirement_evidence_refs.append(evidence.id)


async def discover_sources(sources: dict[str, str], repository_id: str, revision=None, diagnostics=()) -> FunctionDiscovery:
    report = FunctionDiscovery(status="available", source_revision=revision, diagnostics=list(diagnostics))
    raw_records = {}
    total_bytes = 0
    for index, (path, source) in enumerate(sorted(sources.items())):
        if path == ".samanvaya/requirements.json":
            try:
                from domain.schemas.requirement_discovery import RequirementDeclaration
                if len(source.encode()) > 32000:
                    raise ValueError("Repository requirement configuration exceeds its bound")
                document = json.loads(source)
                if not isinstance(document, dict) or set(document) != {"version", "requirements"} or document["version"] != "1" or not isinstance(document["requirements"], list) or not 1 <= len(document["requirements"]) <= 32:
                    raise ValueError("Expected bounded version 1 requirements document")
                declarations = [RequirementDeclaration.model_validate(r).model_dump() for r in document["requirements"]]
                report.requirement_sources.append({"path": path, "source_revision": revision,
                    "source_hash": hashlib.sha256(source.encode()).hexdigest(), "requirements": declarations,
                    "authority_status": "SUGGESTED", "extraction_method": "repository-configuration-v1"})
            except (ValueError, TypeError, RecursionError):
                report.diagnostics.append({"path": path, "kind": "invalid_requirement_configuration"})
            continue
        if not safe_relative_path(path) or not source_language(path):
            report.diagnostics.append({"path": path[:240], "kind": "unsupported_or_unsafe_path"})
            continue
        if index >= MAX_FILES or len(report.functions) >= MAX_FUNCTIONS:
            report.diagnostics.append({"kind": "analysis_bound", "message": "File/function limit reached."})
            break
        size = len(source.encode("utf-8"))
        if size > MAX_SOURCE_BYTES or total_bytes + size > MAX_TOTAL_BYTES:
            report.diagnostics.append({"path": path, "kind": "source_bound"})
            continue
        total_bytes += size
        digest = hashlib.sha256(source.encode()).hexdigest()
        language = source_language(path)
        try:
            extractor = get_function_extractor(language)
            parsed = await extractor(source, path)
            report.diagnostics.extend({"path": path, **d} for d in parsed.get("diagnostics", []))
            if parsed.get("truncated"):
                report.diagnostics.append({"path": path, "kind": "function_bound"})
            for raw in parsed["functions"]:
                if len(report.functions) >= MAX_FUNCTIONS:
                    report.diagnostics.append({"path": path, "kind": "function_bound"})
                    break
                fid = identifier(repository_id, path, digest, raw["qualified_name"], raw["line"], raw.get("column", 0))
                module_counts = (raw.get("bindings") or {}).get("module")
                raw["structure"]["control_flow"] = analyze_flow(
                    raw.pop("control_statements", None), [p["name"] for p in raw["parameters"]], language=language,
                    annotations={p["name"]: p.get("annotation") for p in raw["parameters"]},
                    imports=raw.get("imports") or {}, module_names=set(module_counts or ()),
                    dynamic_namespace="bindings" in raw and module_counts is None)
                evidence = [PurposeEvidence(
                    id=identifier(fid, i, fact["kind"], fact["line"]), path=path,
                    source_revision=revision, source_hash=digest, **fact,
                ) for i, fact in enumerate(raw.get("facts", []))]
                function = DiscoveredFunction(
                    function_id=fid, repository_id=repository_id, path=path, language=language,
                    source_revision=revision, source_hash=digest, evidence=evidence,
                    end_column=raw.get("end_column"), definition_line=raw.get("definition_line"),
                    **{key: raw[key] for key in ("name", "qualified_name", "line", "end_line", "column", "is_async",
                                                 "parameters", "return_annotation", "calls", "returns", "structure")},
                )
                raw_records[fid] = raw
                report.functions.append(function)
        except (SyntaxError, ValueError, TypeError, RecursionError, MemoryError, UnicodeError, OSError, NotImplementedError) as error:
            report.diagnostics.append({"path": path, "kind": type(error).__name__,
                                       "line": getattr(error, "lineno", None),
                                       "message": "Static extraction unavailable for this source; no task conclusion was made."})
    _resolve_calls(report.functions, raw_records, sources)
    for function in report.functions:
        resolve(function)
    # Bound embedded MongoDB evidence independently of source-file bounds.
    while len(report.model_dump_json().encode()) > MAX_REPORT_BYTES and report.functions:
        report.functions.pop()
        if not any(d.get("kind") == "report_bound" for d in report.diagnostics):
            report.diagnostics.append({"kind": "report_bound"})
    retained = {f.function_id for f in report.functions}
    for function in report.functions:
        function.callers = [caller for caller in function.callers if caller["function_id"] in retained]
        for call in function.calls:
            if call.get("resolved_function_id") and call["resolved_function_id"] not in retained:
                call.update(resolved_function_id=None, resolution=UNRESOLVED,
                            resolution_reason="The target is outside the retained snapshot")
            if call.get("possible_function_ids"):
                kept = [i for i in call["possible_function_ids"] if i in retained]
                if len(kept) != len(call["possible_function_ids"]):
                    call["resolution_reason"] = (call.get("resolution_reason") or "") + \
                        "; some candidates are outside the retained snapshot"
                call["possible_function_ids"] = kept
    if report.diagnostics:
        report.status = "partial" if report.functions else "unavailable"
    return report


async def discover_repository(repo_path, repository_id, revision=None, changed_files=()):
    if not repo_path or not Path(repo_path).is_dir():
        return FunctionDiscovery(status="unavailable", source_revision=revision, diagnostics=[
            {"kind": "source_unavailable", "message": "No repository source snapshot is available."}])
    root = Path(repo_path).resolve()
    paths = set(changed_files)
    if (root / ".samanvaya/requirements.json").is_file():
        paths.add(".samanvaya/requirements.json")
    diagnostics = []
    # Include callers and tests, not just changed files, within a bounded snapshot.
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d.lower() not in EXCLUDED_DIRS and not d.startswith(".") and not (Path(current) / d).is_symlink())
        for name in sorted(files):
            path = (Path(current) / name).relative_to(root).as_posix()
            if source_language(path):
                paths.add(path)
        if len(paths) > MAX_FILES:
            diagnostics.append({"kind": "file_bound", "message": "Repository context truncated to 100 files."})
            break
    sources = {}
    total = 0
    ordered = list(dict.fromkeys([*sorted(changed_files), *sorted(paths - set(changed_files))]))
    for path in ordered[:MAX_FILES]:
        if not safe_relative_path(path) or not (source_language(path) or path == ".samanvaya/requirements.json"):
            diagnostics.append({"path": path[:240], "kind": "unsupported_or_unsafe_path"})
            continue
        absolute = (root / path).resolve()
        if not absolute.is_relative_to(root):
            diagnostics.append({"path": path, "kind": "outside_repository"})
            continue
        try:
            with absolute.open("rb") as handle:
                data = handle.read(MAX_SOURCE_BYTES + 1)
            if len(data) > MAX_SOURCE_BYTES or total + len(data) > MAX_TOTAL_BYTES:
                diagnostics.append({"path": path, "kind": "source_bound"})
                continue
            sources[path] = data.decode("utf-8-sig")
            total += len(data)
        except (OSError, UnicodeError):
            diagnostics.append({"path": path, "kind": "source_unavailable"})
    return await discover_sources(sources, repository_id, revision, diagnostics)
