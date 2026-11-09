"""
Stage 18: Scientific Trust, Retraction & Predatory Journal Auditing.
Checks for retracted papers, predatory venues, and excessive self-citation cartels.
"""
from __future__ import annotations

import re
from typing import NamedTuple, Optional
from ..models.citation import BibEntry
from ..sources.retraction_watch import RetractionWatchDatabase, RetractionRecord


class TrustAlert(NamedTuple):
    citation_key: str
    severity: str  # "CRITICAL" | "WARNING" | "INFO"
    alert_type: str  # "RETRACTED_PAPER" | "PREDATORY_VENUE" | "EXCESSIVE_SELF_CITATION"
    title: str
    message: str
    action_required: str


PREDATORY_KEYWORDS = {
    "international journal of latest research",
    "journal of global advance research",
    "wseas transactions",
    "world academy of science engineering and technology",
    "waset",
    "scirp",
    "scientific research publishing",
    "academic journals inc",
}


def run_stage_trust_audit(
    entries: list[BibEntry],
    manuscript_authors: Optional[list[str]] = None,
    rw_db: Optional[RetractionWatchDatabase] = None,
) -> list[TrustAlert]:
    """Run comprehensive scientific trust audit across all entries."""
    if rw_db is None:
        rw_db = RetractionWatchDatabase()

    alerts: list[TrustAlert] = []
    author_citation_counts: dict[str, int] = {}
    total_entries = len(entries)

    for entry in entries:
        # 1. Check for Retractions
        retraction_rec = None
        if entry.doi:
            retraction_rec = rw_db.check_doi(entry.doi)
        if not retraction_rec and entry.title:
            retraction_rec = rw_db.check_title(entry.title)

        if retraction_rec:
            alerts.append(
                TrustAlert(
                    citation_key=entry.key,
                    severity="CRITICAL",
                    alert_type="RETRACTED_PAPER",
                    title=entry.title,
                    message=f"CRITICAL: Cited paper was RETRACTED on {retraction_rec.retraction_date}. Reason: {retraction_rec.reason}",
                    action_required=f"Remove citation '{entry.key}' immediately from manuscript or cite the official retraction notice ({retraction_rec.retraction_url}).",
                )
            )

        # 2. Check for Predatory Venues
        if entry.venue:
            norm_venue = entry.venue.lower().strip()
            for pred_kw in PREDATORY_KEYWORDS:
                if pred_kw in norm_venue:
                    alerts.append(
                        TrustAlert(
                            citation_key=entry.key,
                            severity="WARNING",
                            alert_type="PREDATORY_VENUE",
                            title=entry.title,
                            message=f"WARNING: Cited venue '{entry.venue}' matches known predatory or non-peer-reviewed publisher pattern ('{pred_kw}').",
                            action_required=f"Verify academic credibility of '{entry.key}' or replace with peer-reviewed venue.",
                        )
                    )
                    break

        # Track author frequencies for self-citation cartel analysis
        for author in entry.authors:
            name_key = author.family.lower().strip()
            if name_key:
                author_citation_counts[name_key] = author_citation_counts.get(name_key, 0) + 1

    # 3. Excessive Self-Citation Analysis
    if manuscript_authors and total_entries >= 10:
        for m_author in manuscript_authors:
            norm_m = m_author.lower().strip()
            cite_cnt = author_citation_counts.get(norm_m, 0)
            ratio = cite_cnt / total_entries
            if ratio >= 0.35:
                alerts.append(
                    TrustAlert(
                        citation_key="MANUSCRIPT_WIDE",
                        severity="WARNING",
                        alert_type="EXCESSIVE_SELF_CITATION",
                        title=f"Author: {m_author}",
                        message=f"High self-citation ratio: Author '{m_author}' is cited in {cite_cnt}/{total_entries} ({ratio*100:.1f}%) of references.",
                        action_required="Ensure self-citations are strictly necessary to avoid peer-review inflation flags.",
                    )
                )

    return alerts
