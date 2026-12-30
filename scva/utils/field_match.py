"""
Comparison rules for bibliographic fields.

Sources abbreviate names, drop end pages and shorten venues. These rules separate such
harmless differences from real errors.
"""
from __future__ import annotations

import re
from typing import Optional

from ..models.citation import Author
from .text_utils import normalize_author_name, normalize_title, title_similarity

# Pages


def parse_pages(pages: str) -> tuple[str, str]:
    """Normalise a page field to (first, last); last is '' for a single page or article number."""
    text = re.sub(r"[{}]", "", pages or "").replace("~", " ").strip().lower()
    text = re.sub(r"^(?:pages?|pp?|paper|article|art|no)\b\.?\s*", "", text)
    text = re.sub(r"\s*(?:\\textendash|\\textemdash|[-\u2010-\u2015\u2212])+\s*", "-", text)
    text = text.strip(" .-")
    if text.count("-") != 1:
        return text, ""
    first, last = (p.strip() for p in text.split("-"))
    # Abbreviated end page: 5977-84 means 5977-5984
    if first.isdigit() and last.isdigit() and len(last) < len(first):
        last = first[: len(first) - len(last)] + last
    return first, "" if last == first else last


def pages_match(bib: str, source: str) -> bool:
    """True when the source does not contradict the bib. A source may list only the first page."""
    b, s = parse_pages(bib), parse_pages(source)
    return b == s or (b[0] == s[0] and not s[1])


def is_paper_local_numbering(bib: str, source: str) -> bool:
    """The source counts pages from 1 within the paper (1-7) while the bib has proceedings pages."""
    b, s = parse_pages(bib), parse_pages(source)
    if not all(p.isdigit() for p in b + s) or s[0] != "1" or b[0] == "1":
        return False
    return int(b[1]) - int(b[0]) == int(s[1]) - 1


def format_pages(pages: str) -> str:
    """BibTeX style: an en dash is written '--'."""
    text = re.sub(r"(?<=\w)\s*[-\u2010-\u2015]+\s*(?=\w)", "--", pages.strip())
    first, _, last = text.partition("--")
    return first if first == last else text


# Titles


def titles_match(bib: str, source: str) -> bool:
    """Similar titles, or a source that lists the title without its subtitle."""
    if title_similarity(bib, source) > 0.85:
        return True
    main = re.split(r":\s", bib, maxsplit=1)[0]
    return main != bib and len(normalize_title(source).split()) >= 2 and normalize_title(main) == normalize_title(source)


# Venues

_PREPRINT = re.compile(r"\b(?:arxiv|corr|biorxiv|medrxiv|ssrn|preprint)\b", re.IGNORECASE)
_VENUE_NOISE = frozenset("the of on and in for proceedings proc advances annual ieee acm cvf rsj sice".split())
_ACRONYMS = {
    "neurips": "neural information processing systems",
    "nips": "neural information processing systems",
    "cvpr": "conference computer vision pattern recognition",
    "iros": "international conference intelligent robots systems",
    "corl": "conference robot learning",
    "rss": "robotics science systems",
    "ijrr": "international journal robotics research",
}


def is_preprint_venue(venue: str) -> bool:
    return bool(_PREPRINT.search(venue or ""))


def _venue_words(venue: str) -> list[str]:
    text = re.sub(r"\([^)]*\)", " ", venue)
    words = normalize_title(re.sub(r"[-/&.:]", " ", text)).split()
    if len(words) > 1:  # 'NeurIPS Datasets and Benchmarks'; a lone acronym is compared as such
        words = [part for w in words for part in _ACRONYMS.get(w, w).split()]
    return [w for w in words if w not in _VENUE_NOISE and not re.fullmatch(r"\d+(?:st|nd|rd|th)?", w)]


def venues_match(bib: str, source: str) -> bool:
    """Same venue, allowing for acronyms, abbreviated words and extra words such as the year."""
    if title_similarity(bib, source) > 0.85:
        return True
    a, b = _venue_words(bib), _venue_words(source)
    if not a or not b:
        return False
    if a == b:
        return True
    # One contains the other (4+ words, so 'Nature' does not match 'Nature Communications')
    if min(len(a), len(b)) >= 4 and (set(a) <= set(b) or set(b) <= set(a)):
        return True
    # Word-by-word abbreviations: 'IEEE Trans. Robotics'
    if len(a) == len(b) > 1 and all(x.startswith(y) or y.startswith(x) for x, y in zip(a, b)):
        return True
    return _acronym_match(bib, a, b) or _acronym_match(source, b, a)


def _acronym_match(long_raw: str, long_words: list[str], short_words: list[str]) -> bool:
    if len(short_words) != 1:
        return False
    acronym = short_words[0]
    in_parentheses = [normalize_title(p).split() for p in re.findall(r"\(([^)]*)\)", long_raw)]
    if any(acronym in p for p in in_parentheses):
        return True
    if len(long_words) >= 3 and "".join(w[0] for w in long_words) == acronym:
        return True
    expansion = _ACRONYMS.get(acronym, "").split()
    return bool(expansion) and set(expansion) <= set(long_words)


# Authors


def _comparable_name(author: Author) -> str:
    # Crossref can put a group in front of the first author: 'OpenAI: Marcin Andrychowicz'
    return normalize_author_name(author.full_name().rpartition(": ")[2])


def _same_author(a: Author, b: Author) -> bool:
    name_a, name_b = _comparable_name(a), _comparable_name(b)
    if name_a == name_b:
        return True
    words_a, words_b = name_a.split(), name_b.split()
    if not words_a or not words_b:
        return False
    # Family name last; given names may be initials or missing ('S. Lloyd' = 'Stuart P. Lloyd')
    if words_a[-1] != words_b[-1]:
        return title_similarity(name_a, name_b) > 0.85
    if len(words_a) == 1 or len(words_b) == 1:
        return True
    first_a, first_b = words_a[0], words_b[0]
    # Similarity allows spelling variants (Volodymyr / Volodymir) but not Mark / Mary
    return first_a.startswith(first_b) or first_b.startswith(first_a) or title_similarity(first_a, first_b) > 0.85


def compare_authors(bib: list[Author], source: list[Author]) -> Optional[str]:
    """Return 'match', 'source_incomplete' (the source stops early), or None for a real mismatch."""
    truncated = bool(bib) and bib[-1].full_name().strip().lower() == "others"
    names = bib[:-1] if truncated else bib
    if not names or not source:
        return None
    if not all(_same_author(a, b) for a, b in zip(names, source)):
        return None
    if len(names) == len(source) or (truncated and len(names) < len(source)):
        return "match"
    return "source_incomplete" if len(source) < len(names) else None
