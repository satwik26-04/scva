"""
Stage 14: PDF Deep Verification.
Checks that each evidence quote really occurs in the cited paper, and records where.
"""
from __future__ import annotations

from ..models.paper import ClaimSupport, PaperKnowledge
from ..utils.passages import locate_quote

QUOTE_NOT_FOUND = "quote not found verbatim in the retrieved text"


def run_stage_14(
    claim_supports: list[ClaimSupport],
    knowledge_map: dict[str, PaperKnowledge],
) -> list[ClaimSupport]:
    """Locate supplied quotes in the paper; suggest an abstract sentence where there is none."""
    for cs in claim_supports:
        pk = knowledge_map.get(cs.citation_key)
        if not pk:
            continue
        if cs.evidence_quote:
            cs.evidence_location = locate_quote(cs.evidence_quote, pk.full_text, pk.abstract) or QUOTE_NOT_FOUND
        elif pk.abstract:
            best = _closest_sentence(pk.abstract, cs.explanation)
            if best:
                cs.evidence_quote = best
                cs.evidence_location = "Abstract"
    return claim_supports


def _closest_sentence(abstract: str, explanation: str) -> str:
    """The abstract sentence sharing the most long words with the explanation."""
    reference = explanation.lower()
    best, most = "", 0
    for sentence in (s.strip() for s in abstract.split(".")):
        if len(sentence) <= 15:
            continue
        matches = sum(1 for word in sentence.split() if len(word) > 4 and word.lower() in reference)
        if matches > most:
            best, most = sentence, matches
    return best
