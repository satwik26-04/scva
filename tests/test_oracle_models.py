import asyncio
import json
import os

import aiohttp
import pytest

from scva.oracle import (
    ClaudeCodeOracle, ClaudeOracle, GeminiOracle, OllamaOracle, OpenAICompatibleOracle,
    _claude_code_text, _extract_json, make_claim_support_query, make_oracle,
)
from scva.config import ConfigManager

ANSWER = {"result": {"label": "FULLY_SUPPORTED", "explanation": "e"}, "confidence": 0.7, "explanation": "x"}


def q(n=0):
    return make_claim_support_query(f"claim {n}", f"k{n}", "abstract", "title")


def test_extract_json_variants():
    assert _extract_json('{"a": 1}') == {"a": 1}
    assert _extract_json('sure!\n```json\n{"a": 2}\n```') == {"a": 2}
    assert _extract_json('Answer: {"a": 3} hope that helps') == {"a": 3}
    assert _extract_json("no json here")["result"] is None


def test_claude_code_json_text():
    assert _claude_code_text(json.dumps({"result": "hi"})) == "hi"
    assert _claude_code_text("plain text") == "plain text"
    with pytest.raises(RuntimeError, match="Credit"):
        _claude_code_text(json.dumps({"is_error": True, "result": "Credit balance too low"}))


def test_openai_compatible_success_and_auth_header(server):
    server.reply = lambda path, body: {"choices": [{"message": {"content": "```json\n" + json.dumps(ANSWER) + "\n```"}}]}
    o = OpenAICompatibleOracle("sk-test", base_url=server.url + "/v1", model="m", provider_name="openai")
    r = o.query(q())  # synchronous entry point
    assert r.result["label"] == "FULLY_SUPPORTED" and r.confidence == 0.7
    assert r.verified_by == "openai:m"
    req = server.requests[0]
    assert req["path"] == "/v1/chat/completions" and req["headers"]["Authorization"] == "Bearer sk-test"
    assert req["body"]["model"] == "m"
    assert o.errors == []


def test_http_errors_are_recorded_not_swallowed(server):
    server.status = 401
    o = OpenAICompatibleOracle("sk-bad", base_url=server.url, model="m")
    r = o.query(q())
    assert r.result is None and r.confidence == 0.0
    assert len(o.errors) == 1 and "HTTP 401" in o.errors[0]


def test_timeout_is_recorded(server):
    server.status = 200
    server.reply = lambda p, b: {}
    server.delay = 2
    o = OllamaOracle(base_url=server.url)
    o.request_timeout = 0.3
    r = o.query(q())
    assert r.result is None and o.errors


def test_ollama(server):
    server.reply = lambda path, body: {"response": json.dumps(ANSWER)}
    r = OllamaOracle(base_url=server.url, model="llama").query(q())
    assert r.result["label"] == "FULLY_SUPPORTED"
    assert server.requests[0]["path"] == "/api/generate" and server.requests[0]["body"]["stream"] is False


def test_claude_api(server):
    server.reply = lambda path, body: {"content": [{"type": "text", "text": json.dumps(ANSWER)}]}
    o = ClaudeOracle("key-1")
    o.url = server.url + "/v1/messages"
    r = o.query(q())
    assert r.result["label"] == "FULLY_SUPPORTED"
    h = server.requests[0]["headers"]
    assert h["x-api-key"] == "key-1" and h["anthropic-version"]


def test_gemini_key_goes_in_header_not_url(server):
    server.reply = lambda path, body: {"candidates": [{"content": {"parts": [{"text": json.dumps(ANSWER)}]}}]}
    o = GeminiOracle("gem-key")
    assert "gem-key" not in o.url
    o.url = server.url + "/v1beta/models/x:generateContent"
    r = o.query(q())
    assert r.result["label"] == "FULLY_SUPPORTED"
    assert server.requests[0]["headers"]["x-goog-api-key"] == "gem-key"


def test_sync_query_works_inside_a_running_loop(server):
    server.reply = lambda path, body: {"response": json.dumps(ANSWER)}
    o = OllamaOracle(base_url=server.url)

    async def inner():
        return o.query(q())  # would raise "asyncio.run() cannot be called from a running event loop"

    assert asyncio.run(inner()).result["label"] == "FULLY_SUPPORTED"


def test_make_oracle_uses_config_keys_and_model_override(tmp_path):
    ConfigManager().set_key("claude", "stored-key")
    o = make_oracle("claude", model_override="claude-sonnet-5-5")
    assert isinstance(o, ClaudeOracle) and o.model == "claude-sonnet-5-5" and o.api_key == "stored-key"
    assert make_oracle("claude").model == "claude-haiku-5-5"


def test_legacy_default_model_is_upgraded():
    import scva.config as c
    c.CONFIG_DIR.mkdir(parents=True)
    c.CONFIG_FILE.write_text(json.dumps({"default_models": {"claude": "claude-3-5-haiku-20241022", "openai": "mine"}}))
    cfg = ConfigManager()
    assert cfg.get_model("claude") == "claude-haiku-5-5" and cfg.get_model("openai") == "mine"


# ---- Claude Code (headless) -------------------------------------------------------------

def test_claude_code_oracle_command_and_parse(fake_claude, monkeypatch):
    monkeypatch.setenv("PATH", f"{fake_claude.parent}{os.pathsep}{os.environ['PATH']}")
    o = make_oracle("claude-code", model_override="haiku")
    assert isinstance(o, ClaudeCodeOracle)
    r = o.query(q())
    assert r.result["label"] == "PARTIALLY_SUPPORTED" and r.confidence == 0.8
    assert r.verified_by == "claude-code:haiku"

    (call,) = fake_claude.calls()
    argv = call["argv"]
    for flag in ("-p", "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"):
        assert flag in argv
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--model") + 1] == "haiku"
    assert "claim 0" in call["stdin"]                       # prompt travels on stdin
    assert "abstract" not in " ".join(argv)                 # ...not in argv
    assert "scva-oracle-" in call["cwd"]                    # empty temp dir, not the user's project


def test_claude_code_no_model_flag_by_default_and_extra_args(fake_claude, monkeypatch):
    monkeypatch.setenv("PATH", f"{fake_claude.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SCVA_CLAUDE_CODE_ARGS", "--max-turns 1")
    make_oracle("claude-code").query(q())
    argv = fake_claude.calls()[0]["argv"]
    assert "--model" not in argv and argv[-2:] == ["--max-turns", "1"]


@pytest.mark.parametrize("mode,needle", [("fail", "not logged in"), ("is_error", "Credit balance")])
def test_claude_code_failures_are_recorded(fake_claude, monkeypatch, mode, needle):
    monkeypatch.setenv("PATH", f"{fake_claude.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    o = make_oracle("claude-code")
    r = o.query(q())
    assert r.result is None and needle in o.errors[0]


def test_claude_code_runs_queries_concurrently_but_bounded(fake_claude, monkeypatch):
    monkeypatch.setenv("PATH", f"{fake_claude.parent}{os.pathsep}{os.environ['PATH']}")
    o = make_oracle("claude-code")

    async def go():
        async with aiohttp.ClientSession() as s:
            return await asyncio.gather(*(o.query_async(q(i), s) for i in range(5)))

    results = asyncio.run(go())
    assert all(r.result["label"] == "PARTIALLY_SUPPORTED" for r in results)
    assert len(fake_claude.calls()) == 5
