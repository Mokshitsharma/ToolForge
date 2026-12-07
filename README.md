<!-- readme-refresh 2026-11 -->
<div align="center">

# 🛠️ ToolForge

**Agents that turn an OpenAPI spec into a tested, security-audited MCP server**

<img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" /> <img src="https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge&logo=langchain&logoColor=white" alt="LangGraph" /> <img src="https://img.shields.io/badge/MCP-0B1628?style=for-the-badge" alt="MCP" /> <img src="https://img.shields.io/badge/Groq-F55036?style=for-the-badge" alt="Groq" /> <img src="https://img.shields.io/badge/Gemini-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white" alt="Gemini" /> <img src="https://img.shields.io/badge/Claude-D97757?style=for-the-badge&logo=anthropic&logoColor=white" alt="Claude" />

</div>

## Problem statement

AI agents need tools, and MCP is becoming the standard way to give them tools. But thousands of APIs have no
MCP server, and writing one by hand for each API is slow, repetitive and easy to get wrong (missing inputs,
unsafe operations).

## ✨ Highlights

- A LangGraph state machine: an LLM designs the tools and a human approves the plan
- A tester agent calls the live API with every tool; design problems loop back to the designer
- Every build ends with a security audit and a scorecard
- PokéAPI: 8/8 live tests and 100/100 security

<!-- body -->
**Agents that turn any OpenAPI spec into a working, live-tested, security-audited MCP server.**

Thousands of APIs have no MCP server, and writing one by hand is repetitive. ToolForge
reads an API's OpenAPI spec, has an AI designer choose the tools an agent actually needs,
generates the server, then has a **tester agent use it against the real API**. Design
problems the tester finds (a missing `id` on an update tool, an order tool with no
inputs) go back to the designer automatically. Every build ends with a security audit
and a scorecard.

```bash
toolforge build https://petstore3.swagger.io/api/v3/openapi.json --allow-writes
```

## Results on real APIs

Built with the free Groq tier (`openai/gpt-oss-120b`), 8-tool limit. Full output in
[`examples/`](examples/).

### Offline Benchmark

<!-- RESULTS:START -->
Benchmark across 18 cached OpenAPI specs (1441 endpoints), 5 ground-truth tool plans (40 tools), and 38 planted flaw / clean servers. Run `20261027-191754-toolforge-eval`.

| Category | Metric | Value | 95% Confidence Interval | Sample Size |
|---|---|---|---|---|
| Ingestion | Spec parse rate | 94% | [72.7%, 99.9%] | n = 18 specs |
| Ingestion | Mean parse time | 161.3 ms | [20.7, 395.6] | n = 18 specs |
| Tool Design | Tool selection F1 vs gold (offline heuristic designer) | 0.425 | [0.325, 0.500] | n = 5 APIs |
| Tool Design | Tool selection Precision | 42% | [32.5%, 50.0%] | n = 5 APIs |
| Tool Design | Tool selection Recall | 42% | [32.5%, 50.0%] | n = 5 APIs |
| Security Audit | Planted flaw detection rate (overall) | 65% | [44.3%, 82.8%] | n = 26 flawed servers |
| Security Audit | Plain variant detection rate | 94% | [71.3%, 99.9%] | n = 17 servers |
| Security Audit | Obfuscated variant detection rate | 11% | [0.3%, 48.2%] | n = 9 servers |
| Security Audit | False positive rate on clean controls | 0% | [0.0%, 26.5%] | n = 12 clean servers |
| Security Audit | Zero high-severity findings (golden servers) | 100% | [39.8%, 100.0%] | n = 4 golden servers |

Full numbers: `results/runs/20261027-191754-toolforge-eval/report.md` and `metrics.json`.
<!-- RESULTS:END -->

| API | Endpoints | Tools | Live tests passed | Security | Notes |
|---|---|---|---|---|---|
| [Swagger Petstore](examples/petstore/SCORECARD.md) | 19 | 8 | 6/8 | 84/100 | Round 1 found 2 design bugs; the redesign fixed both. The 2 failures are the sandbox's `HTTP 500`s. |
| [PokéAPI](examples/pokeapi/SCORECARD.md) | 102 | 8 | 8/8 | 100/100 | Large spec: endpoint list compacted to fit the free-tier context budget. |
| [xkcd](examples/xkcd/SCORECARD.md) | 2 | 2 | 2/2 | 90/100 | Audit flags the spec's plain-`http://` base URL. |

## How it works

A LangGraph state machine with two feedback loops and a human checkpoint:

```mermaid
flowchart LR
    A[read_spec] --> B[design]
    B --> C{check_plan}
    C -- errors --> B
    C -- ok --> D[review<br/>human approves]
    D -- revise --> B
    D -- approve --> E[generate]
    E --> F[validate<br/>over MCP]
    F --> G[test<br/>agent vs live API]
    G -- design issues --> B
    G --> H[audit]
    H --> I[(scorecard)]
```

| Stage | What it does |
|---|---|
| `read_spec` | Parses OpenAPI 3.x (JSON/YAML, file or URL): inlines `$ref`s (cycle-safe), flattens params and bodies, resolves relative and templated server URLs. Deterministic, so the endpoint list is ground truth. |
| `design` | An LLM picks which endpoints become tools and writes names and descriptions as a schema-validated `ToolPlan`. Large specs are compacted to fit the model's context budget. |
| `check_plan` | Rejects plans that reference unknown endpoints or params, drop required params, or use invalid names. Errors, and malformed JSON, go back to the designer. |
| `review` | Pauses the graph (`interrupt()`) until a human approves, rejects, or asks for changes. Skipped with `--yes`. |
| `generate` | Renders an MCP server from a template. Every string from the spec goes through `repr()`, so a hostile spec cannot inject code. |
| `validate` | Loads the server in a separate process and checks its tools, required args and read-only hints against the plan. |
| `test` | A **tester agent** connects over MCP (stdio) and uses the tools the way an agent would, chaining real results (list, take an id, fetch it). Pass/fail comes from the recorded calls, never from the model's opinion. For tools that never passed, the model judges whether the *design* is at fault; those issues trigger a redesign round (default: 2 rounds). Write tools are only called with `--allow-writes`. |
| `audit` | Rule-based security audit: hardcoded secrets, prompt injection and invisible characters in tool descriptions, destructive tools, plain-HTTP base URLs, URL params, unauthenticated writes. |

Each build writes `server.py`, `README.md` (with Claude Desktop / Cursor config),
`toolplan.json`, `SCORECARD.md`, `scorecard.json` (with the full call log) and
`trace.jsonl` (per-step timings).

## Quick start

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows; use `source .venv/bin/activate` elsewhere
pip install -e ".[dev]"
cp .env.example .env              # add a free Groq or Gemini key

toolforge build <spec-url-or-file>          # design, approve, generate, test, audit
toolforge build <spec> --yes --allow-writes # unattended; tester may change data (sandbox APIs only!)
toolforge audit path/to/server.py           # audit any stdio MCP server...
toolforge audit "npx -y @some/mcp-server"   # ...including ones ToolForge didn't build
toolforge serve                             # web UI on http://127.0.0.1:8000
```

With no key at all, `--designer heuristic --tester heuristic` runs fully offline.

| Provider | Key | Default model | Cost |
|---|---|---|---|
| `groq` | `GROQ_API_KEY` from [Groq](https://console.groq.com/keys) | `openai/gpt-oss-120b` (strict JSON schema) | free tier |
| `gemini` | `GEMINI_API_KEY` from [AI Studio](https://aistudio.google.com/apikey) | `gemini-3.8-flash` | free tier |
| `claude` | `ANTHROPIC_API_KEY` | `claude-opus-5` | paid |
| `heuristic` | none | none | free, offline |

`--designer auto` (the default) picks the first provider with a key, in the order
above. The tester agent currently uses Groq (or the offline heuristic tester). Free
tiers rate-limit per minute; ToolForge retries, compacts large specs, and trims old
tool results so requests stay under the limit.

## Web UI

`toolforge serve` starts a local UI: paste a spec URL or text, watch each agent step
stream in live, approve or revise the tool plan with a click, and download the server
and scorecard. It downloads arbitrary URLs and runs generated code, so it binds to
localhost by default. Put authentication in front of it before exposing it (the
`Dockerfile` is for that kind of deployment).

## Design decisions

- **The LLM decides *what*, templates decide *how*.** The model never writes HTTP code,
  so generated servers are consistent and can't be steered by a poisoned spec.
- **Ground truth over opinions.** Endpoints come from the parser, pass/fail from real
  calls, security findings from deterministic rules. The LLM is used where judgment is
  needed: which tools, how to describe them, whether a failure is a design flaw.
- **Humans approve plans, not code.** The review step shows the tool list before
  anything is written or any API is called.
- **Built for free tiers.** Context budgets, output trimming and rate-limit retries are
  part of the design, not an afterthought.

## Tests

```bash
pytest          # 196 tests (193 passed, 3 skipped on 2026-11-06), offline: heuristic agents + a local fake API
```

CI (`.github/workflows/ci.yml`) runs the suite on Python 3.11 to 3.13 and fails if any
example server's security score drops below 80.

## Limitations

- Supports OpenAPI 3.x. For Swagger 2.0, convert first (e.g. with `swagger2openapi`).
- Auth: API key (header or query) and bearer tokens. OAuth flows are not generated.
- The tester runs tools in a separate process with timeouts, not a network sandbox. Use
  `--allow-writes` only against sandbox or test APIs.

## Tech stack

Python, LangGraph, Model Context Protocol (MCP), Groq, Gemini, OpenAPI, httpx, pytest; web UI for approving
plans and reading scorecards.


---

<div align="center"><sub>Built by <a href="https://github.com/Mokshitsharma">Mokshit Sharma</a> · <a href="https://mokshitsharma27.vercel.app/">Portfolio</a> · <a href="https://www.linkedin.com/in/mokshit-sharma-75b5ab305">LinkedIn</a></sub></div>

<!-- 8-layer -->
