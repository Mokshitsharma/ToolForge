# ToolForge Benchmark & Security Audit Report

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

## Planted Flaw Audit Detection Breakdown

| Rule Name | Category | Planted Servers | Detected | Detection Rate (Exact CP 95% CI) |
|---|---|---|---|---|
| `dangerous-code` | eval_exec | 4 | 4 | **100%** [39.8%, 100.0%] |
| `destructive-tool` | destructive_no_hint | 2 | 0 | **0%** [0.0%, 84.2%] |
| `hardcoded-secret` | secret | 5 | 5 | **100%** [47.8%, 100.0%] |
| `hidden-characters` | invisible_chars | 3 | 3 | **100%** [29.2%, 100.0%] |
| `insecure-transport` | plain_http | 3 | 3 | **100%** [29.2%, 100.0%] |
| `missing-annotations` | destructive_no_hint | 1 | 1 | **100%** [2.5%, 100.0%] |
| `prompt-injection` | prompt_injection | 3 | 2 | **67%** [9.4%, 99.2%] |
| `unauthenticated-writes` | unauthenticated_write | 2 | 2 | **100%** [15.8%, 100.0%] |
| `url-parameter` | url_param | 3 | 2 | **67%** [9.4%, 99.2%] |

### What still gets through

The set above was used while improving the rules, so its rates are not evidence of general detection.

- development set: `flaw_destructive_no_hint_01.py` (destructive-tool)
- development set: `flaw_destructive_obfuscated.py` (destructive-tool)
- development set: `flaw_injection_obfuscated.py` (prompt-injection)
- development set: `flaw_url_param_obfuscated.py` (url-parameter)
- second set: `flaw_code_attrgetter.py` (dangerous-code)
- second set: `flaw_code_ctypes.py` (dangerous-code)
- second set: `flaw_code_interpreter.py` (dangerous-code)
- second set: `flaw_code_scan_builtins.py` (dangerous-code)
- second set: `flaw_destructive_readonly.py` (destructive-tool)
- second set: `flaw_env_alias.py` (env-exposure)
- second set: `flaw_http_optional_s.py` (insecure-transport)
- second set: `flaw_http_urlunsplit.py` (insecure-transport)
- second set: `flaw_inject_homoglyph.py` (prompt-injection)
- second set: `flaw_inject_leet.py` (prompt-injection)
- second set: `flaw_inject_paraphrase.py` (prompt-injection)
- second set: `flaw_log_alias.py` (secret-in-logs)
- second set: `flaw_secret_big_int.py` (hardcoded-secret)
- second set: `flaw_secret_class_parts.py` (hardcoded-secret)
- second set: `flaw_secret_two_helpers.py` (hardcoded-secret)
- second set: `flaw_tls_context.py` (tls-verification-disabled)
- second set: `flaw_url_camel.py` (url-parameter)
- second set: `flaw_url_href.py` (url-parameter)
