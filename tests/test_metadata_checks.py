import json

import pytest

import scva
from scva.models.citation import Author
from scva.models.report import FieldStatus, FinalReport, IntegritySummary
from scva.sources.base import SourceRecord
from scva.sources.consensus import ConsensusEngine
from scva.utils.bib_parser import bib_entry_to_string, parse_bib_string
from scva.utils.field_match import format_pages, pages_match, parse_pages, venues_match


def authors(*names):
    return [Author(given=n.rpartition(" ")[0], family=n.rpartition(" ")[2], raw=n) for n in names]


def check(bib, *records):
    entry = parse_bib_string(bib)[0]
    meta, corrected = ConsensusEngine().merge_and_verify(entry, list(records))
    return {f.field_name: f for f in meta.fields}, bib_entry_to_string(corrected)


ICLR = """@inproceedings{ghosh2018,
  author = {Ghosh, Dibya and Singh, Avi}, title = {{Divide-and-Conquer} Reinforcement Learning},
  booktitle = {International Conference on Learning Representations}, year = {2018},
  address = {Vancouver}, series = {S}, note = {To appear}, month = jan
}"""


# Pages


@pytest.mark.parametrize("bib, source, same", [
    ("3--20", "3-20", True),
    ("3\u201320", "3-20", True),
    ("3 - 20", "3-20", True),
    ("pp. 3--20", "3-20", True),
    ("5977--84", "5977-5984", True),
    ("28--35", "28", True),          # source knows only the first page
    ("28", "28-35", False),          # bib is missing the last page
    ("7--7", "7", True),
    ("eadc9244", "eadc9244", True),
    ("Paper~11", "11", True),
    ("3--20", "3-21", False),
    ("3--20", "4-20", False),
    ("129--137", "192-137", False),
    ("28--35", "82", False),
    ("104136", "104163", False),
])
def test_page_comparison(bib, source, same):
    assert pages_match(bib, source) is same


def test_page_parsing_and_output_format():
    assert parse_pages("1--1") == ("1", "")
    assert format_pages("5977-5984") == "5977--5984" == format_pages("5977\u20135984") == format_pages("5977--5984")


def test_wrong_pages_are_corrected_in_bibtex_style():
    fields, out = check("@article{a, title={Some Title Here}, journal={J}, pages={5977--5948}}",
                        SourceRecord("Crossref", title="Some Title Here", pages="5977-5984"))
    assert fields["pages"].status is FieldStatus.CORRECTED and "pages={5977--5984}" in out


def test_pages_numbered_within_the_paper_do_not_overwrite_proceedings_pages():
    fields, out = check("@article{a, title={Some Title Here}, journal={J}, pages={5850--5856}}",
                        SourceRecord("Crossref", title="Some Title Here", pages="1-7"))
    assert fields["pages"].status is FieldStatus.UNVERIFIED and "pages={5850--5856}" in out


def test_proceedings_pages_on_a_preprint_record_still_count():
    rec = SourceRecord("OpenAlex", title="Some Title Here", venue="arXiv", pages="1407-1416")
    fields, out = check("@inproceedings{a, title={Some Title Here}, booktitle={ICML}, pages={1470--1416}}", rec)
    assert fields["pages"].status is FieldStatus.CORRECTED and "pages={1407--1416}" in out


def test_first_page_only_source_flags_but_does_not_rewrite_a_range():
    fields, out = check("@article{a, title={Some Title Here}, journal={J}, pages={82--35}}",
                        SourceRecord("Crossref", title="Some Title Here", pages="28"))
    assert fields["pages"].status is FieldStatus.MISMATCH and "28" in fields["pages"].note and "pages={82--35}" in out


def test_article_number_repeated_as_a_range_is_written_once():
    assert format_pages("104136-104136") == "104136"


def test_requests_to_one_host_are_paced():
    import asyncio
    import time
    from scva.utils.async_utils import _pacer
    active = peak = 0

    async def call():
        nonlocal active, peak
        async with _pacer("https://api.crossref.org/works/x"):
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1

    async def main():
        await asyncio.gather(*(call() for _ in range(4)))

    start = time.monotonic()
    asyncio.run(main())
    assert peak == 1 and time.monotonic() - start >= 0.55


def test_a_source_that_keeps_refusing_is_dropped_for_the_run(server):
    import asyncio
    import aiohttp
    from scva.utils.async_utils import fetch_json
    server.status = 429

    async def main():
        async with aiohttp.ClientSession() as session:
            for _ in range(5):
                assert await fetch_json(session, server.url, retries=2, backoff=0.01, params=None) is None

    asyncio.run(main())
    assert server.hits == 4  # two requests, two tries each; the other three are skipped


# Preprint versus published


def test_preprint_record_does_not_overwrite_the_published_version():
    fields, out = check(ICLR, SourceRecord("OpenAlex", title="Divide-and-Conquer Reinforcement Learning", year="2017",
                                           venue="arXiv (Cornell University)", doi="10.48550/arxiv.1711.09874"))
    assert fields["venue"].status is FieldStatus.UNVERIFIED and "preprint" in fields["venue"].note
    assert fields["year"].status is FieldStatus.UNVERIFIED and fields["doi"].status is FieldStatus.UNVERIFIED
    assert "International Conference on Learning Representations" in out and "year={2018}" in out


def test_any_agreeing_source_confirms_and_a_published_conflict_is_still_corrected():
    preprint = SourceRecord("OpenAlex", title="x", year="2017", venue="arXiv")
    fields, _ = check(ICLR, preprint, SourceRecord("DBLP", title="x", year="2018", venue="ICLR (Poster)"))
    assert fields["venue"].status is fields["year"].status is FieldStatus.CORRECT
    fields, out = check(ICLR, preprint, SourceRecord("DBLP", title="x", year="2019", venue="ICML"))
    assert fields["venue"].status is fields["year"].status is FieldStatus.CORRECTED and "year={2019}" in out


@pytest.mark.parametrize("bib, source, same", [
    ("IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)",
     "IEEE Computer Society Conference on Computer Vision and Pattern Recognition/Proceedings", True),
    ("International Conference on Learning Representations", "ICLR", True),
    ("Advances in Neural Information Processing Systems", "NeurIPS", True),
    ("IEEE Transactions on Robotics", "IEEE Trans. Robotics", True),
    ("Nature", "Nature Communications", False),
    ("International Conference on Learning Representations", "ICML", False),
    ("IEEE Transactions on Robotics", "IEEE Transactions on Automatic Control", False),
])
def test_venue_comparison(bib, source, same):
    assert venues_match(bib, source) is same


# Authors and titles


def test_shorter_author_list_never_truncates_the_bib():
    bib = "@article{a, title={Some Title Here}, author={Handa, Ankur and Narang, Yashraj and State, Gavriel}}"
    fields, out = check(bib, SourceRecord("OpenAlex", title="Some Title Here", authors=authors("Ankur Handa", "Yashraj S. Narang")))
    assert fields["authors"].status is FieldStatus.UNVERIFIED and "2 of 3" in fields["authors"].note
    assert "State, Gavriel" in out


def test_initials_match_but_wrong_or_reordered_authors_do_not():
    bib = "@article{a, title={T}, author={Lloyd, Stuart P. and Doe, Jane}}"
    status = lambda *names: check(bib, SourceRecord("Crossref", title="T", authors=authors(*names)))[0]["authors"].status
    assert status("S. Lloyd", "J. Doe") is FieldStatus.CORRECT
    assert status("Jane Doe", "Stuart Lloyd") is FieldStatus.CORRECTED
    assert status("Stuart Lloyd", "Mark Doe") is FieldStatus.CORRECTED
    assert status("Stuart Lloyd", "Jane Doe", "Ann Lee") is FieldStatus.CORRECTED


def test_dropped_subtitle_is_not_a_mismatch():
    bib = "@book{a, title={Modern Robotics: Mechanics, Planning, and Control}}"
    assert check(bib, SourceRecord("Crossref", title="Modern Robotics"))[0]["title"].status is FieldStatus.CORRECT
    assert check(bib, SourceRecord("Crossref", title="Ancient Robotics"))[0]["title"].status is FieldStatus.CORRECTED


# Export, arXiv IDs, scores


def test_export_keeps_every_field_and_braces():
    _, out = check(ICLR)
    for text in ("{{Divide-and-Conquer} Reinforcement Learning}", "address={Vancouver}", "series={S}", "note={To appear}"):
        assert text in out
    again = parse_bib_string(out)[0]
    assert again.raw_fields["address"] == "Vancouver" and again.year == "2018"


@pytest.mark.parametrize("field", [
    "note={arXiv:1707.06347}", "eprint={1707.06347}", "url={https://arxiv.org/abs/1707.06347}",
    "journal={arXiv preprint arXiv:1707.06347}", "doi={10.48550/arXiv.1707.06347}",
    "journal={CoRR}, url={https://arxiv.org/abs/1707.06347}",
])
def test_arxiv_id_is_found_in_any_usual_field(field):
    assert parse_bib_string("@misc{a, title={T}, %s}" % field)[0].arxiv_id == "1707.06347"


def test_unverified_claims_lower_the_claim_score():
    s = IntegritySummary(total_references=2, total_claims=4, unverified_claims=1)
    s.compute_scores()
    assert s.citation_quality_score == 0.75


def test_report_carries_the_package_version():
    assert FinalReport(summary=IntegritySummary()).scva_version == scva.__version__
