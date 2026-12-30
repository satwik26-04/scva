"""
Multi-source validation and consensus engine.
Ranks metadata sources and merges records without blindly overwriting.
"""
from __future__ import annotations

from typing import Optional
from .base import SourceRecord
from ..models.citation import Author, BibEntry
from ..models.report import FieldStatus, FieldVerification, MetadataVerification
from ..utils.bib_parser import set_raw_field
from ..utils.field_match import (
    compare_authors, format_pages, is_paper_local_numbering, is_preprint_venue, pages_match, parse_pages, titles_match, venues_match
)


#: Useful for confirming a value, but its years and page ranges are wrong too often to contradict one.
CONFIRM_ONLY_SOURCES = frozenset({"SemanticScholar"})


def is_preprint_record(record: SourceRecord) -> bool:
    """True when a source describes the arXiv version rather than the published one."""
    return is_preprint_venue(record.venue) or (record.doi or "").lower().startswith("10.48550/")


class ConsensusEngine:
    """Merges and verifies BibTeX entry metadata against multiple API source records."""

    def merge_and_verify(
        self, entry: BibEntry, records: list[SourceRecord]
    ) -> tuple[MetadataVerification, BibEntry]:
        """
        Compare BibEntry fields against fetched records.
        Return (MetadataVerification, corrected_BibEntry).
        """
        sources_queried = [r.source_name for r in records]
        published = not entry.is_arxiv_only()

        verifications: list[FieldVerification] = []

        # 1. Title verification
        v_title, best_title = self._verify_field(
            field_name="title",
            bib_val=entry.title,
            records=records,
            extractor=lambda r: r.title,
            compare_func=titles_match,
        )
        verifications.append(v_title)

        # 2. Authors verification
        v_authors, best_authors_rec = self._verify_authors(entry.authors, records)
        verifications.append(v_authors)

        # 3. Year verification
        v_year, best_year = self._verify_field(
            field_name="year",
            bib_val=entry.year or "",
            records=records,
            extractor=lambda r: r.year or "",
            compare_func=lambda b, s: b.strip() == s.strip(),
            published=published,
        )
        verifications.append(v_year)

        # 4. Venue verification
        v_venue, best_venue = self._verify_field(
            field_name="venue",
            bib_val=entry.venue,
            records=records,
            extractor=lambda r: r.venue or "",
            compare_func=venues_match,
            published=published,
        )
        verifications.append(v_venue)

        # 5. Pages verification
        v_pages, best_pages = self._verify_field(
            field_name="pages",
            bib_val=entry.pages or "",
            records=records,
            extractor=lambda r: r.pages or "",
            compare_func=pages_match,
            # Preprints have no proceedings pages, so pages on any record come from the publication
        )
        if v_pages.status == FieldStatus.CORRECTED:
            if is_paper_local_numbering(entry.pages or "", best_pages):
                v_pages.status = FieldStatus.UNVERIFIED
                v_pages.note = f"{v_pages.source} numbers the pages within the paper ({best_pages}); bib value kept"
                v_pages.verified_value = best_pages = entry.pages or ""
            elif parse_pages(entry.pages or "")[1] and best_pages.strip().isdigit():
                # The first page is wrong, but this source cannot supply a full range to replace it
                v_pages.status = FieldStatus.MISMATCH
                v_pages.note = f"{v_pages.source} gives {best_pages} as the first page; check the range by hand"
                v_pages.verified_value = best_pages = entry.pages or ""
            else:
                v_pages.verified_value = best_pages = format_pages(best_pages)
        verifications.append(v_pages)

        # 6. DOI verification
        v_doi, best_doi = self._verify_field(
            field_name="doi",
            bib_val=entry.doi or "",
            records=records,
            extractor=lambda r: r.doi or "",
            compare_func=lambda b, s: b.lower().strip() == s.lower().strip(),
            published=published,
        )
        verifications.append(v_doi)

        # Construct metadata report
        meta = MetadataVerification(
            key=entry.key,
            fields=verifications,
            sources_queried=sources_queried,
            sources_returned=sources_queried,
        )

        # Construct corrected entry
        corrected_entry = BibEntry(
            key=entry.key,
            entry_type=entry.entry_type,
            title=best_title if v_title.status == FieldStatus.CORRECTED else entry.title,
            authors=best_authors_rec if v_authors.status == FieldStatus.CORRECTED else entry.authors,
            year=best_year if v_year.status == FieldStatus.CORRECTED else entry.year,
            venue=best_venue if v_venue.status == FieldStatus.CORRECTED else entry.venue,
            volume=entry.volume,
            number=entry.number,
            pages=best_pages if v_pages.status == FieldStatus.CORRECTED else entry.pages,
            doi=best_doi if v_doi.status == FieldStatus.CORRECTED else entry.doi,
            url=entry.url,
            publisher=entry.publisher,
            arxiv_id=entry.arxiv_id,
            pmid=entry.pmid,
            isbn=entry.isbn,
            edition=entry.edition,
            note=entry.note,
            raw_fields=dict(entry.raw_fields),
        )
        # Rewrite only the fields that were corrected; everything else is exported as written.
        for v in verifications:
            if v.status == FieldStatus.CORRECTED:
                set_raw_field(corrected_entry, v.field_name)

        return meta, corrected_entry

    def _verify_field(
        self,
        field_name: str,
        bib_val: str,
        records: list[SourceRecord],
        extractor,
        compare_func,
        published: bool = False,
    ) -> tuple[FieldVerification, str]:
        """Check one field. The bib is right if any source agrees with it.

        published=True means the bib cites a published version, so a source that only knows the
        preprint can confirm this field but cannot contradict it or fill it in.
        """
        if not records:
            return (
                FieldVerification(
                    field_name=field_name,
                    bib_value=bib_val,
                    verified_value=bib_val,
                    status=FieldStatus.UNVERIFIED,
                ),
                bib_val,
            )

        # Filter records containing non-empty value for this field
        candidates = []
        for r in records:
            val = extractor(r)
            if val:
                candidates.append((val, r))

        if not candidates:
            return (
                FieldVerification(
                    field_name=field_name,
                    bib_value=bib_val,
                    verified_value=bib_val,
                    status=FieldStatus.UNVERIFIED,
                ),
                bib_val,
            )

        def usable(pool: list) -> list:
            return [(v, r) for v, r in pool if not (published and is_preprint_record(r))]

        strong = [(v, r) for v, r in candidates if r.source_name not in CONFIRM_ONLY_SOURCES]
        agreeing = next((r for val, r in strong if bib_val and compare_func(bib_val, val)), None)
        if not agreeing and not usable(strong):  # nothing better contradicts it
            agreeing = next((r for val, r in candidates if bib_val and compare_func(bib_val, val)), None)
        if agreeing:
            return (
                FieldVerification(
                    field_name=field_name,
                    bib_value=bib_val,
                    verified_value=bib_val,
                    status=FieldStatus.CORRECT,
                    source=agreeing.source_name,
                ),
                bib_val,
            )

        # A confirm-only source may suggest a missing value but not contradict an existing one
        remaining = usable(strong) or ([] if bib_val else usable(candidates))
        if not remaining:
            val, rec = (strong or candidates)[0]
            note = (
                f"{rec.source_name} only knows the preprint version" if published and is_preprint_record(rec)
                else f"{rec.source_name} has '{val}', which is not reliable enough to correct the bib"
            )
            return (
                FieldVerification(
                    field_name=field_name,
                    bib_value=bib_val,
                    verified_value=bib_val,
                    status=FieldStatus.UNVERIFIED,
                    note=note,
                ),
                bib_val,
            )
        candidates = remaining

        # Sources are listed in order of reliability
        best_val, best_source = candidates[0][0], candidates[0][1].source_name

        if not bib_val:
            return (
                FieldVerification(
                    field_name=field_name,
                    bib_value="",
                    verified_value=best_val,
                    status=FieldStatus.MISSING,
                    source=best_source,
                    note=f"Not in the BibTeX entry; value found in {best_source}",
                ),
                best_val,
            )

        return (
            FieldVerification(
                field_name=field_name,
                bib_value=bib_val,
                verified_value=best_val,
                status=FieldStatus.CORRECTED,
                source=best_source,
                note=f"Mismatch against {best_source}: bib has '{bib_val}', source has '{best_val}'",
            ),
            best_val,
        )

    def _verify_authors(
        self, bib_authors: list[Author], records: list[SourceRecord]
    ) -> tuple[FieldVerification, list[Author]]:
        """Compare names in order, treating initials as equal to full given names."""
        bib_str = " and ".join(a.full_name() for a in bib_authors)
        candidates = [r for r in records if r.authors]

        def verdict(status: FieldStatus, source: str = "", note: str = "", value: str = bib_str) -> FieldVerification:
            return FieldVerification(
                field_name="authors", bib_value=bib_str, verified_value=value, status=status, source=source, note=note
            )

        if not candidates:
            return verdict(FieldStatus.UNVERIFIED), bib_authors

        outcomes = [(r, compare_authors(bib_authors, r.authors)) for r in candidates]
        for rec, outcome in outcomes:
            if outcome == "match":
                return verdict(FieldStatus.CORRECT, rec.source_name), bib_authors
        for rec, outcome in outcomes:
            if outcome == "source_incomplete":
                note = f"{rec.source_name} lists only the first {len(rec.authors)} of {len(bib_authors)} authors; bib value kept"
                return verdict(FieldStatus.UNVERIFIED, rec.source_name, note), bib_authors

        rec = candidates[0]
        source_str = " and ".join(a.full_name() for a in rec.authors)
        return (
            verdict(
                FieldStatus.MISSING if not bib_authors else FieldStatus.CORRECTED,
                rec.source_name, f"Author mismatch vs {rec.source_name}", source_str,
            ),
            rec.authors,
        )
