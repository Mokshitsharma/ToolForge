# Results: the small tool-calling model

**In short:** the last of four trained versions (plan 3) raises ACEBench calls from 60.9% to 75.1%, above the base model with thinking on (67.8%), and stays level with its base when no tool fits. On BFCL live calls its gain is not significant (66.1% to 67.6%, p = 0.17), and on BFCL's non-live Python calls it is worse (87.5% to 83.7%). No version met the success rule set for it before training.

| | Base | Run 2 | Plan 2 | Plan 3 | Base, thinking on |
|---|---|---|---|---|---|
| BFCL live calls | 66.1% | 68.4% | 68.1% | 67.6% | **74.8%** |
| BFCL non-live Python calls | 87.5% | 89.2% | **91.3%** | 83.7% | 89.7% |
| BFCL, no tool fits | 80.9% | 75.2% | 65.4% | **81.9%** | 75.0% |
| ACEBench calls | 60.9% | - | 70.0% | **75.1%** | 67.8% |
| ACEBench, no call is right | 56.0% | - | 44.0% | 61.0% | **64.0%** |

ACEBench is scored through the model's own tool format, so these numbers are not comparable with its leaderboard. Mistakes on both benchmarks guided plan 3's data; no question from either is in it. This page covers runs 1 and 2; see [plan 2](tool-calling-model-plan-2.md) and [plan 3](tool-calling-model-plan-3.md) for the others.

Benchmark: BFCL v4 single-turn questions, scored with the official `bfcl-eval` 2026.3.23. Base and fine-tuned models answer the same questions with thinking off. Intervals are 95%, p-values are from the exact McNemar test. The rules were fixed before training, in [the plan](tool-calling-model-plan.md).

## Run 1: worse than the base model

One pass over 11,809 rows, 718 steps on a free Colab T4. Validation loss fell from 0.217 (step 100) to 0.181, but the benchmark score went down. Lower validation loss did not mean better tool calling.

| Questions | Base | Fine-tuned | Change (points) | p |
|---|---|---|---|---|
| **Live calls, main metric** (1,351) | 66.1% | 62.8% | **-3.3** [-5.4, -1.1] | 0.004 |
| Non-live Python calls (1,000) | 87.5% | 86.1% | -1.4 [-3.6, 0.8] | 0.24 |
| No tool fits (1,124) | 80.9% | 83.6% | +2.8 [0.7, 4.8] | 0.012 |

The success rule was not met. Full table: [`results/finetune/run1`](../results/finetune/run1).

**Why.** The model started asking the user for details instead of calling the tool. On the live questions it replied with a question 67 times (base: 20), and on the Python ones 37 times (base: 0). Example: asked for prime factors, it wanted to know whether to return "a formatted string or an array".

It learned this from the data. Of the 740 training rows that teach asking a question on the first turn, 703 came from When2Call, and some of the ones read by hand ask for an *optional* detail although every required one is known. One of them has a tool that needs only `query`, the user names the film, and the "correct" reply asks for a location.

## Run 2: the one planned data fix

The plan allows one data fix and one retrain. The change: When2Call rows whose reply is a question are dropped, and its plain refusals are kept. The 8,848 call rows are the same, and the number of When2Call refusals stays at about 790. ToolACE's own no-call rows go from 1,467 to 771, because the script takes the two sources in equal parts.

The cause was found by reading benchmark mistakes from run 1. Run 2 is therefore not a fully blind test, even though no benchmark question is in the training data.

One pass over 10,408 rows, 635 steps on a free Kaggle T4. (A first attempt on Colab ended at about step 60 when the session closed, before any checkpoint, so this run started from zero.)

| Questions | Base | Run 2 | Change (points) | p |
|---|---|---|---|---|
| **Live calls, main metric** (1,351) | 66.1% | **68.4%** | **+2.3** [0.2, 4.4] | 0.038 |
| Non-live Python calls (1,000) | 87.5% | 89.2% | +1.7 [-0.2, 3.6] | 0.10 |
| No tool fits (1,124) | 80.9% | 75.2% | **-5.7** [-7.9, -3.5] | < 0.001 |

**The success rule was not met.** It asked for two things: a gain on live calls with an interval above zero (met), and a drop of at most 2 points when no tool fits (missed, the drop is 5.7). The data fix cured the needless questions: the model asked instead of calling 67 times on live questions in run 1 and 0 times in run 2. It also made the model too eager to call a tool.

The plan allowed one retrain, so there is no run 3 tuned on this benchmark.

## Against the base model with thinking on

| Questions | Base, thinking off | Base, thinking on | Run 2, thinking off |
|---|---|---|---|
| Live calls | 66.1% | **74.8%** | 68.4% |
| Non-live Python calls | 87.5% | 89.7% | 89.2% |
| No tool fits | **80.9%** | 75.0% | 75.2% |

Letting the untouched model think first gives a larger gain on live calls than this fine-tune (+8.7 points against +2.3). Thinking writes more text before each call; how much slower that is was not measured.

## Speed

vLLM 0.35.0 on one T4, half precision, validation prompts, 100 requests per level.

| Parallel requests | p50 | p95 | Output tokens per second |
|---|---|---|---|
| 1 | 1.8 s | 6.3 s | 38 |
| 4 | 1.8 s | 6.3 s | 105 |
| 8 | 3.1 s | 11.7 s | 142 |

The base model with thinking off has nearly the same speed, as expected: the size is the same.

## In ToolForge's tester agent

The tester agent explored the ten live-API servers in `benchmarks/live_coverage/second_build` (59 read-only tools), twice per model, within one hour.

| Model | Tools called | Tools passed | Calls that worked |
|---|---|---|---|
| Base, run A / B | 59 / 59 | **29 / 31** | 31 of 73 / 38 of 75 |
| Run 2, run A / B | 46 / 46 | 26 / 26 | 103 of 133 / 107 of 140 |

The base model did better here: it tried every tool and passed more of them. The fine-tuned model's calls worked more often (77% against 47%), but it made many more calls to fewer tools. Every tool of two APIs (jikan and tvmaze, 11 tools) failed for both models, so those servers say nothing about the models.

## What this shows

- Fine-tuning gave a small, real gain in picking tools and arguments on questions the model had not trained on.
- It is not a better model overall: it calls tools too readily, and it covers fewer tools as ToolForge's tester. The base model is the better local tester today.
- Validation loss did not predict any of this. The benchmark did.

Full tables: [`results/finetune/run2`](../results/finetune/run2).
