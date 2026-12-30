"""
DBLP Computer Science Bibliography, through its public SPARQL service.

The older search API (dblp.org/search) now answers scripts with a bot check.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

import aiohttp

from .base import MetadataSource, SourceRecord
from ..models.citation import Author
from ..utils.async_utils import fetch_json
from ..utils.field_match import is_preprint_venue
from ..utils.text_utils import title_similarity

_QUERY = """PREFIX dblp: <https://dblp.org/rdf/schema#>
PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>
SELECT ?p ?title ?year ?venue ?pages ?doi ?pos ?name WHERE {
  %s
  ?p dblp:title ?title .
  OPTIONAL { ?p dblp:yearOfPublication ?year }
  OPTIONAL { ?p dblp:publishedIn ?venue }
  OPTIONAL { ?p dblp:pagination ?pages }
  OPTIONAL { ?p dblp:doi ?doi }
  OPTIONAL { ?p dblp:hasSignature ?s . ?s dblp:signatureOrdinal ?pos ; dblp:signatureDblpName ?name }
} LIMIT 500"""


class DBLPSource(MetadataSource):
    name = "DBLP"
    reliability_weight = 0.95  # High reliability for CS venues (ICML, NeurIPS, ICLR, etc.)

    SPARQL_URL = "https://sparql.dblp.org/sparql"

    async def fetch_by_doi(self, session: aiohttp.ClientSession, doi: str) -> Optional[SourceRecord]:
        clean = doi.strip()
        if not re.fullmatch(r"10\.[^\s<>\"{}|\\^`]+", clean):
            return None  # would not be a valid IRI in the query
        iris = " ".join(f"<https://doi.org/{d}>" for d in dict.fromkeys((clean, clean.lower(), clean.upper())))
        records = await self._query(session, f"VALUES ?d {{ {iris} }} ?p dblp:doi ?d .")
        return records[0] if records else None

    async def search_by_title(
        self, session: aiohttp.ClientSession, title: str, author_hint: str = ""
    ) -> Optional[SourceRecord]:
        # Letters and digits only, so nothing from the .bib can alter the query
        words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", title).lower())
        words = list(dict.fromkeys(w for w in words if len(w) > 1))
        if not words:
            return None
        records = await self._query(
            session, f'?text ql:contains-entity ?title . ?text ql:contains-word "{" ".join(words)}" .'
        )
        matches = [r for r in records if title_similarity(title, r.title) >= 0.85]
        # DBLP lists the preprint (CoRR) and the publication separately: prefer the publication
        return min(matches, key=lambda r: (is_preprint_venue(r.venue), -title_similarity(title, r.title)), default=None)

    async def _query(self, session: aiohttp.ClientSession, pattern: str) -> list[SourceRecord]:
        resp = await fetch_json(
            session,
            self.SPARQL_URL,
            params={"query": _QUERY % pattern},
            headers={"Accept": "application/sparql-results+json"},
            timeout=40,
        )
        rows = ((resp or {}).get("results") or {}).get("bindings", [])
        grouped: dict[str, list[dict[str, str]]] = {}
        for row in rows:
            flat = {k: v.get("value", "") for k, v in row.items()}
            grouped.setdefault(flat.get("p", ""), []).append(flat)
        return [self._parse_rows(url, group) for url, group in grouped.items()]

    def _parse_rows(self, url: str, rows: list[dict[str, str]]) -> SourceRecord:
        first = rows[0]
        names = {int(r["pos"]): r["name"] for r in rows if r.get("pos", "").isdigit() and r.get("name")}
        authors = []
        for _, name in sorted(names.items()):
            name = re.sub(r"\s+\d{4}$", "", name)  # homonym suffix, e.g. 'Yang Liu 0001'
            given, _, family = name.rpartition(" ")
            authors.append(Author(given=given, family=family, raw=name))
        return SourceRecord(
            source_name=self.name,
            doi=re.sub(r"^https?://doi\.org/", "", first.get("doi", "")) or None,
            title=first.get("title", "").rstrip("."),
            authors=authors,
            venue=first.get("venue", ""),
            year=first.get("year") or None,
            pages=first.get("pages") or None,
            url=url,
        )
