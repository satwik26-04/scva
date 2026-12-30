"""
Stage 7: Claim-to-Citation Verification.
Determines whether each cited paper genuinely supports the nearby claim.
Asks the AI oracle about every claim whose paper was retrieved, giving it the relevant passages of
the full text. Keyword rules supply the verdict only when no oracle answers.
"""
from __future__ import annotations

import asyncio
from typing import Optional

import aiohttp

from ..models.paper import Claim, ClaimSupport, ClaimSupportLabel, PaperKnowledge
from ..oracle import AIOracle, AIQuery, AIResponse, make_claim_support_query, run_coroutine_sync
from ..utils.passages import select_passages


NEGATION_WORDS = {"not", "never", "no", "fails", "failed", "unsupported", "cannot", "n't"}


def run_stage_07(
    claims: list[Claim],
    knowledge_map: dict[str, PaperKnowledge],
    oracle: AIOracle,
) -> list[ClaimSupport]:
    """Verify all claims against their cited papers (synchronous entry point)."""
    if oracle.is_async:
        return run_coroutine_sync(run_stage_07_async(claims, knowledge_map, oracle))
    results, pending = _plan(claims, knowledge_map)
    for index, claim, key, query in pending:
        results[index] = _apply_oracle(results[index], claim, key, oracle.query(query))
    return results


async def run_stage_07_async(
    claims: list[Claim],
    knowledge_map: dict[str, PaperKnowledge],
    oracle: AIOracle,
) -> list[ClaimSupport]:
    """Verify all claims, asking an API or Claude Code oracle many questions concurrently."""
    results, pending = _plan(claims, knowledge_map)
    if not pending:
        return results

    if not oracle.is_async:
        for index, claim, key, query in pending:
            results[index] = _apply_oracle(results[index], claim, key, oracle.query(query))
        return results

    gate = asyncio.Semaphore(max(1, oracle.max_concurrency))

    async def ask(session: aiohttp.ClientSession, query: AIQuery) -> Optional[AIResponse]:
        async with gate:
            return await oracle.query_async(query, session)

    async with aiohttp.ClientSession() as session:
        answers = await asyncio.gather(*(ask(session, query) for _, _, _, query in pending))
    for (index, claim, key, _), answer in zip(pending, answers):
        results[index] = _apply_oracle(results[index], claim, key, answer)
    return results


def _plan(
    claims: list[Claim],
    knowledge_map: dict[str, PaperKnowledge],
) -> tuple[list[ClaimSupport], list[tuple[int, Claim, str, AIQuery]]]:
    """Rule-based first pass; also lists the claims that still need an oracle's judgement."""
    results: list[ClaimSupport] = []
    pending: list[tuple[int, Claim, str, AIQuery]] = []

    for claim in claims:
        for key in claim.citation_keys:
            pk = knowledge_map.get(key)
            if not pk or not (pk.abstract or pk.full_text):
                # Cannot verify without paper text
                results.append(
                    ClaimSupport(
                        claim_id=claim.claim_id,
                        citation_key=key,
                        label=ClaimSupportLabel.UNVERIFIED,
                        explanation="Cited paper text/abstract unavailable for automated verification.",
                        confidence=0.3,
                        verified_by="rule_based",
                        claim=claim.text,
                    )
                )
                continue

            # 1. Keyword rules give a fallback verdict
            support = _rule_based_verify(claim, pk)
            support.claim = claim.text
            support.evidence_basis = "full_text" if pk.full_text else "abstract"

            # 2. Word overlap cannot establish support, so the oracle judges every claim
            query = make_claim_support_query(
                claim_text=claim.text,
                citation_key=key,
                paper_abstract=pk.abstract,
                paper_title=pk.title,
                paper_passages=select_passages(claim.text, pk.full_text, claim.search_terms),
            )
            pending.append((len(results), claim, key, query))

            results.append(support)

    return results, pending


def _parse_label(value: object) -> ClaimSupportLabel:
    """Accept any capitalisation or spacing an oracle might use for a label."""
    text = str(value or "").strip().upper().replace(" ", "_").replace("-", "_")
    try:
        return ClaimSupportLabel(text)
    except ValueError:
        return ClaimSupportLabel.UNVERIFIED


def _apply_oracle(
    current: ClaimSupport,
    claim: Claim,
    key: str,
    response: Optional[AIResponse],
) -> ClaimSupport:
    """Replace the rule-based verdict with the oracle's, when it gave a usable one."""
    if not response or not isinstance(response.result, dict):
        return current
    res = response.result
    label = _parse_label(res.get("label"))
    if label is ClaimSupportLabel.UNVERIFIED:
        return current  # unusable answer: keep the rule-based verdict rather than erase it
    return ClaimSupport(
        claim_id=claim.claim_id,
        citation_key=key,
        label=label,
        explanation=res.get("explanation") or response.explanation,
        evidence_quote=res.get("evidence_quote", ""),
        confidence=response.confidence,
        verified_by=response.verified_by,
        claim=claim.text,
        evidence_basis=current.evidence_basis,
    )


def _rule_based_verify(claim: Claim, pk: PaperKnowledge) -> ClaimSupport:
    """Perform rule-based keyword & sentiment overlap between claim and paper abstract."""
    claim_words = set(claim.text.lower().split())
    paper_text = (pk.abstract or pk.full_text[:3000]).lower()

    # Calculate token overlap
    words_in_paper = [w for w in claim_words if len(w) > 3 and w in paper_text]
    overlap_ratio = len(words_in_paper) / max(len(claim_words), 1)

    # Check for direct contradictions (negation clash)
    claim_has_negation = bool(claim_words.intersection(NEGATION_WORDS))
    paper_has_negation = any(nw in paper_text for nw in NEGATION_WORDS)

    if overlap_ratio > 0.4:
        if claim_has_negation != paper_has_negation and overlap_ratio > 0.6:
            return ClaimSupport(
                claim_id=claim.claim_id,
                citation_key=pk.key,
                label=ClaimSupportLabel.CONTRADICTS,
                explanation="High keyword overlap but contrasting polarity/negation detected.",
                confidence=0.65,
                verified_by="rule_based",
            )
        return ClaimSupport(
            claim_id=claim.claim_id,
            citation_key=pk.key,
            label=ClaimSupportLabel.FULLY_SUPPORTED,
            explanation=f"Strong overlap ({len(words_in_paper)} key concepts match abstract).",
            confidence=0.75,
            verified_by="rule_based",
        )
    elif overlap_ratio > 0.2:
        return ClaimSupport(
            claim_id=claim.claim_id,
            citation_key=pk.key,
            label=ClaimSupportLabel.PARTIALLY_SUPPORTED,
            explanation="Moderate conceptual overlap with paper abstract.",
            confidence=0.50,
            verified_by="rule_based",
        )
    else:
        return ClaimSupport(
            claim_id=claim.claim_id,
            citation_key=pk.key,
            label=ClaimSupportLabel.BACKGROUND_ONLY,
            explanation="Low direct concept overlap; likely used as general background citation.",
            confidence=0.45,
            verified_by="rule_based",
        )
