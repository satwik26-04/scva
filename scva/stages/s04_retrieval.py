"""
Stage 4 & 5: Paper Retrieval & Semantic Understanding.
Retrieves the full text (open-access PDF) and abstract, and builds a PaperKnowledge object.
"""
from __future__ import annotations

import asyncio
import re
from typing import Optional

import aiohttp

from ..models.citation import BibEntry
from ..models.paper import PaperKnowledge
from ..cache.manager import CacheManager
from ..sources.base import SourceRecord
from ..sources.openalex import OpenAlexSource
from ..sources.semantic_scholar import SemanticScholarSource
from ..sources.arxiv_source import ArXivSource
from ..sources.unpaywall import UnpaywallResolver
from ..utils.async_utils import fetch_bytes
from ..utils.passages import text_matches_title
from ..utils.pdf_utils import extract_text_from_pdf_bytes
from ..utils.text_utils import normalize_title, title_similarity

MAX_PDF_PAGES = 40  # appendices often hold the hyperparameters a manuscript cites
PDF_TIMEOUT = 60  # seconds
MAX_PDF_DOWNLOADS = 4


async def run_stage_04_05(
    entries: list[BibEntry],
    cache: CacheManager,
) -> dict[str, PaperKnowledge]:
    """Retrieve full text and abstract for all entries and extract structured knowledge."""
    downloads = asyncio.Semaphore(MAX_PDF_DOWNLOADS)
    arxiv_api = asyncio.Semaphore(1)  # arXiv asks clients not to query its API in parallel
    async with aiohttp.ClientSession() as session:
        wanted = [e for e in entries if not cache.get_pdf_text(_cache_key(e))]
        s2 = await SemanticScholarSource().fetch_batch(
            session, [SemanticScholarSource.paper_id(e.doi, e.arxiv_id) for e in wanted]
        )
        results = await asyncio.gather(
            *(_retrieve_paper(entry, session, cache, downloads, arxiv_api, s2) for entry in entries)
        )
    return dict(results)


def _cache_key(entry: BibEntry) -> str:
    return "v2:" + (entry.doi or entry.arxiv_id or normalize_title(entry.title) or entry.key)


async def _retrieve_paper(
    entry: BibEntry,
    session: aiohttp.ClientSession,
    cache: CacheManager,
    downloads: asyncio.Semaphore,
    arxiv_api: asyncio.Semaphore,
    s2: dict[str, SourceRecord],
) -> tuple[str, PaperKnowledge]:
    cache_key = _cache_key(entry)
    full_text = cache.get_pdf_text(cache_key) or ""
    cached = cache.get_metadata("paper", cache_key) or {}
    abstract = cached.get("abstract", "")
    source_url = cached.get("source_url", "")

    if not full_text:
        records = await _lookup(entry, session, s2)
        abstract = next((r.abstract for r in records if r.abstract), abstract)
        full_text, source_url = await _fetch_full_text(entry, records, session, downloads, arxiv_api)
        if full_text:
            cache.set_pdf_text(cache_key, full_text)
        if full_text or abstract:
            cache.set_metadata("paper", cache_key, {"abstract": abstract, "source_url": source_url})

    problem, method, conclusions = _heuristic_extract(full_text or abstract)
    return entry.key, PaperKnowledge(
        key=entry.key,
        title=entry.title,
        abstract=abstract,
        full_text=full_text,
        problem=problem,
        method=method,
        conclusions=conclusions,
        pdf_available=bool(full_text),
        abstract_only=bool(abstract and not full_text),
        source_url=source_url,
    )


async def _lookup(
    entry: BibEntry, session: aiohttp.ClientSession, s2: dict[str, SourceRecord]
) -> list[SourceRecord]:
    """Combine the Semantic Scholar batch result with OpenAlex (by DOI, otherwise by title)."""
    source = OpenAlexSource()

    async def from_openalex() -> Optional[SourceRecord]:
        try:
            rec = await source.fetch_by_doi(session, entry.doi) if entry.doi else None
            if rec is None and entry.title:
                rec = await source.search_by_title(session, entry.title)
                # The top search hit can be a different paper; its abstract would mislead the oracle.
                if rec and title_similarity(entry.title, rec.title) < 0.85:
                    rec = None
            return rec
        except Exception:
            return None

    found = [s2.get(SemanticScholarSource.paper_id(entry.doi, entry.arxiv_id)), await from_openalex()]
    return [r for r in found if r]


def _arxiv_pdf(arxiv_id: str) -> str:
    return f"https://arxiv.org/pdf/{arxiv_id}"


def _known_pdf_urls(entry: BibEntry, records: list[SourceRecord]) -> list[str]:
    """PDF locations known without further lookups, best first."""
    urls = [_arxiv_pdf(entry.arxiv_id)] if entry.arxiv_id else []
    for rec in records:
        arxiv_doi = re.fullmatch(r"10\.48550/arxiv\.(\S+)", rec.doi or "", re.IGNORECASE)
        arxiv_id = rec.arxiv_id or (arxiv_doi.group(1) if arxiv_doi else None)
        if arxiv_id:
            urls.append(_arxiv_pdf(arxiv_id))
    for value in (entry.url, entry.raw_fields.get("howpublished"), entry.note):
        urls += re.findall(r"https?://[^\s{}]+\.pdf\b", value or "", re.IGNORECASE)
    for rec in records:
        raw = rec.raw_response
        urls.append((raw.get("openAccessPdf") or {}).get("url") or "")
        urls.append((raw.get("best_oa_location") or {}).get("pdf_url") or "")
    return list(dict.fromkeys(u for u in urls if u))


async def _fetch_full_text(
    entry: BibEntry,
    records: list[SourceRecord],
    session: aiohttp.ClientSession,
    downloads: asyncio.Semaphore,
    arxiv_api: asyncio.Semaphore,
) -> tuple[str, str]:
    """Try each open-access location in turn; return (text, url) or ('', '')."""
    tried: set[str] = set()

    async def attempt(url: str) -> str:
        if url in tried:
            return ""
        tried.add(url)
        async with downloads:
            data = await fetch_bytes(session, url, timeout=PDF_TIMEOUT)
        if not data or b"%PDF" not in data[:1024]:
            return ""
        text = await asyncio.to_thread(extract_text_from_pdf_bytes, data, MAX_PDF_PAGES)
        return text if text and text_matches_title(entry.title, text) else ""

    for url in _known_pdf_urls(entry, records):
        if text := await attempt(url):
            return text, url

    if entry.title:
        async with arxiv_api:
            rec = await ArXivSource().search_by_title(session, entry.title)
        if rec and rec.arxiv_id and title_similarity(entry.title, rec.title) >= 0.9:
            url = _arxiv_pdf(rec.arxiv_id)
            if text := await attempt(url):
                return text, url

    if entry.doi:
        url = await UnpaywallResolver().get_oa_pdf_url(session, entry.doi)
        if url and (text := await attempt(url)):
            return text, url
    return "", ""


def _heuristic_extract(text: str) -> tuple[str, str, str]:
    """Basic sentence-level heuristic extraction of problem, method, conclusion."""
    if not text:
        return "", "", ""

    sentences = [s.strip() for s in text.split(".") if len(s.strip()) > 10]
    problem = ""
    method = ""
    conclusion = ""

    for s in sentences:
        s_lower = s.lower()
        if not problem and any(w in s_lower for w in ("challenge", "problem", "aims to", "we study", "address")):
            problem = s
        elif not method and any(w in s_lower for w in ("propose", "introduce", "framework", "method", "architecture", "model")):
            method = s
        elif not conclusion and any(w in s_lower for w in ("demonstrate", "show", "achieve", "outperform", "result", "conclude")):
            conclusion = s

    return problem, method, conclusion
