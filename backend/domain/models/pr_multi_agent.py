"""Internal PR workflow v1 contracts. Observations and model statements have distinct authority."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_serializer, model_validator

MAX_TEXT_LENGTH = 800
Text = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=MAX_TEXT_LENGTH)]
Label = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Revision = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
Value = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)] | Annotated[bool, Field(strict=True)] | Text
Specialist = Literal["code_analysis", "security_analysis", "algorithm_analysis", "qa_analysis", "cicd_analysis", "devops_analysis"]
DURABLE_STAGES: tuple[Specialist, ...] = (
    "code_analysis", "security_analysis", "algorithm_analysis", "qa_analysis", "cicd_analysis", "devops_analysis",
)
OPTIONAL_STAGE_MARKERS = {
    "security_analysis": "security_verified_finding",
    "algorithm_analysis": "algorithm_verified_decision",
    "cicd_analysis": "ci_verified_artifact",
    "devops_analysis": "release_manifest_digest",
}


def applicable_stages(metrics):
    return tuple(stage for stage in DURABLE_STAGES
                 if stage not in OPTIONAL_STAGE_MARKERS or OPTIONAL_STAGE_MARKERS[stage] in metrics)
AssertionStatus = Literal["SUPPORTED", "PROPOSED", "UNSUPPORTED", "CONFLICTING"]
ReportStatus = Literal["COLLABORATIVE_ADVISORY", "PARTIAL_COLLABORATIVE_ADVISORY", "PARTIAL_SINGLE_SPECIALIST_ADVISORY",
                       "INSUFFICIENT_EVIDENCE", "FAILED", "STALE_ADVISORY"]
Collaboration = Literal["MULTI_SPECIALIST", "TWO_SPECIALIST", "SINGLE_SPECIALIST", "NONE"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class ManualPRRequest(Contract):
    project_id: Label
    pr_number: Annotated[int, Field(strict=True, ge=1)]
    expected_head_sha: Revision | None = None


class PRScope(Contract):
    owner_id: Label
    organization_id: Label
    project_id: Label
    repository: Annotated[str, StringConstraints(strict=True, min_length=3, max_length=201)]
    pr_number: int
    head_sha: Revision
    base_sha: Revision


class EvidenceReference(Contract):
    evidence_id: Digest
    scope: PRScope
    kind: Literal["STATIC_SOURCE", "CI_SUBMISSION", "ALGORITHM_DECISION", "RELEASE_REVISION", "DEPENDENCY_RECEIPT"]
    source_reference: Text
    content_sha256: Digest
    method: Literal["github-blob-and-static-discovery-v1", "scoped-ci-submission-v1", "scoped-algorithm-decision-v1", "scoped-release-revision-v1", "scoped-dependency-receipt-v1"]
    verification_scope: Literal["SOURCE_IDENTITY_AND_BYTES", "LOCAL_RECORDED_SUBMISSION", "APPROVED_CONTRACT_BENCHMARK", "VERIFIED_RELEASE_MANIFEST", "VERIFIED_DEPENDENCY_RECEIPT"]


class FactIdentity(Contract):
    subject: Text
    revision: Revision
    measurement_scope: Text
    measurement_type: Label
    unit: Label


class Observation(Contract):
    observation_id: Digest
    evidence_id: Digest
    subject: Text
    metric: Label
    value: Value
    status: Literal["OBSERVED"] = "OBSERVED"
    fact: FactIdentity | None = None

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        data = handler(self)
        if self.fact is None:
            data.pop("fact", None)
        return data


class PRSnapshot(Contract):
    schema_version: Literal["pr-evidence-v1"] = "pr-evidence-v1"
    snapshot_id: Digest
    scope: PRScope
    references: Annotated[tuple[EvidenceReference, ...], Field(max_length=10)]
    observations: Annotated[tuple[Observation, ...], Field(max_length=64)]
    limitations: Annotated[tuple[Text, ...], Field(max_length=32)] = ()

    def stage_evidence_ids(self, stage: Specialist) -> set[str]:
        marker = OPTIONAL_STAGE_MARKERS.get(stage)
        return {row.evidence_id for row in self.observations if row.metric == marker}

    def stages(self) -> tuple[Specialist, ...]:
        return applicable_stages({row.metric for row in self.observations})

    @model_validator(mode="after")
    def consistent_scope(self):
        refs = {ref.evidence_id for ref in self.references}
        if len(refs) != len(self.references) or any(ref.scope != self.scope for ref in self.references):
            raise ValueError("Evidence references must be unique and share the pinned scope")
        if any(observation.evidence_id not in refs for observation in self.observations):
            raise ValueError("Observations must reference snapshot evidence")
        kinds = {ref.evidence_id: ref.kind for ref in self.references}
        markers = {"security_verified_finding": "STATIC_SOURCE",
                   "algorithm_verified_decision": "ALGORITHM_DECISION",
                   "ci_verified_artifact": "CI_SUBMISSION", "release_manifest_digest": "RELEASE_REVISION"}
        if any(row.metric in markers and kinds[row.evidence_id] != markers[row.metric] for row in self.observations):
            raise ValueError("Specialist evidence marker has the wrong source kind")
        if any(row.fact and (row.fact.revision not in {self.scope.head_sha, self.scope.base_sha}
                             or row.fact.measurement_type != row.metric) for row in self.observations):
            raise ValueError("Fact identity must match its measurement and pinned revisions")
        if len({item.observation_id for item in self.observations}) != len(self.observations):
            raise ValueError("Observation identities must be unique")
        return self


class ClaimDraft(Contract):
    kind: Literal["OBSERVATION", "INTERPRETATION"]
    statement: Text
    topic: Label
    position: Literal["AFFIRM", "DENY", "NEUTRAL"] = "NEUTRAL"
    evidence_refs: Annotated[tuple[Digest, ...], Field(max_length=8)] = ()
    observation_id: Digest | None = None
    asserted_value: Value | None = None

    @field_validator("evidence_refs", mode="before")
    @classmethod
    def reference_array(cls, value):
        return tuple(value) if isinstance(value, list) else value


class SpecialistReply(Contract):
    schema_version: Literal["pr-specialist-v1"] = "pr-specialist-v1"
    summary: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=2400, strip_whitespace=True)]
    claims: Annotated[tuple[ClaimDraft, ...], Field(max_length=12)]
    limitations: Annotated[tuple[Text, ...], Field(max_length=8)] = ()

    @field_validator("claims", "limitations", mode="before")
    @classmethod
    def arrays(cls, value):
        return tuple(value) if isinstance(value, list) else value


class AgentOutcome(Contract):
    specialist: Specialist
    status: Literal["SUCCEEDED", "FAILED", "TIMED_OUT", "SKIPPED"]
    summary: str | None = None
    claims: tuple[ClaimDraft, ...] = ()
    limitations: tuple[Text, ...] = ()
    error_code: Label | None = None
    consumed_outputs: tuple[Specialist, ...] = ()
    consumed_claim_ids: tuple[Label, ...] = ()
    model: Label | None = None
    latency_ms: Annotated[int, Field(strict=True, ge=0, le=900_000)] | None = None
    method: Literal["pr-specialist-v1"] = "pr-specialist-v1"


class AssessedClaim(Contract):
    claim_id: Label
    specialist: Specialist
    draft: ClaimDraft
    statement_status: Literal["ADVISORY"] = "ADVISORY"
    assertion_status: AssertionStatus
    supported_conclusion: str | None = None
    reason: Label
    conflicts_with: tuple[Label, ...] = ()
    corroborating_claim_ids: tuple[Label, ...] = ()
    corroborating_specialists: tuple[Specialist, ...] = ()


class SpecialistView(Contract):
    specialist: Specialist
    snapshot_id: Digest
    scope: PRScope
    references: tuple[EvidenceReference, ...]
    observations: tuple[Observation, ...]
    prior_outcomes: tuple[AgentOutcome, ...] = ()
    handoff_claims: tuple[AssessedClaim, ...] = ()
    handoff_authority: Literal["ADVISORY_NOT_INDEPENDENT_EVIDENCE"] = "ADVISORY_NOT_INDEPENDENT_EVIDENCE"


class PRAnalysisContent(Contract):
    scope: PRScope
    snapshot: PRSnapshot
    status: ReportStatus
    collaboration: Collaboration
    eligible_specialists: tuple[Specialist, ...]
    outcomes: tuple[AgentOutcome, ...]
    claims: tuple[AssessedClaim, ...]
    authoritative_disputes: tuple[tuple[Observation, ...], ...] = ()
    transitions: tuple[str, ...]
    limitations: tuple[Text, ...]
    read_only: Literal[True] = True
    authoritative_score: None = None

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        data = handler(self)
        if not self.authoritative_disputes:
            data.pop("authoritative_disputes", None)
        return data


class PRAdvisoryReport(PRAnalysisContent):
    schema_version: Literal["pr-multi-agent-report-v1"] = "pr-multi-agent-report-v1"
    workflow_type: Literal["pr_multi_agent_v1"] = "pr_multi_agent_v1"
    durable: Literal[False] = False
