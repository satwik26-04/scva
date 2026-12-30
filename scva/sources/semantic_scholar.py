"""
Semantic Scholar REST API integration.
"""
from __future__ import annotations

import re
from typing import Optional
import aiohttp

from .base import MetadataSource, SourceRecord
from ..models.citation import Author
from ..utils.async_utils import fetch_json


class SemanticScholarSource(MetadataSource):
    name = "SemanticScholar"
    reliability_weight = 0.85

    BASE_URL = "https://api.semanticscholar.org/graph/v1/paper"
    FIELDS = "title,authors,venue,year,journal,externalIds,abstract,url,publicationTypes,openAccessPdf"

    def _get_headers(self) -> dict[str, str]:
        from ..config import ConfigManager
        key = ConfigManager().get_key("semantic_scholar")
        return {"x-api-key": key} if key else {}

    BATCH_SIZE = 500  # the API's limit

    @staticmethod
    def paper_id(doi: Optional[str], arxiv_id: Optional[str]) -> str:
        """The identifier the API uses for a paper, or '' when there is none."""
        if doi:
            return f"DOI:{doi.strip()}"
        return "ArXiv:" + re.sub(r"v\d+$", "", arxiv_id) if arxiv_id else ""

    async def fetch_batch(self, session: aiohttp.ClientSession, ids: list[str]) -> dict[str, SourceRecord]:
        """Look up many papers in one request; single requests are heavily rate-limited."""
        ids = list(dict.fromkeys(i for i in ids if i))
        found: dict[str, SourceRecord] = {}
        for start in range(0, len(ids), self.BATCH_SIZE):
            part = ids[start : start + self.BATCH_SIZE]
            resp = await fetch_json(
                session, f"{self.BASE_URL}/batch", params={"fields": self.FIELDS}, headers=self._get_headers(),
                json_body={"ids": part}, retries=5, backoff=2.0, timeout=30,
            )
            if isinstance(resp, list):
                found.update({i: self._parse_paper(p) for i, p in zip(part, resp) if p})
        return found

    async def fetch_by_doi(self, session: aiohttp.ClientSession, doi: str) -> Optional[SourceRecord]:
        clean_doi = doi.strip()
        url = f"{self.BASE_URL}/DOI:{clean_doi}"
        params = {"fields": self.FIELDS}
        resp = await fetch_json(session, url, params=params, headers=self._get_headers())
        if not resp:
            return None
        return self._parse_paper(resp)

    async def search_by_title(
        self, session: aiohttp.ClientSession, title: str, author_hint: str = ""
    ) -> Optional[SourceRecord]:
        url = f"{self.BASE_URL}/search"
        params = {"query": title, "limit": 1, "fields": self.FIELDS}
        resp = await fetch_json(session, url, params=params, headers=self._get_headers())
        if not resp:
            return None
        data = resp.get("data", [])
        if not data:
            return None
        return self._parse_paper(data[0])

    def _parse_paper(self, paper: dict) -> SourceRecord:
        title = paper.get("title", "")

        authors: list[Author] = []
        for a in paper.get("authors", []):
            name = a.get("name", "")
            parts = name.split()
            if len(parts) >= 2:
                authors.append(Author(given=" ".join(parts[:-1]), family=parts[-1], raw=name))
            else:
                authors.append(Author(given="", family=name, raw=name))

        venue = paper.get("venue", "")
        year = str(paper.get("year", "")) if paper.get("year") else None

        ext_ids = paper.get("externalIds", {}) or {}
        doi = ext_ids.get("DOI")
        arxiv_id = ext_ids.get("ArXiv")

        abstract = paper.get("abstract", "") or ""

        return SourceRecord(
            source_name=self.name,
            doi=doi,
            title=title,
            authors=authors,
            venue=venue,
            year=year,
            pages=(paper.get("journal") or {}).get("pages"),
            url=paper.get("url"),
            arxiv_id=arxiv_id,
            abstract=abstract,
            raw_response=paper,
        )
