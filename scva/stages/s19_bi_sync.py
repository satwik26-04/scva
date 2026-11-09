r"""
Stage 19: Bi-Directional TeX and BibTeX Citation Key Synchronization.
Safely updates \cite{old_key} occurrences in .tex files when preprints are upgraded to formal venue keys.
"""
from __future__ import annotations

import re
from pathlib import Path


def sync_tex_citation_keys(
    tex_path: str | Path, key_replacements: dict[str, str]
) -> tuple[str, int]:
    """
    Replace updated citation keys in .tex manuscript cleanly without destroying TeX comments or formatting.
    Returns (updated_tex_content, total_replacements_count).
    """
    path = Path(tex_path)
    if not path.exists() or not key_replacements:
        return "", 0

    content = path.read_text(encoding="utf-8", errors="replace")
    total_count = 0

    for old_key, new_key in key_replacements.items():
        if old_key == new_key:
            continue
        # Match \cite{..., old_key, ...}
        pattern = r'(\\cite(?:p|t|alt|author)?\*?\{[^}]*?\b)' + re.escape(old_key) + r'(\b[^}]*?\})'
        
        def _replace_func(m):
            nonlocal total_count
            total_count += 1
            return m.group(1) + new_key + m.group(2)

        content, num = re.subn(pattern, _replace_func, content)

    return content, total_count
