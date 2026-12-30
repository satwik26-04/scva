"""
PDF extraction and reading utilities using pypdf.
"""
from __future__ import annotations

import io
import logging
from pathlib import Path
import pypdf

# pypdf logs every font it cannot fully decode; the text is still usable
logging.getLogger("pypdf").setLevel(logging.CRITICAL)


def extract_text_from_pdf_bytes(pdf_bytes: bytes, max_pages: int = 20) -> str:
    """Extract plain text from raw PDF bytes, with pages separated by form feeds."""
    try:
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        pages_text = []
        for idx, page in enumerate(reader.pages):
            if idx >= max_pages:
                break
            text = page.extract_text()
            # Keep empty pages so page numbers stay right. Lone surrogates cannot be stored or sent.
            pages_text.append((text or "").replace("\f", " ").encode("utf-8", "ignore").decode("utf-8"))
        text = "\f".join(pages_text)
        return text if text.strip("\f \n") else ""
    except Exception as e:
        return ""


def extract_text_from_pdf_file(pdf_path: str | Path, max_pages: int = 20) -> str:
    """Extract plain text from local PDF file."""
    path = Path(pdf_path)
    if not path.exists():
        return ""
    try:
        bytes_content = path.read_bytes()
        return extract_text_from_pdf_bytes(bytes_content, max_pages=max_pages)
    except Exception:
        return ""
