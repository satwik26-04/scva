import json

import pytest

from scva.oracle import (
    AIQuery, FileBasedOracle, NullOracle, ClaudeCodeOracle, make_claim_support_query, make_oracle,
)


def _query():
    return make_claim_support_query("Transformers beat RNNs.", "vaswani", "We propose the Transformer.", "Attention")


def test_file_modes_are_aliases(tmp_path):
    for mode in ("file", "agent", "claude-app", "antigravity", "FILE"):
        assert isinstance(make_oracle(mode, output_dir=tmp_path), FileBasedOracle)


def test_unknown_mode_and_missing_key_give_clear_errors(tmp_path):
    with pytest.raises(ValueError, match="Unknown oracle mode"):
        make_oracle("nonsense", output_dir=tmp_path)
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        make_oracle("claude", output_dir=tmp_path)
    assert isinstance(make_oracle("null"), NullOracle)


def test_roundtrip_writes_queries_then_reads_answers(tmp_path):
    q = _query()
    oracle = FileBasedOracle(tmp_path)
    assert oracle.query(q) is None
    path = oracle.flush_queries()
    data = json.loads(path.read_text())
    assert data["pending_count"] == 1 and data["queries"][0]["query_id"] == q.query_id
    assert "ai_responses.json" in data["instructions"]

    answer = {"query_id": q.query_id, "result": {"label": "FULLY_SUPPORTED"}, "confidence": 0.9,
              "explanation": "yes", "verified_by": "<your agent name>"}
    (tmp_path / "ai_responses.json").write_text(json.dumps({"responses": [answer]}))
    second = FileBasedOracle(tmp_path)
    r = second.query(_query())  # same claim -> same id
    assert r.result["label"] == "FULLY_SUPPORTED"
    assert r.verified_by == "agent"  # template placeholder is not kept
    assert second.pending_count() == 0


def test_bare_list_of_answers_is_accepted(tmp_path):
    q = _query()
    (tmp_path / "ai_responses.json").write_text(json.dumps([{"query_id": q.query_id, "result": {"label": "CONTRADICTS"}, "confidence": 7}]))
    r = FileBasedOracle(tmp_path).query(q)
    assert r.result["label"] == "CONTRADICTS" and r.confidence == 1.0  # clamped


def test_check_responses_reports_problems(tmp_path):
    q = _query()
    other = AIQuery(query_type="CLAIM_SUPPORT", citation_key="x", claim_text="other")
    oracle = FileBasedOracle(tmp_path)
    oracle.query(q); oracle.query(other)
    oracle.flush_queries()

    resp = tmp_path / "r.json"
    resp.write_text(json.dumps({"responses": [
        {"query_id": q.query_id, "result": {"label": "great"}, "confidence": 2},
        {"query_id": "stale"},
        {"result": {}},
    ]}))
    check = FileBasedOracle.check_responses(resp, tmp_path / "ai_queries.json")
    assert not check.ok
    assert check.unknown_ids == ["stale"]
    assert check.unanswered == [other.query_id]
    text = " ".join(check.problems)
    assert "label 'great'" in text and "confidence" in text and "missing query_id" in text

    resp.write_text(json.dumps({"responses": [{"query_id": q.query_id, "result": {"label": "fully supported".replace(" ", "_")}, "confidence": 0.5}]}))
    good = FileBasedOracle.check_responses(resp, tmp_path / "ai_queries.json")
    assert good.ok and good.valid == 1 and good.unanswered == [other.query_id]


def test_check_responses_rejects_garbage(tmp_path):
    bad = tmp_path / "r.json"
    bad.write_text("{not json")
    assert "not valid JSON" in FileBasedOracle.check_responses(bad).problems[0]
    bad.write_text('"hello"')
    assert FileBasedOracle.check_responses(bad).problems


def test_claude_code_oracle_requires_the_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ValueError, match="Claude Code CLI"):
        ClaudeCodeOracle()
