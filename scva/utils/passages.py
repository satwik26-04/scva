"""
Full-text helpers: pick the passages of a cited paper that bear on a claim, and locate quotes.

Paper text is stored as pages joined by form feeds (see pdf_utils), so passages and quotes
can be reported with a page number.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

PAGE_BREAK = "\f"
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200
#: Characters of paper text sent with one claim (roughly 5k tokens).
PASSAGE_BUDGET = 20_000

_STOPWORDS = frozenset(
    "the and for that this with from are was were has have had its their our his her they them not but "
    "can may will which who whose when where while than then into onto over under between each other "
    "also use used uses using such these those there here both all any one two more most some been "
    "being does did how what about after before during through however".split()
)


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).lower()
    found = re.findall(r"\d+(?:\.\d+)?|[^\W\d_]{2,}", text)
    return [t if t[0].isdigit() else (t[:-1] if len(t) > 3 and t.endswith("s") else t)
            for t in found if t not in _STOPWORDS]


def find_acronyms(text: str) -> dict[str, str]:
    """Map acronyms to the phrases that define them, e.g. 'center of mass (CoM)' -> {'com': 'center of mass'}."""
    found: dict[str, str] = {}
    for m in re.finditer(r"((?:[A-Za-z]+[\s~-]+){1,8})\(([A-Za-z]{2,8})\)", text):
        acronym = m.group(2).lower()
        words = re.split(r"[\s~-]+", m.group(1).strip(" \t\r\n~-"))
        for size in range(1, len(words) + 1):  # the shortest run of words that spells the acronym
            phrase = words[-size:]
            if phrase[0][0].lower() == acronym[0] and _spells(acronym, phrase):
                found.setdefault(acronym, " ".join(phrase))
                break
    return found


def _spells(acronym: str, phrase: list[str]) -> bool:
    initials = "".join(w[0].lower() for w in phrase)
    significant = "".join(w[0].lower() for w in phrase if w.lower() not in ("of", "the", "and", "for", "in", "to"))
    return acronym in (initials, significant)


def _chunks(text: str) -> list[tuple[int, str]]:
    """Split into (page number, chunk); page is 0 when the text carries no page breaks."""
    pages = text.split(PAGE_BREAK)
    out: list[tuple[int, str]] = []
    for number, page in enumerate(pages, 1):
        page = re.sub(r"\s+", " ", page).strip()
        start = 0
        while start < len(page):
            end = min(len(page), start + CHUNK_CHARS)
            out.append((number if len(pages) > 1 else 0, page[start:end]))
            if end == len(page):
                break
            start = end - CHUNK_OVERLAP
    return out


def select_passages(claim: str, full_text: str, extra_terms: str = "", budget: int = PASSAGE_BUDGET) -> str:
    """Return the parts of full_text most relevant to the claim, in reading order with page labels."""
    chunks = _chunks(full_text)
    if not chunks:
        return ""
    if sum(len(c) for _, c in chunks) > budget:
        counts = [Counter(_tokens(c)) for _, c in chunks]
        doc_freq = Counter(t for c in counts for t in c)
        wanted = set(_tokens(claim)) | set(_tokens(extra_terms))

        def score(i: int) -> float:
            total = sum(
                math.log(1 + len(chunks) / doc_freq[t]) * counts[i][t] / (counts[i][t] + 1)
                for t in wanted if counts[i][t]
            )
            # Bibliography pages repeat every title word but hold no evidence.
            is_bibliography = len(re.findall(r"\b(?:19|20)\d\d\b", chunks[i][1])) >= 6
            return total * (0.3 if is_bibliography else 1.0)

        keep: list[int] = []
        used = 0
        for i in sorted(range(len(chunks)), key=lambda i: (-score(i), i)):
            if used + len(chunks[i][1]) > budget:
                break
            keep.append(i)
            used += len(chunks[i][1])
        chunks = [chunks[i] for i in sorted(keep)]
    return "\n\n".join(f"[p. {page}] {chunk}" if page else chunk for page, chunk in chunks)


def _squash(text: str) -> str:
    """Letters and digits only: PDF extraction breaks spacing, hyphenation and ligatures."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def locate_quote(quote: str, full_text: str, abstract: str) -> str:
    """Say where a quote occurs ('Abstract', 'Full text, p. 4'), or '' when it is not in the paper."""
    parts = [p for p in (_squash(s) for s in re.split(r"\.\.\.|\u2026|\[[^\]]*\]", quote)) if len(p) >= 8]
    if not parts:
        return ""
    if abstract and all(p in _squash(abstract) for p in parts):
        return "Abstract"
    pages = [_squash(p) for p in full_text.split(PAGE_BREAK)]
    if not all(p in "".join(pages) for p in parts):
        return ""
    for number, page in enumerate(pages, 1):
        if parts[0] in page and len(pages) > 1:
            return f"Full text, p. {number}"
    return "Full text"


def text_matches_title(title: str, text: str) -> bool:
    """Guard against fetching the wrong paper: most title words must appear at the start of the text."""
    words = [_squash(w) for w in re.findall(r"[^\W_]+", title) if len(w) > 3]
    if not words:
        return True
    head = _squash(text[:6000])
    return sum(w in head for w in words) / len(words) >= 0.6
