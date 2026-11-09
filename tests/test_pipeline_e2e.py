import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

import scva.pipeline as pipeline_mod
from scva.api import audit
from scva.cli import main
from scva.models.paper import PaperKnowledge
from scva.utils.bib_parser import parse_bib_string

BIB = """@article{vaswani2017attention,
  title={Attention is all you need}, author={Vaswani, Ashish and Shazeer, Noam},
  journal={NeurIPS}, year={2017}
}
@article{unused2020, title={Never cited}, author={Doe, Jane}, year={2020}}
"""
TEX = r"""\documentclass{article}
\begin{document}
Transformers outperform recurrent models on machine translation \cite{vaswani2017attention}.
\end{document}
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / "refs.bib").write_text(BIB)
    (tmp_path / "paper.tex").write_text(TEX)

    real_02_03 = pipeline_mod.run_stage_02_03

    async def offline_02_03(entries, cache, sources=None):
        return await real_02_03(entries, cache, sources=[])  # no citation APIs: keeps tests offline

    async def fake_04_05(entries, cache):
        return {"vaswani2017attention": PaperKnowledge(
            key="vaswani2017attention", title="Attention is all you need",
            abstract="We propose the Transformer, based solely on attention. It is more parallelizable and "
                     "requires less time to train than recurrent networks on translation.")}

    monkeypatch.setattr(pipeline_mod, "run_stage_02_03", offline_02_03)
    monkeypatch.setattr(pipeline_mod, "run_stage_04_05", fake_04_05)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_file_protocol_two_pass_flow(project):
    out = project / "out"
    first = audit(project / "refs.bib", project / "paper.tex", out, oracle_mode="antigravity")
    for name in ("report.md", "report.html", "report.json", "report.csv", "references_corrected.bib", "ai_queries.json"):
        assert (out / name).exists(), name
    queries = json.loads((out / "ai_queries.json").read_text())["queries"]
    assert first.ai_queries_pending == len(queries) >= 1
    assert any("waiting for an agent" in w for w in first.warnings)
    assert not (project / "assets").exists()  # no stray files in the user's cwd

    answers = [{"query_id": q["query_id"], "result": {"label": "FULLY_SUPPORTED", "evidence_quote": "x", "explanation": "e"},
                "confidence": 0.9, "explanation": "e", "verified_by": "test-agent"} for q in queries]
    (out / "ai_responses.json").write_text(json.dumps({"responses": answers}))
    second = audit(project / "refs.bib", project / "paper.tex", out, oracle_mode="file")
    assert second.ai_queries_pending == 0
    supports = [cs for e in second.entries for cs in e.claim_supports]
    assert any(cs.verified_by == "test-agent" for cs in supports)


def test_claude_code_oracle_end_to_end(project, fake_claude, monkeypatch):
    monkeypatch.setenv("PATH", f"{fake_claude.parent}{os.pathsep}{os.environ['PATH']}")
    report = audit(project / "refs.bib", project / "paper.tex", project / "out", oracle_mode="claude-code", model="haiku")
    assert report.oracle_mode == "claude-code" and report.oracle_errors == []
    assert report.ai_queries_pending == 0
    supports = [cs for e in report.entries for cs in e.claim_supports]
    assert any(cs.verified_by == "claude-code:haiku" for cs in supports)
    assert not (project / "out" / "ai_queries.json").exists()
    assert fake_claude.calls() and "--model" in fake_claude.calls()[0]["argv"]


def test_oracle_failures_surface_as_warnings(project, fake_claude, monkeypatch):
    monkeypatch.setenv("PATH", f"{fake_claude.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    report = audit(project / "refs.bib", project / "paper.tex", project / "out", oracle_mode="claude-code")
    assert report.oracle_errors and any("oracle failed" in w for w in report.warnings)
    assert not report.scores_reliable
    assert "oracle failed" in (project / "out" / "report.md").read_text()


def test_nothing_verified_is_flagged_not_a_clean_pass(project):
    report = audit(project / "refs.bib", project / "paper.tex", project / "out", oracle_mode="null")
    assert report.integrity.verified_count == 0
    assert not report.scores_reliable and report.warnings[0].startswith("UNRELIABLE")
    assert "no reference was verified" in (project / "out" / "report.md").read_text()


def test_html_report_uses_packaged_template_and_escapes(project):
    (project / "refs.bib").write_text(BIB.replace("Never cited", "<script>alert(1)</script>"))
    audit(project / "refs.bib", project / "paper.tex", project / "out", oracle_mode="null")
    html = (project / "out" / "report.html").read_text()
    assert "Scientific Citation Verification Dashboard" in html  # the Jinja template, not the fallback
    assert "<script>alert(1)</script>" not in html


def test_cli_audit_output_is_clean_when_piped(project):
    res = CliRunner().invoke(main, ["audit", "refs.bib", "paper.tex", "-o", "out", "-m", "null"])
    assert res.exit_code == 0, res.output
    assert "\x1b[" not in res.output and "Warning" in res.output
    assert not (project / "assets").exists()


def test_cli_bad_oracle_is_a_clean_error(project):
    res = CliRunner().invoke(main, ["audit", "refs.bib", "paper.tex", "-m", "claude"])
    assert res.exit_code != 0 and "ANTHROPIC_API_KEY" in res.output and "Traceback" not in res.output


def test_cli_ingest_response_validates(project):
    out = project / "out"
    audit(project / "refs.bib", project / "paper.tex", out, oracle_mode="file")
    qid = json.loads((out / "ai_queries.json").read_text())["queries"][0]["query_id"]
    bad = project / "bad.json"
    bad.write_text(json.dumps({"responses": [{"query_id": qid, "result": {"label": "nope"}}]}))
    res = CliRunner().invoke(main, ["ingest-response", str(bad), "-o", str(out)])
    assert res.exit_code != 0 and "label" in res.output and not (out / "ai_responses.json").exists()

    good = project / "good.json"
    good.write_text(json.dumps({"responses": [{"query_id": qid, "result": {"label": "FULLY_SUPPORTED"}, "confidence": 0.9}]}))
    res = CliRunner().invoke(main, ["ingest-response", str(good), "-o", str(out)])
    assert res.exit_code == 0 and (out / "ai_responses.json").exists()


def test_bib_parser_handles_this_bibtexparser_version():
    entries = parse_bib_string(BIB)
    assert [e.key for e in entries] == ["vaswani2017attention", "unused2020"]
    assert entries[0].entry_type == "article" and entries[0].authors[0].family == "Vaswani"


def test_template_ships_inside_the_package():
    import scva
    assert (Path(scva.__file__).parent / "templates" / "report.html").exists()
