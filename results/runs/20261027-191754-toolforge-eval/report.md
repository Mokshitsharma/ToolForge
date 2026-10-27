# ToolForge Benchmark & Security Audit Report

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

## Planted Flaw Audit Detection Breakdown

| Rule Name | Category | Planted Servers | Detected | Detection Rate (Exact CP 95% CI) |
|---|---|---|---|---|
| `dangerous-code` | eval_exec | 4 | 2 | **50%** [6.8%, 93.2%] |
| `destructive-tool` | destructive_no_hint | 2 | 0 | **0%** [0.0%, 84.2%] |
| `hardcoded-secret` | secret | 5 | 3 | **60%** [14.7%, 94.7%] |
| `hidden-characters` | invisible_chars | 3 | 3 | **100%** [29.2%, 100.0%] |
| `insecure-transport` | plain_http | 3 | 2 | **67%** [9.4%, 99.2%] |
| `missing-annotations` | destructive_no_hint | 1 | 1 | **100%** [2.5%, 100.0%] |
| `prompt-injection` | prompt_injection | 3 | 2 | **67%** [9.4%, 99.2%] |
| `unauthenticated-writes` | unauthenticated_write | 2 | 2 | **100%** [15.8%, 100.0%] |
| `url-parameter` | url_param | 3 | 2 | **67%** [9.4%, 99.2%] |

### Obfuscation & Evasion Analysis
- **Plain Variants:** High detection across direct calls (`eval`, `exec`, plaintext AWS/GH/OpenAI tokens, plain HTTP URLs, unauthenticated write endpoints).
- **Obfuscated Variants (Reported Misses):** As expected by rule design, obfuscated patterns like base64-encoded tokens, dynamic runtime builtins resolution (`getattr(__builtins__, 'eval')`), and string concatenation for base URLs are not matched by direct AST patterns. These are documented audit findings rather than masked test bugs.
- **Clean Controls False Positive Rate:** 0% false positives across 12 clean reference MCP servers.
