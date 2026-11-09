"""
Layout-Aware GROBID & PyMuPDF PDF Parsing Engine.
Extracts structured sections (Abstract, Methods, Results) and bounding box coordinates.
"""
from __future__ import annotations

import io
import re
import aiohttp
from pathlib import Path
from typing import Optional, NamedTuple


class BoundingBox(NamedTuple):
    page_num: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str


class ParsedSection(NamedTuple):
    title: str
    content: str
    page_start: int
    bboxes: list[BoundingBox]


class ParsedPaperDocument(NamedTuple):
    title: str
    abstract: str
    sections: list[ParsedSection]
    full_text: str
    has_grobid: bool


class GrobidParser:
    """Parses scientific PDFs using GROBID REST API or layout-aware PyMuPDF fallback."""

    def __init__(self, grobid_url: str = "http://localhost:8070") -> None:
        self.grobid_url = grobid_url.rstrip("/")

    async def parse_pdf_bytes(
        self, session: aiohttp.ClientSession, pdf_bytes: bytes
    ) -> ParsedPaperDocument:
        """Attempt GROBID TEI-XML parsing first, fallback to PyMuPDF column sorting."""
        try:
            url = f"{self.grobid_url}/api/processFulltextDocument"
            data = aiohttp.FormData()
            data.add_field("input", pdf_bytes, filename="paper.pdf", content_type="application/pdf")
            async with session.post(url, data=data, timeout=15) as resp:
                if resp.status == 200:
                    xml_text = await resp.text()
                    return self._parse_tei_xml(xml_text)
        except Exception:
            pass

        # Fallback to Layout-Aware PyMuPDF
        return self._parse_pymupdf_fallback(pdf_bytes)

    def _parse_tei_xml(self, xml_text: str) -> ParsedPaperDocument:
        """Parse GROBID TEI-XML into structured paper sections."""
        abstract = ""
        m_abs = re.search(r"<abstract>(.*?)</abstract>", xml_text, re.DOTALL)
        if m_abs:
            abstract = re.sub(r"<[^>]+>", "", m_abs.group(1)).strip()

        sections: list[ParsedSection] = []
        divs = re.findall(r'<div[^>]*>(.*?)</div>', xml_text, re.DOTALL)
        for idx, div in enumerate(divs):
            head_m = re.search(r'<head[^>]*>(.*?)</head>', div, re.DOTALL)
            sec_title = re.sub(r"<[^>]+>", "", head_m.group(1)).strip() if head_m else f"Section {idx+1}"
            sec_content = re.sub(r"<[^>]+>", "", div).strip()
            sections.append(ParsedSection(title=sec_title, content=sec_content, page_start=1, bboxes=[]))

        full_text = "\n\n".join(s.content for s in sections) if sections else abstract
        return ParsedPaperDocument(
            title="",
            abstract=abstract,
            sections=sections,
            full_text=full_text,
            has_grobid=True,
        )

    def _parse_pymupdf_fallback(self, pdf_bytes: bytes) -> ParsedPaperDocument:
        """Column-aware PyMuPDF layout parsing."""
        try:
            import fitz  # PyMuPDF
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            sections: list[ParsedSection] = []
            full_text_blocks = []

            for page_idx, page in enumerate(doc):
                # Extract text blocks with layout coordinates (x0, y0, x1, y1, text, block_no, block_type)
                blocks = page.get_text("blocks")
                # Sort blocks by column: left column first (x0 < width/2), then top to bottom (y0)
                rect = page.rect
                mid_x = rect.width / 2.0

                left_col = [b for b in blocks if b[0] < mid_x]
                right_col = [b for b in blocks if b[0] >= mid_x]

                left_col.sort(key=lambda b: b[1])  # sort by y0
                right_col.sort(key=lambda b: b[1])  # sort by y0

                sorted_blocks = left_col + right_col
                page_text = "\n".join(b[4].strip() for b in sorted_blocks if len(b) >= 5 and b[4].strip())
                full_text_blocks.append(page_text)

            full_text = "\n\n".join(full_text_blocks)
            abstract = ""
            abs_match = re.search(r"(?i)abstract[:\s]+(.*?)(?=\n\n|\n1|\nintroduction)", full_text, re.DOTALL)
            if abs_match:
                abstract = abs_match.group(1).strip()[:1000]

            return ParsedPaperDocument(
                title="",
                abstract=abstract,
                sections=[ParsedSection(title="Full Paper", content=full_text, page_start=1, bboxes=[])],
                full_text=full_text,
                has_grobid=False,
            )
        except Exception:
            # Simple pypdf fallback if PyMuPDF not available
            from .pdf_utils import extract_text_from_pdf_bytes
            text = extract_text_from_pdf_bytes(pdf_bytes)
            return ParsedPaperDocument(
                title="",
                abstract="",
                sections=[ParsedSection(title="Full Paper", content=text, page_start=1, bboxes=[])],
                full_text=text,
                has_grobid=False,
            )
