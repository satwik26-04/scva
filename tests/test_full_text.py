import asyncio

import scva.stages.s04_retrieval as s04
from scva.cache.manager import CacheManager
from scva.models.citation import BibEntry
from scva.models.paper import Claim, ClaimSupport, ClaimSupportLabel, PaperKnowledge
from scva.oracle import AIOracle, AIResponse
from scva.reports import generate_markdown_report
from scva.models.report import EntryReport, FinalReport, IntegritySummary, MetadataVerification
from scva.sources.base import SourceRecord
from scva.stages import run_stage_07, run_stage_14
from scva.utils.passages import PASSAGE_BUDGET, find_acronyms, locate_quote, select_passages, text_matches_title

FILLER = "Unrelated prose about weather patterns and gardening habits. " * 60
PAGES = [FILLER] * 12
PAGES[8] = FILLER + " Table 5: Center of Mass [-1.00, 1.00] cm uniform. " + FILLER
FULL_TEXT = "\f".join(PAGES)


class Recorder(AIOracle):
    def __init__(self):
        self.queries = []

    def query(self, q):
        self.queries.append(q)
        return AIResponse(q.query_id, {"label": "FULLY_SUPPORTED", "evidence_quote": "Center of Mass [-1.00, 1.00] cm",
                                       "explanation": "Table 5 gives it."}, 0.9, "", "rec")


def test_oracle_sees_the_full_text_passage_not_only_the_abstract():
    terms = find_acronyms("the center of mass (CoM) matters")["com"]
    claim = Claim("c1", "Qi et al. sample CoM offsets within 1 cm", citation_keys=["qi"], search_terms=terms)
    pk = PaperKnowledge(key="qi", title="T", abstract="We rotate objects.", full_text=FULL_TEXT)
    oracle = Recorder()
    support = run_stage_14(run_stage_07([claim], {"qi": pk}, oracle), {"qi": pk})[0]
    prompt = oracle.queries[0].instruction
    assert "[p. 9]" in prompt and "Center of Mass [-1.00, 1.00] cm" in prompt and len(prompt) < PASSAGE_BUDGET * 1.2
    assert support.evidence_basis == "full_text" and support.evidence_location == "Full text, p. 9"
    assert support.claim == claim.text


def test_full_text_answers_are_not_confused_with_abstract_only_answers():
    claim, oracle = Claim("c1", "X", citation_keys=["k"]), Recorder()
    for text in ("", "body text"):
        run_stage_07([claim], {"k": PaperKnowledge(key="k", abstract="A", full_text=text)}, oracle)
    assert oracle.queries[0].query_id != oracle.queries[1].query_id


def test_high_word_overlap_is_still_judged_by_the_oracle():
    oracle = Recorder()
    run_stage_07([Claim("c", "robots learn grasping", citation_keys=["k"])],
                 {"k": PaperKnowledge(key="k", abstract="robots learn grasping")}, oracle)
    assert len(oracle.queries) == 1


def test_invented_quote_is_flagged():
    pk = PaperKnowledge(key="k", abstract="A real sentence about robots.", full_text="")
    cs = ClaimSupport("c", "k", ClaimSupportLabel.FULLY_SUPPORTED, "e", "A sentence nobody wrote")
    assert "not found" in run_stage_14([cs], {"k": pk})[0].evidence_location


def test_quote_matching_survives_pdf_spacing_and_ellipses():
    assert locate_quote("five random seeds", "intro\fover five ran-\ndom  seeds", "") == "Full text, p. 2"
    assert locate_quote("robots learn ... from demonstration", "", "Robots learn quickly from demonstration.") == "Abstract"


def test_short_paper_is_sent_whole():
    assert select_passages("anything", "page one\fpage two") == "[p. 1] page one\n\n[p. 2] page two"


def test_wrong_pdf_is_rejected():
    assert text_matches_title("Rapid Motor Adaptation for Robots", "RapidMotor Adaptation\nfor Robots")
    assert not text_matches_title("Rapid Motor Adaptation for Robots", "Complementarity-free contact modelling")


def test_retrieval_uses_arxiv_id_from_records_and_keeps_abstract_when_cached(tmp_path, monkeypatch):
    calls = []

    async def lookup(entry, session, s2):
        return [SourceRecord("S2", title=entry.title, abstract="ABS", arxiv_id="2210.04887")]

    async def fetch(session, url, **kwargs):
        calls.append(url)
        return b"%PDF-1.5"

    async def no_batch(self, session, ids):
        return {}

    monkeypatch.setattr(s04.SemanticScholarSource, "fetch_batch", no_batch)
    monkeypatch.setattr(s04, "_lookup", lookup)
    monkeypatch.setattr(s04, "fetch_bytes", fetch)
    monkeypatch.setattr(s04, "extract_text_from_pdf_bytes", lambda data, pages: "Hand Rotation Paper\fbody")
    cache = CacheManager(tmp_path / "c.db")
    entry = BibEntry(key="qi", entry_type="inproceedings", title="Hand Rotation Paper", venue="CoRL")
    for _ in range(2):  # the second run is served from the cache
        pk = asyncio.run(s04.run_stage_04_05([entry], cache))["qi"]
        assert pk.full_text.endswith("body") and pk.abstract == "ABS" and pk.pdf_available
    assert calls == ["https://arxiv.org/pdf/2210.04887"]
    cache.close()


def test_report_prints_the_claim_and_the_assessment_separately(tmp_path):
    cs = ClaimSupport("c", "k", ClaimSupportLabel.INDIRECT_SUPPORT, "the reasoning", claim="the manuscript sentence")
    report = FinalReport(IntegritySummary(), [EntryReport("k", MetadataVerification("k"), [cs])])
    text = generate_markdown_report(report, tmp_path / "r.md").read_text(encoding="utf-8")
    assert '[INDIRECT_SUPPORT] Claim: *"the manuscript sentence"*' in text and "the reasoning" in text
