---
name: scva-citation-audit
description: Audit a BibTeX bibliography and LaTeX manuscript with SCVA (Scientific Citation Verification Agent). It verifies reference metadata against Crossref, DBLP, OpenAlex, Semantic Scholar, arXiv and OpenReview, checks that cited papers actually support the claims made about them, and produces a corrected .bib. Works in any agent that can run shell commands and read and write files (for example Claude Code, the Claude app, Antigravity, or similar). Use whenever the user wants to check, clean or verify references, citations, a .bib file, or a paper before submission (AAAI, NeurIPS, ICML, ICLR, CVPR, Nature, Science), even if they never say "scva".
---

# SCVA citation audit

SCVA runs an 18-stage audit on a `.bib` + `.tex` pair: metadata errors, wrong years/venues/authors/DOIs, duplicate and uncited entries, secondary citations, and whether each cited paper supports the sentence that cites it.

The claim-support step needs a language model to judge ambiguous cases. SCVA calls that judge the **oracle**, and there are three ways to fill the role. `scva oracles` lists them and shows which are ready on this machine.

- **Agent oracle (`-m file`)**: SCVA writes questions to a JSON file, you (the agent reading this) answer them, SCVA reads your answers on the next run. No API key needed, works in every agent, and you can show the user your reasoning. This is the default. `-m antigravity` and `-m agent` are aliases.
- **Claude Code oracle (`-m claude-code`)**: SCVA runs Claude Code itself in the background (`claude -p`), one isolated call per question, and finishes in a single pass. It uses whatever Claude Code is already signed in with, so no API key. Pick it for unattended runs on a machine that has Claude Code. `--model haiku` keeps it cheap and fast.
- **API oracle (`-m claude|openai|gemini|deepseek|moonshot|openrouter|nanogpt|glm|ollama`)**: SCVA calls a model API itself. Use it for CI or when no agent is around. `-m null` skips the model and uses keyword rules only.

## Setup

```bash
pip install scva
```

Use SCVA 1.1.0 or newer (`pip install -U scva`). Older versions crash with `'Entry' object has no attribute 'type'` under bibtexparser 2.x and lack the `claude-code` oracle.

## Running an audit

1. Find the user's `.bib` and `.tex` files. Never edit the originals; everything SCVA produces goes in the output directory.
2. Run it (quote paths; use a fresh output directory per paper):

   ```bash
   scva audit "refs.bib" "paper.tex" -o scva_output -m file
   ```

3. Check that the lookups actually worked **before** trusting any score. Unreachable sources leave fields `UNVERIFIED` rather than wrong, which can still yield 100% scores. SCVA now prints a warning (and marks readiness `NOT ASSESSED`) when no reference was verified or the oracle failed; the same text is in `report.md` and in `warnings` in `report.json`. Also compare `Verified References` with `Total References`: if it is far lower, the metadata sources were only partly reached. Tell the user, and do not describe the bibliography as clean.
4. With `-m file`, if `scva_output/ai_queries.json` has entries (`pending_count` > 0), do the oracle loop below, then re-run the exact same `scva audit` command. With `-m claude-code` or an API oracle there is no loop: the run answers the questions itself. If the oracle failed (warning in the summary), fix the cause it names (not logged in, bad key, model name) and re-run; claims it could not judge fell back to keyword rules.
5. Report back: the readiness and quality scores, which entries have metadata errors (with the corrected values), uncited and duplicate entries, and every claim labelled `DOES_NOT_SUPPORT` or `CONTRADICTS` with the sentence and the reason. Also say how many claims were checked against full text, against the abstract only, or not at all (`UNVERIFIED`). Offer `references_corrected.bib` as a replacement; let the user decide whether to overwrite their file.

## Answering oracle queries

List the pending questions with `scva ask -o scva_output`, or read `scva_output/ai_queries.json` directly. Each query has `query_id`, `query_type`, `citation_key`, `claim_text`, `instruction` and `context` (for claims: the cited paper's title and abstract, plus `paper_passages`, the relevant parts of its full text with page numbers, when an open-access PDF was found).

In the current version only `CLAIM_SUPPORT` queries are generated. Two other types exist in the code (`PRIMARY_SOURCE`, `METADATA_CONFLICT`); if you see one, answer in the shape its `expected_format` field shows.

For `CLAIM_SUPPORT`, judge only from the passages and abstract in `context`, and only the part of the sentence attributed to `citation_key`. Do not fill gaps from memory of the paper; if the text does not settle it, pick a weaker label and say so in the explanation, because an overconfident "supported" is the failure this tool exists to catch.

| Label | Use when the provided text |
|---|---|
| `FULLY_SUPPORTED` | directly states what the manuscript claims |
| `PARTIALLY_SUPPORTED` | supports part of the claim or a weaker version |
| `INDIRECT_SUPPORT` | supports it only through an implication or related result |
| `BACKGROUND_ONLY` | is on topic but does not bear on the specific claim |
| `DOES_NOT_SUPPORT` | does not support the claim |
| `CONTRADICTS` | says the opposite |

Write `scva_output/ai_responses.json` (this exact location is what the next run reads):

```json
{
  "responses": [
    {
      "query_id": "<copied from the query>",
      "result": {
        "label": "PARTIALLY_SUPPORTED",
        "evidence_quote": "<short verbatim quote from the provided text, or empty if none>",
        "explanation": "<one or two sentences>"
      },
      "confidence": 0.8,
      "explanation": "<brief rationale>",
      "verified_by": "<your agent name, e.g. claude-code, claude-app>"
    }
  ]
}
```

Answer every `query_id`; unanswered ones stay pending. Then run `scva ingest-response scva_output/ai_responses.json -o scva_output`. It checks every answer against the questions (unknown ids, labels outside the table, confidence outside 0 to 1, bad JSON), lists each problem, and exits with an error until the file is fine. When it passes, re-run the same audit command.

## Using an API oracle instead

Prefer environment variables over storing keys in files, and never ask the user to paste a key into chat or print one back.

| Provider | Environment variable | Default model |
|---|---|---|
| `claude` | `ANTHROPIC_API_KEY` | `claude-haiku-5-5` |
| `openai` | `OPENAI_API_KEY` | `gpt-4o-mini` |
| `gemini` | `GEMINI_API_KEY` | `gemini-2.0-flash` |
| `deepseek` | `DEEPSEEK_API_KEY` | `deepseek-chat` |
| `moonshot` | `MOONSHOT_API_KEY` | `kimi-latest` |
| `openrouter` | `OPENROUTER_API_KEY` | `meta-llama/llama-3.3-70b-instruct` |
| `glm` | `ZHIPU_API_KEY` | `glm-4-flash` |
| `nanogpt` | `NANOGPT_API_KEY` | `gpt-4o-mini` |
| `ollama` | none (local, `http://localhost:11434`) | `llama3.2` |

```bash
export ANTHROPIC_API_KEY=...            # set outside the chat
scva audit "refs.bib" "paper.tex" -o scva_output -m claude --model claude-sonnet-5-5
```

`--model` overrides the model for one run; `scva config set-model <provider> <model>` sets a lasting default (stored in `~/.scva/config.json`). Failed calls (bad key, rate limit, retired model) are listed in the run summary and `report.json` under `oracle_errors` instead of passing silently. `scva config show` prints the current setup with keys masked. Set `SEMANTIC_SCHOLAR_API_KEY` for better rate limits on that source.

## Where you are running matters

The audit makes outbound HTTPS calls to `api.crossref.org`, `api.openalex.org`, `api.semanticscholar.org`, `export.arxiv.org` / `arxiv.org`, `sparql.dblp.org`, `api.openreview.net` / `api2.openreview.net` and `api.unpaywall.org`, and downloads open-access PDFs from the hosts those services point to.

- **Claude Code** (best fit): runs on the user's machine with normal network access and local files. Install the skill as `.claude/skills/scva-citation-audit/SKILL.md` in the project, or `~/.claude/skills/scva-citation-audit/SKILL.md` for every project. Ask for an audit in plain words, or invoke it as `/scva-citation-audit`. Use `-m file` and answer queries yourself, or `-m claude-code` to let SCVA run them through headless Claude Code in one pass (no key needed). If `claude` is not on PATH, `scva config set-endpoint claude_code_path <full path>`.
- **Claude app** (claude.ai or desktop): upload this skill's folder (zipped, with `SKILL.md` inside) in the app's Skills settings, with code execution and file creation turned on. Have the user attach the `.bib` and `.tex` files, run `pip install scva` in the sandbox, and send the output files back. The sandbox's network is often limited to package registries, in which case every field comes back `UNVERIFIED`. Check step 3 above; if the hosts are blocked, say so and suggest an organization owner allow them under the network access settings, or that the user run the audit in Claude Code instead.
- **Antigravity**: copy this file to `<project>/.agents/skills/scva-citation-audit/SKILL.md`, or `~/.gemini/config/skills/scva-citation-audit/SKILL.md` for all projects.
- **Any other agent**: put this file's contents wherever that agent reads instructions from (its skills folder, or an instruction file such as `AGENTS.md`). The only requirements are a shell and read/write access to files.

## Outputs

In `scva_output/`: `report.md` (per-citation detail), `references_corrected.bib`, `report.json` and `report.csv` (machine-readable), `report.html` (dashboard), and `ai_queries.json` / `ai_responses.json` (oracle handoff, `-m file` only). `scva.db` caches lookups so re-runs are fast. Output is plain text when piped, so it is safe to read from an agent; set `SCVA_FORCE_COLOR=1` for colour or `SCVA_SAVE_SVG=1` to save a terminal screenshot to `assets/`.
