"""Export v1: reviewed curations for downstream publishers (#532). See docs/EXPORT.md."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.curation import RelationshipType
from app.schemas.provenance import Contribution, EvidenceLine


class ExportMethodology(BaseModel):
    schema_name: str | None = Field(None, description="Curation schema name")
    version: int | None = Field(
        None,
        description="Pinned methodology version; null only for a row that pins none",
    )
    version_id: UUID | None = Field(None, description="Pinned methodology version id")


class ExportLumpingSplitting(BaseModel):
    applicable: bool | None = Field(
        None,
        description="Whether ClinGen lumping/splitting was applied in precuration",
    )
    decision: str | None = Field(
        None,
        description="Lumping/splitting decision (e.g. 'lump' or 'split')",
    )
    rationale: str | None = Field(
        None,
        description="Curator rationale for the lumping or splitting decision",
    )
    replaced_mondo_ids: list[str] = Field(
        default_factory=list,
        description="Alternative or merged MONDO terms considered or replaced",
    )


class ExportCuration(BaseModel):
    curation_id: UUID
    entity_key: str = Field(
        ...,
        description="MONDO|MOI, plus |SUSCEPTIBILITY for susceptibility and |ALLELE when "
        "a named allele is set; '' when the curation has no MONDO id",
    )
    url: str = Field(..., description="Link back to the curation in Gene Curator")
    precuration_url: str | None = Field(
        None, description="Link back to the linked precuration in Gene Curator"
    )
    status: str = Field(..., description="Curation status: active or archived")
    scope_name: str
    hgnc_id: str
    approved_symbol: str
    disease_name: str | None = None
    mondo_id: str | None = Field(
        None, description="MONDO:nnnnnnn (MONDO_ typed is normalised)"
    )
    mode_of_inheritance: str | None = Field(
        None,
        description="HPO CURIE of the canonical MOI (as moi_hpo_id); as entered only "
        "when it maps to none",
    )
    mode_of_inheritance_entered: str | None = Field(
        None, description="The MOI as the curator entered it"
    )
    moi_hpo_id: str | None = Field(None, description="HPO CURIE of the canonical MOI")
    relationship_type: RelationshipType = Field(
        "mendelian", description="mendelian or susceptibility (#539)"
    )
    risk_allele: str | None = Field(
        None,
        description="Susceptibility: the risk allele as the curator named it (e.g. "
        "'rs4664308 A'); null for Mendelian entities (#614)",
    )
    computed_verdict: str | None = None
    final_classification: str | None = Field(
        None, description="Curator classification confirmed at approval, else computed"
    )
    curator_classification_rationale: str | None = Field(
        None, description="Why the curator's class differs from the computed one"
    )
    approval_kind: Literal["human", "ai"] | None = Field(
        None,
        description="human when a person approved it, ai when only agent accounts did "
        "(scope review_policy ai, #639); null only before approval",
    )
    approval_model: str | None = Field(
        None,
        description="The approving agent's model when approval_kind is ai, else null",
    )
    genetic_score: float | None = None
    experimental_score: float | None = None
    association_score: float | None = Field(
        None, description="Susceptibility association points (scores.association_total)"
    )
    total_score: float | None = None
    methodology: ExportMethodology
    pmids: list[str] = Field(..., description="Cited PMIDs, deduplicated, sorted")
    # #558: null unless the caller is a scope member or the scope exports evidence publicly
    evidence: dict[str, Any] | None = Field(
        None, description="Evidence as stored, keyed by the methodology's field ids"
    )
    scores: dict[str, Any] | None = Field(
        None, description="Computed scores as stored: section totals and per-row trace"
    )
    summary: str | None = Field(None, description="Computed summary of the verdict")
    curator_name: str | None = None
    reviewer_name: str | None = Field(None, description="Who approved the curation")
    approved_at: datetime | None = None
    activated_at: datetime
    archived_at: datetime | None = None
    archive_reason: str | None = Field(
        None,
        description="Why it was archived: 'Curation deleted' (retract it) or "
        "'Replaced by new active curation'",
    )
    updated_at: datetime = Field(..., description="Last change; the paging key")
    adoption: dict[str, Any] | None = Field(
        None,
        description="Adopted ClinGen classification (#105) as a VA-Spec statement: id "
        "(CGGV), reportedIn [Document], contributions [GCEP interpreter, curator, "
        "approver]; null for a curation of our own",
    )
    clingen_reference: dict[str, Any] | None = Field(
        None,
        description="ClinGen's classification of the same entity, cited beside ours, as a "
        "statement shaped like adoption (contributions: the GCEP interpreter only); "
        "null when the curation cites none",
    )
    # #593: VA-Spec provenance; evidence_lines is null where evidence is
    contributions: list[Contribution] = Field(
        default_factory=list,
        description="VA-Spec Contribution[]: curator and approver (persons) and any "
        "software agent that wrote evidence rows",
    )
    synopsis: str | None = Field(
        None,
        description="The entity's synopsis: the text field the schema names in "
        "ui_configuration.synopsis_field; null like evidence",
    )
    evidence_lines: list[EvidenceLine] | None = Field(
        None,
        description="VA-Spec EvidenceLine per evidence row with sources (reportedIn), "
        "directionOfEvidenceProvided or contributions",
    )
    lumping_splitting: ExportLumpingSplitting | None = Field(
        None,
        description="Precuration lumping/splitting decision and rationale; null when "
        "evidence is hidden or precuration carries none",
    )

    @field_validator("mondo_id")
    @classmethod
    def _mondo_curie(cls, v: str | None) -> str | None:
        """As the entity_key: trimmed, upper case, MONDO_ -> MONDO: (#615)."""
        return (v.strip().upper().replace("_", ":") or None) if v else v


class CurationExportPage(BaseModel):
    export_version: Literal["1"] = "1"
    items: list[ExportCuration]
    next_cursor: str | None = Field(
        None, description="Pass as cursor for the next page; null on the last page"
    )
