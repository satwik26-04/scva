"""Each citation must be paired with the sentence it appears in, not a neighbouring one."""
from scva.utils.tex_parser import parse_tex_string


def sentences(tex: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for occ in parse_tex_string(tex):
        found.setdefault(occ.key, []).append(occ.sentence)
    return found


def test_adjacent_cited_sentences_on_separate_lines():
    s = sentences(
        "Alpha grasps cubes~\\cite{a}.\nBeta rotates pens~\\cite{b}.\nGamma opens doors~\\cite{c}.\n"
    )
    assert "Alpha" in s["a"][0] and "Beta" not in s["a"][0]
    assert "Beta" in s["b"][0] and "Alpha" not in s["b"][0]
    assert "Gamma" in s["c"][0] and "Beta" not in s["c"][0]


def test_several_cited_sentences_on_one_line():
    s = sentences("Alpha grasps cubes~\\cite{a}. Beta rotates pens~\\cite{b}. Nothing here.")
    assert s["a"][0].startswith("Alpha") and "Beta" not in s["a"][0]
    assert s["b"][0].startswith("Beta") and "Nothing" not in s["b"][0]


def test_same_key_cited_twice_gets_both_sentences():
    s = sentences("Alpha grasps cubes~\\cite{a}. Later work extends it~\\cite{a}.")
    assert s["a"][0].startswith("Alpha") and s["a"][1].startswith("Later")


def test_sentence_wrapped_over_many_lines():
    s = sentences("First one~\\cite{a}.\nThe method\nuses\na long\nwrapped\nsentence~\\cite{b}\nthat ends here. Next.")
    assert s["b"][0].startswith("The method") and s["b"][0].endswith("that ends here.")


def test_does_not_cross_paragraphs_sections_items_or_environments():
    s = sentences(
        "Intro text without a stop\n\nPara~\\cite{p}\n\\section{Next}\nBody~\\cite{q}\n"
        "\\begin{itemize}\n\\item One~\\cite{r}\n\\item Two~\\cite{t}\n\\end{itemize}\nAfter~\\cite{u}\n"
    )
    assert "Intro" not in s["p"][0] and "Next" not in s["p"][0]
    assert "One" not in s["q"][0]
    assert "One" in s["r"][0] and "Two" not in s["r"][0]
    assert "Two" in s["t"][0] and "One" not in s["t"][0] and "After" not in s["t"][0]
    assert "Two" not in s["u"][0]


def test_abbreviations_do_not_split_sentences():
    s = sentences("We follow Eq. 3 of Chen et al. \\cite{a} here. Then we stop.")
    assert s["a"][0].startswith("We follow") and s["a"][0].endswith("here.")


def test_et_al_can_end_a_sentence():
    s = sentences("This extends Chen et al. We also use pens~\\cite{b}.")
    assert s["b"][0].startswith("We also")
