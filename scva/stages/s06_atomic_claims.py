r"""
Stage 6 Upgrade: Atomic Claim Deconstruction.
Extracts sentences containing \cite{key} and deconstructs them into atomic claim tuples.
"""
from __future__ import annotations

import re
from typing import NamedTuple
from ..models.citation import CitationGraph, CitationOccurrence


class AtomicClaim(NamedTuple):
    citation_key: str
    sentence_text: str
    subject: str
    predicate: str
    obj: str
    qualifiers: str
    section: str
    line_number: int


def deconstruct_sentence_to_claim(sentence: str, citation_key: str, section: str = "", line_no: int = 0) -> AtomicClaim:
    """Deconstruct a sentence containing a citation into an atomic claim tuple."""
    clean_s = re.sub(r'\\cite\{[^}]+\}', '', sentence).strip()
    clean_s = re.sub(r'\s+', ' ', clean_s)

    # Regex-based clause deconstruction heuristics
    subject, predicate, obj, qualifiers = "", "", "", ""
    
    verb_match = re.search(r'\b(show|shows|demonstrated|demonstrates|proved|proves|found|proposed|achieves|outperforms|evaluated|reported)\b', clean_s, re.IGNORECASE)
    if verb_match:
        verb_pos = verb_match.start()
        subject = clean_s[:verb_pos].strip()
        rest = clean_s[verb_pos:].strip()

        qual_match = re.search(r'\b(when|under|provided that|assuming|in cases where|with)\b', rest, re.IGNORECASE)
        if qual_match:
            qual_pos = qual_match.start()
            predicate_and_obj = rest[:qual_pos].strip()
            qualifiers = rest[qual_pos:].strip()
        else:
            predicate_and_obj = rest

        parts = predicate_and_obj.split(maxsplit=1)
        predicate = parts[0] if parts else ""
        obj = parts[1] if len(parts) > 1 else ""
    else:
        subject = clean_s
        predicate = "claims"
        obj = clean_s

    return AtomicClaim(
        citation_key=citation_key,
        sentence_text=sentence.strip(),
        subject=subject,
        predicate=predicate,
        obj=obj,
        qualifiers=qualifiers,
        section=section,
        line_number=line_no,
    )


def extract_atomic_claims(graph: CitationGraph) -> list[AtomicClaim]:
    """Extract and deconstruct all atomic claims across manuscript citation occurrences."""
    claims: list[AtomicClaim] = []

    for key, occ_list in graph.occurrences.items():
        for occ in occ_list:
            claim = deconstruct_sentence_to_claim(
                sentence=occ.sentence or occ.nearby_claim,
                citation_key=key,
                section=occ.section,
                line_no=occ.line_number,
            )
            claims.append(claim)

    return claims
