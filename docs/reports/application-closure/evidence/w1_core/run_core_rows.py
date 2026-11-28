"""Closure W1 evidence: run the mapped tests for each U-mode AL / AL2-CORE row.

Usage: python run_core_rows.py <backend_dir> <out_json>

Each row names test functions. The runner resolves every name to exactly one test
file (a missing or ambiguous name fails the row), runs that row's tests in one
pytest process with a JUnit report, and records passed / failed / skipped counts.
A row passes only if every mapped test ran and passed with none skipped.
"""

import json
import pathlib
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROWS = {
    "AL-12": ["test_missing_contract_preserves_static_findings_without_execution",
              "test_global_execution_flag_is_preserved",
              "test_ollama_unavailability_does_not_block_deterministic_workflow",
              "test_a_new_function_with_execution_disabled_is_static_only"],
    "AL-13": ["test_unapproved_or_candidate_controlled_contract_cannot_trigger_execution",
              "test_missing_and_proposed_contracts_do_not_execute_or_establish_compatibility",
              "test_changed_datasets_or_source_cannot_reuse_approved_validation",
              "test_approval_does_not_resume_stale_pr"],
    "AL-14": ["test_mode_a_function_without_a_predecessor_is_analysed_not_marked_unsupported",
              "test_new_or_renamed_function_has_no_assumed_previous_implementation"],
    "AL-15": ["test_python_javascript_typescript_previous_current_identification",
              "test_matching_signatures_need_actual_behavioral_evidence_and_complete_coverage",
              "test_relationships_use_revision_identity_and_context_without_certifying_replacement"],
    "AL-16": ["test_mode_c_pairs_two_declarations_referenced_by_one_static_assertion",
              "test_shared_assertion_does_not_turn_test_support_into_an_alternative",
              "test_python_only_directly_compared_calls_become_mode_c",
              "test_javascript_only_directly_compared_calls_become_mode_c"],
    "AL-17": ["test_correctness_failure_prevents_any_superiority_claim",
              "test_incorrect_fastest_never_wins_and_only_valid_has_no_speed_claim",
              "test_a_forbidden_mutation_is_a_correctness_failure",
              "test_a_faster_mutating_candidate_cannot_win",
              "test_data_only_invocation_checks"],
    "AL-20": ["test_incompatible_or_absent_methodology_never_compares",
              "test_historical_measurements_cannot_fill_missing_current_evidence",
              "test_historical_missing_measurements_are_not_upgraded_to_pass",
              "test_new_protocol_cannot_be_silently_downgraded"],
    "AL2-CORE-01": ["test_a_resolved_helper_is_costed_from_its_body",
                    "test_calls_a_summary_cannot_justify_abstain",
                    "test_an_unresolved_free_name_is_not_treated_as_allocation_free",
                    "test_discovery_flow_and_complexity_never_execute_the_source",
                    "test_the_parser_process_gets_no_server_secrets"],
    "AL2-CORE-02": ["test_renaming_and_misleading_comments_do_not_change_purpose",
                    "test_method_names_alone_do_not_establish_behaviour",
                    "test_a_constant_plain_function_is_a_helper_rather_than_an_algorithm"],
    "AL2-CORE-03": ["test_a_whole_repository_scope_is_pinned_and_complete",
                    "test_a_selected_directory_is_analysed_first_and_reported",
                    "test_a_file_bound_truncation_is_reported_and_marks_coverage_incomplete",
                    "test_an_oversized_source_is_reported_not_silently_dropped",
                    "test_selected_files_expands_directories_with_or_without_trailing_slash",
                    "test_the_pr_flow_prioritises_changed_files_and_reports_coverage"],
    "AL2-CORE-04": ["test_python_only_directly_compared_calls_become_mode_c",
                    "test_mode_c_pairs_two_declarations_referenced_by_one_static_assertion",
                    "test_provisional_relationship_endpoint_and_history_are_read_only"],
    "AL2-CORE-05": ["test_approved_new_function_uses_one_candidate_without_comparison",
                    "test_an_approved_new_function_is_measured_alone_with_no_competitor_or_winner",
                    "test_a_new_function_without_an_approved_contract_is_static_only",
                    "test_one_eligible_candidate_never_implies_multiple_eligible_or_comparative_superiority"],
    "AL2-CORE-06": ["test_new_head_gets_new_analysis_and_stale_run_never_publishes",
                    "test_head_change_while_worker_runs_retains_history_without_recommendation",
                    "test_historical_report_is_immutable_and_new_revision_is_a_new_job",
                    "test_approval_does_not_resume_stale_pr"],
    "AL2-CORE-07": ["test_two_implementations_agreeing_on_a_wrong_answer_are_both_rejected",
                    "test_both_wrong_yields_no_eligible_implementation_and_no_winner"],
    "AL2-CORE-08": ["test_seeded_inputs_are_reproducible_and_identical_in_python_and_node",
                    "test_a_different_seed_changes_the_input",
                    "test_input_generation_is_deterministic_and_distributions_preserve_multiset",
                    "test_ai_draft_is_not_approval_or_execution",
                    "test_ai_draft_without_external_oracle_abstains"],
    "AL2-CORE-09": ["test_unknown_threshold_does_not_invent_constraints_or_block_time",
                    "test_explicit_unresolved_relationships_are_conflicts",
                    "test_conflicting_authorized_requirements_skip_automatic_execution",
                    "test_outdated_pr_and_historical_benchmarks_do_not_establish_limits"],
    "AL2-CORE-10": ["test_declared_units_convert_exactly_to_the_canonical_unit",
                    "test_mismatched_or_ambiguous_units_are_rejected",
                    "test_policy_constraints_stay_canonical_only",
                    "test_a_millisecond_budget_fails_a_slower_observation",
                    "test_a_millisecond_budget_passes_a_faster_observation",
                    "test_a_mebibyte_budget_is_evaluated_in_bytes_at_the_boundary",
                    "test_an_rss_budget_in_mebibytes_is_not_satisfied_by_memray_evidence",
                    "test_established_memory_budget_with_wrong_or_missing_evidence_is_unverified"],
    "AL2-CORE-11": ["test_all_fail_and_fail_plus_unverified_are_distinct",
                    "test_conflict_and_correctness_failure_remain_independent_findings",
                    "test_correctness_failure_is_contract_wide_even_outside_policy_required_subset"],
    "AL2-CORE-12": ["test_no_policy_objective_means_tradeoffs_not_legacy_request_time_objective",
                    "test_a_speed_memory_tradeoff_keeps_both_options_and_names_no_winner",
                    "test_one_option_dominating_the_rest_is_still_not_a_winner",
                    "test_a_time_difference_within_the_practical_threshold_is_a_tie",
                    "test_equal_options_do_not_dominate_each_other",
                    "test_dominance_is_not_assessed_without_comparable_stable_evidence",
                    "test_memory_winner_can_be_slower"],
    "AL2-CORE-13": ["test_unstable_timings_are_inconclusive",
                    "test_known_growth_held_out"],
    "AL2-CORE-14": ["test_reevaluation_preserves_evidence_original_decision_and_legacy_recommendation",
                    "test_new_explanation_never_selects_legacy_winner_or_model_invented_facts",
                    "test_historical_winner_never_overrides_current_passing_evidence"],
    "AL2-CORE-15": ["test_benchmark_retry_runs_only_the_model_and_keeps_the_measurement",
                    "test_benchmark_retry_of_the_same_evidence_does_not_call_the_model_again",
                    "test_benchmark_retry_waits_for_deterministic_execution",
                    "test_pr_retry_on_the_current_revision_publishes_only_an_advisory",
                    "test_pr_retry_for_a_historical_revision_is_refused_before_the_model",
                    "test_pr_retry_after_a_new_approval_is_refused",
                    "test_pr_retry_drops_an_advisory_whose_revision_changed_during_inference",
                    "test_pr_retry_when_freshness_cannot_be_verified_is_unavailable"],
    "AL2-CORE-16": ["test_forged_approval_fields_rejected_and_self_approval_denied",
                    "test_contract_approval_is_independent_role_scoped_atomic_and_immutable",
                    "test_review_independence_and_stale_fingerprint",
                    "test_api_rejects_forged_authority_before_execution"],
}


def resolve(tests_dir, name):
    pattern = re.compile(rf"^\s*(async\s+)?def {re.escape(name)}\(", re.M)
    hits = [p for p in sorted(tests_dir.glob("test_*.py")) if pattern.search(p.read_text(encoding="utf-8"))]
    return hits


def main(backend, out, rows=None, method="w1-core-row-runner-v1"):
    backend = pathlib.Path(backend)
    tests_dir = backend / "tests"
    report = {"method": method, "rows": {}}
    for row, names in (rows or ROWS).items():
        selectors, problems = [], []
        for name in names:
            hits = resolve(tests_dir, name)
            if len(hits) != 1:
                problems.append({"test": name, "files": [h.name for h in hits]})
            else:
                selectors.append(f"tests/{hits[0].name}::{name}")
        counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
        if selectors:
            with tempfile.TemporaryDirectory() as tmp:
                junit = pathlib.Path(tmp) / "r.xml"
                subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-W", "ignore",
                                f"--junitxml={junit}", *selectors], cwd=backend, capture_output=True, text=True)
                suite = ET.parse(junit).getroot()
                for case in suite.iter("testcase"):
                    kinds = {child.tag for child in case}
                    key = "failed" if "failure" in kinds else "errors" if "error" in kinds else "skipped" if "skipped" in kinds else "passed"
                    counts[key] += 1
        status = "PASS" if not problems and counts["passed"] and not (counts["failed"] or counts["errors"] or counts["skipped"]) else "FAIL"
        report["rows"][row] = {"status": status, "selectors": selectors, "unresolved": problems, **counts}
    pathlib.Path(out).write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({r: v["status"] + f" {v['passed']}p/{v['failed']}f/{v['skipped']}s/{v['errors']}e"
                      + (f" unresolved={v['unresolved']}" if v["unresolved"] else "") for r, v in report["rows"].items()}, indent=1))
    return 0 if all(v["status"] == "PASS" for v in report["rows"].values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
