"""Versioned read-only boundary for authoritative Phase 2 algorithm evidence."""

from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from domain.models.pr_multi_agent import Digest, Label, PRScope, Revision, Text

AlgorithmUnit = Literal["ns", "us", "ms", "s", "ops/s", "bytes", "KiB", "MiB"]


class Phase2Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)

    @field_validator("*", mode="before")
    @classmethod
    def tuple_inputs(cls, value):
        return tuple(value) if isinstance(value, list) else value


class Phase2ContractAuthority(Phase2Contract):

    contract_id: Label | None = None
    contract_revision: Label | None = None
    contract_hash: Digest | None = None
    policy_revision: Label | None = None
    policy_hash: Digest | None = None
    state: Literal["approved", "missing", "revoked", "superseded", "unsupported"]

    @model_validator(mode="after")
    def approved_authority_is_complete(self):
        if self.state == "approved" and any(value is None for value in (
            self.contract_id, self.contract_revision, self.contract_hash, self.policy_revision, self.policy_hash,
        )):
            raise ValueError("Approved Phase 2 authority requires its contract and policy revisions and hashes")
        return self


class Phase2StaticEvidence(Phase2Contract):
    status: Literal["available", "conditional", "unsupported", "unavailable"]
    time_bound: Text | None = None
    space_bound: Text | None = None
    evidence_refs: tuple[Digest, ...] = ()
    assumptions: tuple[Text, ...] = ()


class Phase2CorrectnessEvidence(Phase2Contract):
    status: Literal["passed", "failed", "not_run", "blocked", "unsupported"]
    evidence_refs: tuple[Digest, ...] = ()

    @model_validator(mode="after")
    def completed_correctness_has_evidence(self):
        if self.status in {"passed", "failed"} and not self.evidence_refs:
            raise ValueError("Completed Phase 2 correctness evidence requires source references")
        return self


class Phase2BenchmarkEvidence(Phase2Contract):
    status: Literal["complete", "blocked", "not_run", "incomparable", "unsupported"]
    method_version: Label | None = None
    measurement_digest: Digest | None = None
    baseline_unit: AlgorithmUnit | None = None
    candidate_unit: AlgorithmUnit | None = None
    baseline_value: Annotated[float, Field(strict=True, ge=0)] | None = None
    candidate_value: Annotated[float, Field(strict=True, ge=0)] | None = None
    evidence_refs: tuple[Digest, ...] = ()

    @model_validator(mode="after")
    def completed_measurement_is_comparable_and_complete(self):
        if self.status == "complete":
            if (self.method_version is None or self.measurement_digest is None or not self.evidence_refs
                    or self.baseline_unit is None or self.candidate_unit is None
                    or self.baseline_value is None or self.candidate_value is None):
                raise ValueError("Completed Phase 2 benchmark requires units, measurements, method and evidence")
            if self.baseline_unit != self.candidate_unit:
                raise ValueError("Phase 2 benchmark values with different units are not comparable")
        return self


class Phase2DecisionEvidence(Phase2Contract):
    status: Literal["approved", "unverified", "rejected"]
    winner: Label | None = None
    decision_digest: Digest | None = None
    evidence_refs: tuple[Digest, ...] = ()

    @model_validator(mode="after")
    def winner_matches_decision_state(self):
        if (self.status == "approved") != (self.winner is not None):
            raise ValueError("Only an approved Phase 2 decision may name a winner")
        if self.status == "approved" and (self.decision_digest is None or not self.evidence_refs):
            raise ValueError("Approved Phase 2 decisions require a digest and evidence references")
        return self


class Phase2AlgorithmEvidenceV1(Phase2Contract):
    schema_version: Literal["phase2-algorithm-evidence-v1"]
    org_id: Label
    project_id: Label
    repo_id: Annotated[str, StringConstraints(strict=True, min_length=3, max_length=201)]
    revision: Revision
    report_id: Label
    candidate_id: Label
    source_hash: Digest
    authority: Phase2ContractAuthority
    static: Phase2StaticEvidence
    correctness: Phase2CorrectnessEvidence
    benchmark: Phase2BenchmarkEvidence
    decision: Phase2DecisionEvidence
    current: bool
    provenance: Literal["phase2_persisted", "synthetic_fixture_only"]

    @property
    def has_current_static_facts(self):
        return self.current and self.static.status in {"available", "conditional"} and bool(self.static.evidence_refs)

    @property
    def has_verified_benchmark(self):
        return (self.current and self.authority.state == "approved" and self.correctness.status == "passed"
                and self.benchmark.status == "complete")

    @property
    def has_approved_decision(self):
        return self.has_verified_benchmark and self.decision.status == "approved"


class Phase2AlgorithmEvidenceReader(Protocol):
    """Read-only integration point; Phase 2 owns persistence and result generation."""

    async def read_scoped_results(self, scope: PRScope) -> tuple[Phase2AlgorithmEvidenceV1 | None, ...]:
        """None marks a malformed stored row, which callers must reject."""
        ...


def validate_phase2_record(record, scope: PRScope, *, allow_synthetic=False):
    """Validate persisted identity and reject synthetic data outside controlled tests."""
    typed = record if isinstance(record, Phase2AlgorithmEvidenceV1) else Phase2AlgorithmEvidenceV1.model_validate(record)
    if (typed.org_id != scope.organization_id or typed.project_id != scope.project_id
            or typed.repo_id.casefold() != scope.repository.casefold() or typed.revision != scope.head_sha):
        raise ValueError("Phase 2 evidence does not match the authorized PR scope and revision")
    if not typed.current:
        raise ValueError("Stale Phase 2 evidence cannot enter a current workflow")
    if typed.decision.status == "approved" and not typed.has_approved_decision:
        raise ValueError("Approved Phase 2 decision lacks current authority or verified evidence")
    if typed.provenance == "synthetic_fixture_only" and not allow_synthetic:
        raise ValueError("Synthetic Phase 2 fixtures cannot be treated as persisted evidence")
    return typed
