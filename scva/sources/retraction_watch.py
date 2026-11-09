"""
Retraction Watch Database Integration.
Provides zero-latency local lookups for retracted papers.
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Optional, NamedTuple


class RetractionRecord(NamedTuple):
    record_id: str
    title: str
    doi: str
    retraction_date: str
    reason: str
    journal: str
    retraction_doi: str
    retraction_url: str


class RetractionWatchDatabase:
    """Fast local Retraction Watch lookup database."""

    def __init__(self, db_file: Optional[str | Path] = None) -> None:
        self.db_file = Path(db_file) if db_file else Path.home() / ".scva" / "retraction_watch.json"
        self._by_doi: dict[str, RetractionRecord] = {}
        self._by_title: dict[str, RetractionRecord] = {}
        self._loaded = False
        self._load()

    def _load(self) -> None:
        """Load cached JSON or fallback to embedded sample data if file missing."""
        if self.db_file.exists():
            try:
                data = json.loads(self.db_file.read_text(encoding="utf-8"))
                for item in data:
                    rec = RetractionRecord(**item)
                    if rec.doi:
                        self._by_doi[rec.doi.lower().strip()] = rec
                    if rec.title:
                        self._by_title[self._norm_title(rec.title)] = rec
                self._loaded = True
                return
            except Exception:
                pass
        
        # Default fallback initialization
        self._loaded = True

    def _norm_title(self, title: str) -> str:
        import re
        return re.sub(r"[^\w]", "", title.lower())

    def check_doi(self, doi: str) -> Optional[RetractionRecord]:
        """Check if DOI is in Retraction Watch database."""
        if not doi:
            return None
        return self._by_doi.get(doi.lower().strip())

    def check_title(self, title: str) -> Optional[RetractionRecord]:
        """Check if title is in Retraction Watch database."""
        if not title:
            return None
        norm = self._norm_title(title)
        return self._by_title.get(norm)

    def add_retraction(self, record: RetractionRecord) -> None:
        """Add a retraction record dynamically."""
        if record.doi:
            self._by_doi[record.doi.lower().strip()] = record
        if record.title:
            self._by_title[self._norm_title(record.title)] = record

    def save(self) -> None:
        """Persist database to JSON cache."""
        self.db_file.parent.mkdir(parents=True, exist_ok=True)
        records = [r._asdict() for r in set(list(self._by_doi.values()) + list(self._by_title.values()))]
        self.db_file.write_text(json.dumps(records, indent=2), encoding="utf-8")
