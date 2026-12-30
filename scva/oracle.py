"""
Unified AI Oracle Provider Framework for SCVA.
Supports:
  - Agent file protocol (-m file): any agent that can read and write files answers via
    ai_queries.json / ai_responses.json (Claude Code, the Claude app, Antigravity, ...).
    'antigravity' is kept as an alias.
  - Claude Code headless (-m claude-code): scva runs `claude -p` itself, no API key needed
  - Google Gemini API
  - OpenAI API (GPT-4o, GPT-4o-mini, etc.)
  - Anthropic Claude API
  - Local LLMs via Ollama (localhost:11434)
  - OpenRouter (Meta Llama 3.3, DeepSeek, etc.)
  - NanoGPT API
  - Zhipu GLM / Z.ai
  - Custom OpenAI-Compatible Endpoints
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import json
import os
import shlex
import shutil
import tempfile
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import aiohttp

from .config import ConfigManager
from .models.paper import ClaimSupportLabel



# Query / Response schemas


@dataclass
class AIQuery:
    query_id: str = ""
    query_type: str = ""
    instruction: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    expected_format: dict[str, Any] = field(default_factory=dict)
    citation_key: str = ""
    claim_text: str = ""

    def __post_init__(self):
        if not self.query_id:
            raw = f"{self.citation_key}::{self.query_type}::{self.claim_text}"
            self.query_id = hashlib.sha256(raw.encode()).hexdigest()[:12]


@dataclass
class AIResponse:
    query_id: str
    result: Any
    confidence: float = 1.0
    explanation: str = ""
    verified_by: str = "ai_oracle"



# Abstract Base Oracle


class AIOracle(ABC):
    #: True for oracles that answer by themselves (an HTTP API or a subprocess) and can
    #: be asked many questions at once through query_async(). False for the file
    #: protocol and the null oracle, which are asked one query at a time.
    is_async: bool = False
    #: Most simultaneous query_async() calls the stage dispatcher will make.
    max_concurrency: int = 1

    @property
    def errors(self) -> list[str]:
        """Failures seen while answering queries; empty when everything worked."""
        return self.__dict__.setdefault("_errors", [])

    def record_error(self, message: str) -> None:
        self.errors.append(message)

    @abstractmethod
    def query(self, q: AIQuery) -> Optional[AIResponse]:
        """Submit query synchronously or return cached answer."""
        ...

    async def query_async(self, q: AIQuery, session: aiohttp.ClientSession) -> Optional[AIResponse]:
        """Async implementation for online API providers."""
        return self.query(q)


def run_coroutine_sync(coro):
    """Run a coroutine to completion from synchronous code, even when an event loop is running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # A loop already runs in this thread (for example the async pipeline): use a worker thread.
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class AsyncOracle(AIOracle):
    """Base class for oracles that call a model themselves (an HTTP API or a subprocess).

    Subclasses implement _complete(prompt) -> text. This class turns the text into an
    AIResponse, records failures instead of hiding them, and provides a synchronous
    query() so the oracle also works outside the async pipeline.
    """

    is_async = True
    provider_name = "oracle"
    model = ""
    default_confidence = 0.9
    request_timeout = 45  # seconds
    max_concurrency = 8

    async def _complete(self, session: aiohttp.ClientSession, prompt: str) -> str:
        raise NotImplementedError

    async def query_async(self, q: AIQuery, session: aiohttp.ClientSession) -> Optional[AIResponse]:
        prompt = _build_prompt(q)
        try:
            content = await self._complete(session, prompt)
        except Exception as e:  # network, HTTP status, timeout, subprocess failure
            return self._fail(q, str(e) or type(e).__name__)
        parsed = _extract_json(content)
        return AIResponse(
            query_id=q.query_id,
            result=parsed.get("result"),
            confidence=_clamp01(parsed.get("confidence"), self.default_confidence),
            explanation=parsed.get("explanation", content),
            verified_by=f"{self.provider_name}:{self.model}" if self.model else self.provider_name,
        )

    def _fail(self, q: AIQuery, detail: str) -> AIResponse:
        message = f"{self.provider_name} error on {q.citation_key or q.query_id}: {detail}"
        self.record_error(message)
        return AIResponse(
            query_id=q.query_id,
            result=None,
            confidence=0.0,
            explanation=message,
            verified_by=f"{self.provider_name}_error",
        )

    async def _post(self, session: aiohttp.ClientSession, url: str, payload: dict, headers: Optional[dict] = None) -> dict:
        timeout = aiohttp.ClientTimeout(total=self.request_timeout)
        async with session.post(url, json=payload, headers=headers, timeout=timeout) as resp:
            if resp.status != 200:
                body = (await resp.text())[:200].replace("\n", " ")
                raise RuntimeError(f"HTTP {resp.status}: {body}")
            return await resp.json()

    async def _query_with_own_session(self, q: AIQuery) -> Optional[AIResponse]:
        async with aiohttp.ClientSession() as session:
            return await self.query_async(q, session)

    def query(self, q: AIQuery) -> Optional[AIResponse]:
        return run_coroutine_sync(self._query_with_own_session(q))


# Null Oracle (Rule-based fallback)


class NullOracle(AIOracle):
    def query(self, q: AIQuery) -> Optional[AIResponse]:
        return None



# FileBasedOracle — agent file protocol (Claude Code, Claude app, Antigravity, any agent)


DEFAULT_VERIFIER = "agent"

# Labels an answer to a CLAIM_SUPPORT query may use (UNVERIFIED means "not answered yet").
CLAIM_LABELS = [lbl.value for lbl in ClaimSupportLabel if lbl is not ClaimSupportLabel.UNVERIFIED]


@dataclass
class ResponseCheck:
    """What validating an ai_responses.json file against ai_queries.json found."""

    total: int = 0
    valid: int = 0
    problems: list[str] = field(default_factory=list)
    unknown_ids: list[str] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and not self.unknown_ids


class FileBasedOracle(AIOracle):
    """
    Agent file protocol. Any agent that can read and write files can act as the oracle:
    scva writes its questions to ai_queries.json and, on the next run, reads the answers
    from ai_responses.json in the same output directory. Works with Claude Code, the
    Claude app, Antigravity and similar agents.
    """

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._pending: list[AIQuery] = []
        self._responses: dict[str, AIResponse] = {}

        resp_path = self.output_dir / "ai_responses.json"
        if resp_path.exists():
            self._load_responses(resp_path)

    def query(self, q: AIQuery) -> Optional[AIResponse]:
        if q.query_id in self._responses:
            return self._responses[q.query_id]
        self._pending.append(q)
        return None

    def flush_queries(self) -> Path:
        from . import __version__

        path = self.output_dir / "ai_queries.json"
        payload = {
            "scva_version": __version__,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "pending_count": len(self._pending),
            "instructions": (
                "You (the agent) are the oracle. For each query below, fill in 'result' "
                "(shaped like 'expected_format'), 'confidence' (0-1) and 'explanation', and set "
                "'verified_by' to your agent name. Save the answered objects as "
                "ai_responses.json in this directory, as {\"responses\": [...]}, then re-run the "
                "same `scva audit` command. `scva ingest-response` checks the file first."
            ),
            "queries": [_query_to_dict(q) for q in self._pending],
        }
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    def ingest(self, response_path: Path) -> int:
        self._load_responses(response_path)
        return len(self._responses)

    def pending_count(self) -> int:
        return len(self._pending)

    def _load_responses(self, path: Path) -> None:
        for r in _read_response_entries(Path(path)):
            if not isinstance(r, dict) or not r.get("query_id"):
                continue  # check_responses() reports these; the audit itself just skips them
            qid = str(r["query_id"])
            self._responses[qid] = AIResponse(
                query_id=qid,
                result=r.get("result"),
                confidence=_clamp01(r.get("confidence"), 1.0),
                explanation=r.get("explanation", ""),
                verified_by=_clean_verifier(r.get("verified_by")),
            )

    @staticmethod
    def check_responses(response_path: Path, queries_path: Optional[Path] = None) -> ResponseCheck:
        """Validate an answers file, optionally against the queries file it should answer."""
        check = ResponseCheck()
        try:
            entries = _read_response_entries(Path(response_path))
        except ValueError as e:
            check.problems.append(str(e))
            return check

        queries: dict[str, dict] = {}
        if queries_path and Path(queries_path).exists():
            try:
                data = json.loads(Path(queries_path).read_text(encoding="utf-8", errors="replace"))
                queries = {str(q["query_id"]): q for q in data.get("queries", []) if isinstance(q, dict) and "query_id" in q}
            except (ValueError, AttributeError):
                check.problems.append(f"{Path(queries_path).name} is not valid JSON")

        seen: set[str] = set()
        for i, r in enumerate(entries, 1):
            check.total += 1
            qid = r.get("query_id") if isinstance(r, dict) else None
            if not qid:
                check.problems.append(f"entry {i}: missing query_id")
                continue
            qid = str(qid)
            where = f"entry {i} ({qid})"
            if qid in seen:
                check.problems.append(f"{where}: duplicate query_id")
            seen.add(qid)
            unknown = bool(queries) and qid not in queries
            if unknown:
                check.unknown_ids.append(qid)
            problems = _response_problems(r, queries.get(qid, {}).get("query_type"))
            check.problems.extend(f"{where}: {m}" for m in problems)
            if not problems and not unknown:
                check.valid += 1
        check.unanswered = [qid for qid in queries if qid not in seen]
        return check


# Model-backed oracles: OpenAI-compatible APIs, Ollama, Claude API, Gemini, Claude Code


class OpenAICompatibleOracle(AsyncOracle):
    """Generic oracle for any OpenAI-compatible chat completions API."""

    default_confidence = 0.9

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        provider_name: str = "openai",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.provider_name = provider_name

    async def _complete(self, session: aiohttp.ClientSession, prompt: str) -> str:
        data = await self._post(
            session,
            f"{self.base_url}/chat/completions",
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": "You are a scientific citation verification assistant."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.1,
            },
            {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        return data["choices"][0]["message"]["content"]


class OllamaOracle(AsyncOracle):
    """Local LLM oracle connecting to Ollama (http://localhost:11434)."""

    provider_name = "ollama"
    default_confidence = 0.85
    request_timeout = 120  # local models can be slow to load
    max_concurrency = 2

    def __init__(self, base_url: str = "http://localhost:11434", model: str = "llama3.2") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model

    async def _complete(self, session: aiohttp.ClientSession, prompt: str) -> str:
        data = await self._post(
            session,
            f"{self.base_url}/api/generate",
            {"model": self.model, "prompt": prompt, "stream": False, "options": {"temperature": 0.1}},
        )
        return data.get("response", "")


class ClaudeOracle(AsyncOracle):
    """Anthropic Claude API integration (needs an API key)."""

    provider_name = "claude"
    default_confidence = 0.95

    def __init__(self, api_key: str, model: str = "claude-haiku-5-5") -> None:
        self.api_key = api_key
        self.model = model
        self.url = "https://api.anthropic.com/v1/messages"

    async def _complete(self, session: aiohttp.ClientSession, prompt: str) -> str:
        data = await self._post(
            session,
            self.url,
            {"model": self.model, "max_tokens": 1000, "messages": [{"role": "user", "content": prompt}]},
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        )
        return data["content"][0]["text"]


class GeminiOracle(AsyncOracle):
    """Google Gemini API integration via REST endpoint."""

    provider_name = "gemini"
    default_confidence = 0.95

    def __init__(self, api_key: str, model: str = "gemini-2.0-flash") -> None:
        self.api_key = api_key
        self.model = model
        # The key travels in a header, not the URL, so it cannot leak into error messages or logs.
        self.url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    async def _complete(self, session: aiohttp.ClientSession, prompt: str) -> str:
        data = await self._post(
            session,
            self.url,
            {"contents": [{"parts": [{"text": prompt}]}]},
            {"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
        )
        return data["candidates"][0]["content"]["parts"][0]["text"]


class ClaudeCodeOracle(AsyncOracle):
    """Answers queries by running Claude Code headlessly (`claude -p`).

    Uses whatever Claude Code is already signed in with, so no API key is needed. Every
    query runs in an empty temporary directory with all tools, MCP servers, slash
    commands and user/project settings switched off, so the model sees only the prompt:
    never your files, and never your hooks. Extra flags can be appended through the
    SCVA_CLAUDE_CODE_ARGS environment variable.
    """

    provider_name = "claude-code"
    default_confidence = 0.9
    request_timeout = 180
    max_concurrency = 3  # each query is a separate Claude Code process
    SYSTEM_PROMPT = (
        "You are a scientific citation verification oracle. Judge only from the text in the "
        "user's message. Do not use tools. Reply with the requested JSON only."
    )

    def __init__(self, model: str = "", executable: str = "claude") -> None:
        found = shutil.which(executable)
        if not found:
            raise ValueError(
                f"Claude Code CLI ('{executable}') was not found on PATH. Install Claude Code and sign in, "
                "point scva at it with `scva config set-endpoint claude_code_path <path>`, "
                "or use -m file (answer queries yourself) or -m claude (API key)."
            )
        self.executable = found
        self.model = model or ""

    def _command(self) -> list[str]:
        cmd = [
            self.executable, "-p",
            "--output-format", "json",
            "--no-session-persistence",
            "--tools", "",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--setting-sources", "",
            "--system-prompt", self.SYSTEM_PROMPT,
        ]
        if self.model:
            cmd += ["--model", self.model]
        cmd += shlex.split(os.environ.get("SCVA_CLAUDE_CODE_ARGS", ""))
        return cmd

    async def _complete(self, session: aiohttp.ClientSession, prompt: str) -> str:
        with tempfile.TemporaryDirectory(prefix="scva-oracle-") as workdir:
            proc = await asyncio.create_subprocess_exec(
                *self._command(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(prompt.encode("utf-8")), timeout=self.request_timeout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise RuntimeError(f"no answer within {self.request_timeout}s")
        text = out.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            detail = (err.decode("utf-8", errors="replace").strip() or text)[:200].replace("\n", " ")
            raise RuntimeError(f"claude exited with code {proc.returncode}: {detail}")
        return _claude_code_text(text)


# Multi-Provider Factory


#: Names that all select the agent file protocol.
FILE_MODES = ("file", "agent", "claude-app", "antigravity")
#: Names that all select headless Claude Code.
CLAUDE_CODE_MODES = ("claude-code", "claude-agent")

_KEY_ENV = {
    "gemini": "GEMINI_API_KEY",
    "claude": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "moonshot": "MOONSHOT_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "glm": "ZHIPU_API_KEY",
}


def _require_key(config: ConfigManager, provider: str) -> str:
    key = config.get_key(provider)
    if not key:
        env = _KEY_ENV.get(provider)
        hint = f"set the {env} environment variable or " if env else ""
        raise ValueError(f"No API key for '{provider}': {hint}run `scva config set-key {provider} <key>`.")
    return key


def make_oracle(
    mode: str = "file",
    output_dir: Optional[Path] = None,
    model_override: Optional[str] = None,
) -> AIOracle:
    """
    Factory creating an AIOracle instance for any requested provider.
    Supported modes:
      - 'file' (aliases 'agent', 'claude-app', 'antigravity'): an agent answers via JSON files
      - 'claude-code' (alias 'claude-agent'): scva runs headless Claude Code itself
      - 'claude', 'openai', 'gemini', 'deepseek', 'moonshot', 'openrouter', 'nanogpt',
        'glm' / 'z.ai' / 'zhipu': model APIs (need a key)
      - 'ollama': local models
      - 'null': keyword rules only, no model
    """
    config = ConfigManager()
    mode = (mode or "file").lower().strip()

    if mode in FILE_MODES:
        if output_dir is None:
            raise ValueError("output_dir is required for the agent file oracle")
        return FileBasedOracle(Path(output_dir))

    if mode == "null":
        return NullOracle()

    if mode in CLAUDE_CODE_MODES:
        model = model_override or config.get_model("claude-code")
        return ClaudeCodeOracle(model=model, executable=config.get_endpoint("claude_code_path") or "claude")

    if mode == "ollama":
        endpoint = config.get_endpoint("ollama_base_url") or "http://localhost:11434"
        model = model_override or config.get_model("ollama") or "llama3.2"
        return OllamaOracle(base_url=endpoint, model=model)

    if mode == "gemini":
        model = model_override or config.get_model("gemini") or "gemini-2.0-flash"
        return GeminiOracle(api_key=_require_key(config, "gemini"), model=model)

    if mode == "claude":
        model = model_override or config.get_model("claude") or "claude-haiku-5-5"
        return ClaudeOracle(api_key=_require_key(config, "claude"), model=model)

    if mode == "openai":
        model = model_override or config.get_model("openai") or "gpt-4o-mini"
        return OpenAICompatibleOracle(api_key=_require_key(config, "openai"), base_url="https://api.openai.com/v1", model=model, provider_name="openai")

    if mode == "deepseek":
        endpoint = config.get_endpoint("deepseek_base_url") or "https://api.deepseek.com"
        model = model_override or config.get_model("deepseek") or "deepseek-chat"
        return OpenAICompatibleOracle(api_key=_require_key(config, "deepseek"), base_url=endpoint, model=model, provider_name="deepseek")

    if mode == "moonshot":
        endpoint = config.get_endpoint("moonshot_base_url") or "https://api.moonshot.ai/v1"
        model = model_override or config.get_model("moonshot") or "kimi-latest"
        return OpenAICompatibleOracle(api_key=_require_key(config, "moonshot"), base_url=endpoint, model=model, provider_name="moonshot")

    if mode == "openrouter":
        model = model_override or config.get_model("openrouter") or "meta-llama/llama-3.3-70b-instruct"
        return OpenAICompatibleOracle(api_key=_require_key(config, "openrouter"), base_url="https://openrouter.ai/api/v1", model=model, provider_name="openrouter")

    if mode == "nanogpt":
        model = model_override or config.get_model("nanogpt") or "gpt-4o-mini"
        return OpenAICompatibleOracle(api_key=_require_key(config, "nanogpt"), base_url="https://nano-gpt.com/api/v1", model=model, provider_name="nanogpt")

    if mode in ("glm", "z.ai", "zhipu"):
        model = model_override or config.get_model("glm") or "glm-4-flash"
        return OpenAICompatibleOracle(api_key=_require_key(config, "glm"), base_url="https://open.bigmodel.cn/api/paas/v4", model=model, provider_name="glm")

    raise ValueError(
        f"Unknown oracle mode '{mode}'. Choose from: file, claude-code, claude, openai, gemini, "
        "deepseek, moonshot, openrouter, nanogpt, glm, ollama, null"
    )


# Helpers


def make_claim_support_query(
    claim_text: str,
    citation_key: str,
    paper_abstract: str,
    paper_title: str,
    paper_passages: str = "",
) -> AIQuery:
    """Ask whether a paper supports a claim, from its full-text passages when they are available."""
    basis = "full_text" if paper_passages else "abstract"
    evidence = f"PAPER ABSTRACT:\n{paper_abstract or '(not available)'}\n\n"
    if paper_passages:
        evidence += (
            "PASSAGES FROM THE PAPER'S FULL TEXT (the parts most relevant to the claim, extracted from "
            f"the PDF, so symbols and tables may be garbled):\n{paper_passages}\n\n"
        )
    # Answers given from the abstract alone must not be reused once the full text is available.
    query_id = ""
    if paper_passages:
        raw = f"{citation_key}::CLAIM_SUPPORT::full_text::{claim_text}"
        query_id = hashlib.sha256(raw.encode()).hexdigest()[:12]
    return AIQuery(
        query_id=query_id,
        query_type="CLAIM_SUPPORT",
        citation_key=citation_key,
        claim_text=claim_text,
        instruction=(
            f"Does the paper '{paper_title}' (text below) genuinely support "
            f"the following claim from a manuscript?\n\n"
            f"CLAIM: {claim_text}\n\n"
            f"In the claim, this paper's citation key is '{citation_key}'. The sentence may cite other papers "
            f"or describe the manuscript's own work: judge only what is attributed to '{citation_key}'.\n\n"
            f"{evidence}"
            f"Classify the support and explain. Check numbers and settings against the text. If the text "
            f"provided does not settle the point, say so rather than assuming."
        ),
        context={
            "claim": claim_text,
            "paper_title": paper_title,
            "paper_abstract": paper_abstract,
            "paper_passages": paper_passages,
            "evidence_basis": basis,
            "citation_key": citation_key,
        },
        expected_format={
            "result": {
                "label": "one of: FULLY_SUPPORTED | PARTIALLY_SUPPORTED | INDIRECT_SUPPORT | BACKGROUND_ONLY | DOES_NOT_SUPPORT | CONTRADICTS",
                "evidence_quote": "short verbatim quote from the text above",
                "explanation": "your reasoning",
            },
            "confidence": "float 0-1",
            "explanation": "brief rationale",
        },
    )


def make_metadata_conflict_query(
    citation_key: str,
    field_name: str,
    bib_value: str,
    source_values: dict[str, str],
) -> AIQuery:
    return AIQuery(
        query_type="METADATA_CONFLICT",
        citation_key=citation_key,
        instruction=(
            f"Multiple metadata sources disagree on the '{field_name}' field for '{citation_key}'.\n"
            f"BibTeX value: {bib_value}\n"
            f"Source values: {json.dumps(source_values)}\n"
            f"Which is correct? Provide the authoritative value."
        ),
        context={
            "citation_key": citation_key,
            "field": field_name,
            "bib_value": bib_value,
            "source_values": source_values,
        },
        expected_format={
            "result": {
                "correct_value": "authoritative value",
                "winning_source": "most reliable source",
                "explanation": "reasoning",
            },
            "confidence": "float 0-1",
        },
    )


def make_primary_source_query(
    citation_key: str,
    paper_title: str,
    paper_abstract: str,
    claim_context: str,
) -> AIQuery:
    return AIQuery(
        query_type="PRIMARY_SOURCE",
        citation_key=citation_key,
        instruction=(
            f"The citation '{citation_key}' ({paper_title}) appears to be a review/survey paper.\n"
            f"Is the original primary source omitted?\n"
            f"CLAIM CONTEXT: {claim_context}\n"
            f"PAPER ABSTRACT: {paper_abstract}\n"
        ),
        context={
            "citation_key": citation_key,
            "paper_title": paper_title,
            "paper_abstract": paper_abstract,
            "claim_context": claim_context,
        },
        expected_format={
            "result": {
                "is_secondary_citation": "true | false",
                "primary_source_suggestion": "title or description",
                "explanation": "reasoning",
            },
            "confidence": "float 0-1",
        },
    )


def _query_to_dict(q: AIQuery) -> dict:
    return {
        "query_id": q.query_id,
        "query_type": q.query_type,
        "citation_key": q.citation_key,
        "claim_text": q.claim_text,
        "instruction": q.instruction,
        "context": q.context,
        "expected_format": q.expected_format,
        "result": None,
        "confidence": None,
        "explanation": "",
        "verified_by": DEFAULT_VERIFIER,
    }


def _build_prompt(q: AIQuery) -> str:
    return (
        f"You are a scientific citation verification assistant.\n\n"
        f"TASK TYPE: {q.query_type}\n\n"
        f"{q.instruction}\n\n"
        f"Respond ONLY with valid JSON matching this schema:\n"
        f"{json.dumps(q.expected_format, indent=2)}\n\n"
        f"Wrap your JSON in ```json ... ``` fences."
    )


def _extract_json(text: str) -> dict:
    """Pull the JSON object out of a model reply (fenced, bare, or surrounded by prose)."""
    import re

    candidates = []
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        candidates.append(fenced.group(1))
    candidates.append(text)
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate.strip())
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict):
            return data
    return {"result": None, "explanation": text}


def _claude_code_text(stdout: str) -> str:
    """Extract the model's reply from `claude -p --output-format json` output."""
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return stdout  # older/other output formats: treat stdout as the reply itself
    if isinstance(data, dict):
        if data.get("is_error"):
            raise RuntimeError(str(data.get("result") or data.get("subtype") or "Claude Code reported an error")[:200])
        if isinstance(data.get("result"), str):
            return data["result"]
    return stdout


def _clamp01(value: Any, default: float) -> float:
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return default


def _clean_verifier(value: Any) -> str:
    text = str(value or "").strip()
    return DEFAULT_VERIFIER if not text or text.startswith("<") else text


def _read_response_entries(path: Path) -> list:
    """Read an answers file: either {"responses": [...]} or a bare list."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    except ValueError as e:
        raise ValueError(f"{Path(path).name} is not valid JSON: {e}") from None
    entries = data if isinstance(data, list) else data.get("responses") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f'{Path(path).name} must be a list of answers or {{"responses": [...]}}')
    return entries


def _response_problems(r: dict, query_type: Optional[str]) -> list[str]:
    problems: list[str] = []
    result = r.get("result")
    if result in (None, "", {}):
        problems.append("result is empty")
    elif not isinstance(result, dict):
        problems.append("result must be an object")
    elif query_type == "CLAIM_SUPPORT" or (query_type is None and "label" in result):
        label = str(result.get("label", "")).strip().upper()
        if label not in CLAIM_LABELS:
            problems.append(f"label {result.get('label')!r} is not one of {', '.join(CLAIM_LABELS)}")
    elif query_type == "PRIMARY_SOURCE" and "is_secondary_citation" not in result:
        problems.append("result needs 'is_secondary_citation'")
    elif query_type == "METADATA_CONFLICT" and "correct_value" not in result:
        problems.append("result needs 'correct_value'")
    confidence = r.get("confidence")
    if confidence is not None:
        try:
            if not 0.0 <= float(confidence) <= 1.0:
                problems.append("confidence must be between 0 and 1")
        except (TypeError, ValueError):
            problems.append("confidence must be a number between 0 and 1")
    return problems
