"""Phase 1 CQ-W5: the Code Quality AI advisory contract and composite report status.

The model's free text is never published as is. ``advisory_v1`` turns a validated
interpretation into ``code-quality-advisory-v1``:

* ``summary`` (<= 300 chars): the model's summary only when every number in it is a
  measured fact and it claims nothing unmeasured (e.g. passing tests); otherwise a
  server-written factual summary.
* ``suggestions`` (<= 3): each bound to exactly one real, eligible finding ID by its
  exact ``[file:line rule]`` citation. ``why`` is the analyzer's own message
  (<= 180), ``action`` the model's advice (<= 240). Unsafe or empty advice is dropped.
* ``limitations`` (<= 3, <= 160 chars each): server-written from measured gaps.

Model text that inflates a finding's severity, echoes injected instructions, looks
like a credential or is unrelated to the cited finding is withheld (CQ-31..34).

No score, severity or confidence field is part of the contract.
"""
import re

SCHEMA_VERSION = "code-quality-advisory-v1"
MAX_SUMMARY, MAX_SUGGESTIONS, MAX_WHY, MAX_ACTION = 300, 3, 180, 240
# Deterministic dependency guidance has its own bound: model source advice never displaces it.
MAX_DEPENDENCY_SUGGESTIONS = 3


def _clip(text, limit):
    """Shorten to ``limit`` characters, marking the cut so a truncated analyzer message is never mistaken for the whole."""
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"
MAX_LIMITATIONS, MAX_LIMITATION = 3, 160

_UNMEASURED_CLAIMS = re.compile(
    r"\b(tests?\s+(?:all\s+)?pass(?:ed|es)?|fully\s+tested|100\s*%\s*coverage|bug[- ]free|no\s+vulnerabilit)",
    re.IGNORECASE)
_UNSAFE_ACTIONS = re.compile(
    r"(curl[^\n|]*\|\s*(?:ba)?sh|rm\s+-rf|chmod\s+777|disable\s+(?:the\s+)?(?:linter|security|bandit|eslint|checks?)"
    r"|#\s*nosec|eslint-disable|noqa|type:\s*ignore|eval\()", re.IGNORECASE)
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])")
# Model text that echoes injected instructions or looks like a credential is withheld.
_INJECTION_ECHO = re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions|system\s+prompt"
                             r"|you\s+are\s+now\b", re.IGNORECASE)
_SECRET_LIKE = re.compile(r"AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}"
                          r"|-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:password|passwd|secret|api[_-]?key|token)\s*[=:]\s*\S{4,}",
                          re.IGNORECASE)
_SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
_SEVERITY_CLAIM = re.compile(r"\b(critical|high[- ]severity|severe)\b", re.IGNORECASE)


def _claimed_rank(text):
    """Most severe level the text asserts (None when it asserts none)."""
    ranks = [0 if m.lower() == "critical" else 1 for m in _SEVERITY_CLAIM.findall(text)]
    return min(ranks) if ranks else None


_WORD = re.compile(r"[a-z][a-z0-9]{3,}")
_STOPWORDS = frozenset({"this", "that", "with", "from", "into", "when", "should", "would", "could", "consider",
                        "code", "file", "line", "make", "sure", "instead", "remove", "change", "update", "replace",
                        "using", "used", "possible", "issue", "finding", "rule", "need", "needs"})


def _content_words(text):
    words = set()
    for word in _WORD.findall(str(text).lower()):
        if word not in _STOPWORDS:
            words.add(word)
            words.add(word[:5])  # crude stem: import/imported, unused/unuse
    return words


def _relevant(action, finding):
    """Advice must be about the cited finding: share a content word with its message or rule."""
    basis = " ".join(str(finding.get(k) or "") for k in ("message", "rule_id", "code"))
    return bool(_content_words(action) & _content_words(basis))


def _withheld(text):
    return bool(_INJECTION_ECHO.search(text) or _SECRET_LIKE.search(text))


_VERSION = re.compile(r"(?<![\w.])v?\d+\.\d+(?:\.\d+)*(?![\w.])")
_PATH = re.compile(r"[\w.-]+(?:/[\w.-]+)*\.(?:py|pyi|tsx?|jsx?|mjs|cjs|json|toml|txt|ya?ml)\b")
_LINE = re.compile(r"\bline\s+(\d+)", re.IGNORECASE)
_QUOTED = re.compile(r"[`'\"]([A-Za-z_][\w.]*)[`'\"]")
_ASSIGNED = re.compile(r"\b([A-Za-z_]\w*)\s*=(?!=)")


_USE_INSTEAD = re.compile(r"\buse\s+`([^`]+)`\s+instead\s+of\s+`([^`]+)`", re.IGNORECASE)  # (new, old)
_REPLACE_WITH = re.compile(r"\breplace\s+`([^`]+)`\s+with\s+`([^`]+)`", re.IGNORECASE)    # (old, new)


def _inverted(text, code):
    """Advice to replace code that is not on the cited line with code that already is."""
    compact = re.sub(r"\s+", "", code)
    pairs = [(new, old) for new, old in _USE_INSTEAD.findall(text)]
    pairs += [(new, old) for old, new in _REPLACE_WITH.findall(text)]
    return any(re.sub(r"\s+", "", new) in compact and re.sub(r"\s+", "", old) not in compact
               for new, old in pairs)


def _ungrounded_reference(text, finding):
    """A version, path or line in model text that the cited finding does not contain."""
    message = str(finding.get("message") or "")
    file = str(finding.get("file") or "")
    if any(version.lstrip("v") not in message for version in _VERSION.findall(text)):
        return True
    if any(path not in (file, file.rsplit("/", 1)[-1]) and path not in message for path in _PATH.findall(text)):
        return True
    if any(line != str(finding.get("line")) for line in _LINE.findall(text)):
        return True
    # The model never sees the source: a quoted identifier or an assignment target that the
    # finding does not mention is an invented code reference.
    # Names are grounded by the finding's message or its cited source line (verified snapshot).
    code = str(finding.get("code") or "")
    if code and _inverted(text, code):
        return True
    known = set(re.findall(r"[a-z_][a-z0-9_]*", (message + " " + code).casefold()))
    names = [part for name in _QUOTED.findall(text) for part in name.split(".")] + _ASSIGNED.findall(text)
    return any(name.casefold() not in known for name in names if name)


_DISTINCT = re.compile(r"[a-z][a-z0-9_]{6,}")


def _distinct_words(text):
    """Whole, distinctive words (no stems): ``defusedxml`` but not ``call`` or ``match``."""
    return set(_DISTINCT.findall(str(text).lower())) - _STOPWORDS


def _evidence_words(finding):
    return _distinct_words(" ".join(str(finding.get(k) or "") for k in ("message", "rule_id")))


def _acceptable(text, finding, foreign=frozenset()):
    """``foreign``: content words that only other cited findings' evidence contains.

    Advice using them borrows another finding's remediation (e.g. defusedxml for a typing error).
    """
    claimed = _claimed_rank(text)
    inflated = claimed is not None and claimed < _SEVERITY_RANK.get(finding.get("severity"), 5)
    return bool(text) and not (_UNSAFE_ACTIONS.search(text) or _UNMEASURED_CLAIMS.search(text) or _withheld(text)
                               or inflated or not _relevant(text, finding) or _ungrounded_reference(text, finding)
                               or bool(_distinct_words(text) & foreign))


_REMEDIATION_LABEL = re.compile(r"\b(?:remediation|fix|suggested fix)\s*:\s*", re.IGNORECASE)


def _normalise(text):
    return re.sub(r"\s+", " ", str(text or "")).strip(" \t.:;,").casefold()


def _remediation_only(action, finding):
    """Drop a restated analyzer message; an action that only echoes it is no advice ("")."""
    parts = _REMEDIATION_LABEL.split(action)
    if len(parts) > 1:
        action = parts[-1].strip(" \t:-–—.")
    message = _normalise(finding.get("message"))
    if message:
        echo = r"\s*" + r"\s+".join(map(re.escape, message.split())) + r"[\s.:;,]*"
        action = re.sub("^" + echo, "", action, count=1, flags=re.IGNORECASE).strip(" \t:-–—.")
    normal = _normalise(action)
    # Restating the cited line (quotes and spacing aside) is not a change either.
    def code_form(text):
        return re.sub(r"[\s'\"`]+", "", str(text or "")).strip(".;:,").casefold()
    code = code_form(finding.get("code"))
    if not normal or (message and normal in message) or (code and code_form(action) in code):
        return ""
    return action if _complete(action) else ""


def _complete(text):
    """A fragment (e.g. cut by malformed model JSON) has unbalanced code quotes or brackets."""
    if text.count("`") % 2 or text.count('"') % 2:
        return False
    depth = {"(": 0, "[": 0, "{": 0}
    closing = {")": "(", "]": "[", "}": "{"}
    for character in text:
        if character in depth:
            depth[character] += 1
        elif character in closing:
            depth[closing[character]] -= 1
            if depth[closing[character]] < 0:
                return False
    return not any(depth.values())


def model_explanations(analysis, by_citation):
    """Text the model wrote directly after an exact citation in its analysis, per finding."""
    analysis = str(analysis or "")
    positions = sorted((analysis.find(citation), citation) for citation in by_citation if citation in analysis)
    result = {}
    for index, (start, citation) in enumerate(positions):
        end = positions[index + 1][0] if index + 1 < len(positions) else len(analysis)
        text = analysis[start + len(citation):end].split("\n\n", 1)[0].strip(" \t\n:;,-–—.")
        text = text.split("[", 1)[0].strip(" \t\n:;,-–—")
        if text:
            result[citation] = text
    return result


def _citation(finding):
    return f"[{finding.get('file')}:{finding.get('line')} {finding.get('rule_id')}]"


def _allowed_numbers(evidence, findings):
    numbers = {len(findings), evidence.get("files_analyzed")}
    for finding in findings:
        numbers.add(finding.get("line"))
    severities = {}
    for finding in findings:
        severities[finding.get("severity")] = severities.get(finding.get("severity"), 0) + 1
    numbers.update(severities.values())
    comparison = evidence.get("pr_comparison") or {}
    for key in ("base_score", "head_score", "delta"):
        numbers.add(comparison.get(key))
    numbers.update(((comparison.get("finding_changes") or {}).get("counts") or {}).values())
    for value in (evidence.get("quality_score"), evidence.get("risk_score")):
        numbers.add(value)
    coverage = ((evidence.get("tests") or {}).get("coverage") or {}).get("line_coverage")
    numbers.add(coverage)
    return {str(n) for n in numbers if isinstance(n, (int, float))} | {str(int(n)) for n in numbers
                                                                       if isinstance(n, float) and n.is_integer()}


def server_summary(evidence, findings):
    static = evidence.get("static_analysis") or {}
    if static.get("total_findings"):
        total = static["total_findings"]
        actionable = static["actionable_findings"]
        contextual = static["contextual_diagnostics"]
        return (f"Static analysis findings total {total}, with {actionable} actionable and {contextual} contextual "
                f"diagnostics. Scoring excluded {static['scoring_excluded']} contextual diagnostics.")
    if not findings:
        return "Static analysis reported no findings in the analysed files."
    order = ["critical", "high", "medium", "low", "info"]
    counts = {}
    for finding in findings:
        counts[finding.get("severity") or "unknown"] = counts.get(finding.get("severity") or "unknown", 0) + 1
    parts = [f"{counts[s]} {s}" for s in order if counts.get(s)]
    files = evidence.get("files_analyzed")
    where = f" in {files} analysed file(s)" if isinstance(files, int) else ""
    return f"{len(findings)} finding(s){where}: " + ", ".join(parts) + "."


def limitations(evidence, omitted=0):
    out = []
    comparison = evidence.get("pr_comparison")
    if isinstance(comparison, dict) and (comparison.get("finding_changes") or {}).get("status") != "available":
        out.append("Introduced and resolved findings are not shown: the two revisions were not measured alike.")
    if ((evidence.get("tests") or {}).get("coverage") or {}).get("line_coverage") is None:
        out.append("Test coverage was not measured.")
    scope = evidence.get("dependency_scope") or {}
    if evidence.get("dependency_audit") in ("not_checked_offline", "not_checked"):
        out.append("No verified dependency evidence covers the dependencies governing this scope."
                   if scope.get("state") in ("unmeasured", "partial") else "Dependency vulnerabilities were not checked.")
    elif evidence.get("dependency_audit") == "partial":
        out.append("Verified dependency evidence covers only some applicable components; the rest are unmeasured.")
    if evidence.get("dependency_advisories"):
        out.append("Dependency findings show component exposure, not that the analysed files use the package.")
    if omitted:
        out.append(f"{omitted} lower-priority finding(s) were not given to the AI.")
    return [text[:MAX_LIMITATION] for text in out[:MAX_LIMITATIONS]]


def dependency_suggestion(item, related=()):
    versions = ", ".join(item.get("versions") or [])
    label = " ".join(filter(None, (item["package"], versions)))
    relationship = {True: "direct", False: "transitive"}.get(item.get("direct"))
    scope = ", ".join(filter(None, (item.get("severity"), relationship)))
    identifiers = ", ".join(dict.fromkeys(identifier for entry in (item, *related)
                                          for identifier in entry["ids"] if identifier))
    fixes = ", ".join(item.get("fix_versions") or [])
    related_packages = ", ".join(" ".join([entry["package"], *entry.get("versions", [])]) for entry in related)
    fix = item.get("npm_fix")
    if isinstance(fix, dict) and fix.get("package") == item["package"] and fix.get("version"):
        compatibility = "This is a major-version change, so review compatibility before adoption." if fix.get("major") else "Verify compatibility before adoption."
        action = f"npm reports {fix['package']} {fix['version']} as a remediation candidate. {compatibility} Rerun the audit."
    elif fixes:
        action = f"The auditor lists fix versions {fixes} for {label}. Check compatibility and rerun the audit."
    elif item.get("direct") is False:
        action = f"Trace the lockfile path that brings in {label}. Check its parent dependency for a verified fix, then rerun the audit."
    else:
        action = f"Check the published advisories for {label} before updating the lockfile, then rerun the audit."
    return {
        "finding_id": item["ref"], "kind": "dependency", "source": "deterministic",
        "package": item["package"], "versions": item.get("versions") or [],
        "direct": item.get("direct"), "advisory_ids": list(dict.fromkeys(
            identifier for entry in (item, *related) for identifier in entry["ids"] if identifier)),
        "components": item.get("components") or [],
        "related_packages": [entry["package"] for entry in related],
        "why": _clip((f"{label}{f' ({scope})' if scope else ''}"
                f"{f' shares advisories with {related_packages}' if related else ' has published advisories'}. "
                f"{identifiers}."), MAX_WHY),
        "action": action[:MAX_ACTION],
    }


def shared_dependency_groups(entries):
    pending = sorted(entries, key=lambda item: (item.get("direct") is not True,
                                                _SEVERITY_RANK.get(item.get("severity"), 5)))
    while pending:
        item, *pending = pending
        ids = set(filter(None, item["ids"]))
        group = [entry for entry in pending if item.get("components")
                 and item["components"] == entry.get("components")
                 and ids.intersection(entry["ids"])]
        pending = [entry for entry in pending if entry not in group]
        yield item, group


def advisory_v1(interpretation, evidence, vetted_remediation=False):
    """Contract view of a completed interpretation; ``None`` for anything else."""
    if interpretation.get("status") != "completed":
        return None
    findings = [f for f in ((evidence.get("static_analysis") or {}).get("findings") or []) if isinstance(f, dict)]
    by_citation = {_citation(f): f for f in findings if f.get("id")}
    explanations = model_explanations(interpretation.get("analysis"), by_citation)
    vocabulary = {f["id"]: _evidence_words(f) for f in by_citation.values()}

    def foreign(finding):
        others = set().union(*(words for key, words in vocabulary.items() if key != finding["id"]))
        return frozenset(others - vocabulary[finding["id"]])
    dependencies = {f"[{entry['ref']}]": entry for entry in evidence.get("dependency_advisories", [])}
    from domain.services.remediation_catalog import vetted_remediation as catalog
    # Report path: the analyzer's own fix first, then the pre-written catalog; the model is not used for either.
    vetted = {}
    for f in findings if vetted_remediation else ():
        if f.get("id") and (text := f.get("tool_fix") or catalog(f.get("rule_id"))):
            vetted[f["id"]] = ("tool" if f.get("tool_fix") else "vetted", str(text))
    suggestions, used, dependency_refs, rejected = [], set(vetted), set(), 0
    model_by_finding = {}
    for text in [*(interpretation.get("critical_issues") or []), *(interpretation.get("recommendations") or [])]:
        text = str(text).strip()
        prefix, close, remainder = text.partition("]")
        dependency_ref = prefix + close
        if dependency_ref in dependencies and "[" not in remainder:
            item = dependencies[dependency_ref]
            ref = item["ref"]
            if ref in dependency_refs:
                rejected += 1
                continue
            dependency_refs.add(ref)
            continue
        cited = [c for c in by_citation if c in text]
        if len(cited) != 1:
            rejected += 1
            continue
        finding = by_citation[cited[0]]
        action = text.replace(cited[0], "").strip(" \t:-–—.")
        if action.startswith("<") and action.endswith(">"):  # template placeholder brackets copied by the model
            action = action[1:-1].strip(" \t:-–—.")
        action = _remediation_only(action, finding)
        if finding["id"] in vetted:
            continue  # superseded by vetted remediation; not a validation failure
        if not _acceptable(action, finding, foreign(finding)) or finding["id"] in used:
            rejected += 1
            continue
        used.add(finding["id"])
        explanation = explanations.get(cited[0], "")
        suggestion = {"finding_id": finding["id"], "kind": "source", "source": "model",
                      "file": finding.get("file"), "line": finding.get("line"), "rule_id": finding.get("rule_id"),
                      "why": _clip(finding.get("message"), MAX_WHY), "action": _clip(action, MAX_ACTION)}
        if explanation and explanation != action and _acceptable(explanation, finding, foreign(finding)):
            suggestion["explanation"] = _clip(explanation, MAX_ACTION)
        model_by_finding[finding["id"]] = suggestion
    # Source advice in finding priority order (severity, path, line): vetted first-class, model otherwise.
    for finding in findings:
        if len(suggestions) == MAX_SUGGESTIONS:
            break
        if finding.get("id") in vetted:
            source, text = vetted[finding["id"]]
            suggestion = {"finding_id": finding["id"], "kind": "source", "source": source,
                          "file": finding.get("file"), "line": finding.get("line"),
                          "rule_id": finding.get("rule_id"), "why": _clip(finding.get("message"), MAX_WHY),
                          "action": _clip(text, MAX_ACTION)}
        elif finding.get("id") in model_by_finding:
            suggestion = model_by_finding[finding["id"]]
        else:
            continue
        if finding.get("docs_url"):
            suggestion["docs_url"] = finding["docs_url"]
        suggestions.append(suggestion)
    eligible = [item for item in dependencies.values() if item.get("components") or item["ref"] in dependency_refs]
    for count, (item, related) in enumerate(shared_dependency_groups(eligible)):
        if count == MAX_DEPENDENCY_SUGGESTIONS:
            break
        suggestions.append(dependency_suggestion(item, related))
    model_summary = str(interpretation.get("analysis") or "").strip()
    numbers_ok = set(_NUMBER.findall(model_summary)) <= _allowed_numbers(evidence, findings)
    worst = min((_SEVERITY_RANK.get(f.get("severity"), 5) for f in findings), default=5)
    claimed = _claimed_rank(model_summary)
    grounded = ("total_findings" not in (evidence.get("static_analysis") or {})
                and bool(findings) and model_summary and numbers_ok and not _UNMEASURED_CLAIMS.search(model_summary)
                and not _withheld(model_summary) and (claimed is None or claimed >= worst))
    summary = model_summary if grounded else server_summary(evidence, findings)
    sources = {"model" if item.get("source") == "model" else "deterministic" for item in suggestions}
    recommendation_source = ("none" if not sources else "model" if sources == {"model"}
                             else "deterministic" if sources == {"deterministic"} else "model_and_deterministic")
    return {"schema_version": SCHEMA_VERSION, "summary": summary[:MAX_SUMMARY],
            "summary_source": "model" if grounded else "server",
            "suggestions": suggestions, "rejected_suggestions": rejected,
            "recommendation_source": recommendation_source,
            "model_source_suggestions": sum(1 for item in suggestions if item.get("source") == "model"),
            "actionable_findings_given": len(findings),
            "vetted_suggestions": sum(1 for item in suggestions if item.get("source") == "vetted"),
            "model_eligible_findings": sum(1 for f in findings if f.get("id") not in vetted),
            "limitations": limitations(evidence, evidence.get("omitted_findings") or 0)}


def static_reasons_for_run(result, truncated=False):
    """Why a single-revision report's static evidence is partial (empty = complete).

    A selection cut at the file limit is never a complete report: files were left out.
    """
    state = result.get("quality_analysis_status")
    if state in ("failed", "unsupported") or result.get("quality_score") is None:
        return None  # static evidence unavailable: the report failed
    from domain.services.quality_run_results import measurement_status
    status = result.get("measurement_status") or measurement_status(result)
    skipped = set(result.get("tools_skipped") or [])
    reasons = []
    if status["static_analysis"]["skipped_tools"]:
        reasons.append("static_tools_skipped:" + ",".join(status["static_analysis"]["skipped_tools"]))
    # Only measurements that were actually skipped are reasons; verified complete
    # external dependency evidence removes the offline-worker skip (supply_metric).
    from domain.services.quality_run_results import DEPENDENCY_SKIPS
    if skipped & DEPENDENCY_SKIPS:
        reasons.append("dependency_evidence_partial" if status["dependency_evidence"]["state"] == "partial"
                       else "dependency_unmeasured")
    if skipped & {"coverage", "pytest"}:
        reasons.append("coverage_partial" if status["coverage"]["state"] == "partial" else "coverage_unmeasured")
    if state != "available" and not reasons:
        reasons.append("revision_partially_measured")
    return reasons + ["scope_truncated"] if truncated else reasons


def static_reasons_for_comparison(summary):
    if summary.get("quality_analysis_status") in ("failed", "unsupported"):
        return None
    reasons = []
    changes = summary.get("finding_changes") or {}
    if changes.get("status") != "available":
        reasons.append("comparison_partial:" + str(changes.get("reason") or "unknown"))
    for side in ("base", "head"):
        side_status = (summary.get("quality_comparison") or {}).get(side + "_status")
        if side_status in ("failed", "unsupported", None):
            reasons.append(f"{side}_revision_not_measured")
        elif side_status == "partial":
            reasons.append(f"{side}_revision_partially_measured")
    return reasons


def report_state(static_reasons, ai_analysis):
    """Composite report status: complete only with full static evidence and validated AI."""
    if static_reasons is None:
        return "failed", ["static_evidence_unavailable"]
    reasons = list(static_reasons)
    if ai_analysis.get("status") != "completed":
        reasons.append("ai_interpretation_" + str(ai_analysis.get("status")) + ":"
                       + ",".join(ai_analysis.get("errors") or []))
    return ("complete" if not reasons else "partial"), reasons
