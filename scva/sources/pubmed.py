"""
PubMed & Europe PMC API Integration.
Provides direct PMID, PMCID, MeSH term, and medical paper metadata lookups.
"""
from __future__ import annotations

from typing import Optional
import aiohttp

from .base import MetadataSource, SourceRecord
from ..models.citation import Author
from ..utils.async_utils import fetch_json


class PubMedSource(MetadataSource):
    name = "PubMed"
    reliability_weight = 0.98  # Highly authoritative for biomedical & clinical literature

    BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
    SEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"

    async def fetch_by_doi(self, session: aiohttp.ClientSession, doi: str) -> Optional[SourceRecord]:
        params = {"db": "pubmed", "term": f"{doi}[Location ID]", "retmode": "json"}
        res = await fetch_json(session, self.SEARCH_URL, params=params)
        if not res:
            return None
        id_list = res.get("esearchresult", {}).get("idlist", [])
        if not id_list:
            return None
        return await self._fetch_summary(session, id_list[0])

    async def search_by_title(
        self, session: aiohttp.ClientSession, title: str, author_hint: str = ""
    ) -> Optional[SourceRecord]:
        query = f"{title}[Title]"
        params = {"db": "pubmed", "term": query, "retmode": "json", "retmax": 1}
        res = await fetch_json(session, self.SEARCH_URL, params=params)
        if not res:
            return None
        id_list = res.get("esearchresult", {}).get("idlist", [])
        if not id_list:
            return None
        return await self._fetch_summary(session, id_list[0])

    async def _fetch_summary(self, session: aiohttp.ClientSession, pmid: str) -> Optional[SourceRecord]:
        params = {"db": "pubmed", "id": pmid, "retmode": "json"}
        res = await fetch_json(session, self.BASE_URL, params=params)
        if not res:
            return None
        doc = res.get("result", {}).get(pmid, {})
        if not doc:
            return None
        return self._parse_doc(doc, pmid)

    def _parse_doc(self, doc: dict, pmid: str) -> SourceRecord:
        title = doc.get("title", "").rstrip(".")
        venue = doc.get("fulljournalname", "") or doc.get("source", "")
        pub_date = doc.get("pubdate", "")
        year = pub_date.split()[0] if pub_date else None

        authors: list[Author] = []
        for a in doc.get("authors", []):
            name = a.get("name", "")
            parts = name.split()
            if len(parts) >= 2:
                authors.append(Author(given=" ".join(parts[1:]), family=parts[0], raw=name))
            else:
                authors.append(Author(given="", family=name, raw=name))

        doi = None
        for item in doc.get("articleids", []):
            if item.get("idtype") == "doi":
                doi = item.get("value")
                break

        return SourceRecord(
            source_name=self.name,
            doi=doi,
            title=title,
            authors=authors,
            venue=venue,
            year=year,
            volume=doc.get("volume"),
            number=doc.get("issue"),
            pages=doc.get("pages"),
            url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            raw_response=doc,
        )
