"""
Unpaywall REST API Integration.
Discovers free, legal open-access PDF URLs for paywalled papers.
"""
from __future__ import annotations

from typing import Optional
import aiohttp

from ..config import ConfigManager
from ..utils.async_utils import fetch_json


class UnpaywallResolver:
    """Retrieves open-access PDF URLs via Unpaywall API."""

    BASE_URL = "https://api.unpaywall.org/v2"

    def __init__(self) -> None:
        self.config = ConfigManager()

    async def get_oa_pdf_url(self, session: aiohttp.ClientSession, doi: str) -> Optional[str]:
        """Fetch best legal open-access PDF URL for a DOI."""
        if not doi:
            return None
        clean_doi = doi.strip()
        mailto = self.config.get_key("crossref_mailto") or "scva-unpaywall@research-community.org"
        url = f"{self.BASE_URL}/{clean_doi}"
        params = {"email": mailto}

        res = await fetch_json(session, url, params=params)
        if not res:
            return None

        best_loc = res.get("best_oa_location", {}) or {}
        pdf_url = best_loc.get("url_for_pdf") or best_loc.get("url")
        if pdf_url:
            return pdf_url

        # Check alternative OA locations
        for loc in res.get("oa_locations", []):
            p_url = loc.get("url_for_pdf")
            if p_url:
                return p_url

        return None
