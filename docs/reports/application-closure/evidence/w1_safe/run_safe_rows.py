"""Closure W1 evidence: run the mapped tests for AL-21, AL-22 and AL2-SAFE-01..06.

Usage: python run_safe_rows.py <backend_dir> <out_json>

Uses the same resolver and rules as evidence/w1_core/run_core_rows.py: every name
must resolve to one file and every test must run and pass; a skip fails the row.
AL2-SAFE-03 runs real containers, so this must run with Docker available and
SAMANVAYA_DOCKER_BENCHMARK_TESTS=1 (otherwise its tests skip and the row fails).
"""

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "w1_core"))
from run_core_rows import main  # noqa: E402

ROWS = {
    "AL-21": ["test_approval_unblocks_same_revision_without_replaying_a_duplicate",
              "test_approval_queues_new_revision_without_mutating_original",
              "test_duplicate_delivery_and_concurrent_claim_do_not_duplicate_benchmarks",
              "test_benchmark_retry_of_the_same_evidence_does_not_call_the_model_again",
              "test_changed_datasets_or_source_cannot_reuse_approved_validation"],
    "AL-22": ["test_contracts_and_runs_do_not_cross_organization_boundaries",
              "test_function_contract_approval_from_a_different_current_organization_is_not_resolved",
              "test_requirement_approval_from_a_different_current_organization_is_not_enforced",
              "test_stale_fingerprint_and_superseded_revision_never_enforced",
              "test_revoke_preserves_approval_but_removes_authority",
              "test_review_independence_and_stale_fingerprint"],
    "AL2-SAFE-01": ["test_no_model_request_carries_source_or_injected_text",
                    "test_attacker_shaped_model_answers_are_rejected",
                    "test_benchmark_explanation_prompt_carries_no_source",
                    "test_rejects_new_factual_claims",
                    "test_valid_advice_and_unknown_reference",
                    "test_exact_reference_with_false_observation_or_unrelated_action",
                    "test_too_many_candidates_and_entrypoint_injection"],
    "AL2-SAFE-02": ["test_foreign_run_is_indistinguishable_from_a_missing_run",
                    "test_foreign_run_looks_exactly_like_a_missing_run",
                    "test_foreign_project_is_indistinguishable_from_a_missing_project",
                    "test_missing_user_org_cannot_access_tenant_evidence",
                    "test_project_authorization_on_all_evidence_paths",
                    "test_benchmark_retry_of_another_organisations_run_is_not_found",
                    "test_pr_retry_for_another_organisation_is_not_found",
                    "test_reuse_is_scoped_to_one_tenant",
                    "test_legacy_recommendation_route_cannot_bypass_algorithm_organization_scope",
                    "test_mapped_algorithm_history_needs_no_manual_project_id_and_stays_tenant_scoped"],
    "AL2-SAFE-03": ["test_python_probe_finds_the_boundary_closed",
                    "test_node_probe_finds_the_boundary_closed",
                    "test_a_memory_blow_up_ends_the_run_not_the_host",
                    "test_security_flags_stdin_fixed_image_and_schema",
                    "test_timeout_kills_client_and_force_removes_container",
                    "test_cancellation_force_removes_container_and_propagates",
                    "test_unknown_fields_cannot_select_image_or_reach_worker",
                    "test_the_parser_process_gets_no_server_secrets",
                    "test_trusted_sorting_fixtures_inside_docker_only",
                    "test_every_sample_is_validated_inside_docker"],
    "AL2-SAFE-04": ["test_expired_lease_fails_without_replay",
                    "test_cancel_while_queued_releases_lease",
                    "test_cancel_queued_duplicate_does_not_fail_running_owner",
                    "test_cancellation_releases_existing_benchmark_lease",
                    "test_execute_terminal_failures_release_lease",
                    "test_new_head_gets_new_analysis_and_stale_run_never_publishes",
                    "test_head_change_while_worker_runs_retains_history_without_recommendation",
                    "test_pr_retry_drops_an_advisory_whose_revision_changed_during_inference",
                    "test_worker_failures_are_terminal_and_do_not_create_replacement_recommendations"],
    "AL2-SAFE-05": ["test_execution_and_ai_drafts_are_off_by_default",
                    "test_no_application_code_switches_execution_on",
                    "test_starting_a_run_fails_closed_while_execution_is_off",
                    "test_a_policy_write_needs_an_engineering_role",
                    "test_only_an_independent_lead_or_pm_approves_a_contract",
                    "test_only_an_independent_lead_or_pm_approves_a_requirement_source",
                    "test_an_approver_cannot_approve_their_own_proposal",
                    "test_untrusted_binding_with_a_declared_git_label_does_not_enable_execution",
                    "test_global_execution_flag_is_preserved"],
    "AL2-SAFE-06": ["test_source_is_stored_only_where_it_must_execute_and_no_read_returns_it",
                    "test_no_model_request_carries_source_or_injected_text",
                    "test_no_source_or_user_text_in_advisory_context",
                    "test_retrieval_scopes_completed_workload_and_history_redacts_sources",
                    "test_developer_start_background_execution_get_and_history_contract"],
}

if __name__ == "__main__":
    if os.environ.get("SAMANVAYA_DOCKER_BENCHMARK_TESTS") != "1":
        sys.exit("Set SAMANVAYA_DOCKER_BENCHMARK_TESTS=1 with Docker available; AL2-SAFE-03 runs real containers")
    sys.exit(main(sys.argv[1], sys.argv[2], ROWS, "w1-safe-row-runner-v1"))
