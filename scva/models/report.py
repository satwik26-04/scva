"""
Report models — per-entry and aggregate results.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from .. import __version__
from .paper import ClaimSupport, ClaimSupportLabel


class FieldStatus(str, Enum):
    CORRECT   = "CORRECT"
    CORRECTED = "CORRECTED"
    MISMATCH  = "MISMATCH"
    MISSING   = "MISSING"
    UNVERIFIED = "UNVERIFIED"


@dataclass
class FieldVerification:
    field_name: str
    bib_value: str
    verified_value: str
    status: FieldStatus
    source: str = ""          # which API source provided the verified value
    note: str = ""

    @property
    def field(self) -> str:
        return self.field_name

    @property
    def value(self) -> str:
        return self.verified_value or self.bib_value


@dataclass
class MetadataVerification:
    key: str
    fields: list[FieldVerification] = field(default_factory=list)
    sources_queried: list[str] = field(default_factory=list)
    sources_returned: list[str] = field(default_factory=list)

    def errors(self) -> list[FieldVerification]:
        return [f for f in self.fields
                if f.status in (FieldStatus.MISMATCH, FieldStatus.CORRECTED)]

    def has_errors(self) -> bool:
        return bool(self.errors())


@dataclass
class DuplicateInfo:
    duplicate_of: str       # the other key
    reason: str             # "same_doi" | "same_title" | "same_key"


@dataclass
class VersionInfo:
    key: str
    current_version: str    # "arxiv" | "conference" | "journal"
    recommended_version: str
    note: str = ""


@dataclass
class ConfidenceScore:
    metadata_confidence: float = 0.0     # 0–1
    retrieval_confidence: float = 0.0    # 0–1
    claim_confidence: float = 0.0        # 0–1
    overall: float = 0.0

    def compute(self) -> None:
        self.overall = (
            0.4 * self.metadata_confidence
            + 0.3 * self.retrieval_confidence
            + 0.3 * self.claim_confidence
        )

    def label(self) -> str:
        if self.overall >= 0.85:
            return "HIGH"
        if self.overall >= 0.60:
            return "MEDIUM"
        return "LOW"


_WORST_FIRST = (
    ClaimSupportLabel.CONTRADICTS,
    ClaimSupportLabel.DOES_NOT_SUPPORT,
    ClaimSupportLabel.UNVERIFIED,
    ClaimSupportLabel.BACKGROUND_ONLY,
    ClaimSupportLabel.INDIRECT_SUPPORT,
    ClaimSupportLabel.PARTIALLY_SUPPORTED,
    ClaimSupportLabel.FULLY_SUPPORTED,
)


@dataclass
class EntryReport:
    """Full verification report for a single BibTeX entry."""
    key: str
    metadata: MetadataVerification
    claim_supports: list[ClaimSupport] = field(default_factory=list)
    confidence: ConfidenceScore = field(default_factory=ConfidenceScore)
    is_duplicate: bool = False
    duplicate_info: Optional[DuplicateInfo] = None
    version_info: Optional[VersionInfo] = None
    is_uncited: bool = False
    corrected_bib: str = ""     # corrected BibTeX snippet
    pdf_retrieved: bool = False
    abstract_retrieved: bool = False
    recommendations: list[str] = field(default_factory=list)

    def overall_status(self) -> str:
        if self.metadata.has_errors():
            return "ERRORS_FOUND"
        if any(cs.label == ClaimSupportLabel.CONTRADICTS
               for cs in self.claim_supports):
            return "CLAIM_CONTRADICTED"
        if any(cs.label == ClaimSupportLabel.DOES_NOT_SUPPORT
               for cs in self.claim_supports):
            return "CLAIM_UNSUPPORTED"
        return "OK"

    def claim_status(self) -> str:
        """The weakest verdict among this entry's claims."""
        order = list(_WORST_FIRST)
        labels = [cs.label for cs in self.claim_supports]
        return min(labels, key=order.index).value if labels else ""

    @property
    def title(self) -> str:
        for f in self.metadata.fields:
            if f.field_name == "title":
                return f.verified_value or f.bib_value
        return ""

    @property
    def venue(self) -> str:
        for f in self.metadata.fields:
            if f.field_name == "venue":
                return f.verified_value or f.bib_value
        return ""

    @property
    def year(self) -> str:
        for f in self.metadata.fields:
            if f.field_name == "year":
                return f.verified_value or f.bib_value
        return ""

    @property
    def authors(self) -> list[str]:
        for f in self.metadata.fields:
            if f.field_name in ("authors", "author"):
                val = f.verified_value or f.bib_value
                return [a.strip() for a in val.split(" and ") if a.strip()]
        return []

    @property
    def fields(self) -> list[FieldVerification]:
        return self.metadata.fields


@dataclass
class IntegritySummary:
    total_references: int = 0
    verified_count: int = 0
    corrected_count: int = 0
    metadata_error_count: int = 0
    wrong_year: int = 0
    wrong_pages: int = 0
    wrong_venue: int = 0
    wrong_authors: int = 0
    wrong_doi: int = 0
    claim_mismatch_count: int = 0
    unsupported_claims: int = 0
    contradicted_claims: int = 0
    total_claims: int = 0
    unverified_claims: int = 0       # no text of the cited paper could be retrieved
    weak_claims: int = 0             # INDIRECT_SUPPORT or BACKGROUND_ONLY
    full_text_claims: int = 0
    abstract_only_claims: int = 0
    missing_citations: int = 0
    duplicate_references: int = 0
    unused_references: int = 0
    broken_urls: int = 0
    bibliography_quality_score: float = 0.0
    citation_quality_score: float = 0.0
    publication_readiness_score: float = 0.0

    def compute_scores(self) -> None:
        if self.total_references == 0:
            self.bibliography_quality_score = 1.0
            self.citation_quality_score = 1.0
            self.publication_readiness_score = 1.0
            return

        bib_err_ratio = self.metadata_error_count / max(1, self.total_references)
        self.bibliography_quality_score = round(max(0.0, 1.0 - (bib_err_ratio * 0.4)), 2)

        claim_err_ratio = self.claim_mismatch_count / max(1, self.total_references)
        # Unverified claims earn no credit: they must not read as "supported"
        checked = 1.0 - self.unverified_claims / max(1, self.total_claims)
        self.citation_quality_score = round(max(0.0, 1.0 - (claim_err_ratio * 0.5)) * checked, 2)

        self.publication_readiness_score = round(
            (0.5 * self.bibliography_quality_score) + (0.5 * self.citation_quality_score), 2
        )


@dataclass
class FinalReport:
    summary: IntegritySummary
    entries: list[EntryReport] = field(default_factory=list)
    uncited_entries: list[str] = field(default_factory=list)
    missing_citations: list[str] = field(default_factory=list)
    ai_queries_pending: int = 0
    run_id: str = "RUN-001"
    scva_version: str = __version__
    input_tex: str = "manuscript.tex"
    input_bib: str = "references.bib"
    oracle_mode: str = ""
    oracle_errors: list[str] = field(default_factory=list)
    #: Reasons the scores should not be taken at face value (nothing verified, oracle failures...).
    warnings: list[str] = field(default_factory=list)

    @property
    def scores_reliable(self) -> bool:
        return not any(w.startswith("UNRELIABLE") for w in self.warnings)

    @property
    def integrity(self) -> IntegritySummary:
        return self.summary
