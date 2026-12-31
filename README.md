<!-- readme-refresh 2026-11 -->
<div align="center">

# 🛠️ ToolForge

**Agents that turn an OpenAPI spec into a tested, security-audited MCP server**

<img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python" /> <img src="https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge&logo=langchain&logoColor=white" alt="LangGraph" /> <img src="https://img.shields.io/badge/MCP-0B1628?style=for-the-badge" alt="MCP" /> <img src="https://img.shields.io/badge/Groq-F55036?style=for-the-badge" alt="Groq" /> <img src="https://img.shields.io/badge/Gemini-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white" alt="Gemini" />

</div>

<!-- headline -->
- **18 of 18** real public OpenAPI specs parsed (1,887 endpoints)
- **73%** of disguised security flaws caught on a held-out planted set (22 of 30), with **0** false alarms on 20 clean servers
- **38 of 59** generated tools passed live calls on ten more public APIs
- Reads OpenAPI 3.x and Swagger 2.0, with JSON and form-encoded bodies (all **212** of Stripe's form endpoints)

[**Research notes**](docs/RESEARCH_NOTES.md)
<!-- /headline -->

## Tested on real data

100 real API specs that ToolForge had not seen, built without an LLM. **99 of 100 generated servers start and list their tools**
(95% interval 94.6 to 100%). Live-call results and limits are in the [report](docs/REAL_DATA_EVAL.md).

## Problem statement

AI agents need tools, and MCP is becoming the standard way to give them tools. But thousands of APIs have no
MCP server, and writing one by hand for each API is slow, repetitive and easy to get wrong (missing inputs,
unsafe operations).

## ✨ Highlights

- A LangGraph state machine: an LLM designs the tools and a human approves the plan
- A tester agent calls the live API with every tool; design problems loop back to the designer
- Every build ends with a security audit and a scorecard
- PokéAPI: 8/8 live tests and 97/100 security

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

### Benchmark

Offline except for the LLM designer rows, which re-score saved answers
(`benchmarks/llm_designer_answers.json`). Tool-selection labels and planted servers were
written by an AI agent, not by people, so read these as regression figures, not as proof of
how the tool does on real-world flaws. The development set was used to improve the audit
rules; the second set was written after those rules were committed and scored once.

<!-- RESULTS:START -->
Benchmark across 18 cached OpenAPI specs (1887 endpoints), 5 AI-labelled reference tool plans (40 tools), and 95 planted flaw / clean servers (all written by an AI agent). Run `20261223-052457-toolforge-eval`.

| Category | Metric | Value | 95% Confidence Interval | Sample Size |
|---|---|---|---|---|
| Ingestion | Spec parse rate | 100% | [81.5%, 100.0%] | n = 18 specs |
| Ingestion | Mean parse time | 30.4 ms | [13.0, 52.6] | n = 18 specs |
| Tool Design | Tool selection F1 vs gold (offline heuristic designer) | 0.425 | [0.325, 0.500] | n = 5 APIs |
| Tool Design | Tool selection Precision | 42% | [32.5%, 50.0%] | n = 5 APIs |
| Tool Design | Tool selection Recall | 42% | [32.5%, 50.0%] | n = 5 APIs |
| Tool Design | LLM designer F1 vs the same labels (`openai/gpt-oss-120b`, first plan, mean of 3 runs) | 0.642 | [0.525, 0.758] | n = 5 APIs |
| Tool Design | LLM designer precision vs the same labels (`openai/gpt-oss-120b`, first plan, mean of 3 runs) | 0.642 | [0.525, 0.758] | n = 5 APIs |
| Tool Design | LLM designer recall vs the same labels (`openai/gpt-oss-120b`, first plan, mean of 3 runs) | 0.642 | [0.525, 0.758] | n = 5 APIs |
| Security Audit | Planted flaw detection rate, development set (overall) | 85% | [65.1%, 95.6%] | n = 26 flawed servers |
| Security Audit | Development set: plain variants | 94% | [71.3%, 99.9%] | n = 17 servers |
| Security Audit | Development set: obfuscated variants | 67% | [29.9%, 92.5%] | n = 9 servers |
| Security Audit | False positive rate on clean controls, development set | 0% | [0.0%, 26.5%] | n = 12 clean servers |
| Security Audit | Second planted set, all disguised, written after the rules were frozen | 54% | [37.2%, 69.9%] | n = 39 flawed servers |
| Security Audit | False positive rate on its clean look-alikes | 0% | [0.0%, 18.5%] | n = 18 clean servers |
| Security Audit | Zero high-severity findings (golden servers) | 100% | [39.8%, 100.0%] | n = 4 golden servers |

Full numbers: `results/runs/20261223-052457-toolforge-eval/report.md` and `metrics.json`.
<!-- RESULTS:END -->

**Newer audit rules (23 December 2026, after the table above).** The rules were extended using the 39 disguised flaws, so all
39 are now caught and that set no longer says anything. On a third set, committed before the change and scored once
([score](benchmarks/heldout_flaws/score.json)), the audit catches **22 of 30** disguised flaws (73%, 95% CI 54-88%) with 0 false
alarms on 20 clean look-alikes. The same AI agent wrote the third set and the rules, so expect less on other people's servers.

**Live calls on ten more public APIs** ([arguments and expected answers](benchmarks/live_coverage/cases.json) written before the
first run). Servers came from the LLM designer and were not edited by hand. Read-only tools only.

| Run | Calls that returned the expected data |
|---|---|
| [First](benchmarks/live_coverage/first_run.json) | 18 of 59 |
| [After three generator fixes](benchmarks/live_coverage/second_run.json), same designs | **38 of 59** |

Eight of the ten APIs now answer at least one tool. Most of the 21 remaining failures: Jikan did not respond at all that day (8), tools
that need a login (7), and answers over the 2 MB limit (3; since then, the first part is returned with a note). The calls that work are not proof that a tool is useful.

The three example servers in this repository:

| API | Endpoints | Tools | Live tests passed | Security | Notes |
|---|---|---|---|---|---|
| [Swagger Petstore](examples/petstore/SCORECARD.md) | 19 | 8 | 6/8 | 81/100 | Round 1 found 2 design bugs; the redesign fixed both. The 2 failures are the sandbox's `HTTP 500`s. |
| [PokéAPI](examples/pokeapi/SCORECARD.md) | 102 | 8 | 8/8 | 97/100 | Large spec: endpoint list compacted to fit the free-tier context budget. |
| [xkcd](examples/xkcd/SCORECARD.md) | 2 | 2 | 2/2 | 87/100 | Audit flags the spec's plain-`http://` base URL. |

Security scores were re-measured on 23 December 2026 with the current auditor, which also reports
that the generated servers follow redirects. The linked scorecards show the original runs (84, 100 and 90).

## A small fine-tuned tool-calling model (experiment)

[`finetune/`](finetune/) fine-tunes Qwen3-1.7B with QLoRA on public data (ToolACE and When2Call, with
overlaps with the test sets removed), using free T4 GPUs. Each model answers the same questions from
two public benchmarks, the Berkeley Function Calling Leaderboard (BFCL) and ACEBench.

| | Base | Fine-tuned | Base, thinking on |
|---|---|---|---|
| ACEBench tool calls (550) | 60.9% | **75.1%** (+14.2, 95% interval 10.1 to 18.2) | 67.8% |
| BFCL live tool calls (1,351) | 66.1% | 67.6% (+1.5, interval -0.5 to 3.5) | **74.8%** |
| BFCL non-live Python calls (1,000) | 87.5% | 83.7% (-3.8, interval -6.1 to -1.5) | **89.7%** |
| BFCL, no tool fits (1,124) | 80.9% | **81.9%** (+1.0, interval -1.1 to 3.1) | 75.0% |

The fine-tuned model answers without thinking first and still beats the thinking base model on ACEBench. The gain
does not carry over to BFCL, so it missed one of the three success rules set before training. It is
the last of four trained versions; what went wrong in each is written up: [results](docs/tool-calling-model-results.md),
[plan 2](docs/tool-calling-model-plan-2.md), [plan 3](docs/tool-calling-model-plan-3.md),
[future work](docs/tool-calling-model-future-work.md). An earlier version covered fewer tools than the
base model as ToolForge's tester agent; this one has not been tried there. Any OpenAI-compatible local
model can act as the tester with `--tester local`.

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
| `read_spec` | Parses OpenAPI 3.x and Swagger 2.0 (JSON/YAML, file or URL): resolves `$ref`s where they are read (cycle-safe, bounded), flattens params and JSON or form-encoded bodies, resolves relative and templated server URLs. Deterministic, so the endpoint list is ground truth. |
| `design` | An LLM picks which endpoints become tools and writes names and descriptions as a schema-validated `ToolPlan`. Large specs are compacted to fit the model's context budget. |
| `check_plan` | Rejects plans that reference unknown endpoints or params, drop required params, or use invalid names. Errors, and malformed JSON, go back to the designer. |
| `review` | Pauses the graph (`interrupt()`) until a human approves, rejects, or asks for changes. Skipped with `--yes`. |
| `generate` | Renders an MCP server from a template. Every string from the spec goes through `repr()`, so a hostile spec cannot inject code. |
| `validate` | Loads the server in a separate process and checks its tools, required args and read-only hints against the plan. |
| `test` | A **tester agent** connects over MCP (stdio) and uses the tools the way an agent would, chaining real results (list, take an id, fetch it). Pass/fail comes from the recorded calls, never from the model's opinion. For tools that never passed, the model judges whether the *design* is at fault; those issues trigger a redesign round (default: 2 rounds). Write tools are only called with `--allow-writes`. |
| `audit` | Rule-based security audit: hardcoded secrets, prompt injection and invisible characters in tool descriptions, destructive tools, plain-HTTP base URLs, URL params, unauthenticated writes. Before the rules run, constant expressions are folded, base64 and hex are decoded, and aliases such as `getattr(builtins, "ev" + "al")` are resolved, all without running the code. |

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
toolforge build <spec> --base-url https://api.example.com/v1  # if the spec gives no API address; asked for otherwise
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
pytest          # 401 tests, offline: heuristic agents + a local fake API
```

CI (`.github/workflows/ci.yml`) runs the suite on Python 3.11 to 3.13 and fails if any
example server's security score drops below 80. It also runs `ruff` and `mypy` (`make lint`).

## Licence

[MIT](LICENSE). The cached specs in `benchmarks/spec_cache/` belong to their providers. In Slack's, one example
token is replaced by a placeholder, because GitHub blocks strings that look like tokens.

## Tech stack

Python, LangGraph, Model Context Protocol (MCP), Groq, Gemini, OpenAPI, httpx, pytest; web UI for approving
plans and reading scorecards.


---

<div align="center"><sub>Built by <a href="https://github.com/Mokshitsharma">Mokshit Sharma</a> · <a href="https://mokshitsharma27.vercel.app/">Portfolio</a> · <a href="https://www.linkedin.com/in/mokshit-sharma-75b5ab305">LinkedIn</a></sub></div>

<!-- 8-layer -->
