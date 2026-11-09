"""
SCVA Scientific Integrity Score Calculator.
Computes a normalized 0-100 manuscript integrity score.
"""
from __future__ import annotations

from typing import NamedTuple
from .report import FinalReport


class IntegrityScoreBreakdown(NamedTuple):
    composite_score: float  # 0.0 to 100.0
    grade: str  # "A+" | "A" | "B" | "C" | "F"
    metadata_accuracy_pct: float
    claim_entailment_pct: float
    retraction_penalties: float
    predatory_penalties: float
    summary_verdict: str


def compute_scva_score(
    metadata_correct_ratio: float,
    claim_entail_ratio: float,
    retracted_count: int,
    predatory_count: int,
    misclaim_count: int,
) -> IntegrityScoreBreakdown:
    """
    Calculate composite SCVA Scientific Integrity Score.
    SCVA-Score = 100 * (0.45 * MetaAcc + 0.45 * ClaimEntail - RetractPenalty - PredatoryPenalty)
    """
    meta_acc = max(0.0, min(1.0, metadata_correct_ratio))
    claim_entail = max(0.0, min(1.0, claim_entail_ratio))

    retract_penalty = retracted_count * 35.0  # Retracted paper is a severe flaw
    predatory_penalty = predatory_count * 15.0
    misclaim_penalty = misclaim_count * 8.0

    raw_score = (meta_acc * 45.0) + (claim_entail * 55.0) - retract_penalty - predatory_penalty - misclaim_penalty
    composite = round(max(0.0, min(100.0, raw_score)), 1)

    if composite >= 95.0:
        grade = "A+"
        verdict = "Publication Ready: Exceptional citation integrity and verification."
    elif composite >= 85.0:
        grade = "A"
        verdict = "Strong Integrity: Minor metadata or formatting fixes suggested."
    elif composite >= 70.0:
        grade = "B"
        verdict = "Moderate Integrity: Unverified claims or metadata mismatches detected."
    elif composite >= 50.0:
        grade = "C"
        verdict = "Substantial Issues: Multiple citation mismatches or missing DOIs."
    else:
        grade = "F"
        verdict = "Critical Integrity Alert: Retracted papers or severe claim contradictions."

    return IntegrityScoreBreakdown(
        composite_score=composite,
        grade=grade,
        metadata_accuracy_pct=round(meta_acc * 100.0, 1),
        claim_entailment_pct=round(claim_entail * 100.0, 1),
        retraction_penalties=retract_penalty,
        predatory_penalties=predatory_penalty,
        summary_verdict=verdict,
    )
