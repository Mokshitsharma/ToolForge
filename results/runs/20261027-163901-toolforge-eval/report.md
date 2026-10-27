# ToolForge Benchmark Report

Benchmark across 18 cached OpenAPI specs (1441 endpoints), 5 ground-truth tool plans (40 tools), and 4 golden servers. Run `20261027-163901-toolforge-eval`.

| Category | Metric | Value | 95% Confidence Interval | Sample Size |
|---|---|---|---|---|
| Ingestion | Spec parse rate | 94% | [72.7%, 99.9%] | n = 18 specs |
| Ingestion | Mean parse time | 179.8 ms | [22.2, 450.5] | n = 18 specs |
| Tool Design | Tool selection F1 vs gold | 0.425 | [0.325, 0.500] | n = 5 APIs |
| Tool Design | Tool selection Precision | 42% | [32.5%, 50.0%] | n = 5 APIs |
| Tool Design | Tool selection Recall | 42% | [32.5%, 50.0%] | n = 5 APIs |
| Security | Mean AST audit score | 100/100 | [100, 100] | n = 4 servers |
| Security | Zero high-severity findings | 100% | [39.8%, 100.0%] | n = 4 servers |
| Verification | Offline test suite pass rate | 100% | [98.1%, 100.0%] | n = 193 tests |

Full numbers: `results/runs/20261027-163901-toolforge-eval/report.md` and `metrics.json`.
