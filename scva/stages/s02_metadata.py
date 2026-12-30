"""
Stage 2 & 3: Metadata Verification & Multi-Source Validation across Crossref, DBLP, OpenAlex, etc.
Semantic Scholar (one batch request) and OpenReview (unconfirmed venues) follow the other sources.
"""
from __future__ import annotations

import asyncio
import aiohttp
from typing import Optional

from ..models.citation import BibEntry
from ..models.report import FieldStatus, MetadataVerification
from ..cache.manager import CacheManager
from ..sources.base import SourceRecord
from ..sources.crossref import CrossrefSource
from ..sources.dblp import DBLPSource
from ..sources.openreview import OpenReviewSource
from ..sources.openalex import OpenAlexSource
from ..sources.semantic_scholar import SemanticScholarSource
from ..sources.arxiv_source import ArXivSource
from ..sources.consensus import ConsensusEngine
from ..utils.text_utils import title_similarity


async def run_stage_02_03(
    entries: list[BibEntry],
    cache: CacheManager,
    sources: Optional[list] = None,
) -> tuple[dict[str, MetadataVerification], dict[str, BibEntry]]:
    """
    Fetch metadata concurrently for all entries, apply consensus,
    and return (verifications_map, corrected_entries_map).
    """
    use_followups = sources is None
    if sources is None:
        sources = [CrossrefSource(), DBLPSource(), OpenAlexSource(), ArXivSource()]

    consensus = ConsensusEngine()
    verifications: dict[str, MetadataVerification] = {}
    corrected_entries: dict[str, BibEntry] = {}

    async with aiohttp.ClientSession() as session:
        tasks = [
            _fetch_records(entry, session, sources, cache)
            for entry in entries
        ]
        records = await asyncio.gather(*tasks)
        if use_followups:
            await _add_semantic_scholar(entries, records, session)
            await _add_openreview(entries, records, session, consensus)

    for entry, recs in zip(entries, records):
        verifications[entry.key], corrected_entries[entry.key] = consensus.merge_and_verify(entry, recs)

    return verifications, corrected_entries


async def _add_semantic_scholar(
    entries: list[BibEntry], records: list[list[SourceRecord]], session: aiohttp.ClientSession
) -> None:
    """Look up every entry that has a DOI or arXiv ID in a single batch request."""
    ids = []
    for entry, recs in zip(entries, records):
        arxiv_id = entry.arxiv_id or next((r.arxiv_id for r in recs if r.arxiv_id), None)
        ids.append(SemanticScholarSource.paper_id(entry.doi, arxiv_id))
    found = await SemanticScholarSource().fetch_batch(session, ids)
    for entry, recs, paper_id in zip(entries, records, ids):
        rec = found.get(paper_id)
        if rec and (entry.doi or title_similarity(entry.title, rec.title) >= 0.85):
            recs.append(rec)


async def _add_openreview(
    entries: list[BibEntry],
    records: list[list[SourceRecord]],
    session: aiohttp.ClientSession,
    consensus: ConsensusEngine,
) -> None:
    """Ask OpenReview about published papers whose venue no other source confirmed."""

    async def follow_up(entry: BibEntry, recs: list[SourceRecord]) -> None:
        if entry.is_arxiv_only() or not entry.venue or not entry.title:
            return
        meta, _ = consensus.merge_and_verify(entry, recs)
        if any(f.field_name == "venue" and f.status == FieldStatus.CORRECT for f in meta.fields):
            return
        rec = await OpenReviewSource().search_by_title(session, entry.title)
        if rec:
            recs.append(rec)

    await asyncio.gather(*(follow_up(e, r) for e, r in zip(entries, records)))


async def _fetch_records(
    entry: BibEntry,
    session: aiohttp.ClientSession,
    sources: list,
    cache: CacheManager,
) -> list[SourceRecord]:
    records: list[SourceRecord] = []

    # 1. Fetch by DOI if present
    if entry.doi:
        cached_doi = cache.get_metadata("doi", entry.doi)
        if cached_doi:
            # Parse cached JSON if available
            pass

        found = await asyncio.gather(
            *(source.fetch_by_doi(session, entry.doi) for source in sources), return_exceptions=True
        )
        records = [r for r in found if isinstance(r, SourceRecord)]

    # 2. If no DOI or no records returned, search by title with strict match check
    if not records and entry.title:
        author_hint = entry.authors[0].family if entry.authors else ""
        # Ask every source: one index may only know the preprint while another has the publication
        found = await asyncio.gather(
            *(source.search_by_title(session, entry.title, author_hint) for source in sources),
            return_exceptions=True,
        )
        records = [
            r for r in found
            if isinstance(r, SourceRecord) and r.title and title_similarity(entry.title, r.title) >= 0.85
        ]

    # 3. If arXiv ID present, fetch from arXiv source
    if entry.arxiv_id:
        arxiv_src = ArXivSource()
        try:
            rec = await arxiv_src.fetch_by_arxiv_id(session, entry.arxiv_id)
            if rec:
                records.append(rec)
        except Exception:
            pass

    return records
