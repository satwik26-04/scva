import asyncio

import aiohttp
import pytest

import scva.sources.dblp as dblp
import scva.sources.openreview as openreview
import scva.sources.semantic_scholar as s2
from scva.models.citation import Author
from scva.models.report import FieldStatus
from scva.sources.base import SourceRecord
from scva.sources.consensus import ConsensusEngine
from scva.utils.bib_parser import parse_bib_string
from scva.utils.field_match import compare_authors, venues_match


def run(coro_fn):
    async def main():
        async with aiohttp.ClientSession() as session:
            return await coro_fn(session)
    return asyncio.run(main())


def fake_fetch(monkeypatch, module, reply):
    calls = []

    async def fetch_json(session, url, **kwargs):
        calls.append({"url": url, **kwargs})
        return reply(url) if callable(reply) else reply

    monkeypatch.setattr(module, "fetch_json", fetch_json)
    return calls


def rows(*records):
    return {"results": {"bindings": [{k: {"value": v} for k, v in r.items()} for r in records]}}


def test_dblp_prefers_the_publication_and_orders_authors(monkeypatch):
    conf = {"p": "conf/iclr/x", "title": "Divide-and-Conquer Reinforcement Learning.", "year": "2018", "venue": "ICLR (Poster)"}
    corr = {**conf, "p": "corr/x", "year": "2017", "venue": "CoRR"}
    calls = fake_fetch(monkeypatch, dblp, rows(corr, {**conf, "pos": "2", "name": "Avi Singh 0001"}, {**conf, "pos": "1", "name": "Dibya Ghosh"}))
    rec = run(lambda s: dblp.DBLPSource().search_by_title(s, 'Divide-and-Conquer Reinforcement Learning" } #'))
    assert (rec.venue, rec.year) == ("ICLR (Poster)", "2018")
    assert [a.full_name() for a in rec.authors] == ["Dibya Ghosh", "Avi Singh"]
    assert '"divide and conquer reinforcement learning"' in calls[0]["params"]["query"]  # quotes cannot leak in


def test_dblp_refuses_a_doi_that_would_break_the_query(monkeypatch):
    calls = fake_fetch(monkeypatch, dblp, rows())
    assert run(lambda s: dblp.DBLPSource().fetch_by_doi(s, "10.1/x> } DROP")) is None and calls == []


def test_semantic_scholar_batch_maps_results_to_ids(monkeypatch):
    calls = fake_fetch(monkeypatch, s2, [{"title": "A", "journal": {"pages": "1-9"}}, None])
    make = s2.SemanticScholarSource.paper_id
    ids = [make("10.1/a", None), make(None, "1711.09874v2"), make(None, None)]
    found = run(lambda s: s2.SemanticScholarSource().fetch_batch(s, ids))
    assert ids == ["DOI:10.1/a", "ArXiv:1711.09874", ""] and calls[0]["json_body"] == {"ids": ids[:2]}
    assert list(found) == ["DOI:10.1/a"] and found["DOI:10.1/a"].pages == "1-9"


@pytest.mark.parametrize("venue, expected", [
    ("ICLR 2026 Poster", ("ICLR", "2026")),
    ("ICLR 2023 notable top 5%", ("ICLR", "2023")),
    ("Submitted to ICLR 2026", None),
    ("ICLR 2024 Conference Withdrawn Submission", None),
    ("CoRR 2019", None),
])
def test_openreview_counts_only_accepted_papers(monkeypatch, venue, expected):
    note = {"id": "n", "content": {"title": {"value": "Some Title Here"}, "venue": {"value": venue}, "authors": {"value": ["A B"]}}}
    fake_fetch(monkeypatch, openreview, {"notes": [note]})
    rec = run(lambda s: openreview.OpenReviewSource().search_by_title(s, "Some Title Here"))
    assert (rec and (rec.venue, rec.year)) == expected


def field(bib_fields, name, *records):
    entry = parse_bib_string("@inproceedings{a, title={Some Title}, booktitle={ICLR}, %s}" % bib_fields)[0]
    meta, _ = ConsensusEngine().merge_and_verify(entry, list(records))
    return next(f for f in meta.fields if f.field_name == name).status


def test_semantic_scholar_confirms_but_never_overrules():
    weak = SourceRecord("SemanticScholar", title="Some Title", year="2017", pages="129-136", venue="ICLR")
    crossref = SourceRecord("Crossref", title="Some Title", pages="129-137", year="2018")
    assert field("year={2018}", "year", weak) is FieldStatus.UNVERIFIED
    assert field("year={2017}", "year", weak) is FieldStatus.CORRECT
    assert field("pages={129--137}", "pages", crossref, weak) is FieldStatus.CORRECT
    assert field("pages={129--136}", "pages", crossref, weak) is FieldStatus.CORRECTED


def test_group_prefix_and_spelling_variants_are_the_same_author():
    def names(*full):
        return [Author(given=n.rpartition(" ")[0], family=n.rpartition(" ")[2]) for n in full]
    assert compare_authors(names("Marcin Andrychowicz"), names("OpenAI: Marcin Andrychowicz")) == "match"
    assert compare_authors(names("Volodymyr Mnih"), names("Volodymir Mnih")) == "match"
    assert compare_authors(names("Mark Doe"), names("Mary Doe")) is None


def test_datasets_and_benchmarks_track_matches_dblp_name():
    bib = "Proceedings of the Neural Information Processing Systems Track on Datasets and Benchmarks"
    assert venues_match(bib, "NeurIPS Datasets and Benchmarks")
    assert not venues_match(bib, "ICML")
