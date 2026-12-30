# Scientific Citation Verification Agent (SCVA)

[![PyPI Version](https://img.shields.io/pypi/v/scva.svg)](https://pypi.org/project/scva/)
[![Python Version](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Code Style](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](http://makeapullrequest.com)

**SCVA** is an 18-stage citation verification agent for pre-submission academic paper auditing. It functions like an independent scientific editor, catching bibliographic errors, missing DOIs, incorrect author order, venue mismatches, and semantic claim-to-citation discrepancies before submitting to top venues (AAAI, NeurIPS, ICML, ICLR, CVPR, Nature, Science, etc.).

---

## Key Features

- **Multi-Source Metadata Consensus:** Cross-verifies references against Crossref, DBLP, OpenAlex, Semantic Scholar, arXiv, and OpenReview.
- **Multi-Provider AI Oracle:** Supports DeepSeek, Moonshot AI (Kimi), Google Gemini, OpenAI, Anthropic Claude, OpenRouter, NanoGPT, Zhipu GLM, and Local LLMs (Ollama).
- **Agent Integration:** Works with any coding or chat agent that can run shell commands and read/write files (Claude Code, the Claude app, Antigravity, and others) via a zero-config `ai_queries.json` / `ai_responses.json` file protocol (`-m file`), with `scva ingest-response` validating the agent's answers.
- **Claude Code Oracle:** `-m claude-code` runs headless Claude Code for you (`claude -p`, sandboxed: no tools, no MCP servers, no project files), so a whole audit finishes in one pass with no API key.
- **Honest Scores:** warns, and marks readiness `NOT ASSESSED`, when no reference could be verified or the oracle failed, instead of showing a clean 100%.
- **Claim-to-Citation Audit:** Verifies if cited papers genuinely support manuscript assertions (`FULLY_SUPPORTED`, `CONTRADICTS`, etc.).
- **Full-Text Evidence:** Finds open-access PDFs (arXiv, Semantic Scholar, OpenAlex, Unpaywall), gives the oracle the passages relevant to each claim, and checks that quoted evidence really occurs in the paper. Falls back to the abstract when no PDF is available, and reports which was used.
- **Automatic BibTeX Repair:** Generates clean, corrected, publication-ready `.bib` files.
- **Multi-Format Exports:** Produces Markdown reports, interactive HTML dashboards, JSON, CSV, and corrected BibTeX.

---

## Equipping Your AI Agent with the SCVA Skill

[`SKILL.md`](SKILL.md) teaches any agent that can run shell commands and read/write files to run SCVA audits and to act as the AI oracle itself (no API key needed) through the `ai_queries.json` / `ai_responses.json` file protocol.

1. **Install SCVA:**
   ```bash
   pip install scva
   ```

2. **Add `SKILL.md` where your agent looks for skills:**

   | Agent | Project scope | Global scope |
   |---|---|---|
   | **Claude Code** | `.claude/skills/scva-citation-audit/SKILL.md` | `~/.claude/skills/scva-citation-audit/SKILL.md` |
   | **Claude app** (claude.ai / desktop) | Upload the skill folder (zipped, with `SKILL.md` inside) in the app's Skills settings; code execution and file creation must be on | n/a |
   | **Antigravity** | `.agents/skills/scva-citation-audit/SKILL.md` | `~/.gemini/config/skills/scva-citation-audit/SKILL.md` |
   | **Other agents** | Paste the contents into the agent's instruction file (e.g. `AGENTS.md`) | n/a |

3. **Ask your agent:**
   > *"Audit my paper's bibliography `references.bib` and manuscript `paper.tex`."*

   The agent runs SCVA, answers the claim-support questions via `-m file`, and delivers a corrected `.bib` plus reports. For unattended runs use `-m claude-code` (Claude Code installed) or an API provider such as `-m claude`.

> **Network note:** metadata verification calls Crossref, DBLP, OpenAlex, Semantic Scholar, arXiv and OpenReview. Agents running in a sandbox with restricted network access (this can include the Claude app) will see every field come back `UNVERIFIED`. Claude Code on your own machine does not have this limit.

---

## 18-Stage Verification Architecture 
![18-stage citation verification pipeline](https://github.com/user-attachments/assets/c9a4d1da-c750-424b-ab84-e93f9c3faed5) 

## Installation

Install SCVA directly from PyPI via `pip`:

```bash
pip install scva          # upgrade later with: pip install -U scva
```

Or install the newest unreleased code straight from GitHub:

```bash
pip install git+https://github.com/satwik26-04/scva.git
```

Or from a local clone:

```bash
git clone https://github.com/satwik26-04/scva.git
cd scva
pip install -e .
```

---

## Quick Start CLI

### 1. Run Full Audit

```bash
scva audit references.bib manuscript.tex --output-dir ./scva_output
```

### 2. Configure API Keys & Preferred Providers

SCVA includes a secure config manager storing encrypted/masked keys in `~/.scva/config.json`:

```bash
# Set API keys securely
scva config set-key deepseek YOUR_DEEPSEEK_API_KEY
scva config set-key moonshot YOUR_MOONSHOT_API_KEY
scva config set-key gemini YOUR_GEMINI_API_KEY
scva config set-key openai YOUR_OPENAI_API_KEY
scva config set-key claude YOUR_CLAUDE_API_KEY

# Set default oracle provider & models
scva config set-default-oracle deepseek
scva config set-model deepseek deepseek-reasoner
scva config set-model ollama llama3.2

# Show configuration (keys are automatically masked)
scva config show
```

### 3. Run Standalone Audit with Specific LLM Backend

```bash
# See which oracles are ready on this machine
scva oracles

# Let Claude Code answer the claim-support questions (no API key; needs `claude` on PATH)
scva audit references.bib manuscript.tex -m claude-code --model haiku

# Run with DeepSeek
scva audit references.bib manuscript.tex -m deepseek

# Run with Moonshot AI (Kimi)
scva audit references.bib manuscript.tex -m moonshot --model kimi-latest

# Run with Local Ollama
scva audit references.bib manuscript.tex -m ollama --model llama3.2
```

---

## Python API Usage

```python
from scva.api import audit

report = audit(
    bib_path="references.bib",
    tex_path="manuscript.tex",
    output_dir="./scva_output",
    oracle_mode="file",  # agent file protocol; "antigravity" is an alias
)

print(f"Publication Readiness Score: {report.integrity.publication_readiness_score * 100:.1f}%")
print(f"Bibliography Quality Score: {report.integrity.bibliography_quality_score * 100:.1f}%")
for warning in report.warnings:  # e.g. "UNRELIABLE: no reference was verified ..."
    print(warning)
```

---

## Model Selection & Customization

SCVA provides **three flexible ways** to select and customize AI models across all integrated providers:

### 1. One-Time CLI Flag Override (`--model`)
Pass `--model` on any command to override the model for a single audit:

```bash
# DeepSeek Reasoner (R1 reasoning model)
scva audit references.bib manuscript.tex -m deepseek --model deepseek-reasoner

# Google Gemini 2.0 Flash / Pro
scva audit references.bib manuscript.tex -m gemini --model gemini-2.0-pro-exp

# Moonshot AI (Kimi K1.5)
scva audit references.bib manuscript.tex -m moonshot --model kimi-k1.5

# OpenAI GPT-4o
scva audit references.bib manuscript.tex -m openai --model gpt-4o

# Anthropic Claude API
scva audit references.bib manuscript.tex -m claude --model claude-sonnet-5-5

# Local Ollama
scva audit references.bib manuscript.tex -m ollama --model qwen2.5-coder:32b
```

### 2. Persistent Model Configuration (`scva config set-model`)
Set permanent default models per provider in `~/.scva/config.json`:

```bash
# Configure default models
scva config set-model deepseek deepseek-reasoner
scva config set-model gemini gemini-2.0-pro-exp
scva config set-model moonshot kimi-latest
scva config set-model openai gpt-4o
scva config set-model ollama llama3.3

# Check configured defaults
scva config show
```

### 3. Programmatic Python API
Specify `oracle_mode` and `model` directly when calling SCVA in Python code:

```python
from scva.api import audit

report = audit(
    bib_path="references.bib",
    tex_path="manuscript.tex",
    oracle_mode="deepseek",
    model="deepseek-reasoner",
)
```

---

## Supported LLM Oracle Providers

| Provider | Oracle Flag (`-m`) | Base Endpoint / API | Default Model | Custom Model Selection |
|---|---|---|---|---|
| **Agent file protocol** (Claude Code, Claude app, Antigravity, any agent) | `-m file` (alias `-m antigravity`) | `ai_queries.json` / `ai_responses.json` | The agent's own model | Automatic |
| **Claude Code (headless)** | `-m claude-code` (alias `-m claude-agent`) | `claude -p` on your machine, signed-in account | Claude Code's own default | `--model haiku` / `sonnet` / `opus` or a full model name |
| **DeepSeek** | `-m deepseek` | `https://api.deepseek.com` | `deepseek-chat` | `--model deepseek-reasoner` |
| **Moonshot AI (Kimi)** | `-m moonshot` | `https://api.moonshot.ai/v1` | `kimi-latest` | `--model kimi-k1.5` |
| **Google Gemini API** | `-m gemini` | REST `generativelanguage.googleapis.com` | `gemini-2.0-flash` | `--model gemini-2.0-pro-exp` |
| **OpenAI API** | `-m openai` | REST `api.openai.com/v1` | `gpt-4o-mini` | `--model gpt-4o` |
| **Anthropic Claude API** | `-m claude` | REST `api.anthropic.com/v1` | `claude-haiku-5-5` | `--model claude-sonnet-5-5` |
| **Local LLMs (Ollama)** | `-m ollama` | `http://localhost:11434` | `llama3.2` | `--model qwen2.5-coder:32b` |
| **OpenRouter** | `-m openrouter` | REST `openrouter.ai/api/v1` | `meta-llama/llama-3.3-70b-instruct` | `--model anthropic/claude-3.5-sonnet` |
| **NanoGPT** | `-m nanogpt` | REST `nano-gpt.com/api/v1` | `gpt-4o-mini` | `--model gpt-4o` |
| **Zhipu GLM / Z.ai** | `-m glm` | REST `open.bigmodel.cn/api/paas/v4` | `glm-4-flash` | `--model glm-4-plus` |

---

## Output Reports

When an audit completes, SCVA outputs:

1. **`report.md`**: Detailed Markdown report per citation with metadata comparisons and claim support quotes.
2. **`report.html`**: Interactive dark-themed web dashboard.
3. **`references_corrected.bib`**: Auto-repaired, publication-ready BibTeX file.
4. **`report.json` & `report.csv`**: Machine-readable structured exports.

---

## License

This project is licensed under the [MIT License](LICENSE).
