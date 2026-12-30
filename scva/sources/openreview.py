"""
OpenReview: confirms acceptance at venues that publish there (ICLR, NeurIPS, ICML, CoRL, ...).
"""
from __future__ import annotations

import re
from typing import Any, Optional

import aiohttp

from .base import MetadataSource, SourceRecord
from ..models.citation import Author
from ..utils.async_utils import fetch_json
from ..utils.field_match import is_preprint_venue
from ..utils.text_utils import title_similarity

_NOT_ACCEPTED = re.compile(r"submitted|submission|withdrawn|reject", re.IGNORECASE)
_DECISION = re.compile(r"\b(?:(?:19|20)\d\d|conference|poster|oral|spotlight|notable|top|regular|\d+%?)\b|[%-]", re.IGNORECASE)


class OpenReviewSource(MetadataSource):
    name = "OpenReview"
    reliability_weight = 0.90

    # Venues moved from the first API to the second around 2023; neither has everything.
    SEARCH_URLS = ("https://api2.openreview.net/notes/search", "https://api.openreview.net/notes/search")

    async def fetch_by_doi(self, session: aiohttp.ClientSession, doi: str) -> Optional[SourceRecord]:
        return None  # OpenReview does not assign DOIs

    async def search_by_title(
        self, session: aiohttp.ClientSession, title: str, author_hint: str = ""
    ) -> Optional[SourceRecord]:
        for url in self.SEARCH_URLS:
            resp = await fetch_json(session, url, params={"term": title, "limit": 10})
            for note in (resp or {}).get("notes", []):
                rec = self._parse_note(note)
                if rec and title_similarity(title, rec.title) >= 0.95:
                    return rec
        return None

    def _parse_note(self, note: dict) -> Optional[SourceRecord]:
        content = note.get("content") or {}

        def get(name: str) -> Any:
            value = content.get(name)
            return value.get("value") if isinstance(value, dict) else value  # API v2 wraps values

        venue = get("venue")
        if not isinstance(venue, str) or _NOT_ACCEPTED.search(venue) or is_preprint_venue(venue):
            return None
        year = re.search(r"\b(?:19|20)\d\d\b", venue)
        authors = []
        for name in get("authors") or []:
            given, _, family = str(name).strip().rpartition(" ")
            authors.append(Author(given=given, family=family, raw=str(name)))
        return SourceRecord(
            source_name=self.name,
            title=str(get("title") or ""),
            authors=authors,
            venue=re.sub(r"\s+", " ", _DECISION.sub(" ", venue)).strip(),
            year=year.group(0) if year else None,
            url=f"https://openreview.net/forum?id={note.get('forum') or note.get('id')}",
        )
