# Plan: a small tool-calling model for ToolForge

Status, 25 December 2026: finished up to step 5, plus the vLLM speed test and the tester check. Run 2 gained 2.3 points on the main metric but lost 5.7 points when no tool fits, so the success rule was not met. See [the results](tool-calling-model-results.md) and [future work](tool-calling-model-future-work.md).

## Goal

Fine-tune an open model of about 1.7B parameters to pick the right tool and fill in its arguments, measure it on a public benchmark, and use it as a local option for ToolForge's tester agent.

**Where it fits.** `GroqTester` in `src/toolforge/tester.py` explores a generated MCP server through function calling. The new model becomes a `LocalTester` behind the same interface, talking to an OpenAI-compatible server.

**What it will not change.** The tool-selection F1 (0.642) measures the *designer*, which chooses the endpoints to expose. That is a different task. Pass or fail in the tester still comes from recorded calls, never from the model.

## Model and data

| Item | Choice | Checked on 25 December 2026 |
|---|---|---|
| Base model | `Qwen/Qwen3-1.7B` | Apache-2.0, no access request |
| Fallback | `Qwen/Qwen3-0.6B` | Apache-2.0, no access request |
| Training: calls | `Team-ACE/ToolACE`, 11,300 rows | Apache-2.0. Synthetic. About 97% of rows are under roughly 1,536 tokens |
| Training: when *not* to call | `nvidia/When2Call` SFT split, 15,000 rows | CC-BY-4.0. Refusals and follow-up questions, no calls |
| Optional extra | `Salesforce/xlam-function-calling-60k` | CC-BY-4.0, but needs a Hugging Face login and accepting its terms |
| Test | Berkeley Function Calling Leaderboard (BFCL), run with `bfcl-eval` | Apache-2.0, latest package 2026.3.23 |

Token counts are estimates (characters / 4).

**Leak check.** `finetune/prepare_data.py` removes training rows that share a tool name, a question or a near-identical question with BFCL: 282 from ToolACE and 897 from When2Call. No remaining row overlaps the test files inside `bfcl-eval` 2026.3.23. When2Call is then cut down so that 25% of rows are "no call" in run 1 and 15% in run 2; using all of it would teach the model to refuse. (Run 2 also drops its follow-up questions, so its own removed-row count differs.) Counts are in `finetune/data_report.json`.

**The base model is already good.** BenchmarkList, a third-party site, reports 82.9% (non-live) and 74.6% (live) for Qwen3-1.7B on BFCL V4 single-turn calls, and 11.0% on multi-turn. Our own baseline run replaces these figures. Expect a modest gain on single-turn calls. Multi-turn is reported, not targeted.

## Measurement rules, fixed before training

1. **Main metric:** BFCL live single-turn accuracy, base against fine-tuned, on the same questions, with a paired test (McNemar) and a 95% interval.
2. **Success:** the interval for the gain is above zero, **and** accuracy on the irrelevance questions (no tool fits) drops by no more than 2 points.
3. All choices (data mix, learning rate, checkpoint) use a validation split cut from the training data. BFCL is run on the base model and on each final model only.
   The model is trained with Qwen3's thinking switched off, so the paired test uses the base model with thinking off too. The base model with thinking on, the leaderboard's own setting, is reported next to it.
4. Compare four systems: base, SFT, SFT + GRPO, and `openai/gpt-oss-120b` on Groq's free tier. If quota runs out, use a fixed random subset for all four and say so.
5. **ToolForge check:** run the tester with each model on the ten servers in `benchmarks/live_coverage/second_build`. Report valid calls and tools passed. Public APIs vary from day to day, so run all models on the same day.
6. Publish the result even if the fine-tune loses.

## Hardware

- **Google Colab, free tier:** all GPU work. Colab does not guarantee a GPU type or session length, so step 1 records what it gives. A T4 (16 GB) is the usual free GPU.
- **Dev PC (no NVIDIA GPU):** data preparation, tests, scoring, CPU serving of the GGUF model and the ToolForge changes.
- **Claude cloud session (optional):** code, data preparation and tests only. Its documented machine is 4 vCPUs, 16 GB RAM and 30 GB disk, with no GPU listed, so it does not train.
- No paid compute. Free Kaggle GPUs are the backup if Colab gives no GPU.

**Built for disconnects:** one notebook per GPU step, checkpoints saved to Google Drive during training, and every run can resume. A T4 has no native bf16, so training uses fp16 there.

Unsloth lists 3.5 GB as the absolute minimum for 4-bit QLoRA on a 3B model, and 5 GB for GRPO on models up to 1.5B. Both SFT and GRPO on 1.7B should therefore fit in 16 GB; step 1 checks SFT.

## Steps

| # | Step | Where | Done when |
|---|---|---|---|
| 1 | GPU check: VRAM, CUDA, bf16, then a 20-step QLoRA run | Colab | Peak VRAM and seconds per step are recorded. They set the model size and run length |
| 2 | Data script: convert to the Qwen chat format, remove leaks, split, test | Dev PC | Tests pass; row counts and removed rows are saved |
| 3 | Baseline: BFCL on the base model and Groq | Colab | Scores saved with package version and model revision |
| 4 | SFT with QLoRA: 4-bit NF4, rank 16, max length 1,536, batch 4 x 4 accumulation, one pass over the data (two would take about 6 hours), checkpointing on | Colab, resumable | Best validation checkpoint saved with `run_info.json` |
| 5 | BFCL on the SFT model, then error analysis by type: wrong tool, wrong argument, bad format, needless call | Colab | Result table and paired test |
| 6 | GRPO, reward = the call matches the reference call (tool name and arguments) | Colab | Reward curve and BFCL score |
| 7 | Quantize; serve with vLLM on Colab and as GGUF on the dev PC's CPU | Colab + dev PC | Accuracy lost, p50/p95 latency and throughput at 1, 4 and 8 parallel requests |
| 8 | `LocalTester` in ToolForge, model card, README section | Dev PC | Existing tests still pass; live check from rule 5 reported |

**Stop points**
- After step 1: if 1.7B does not fit, use 0.6B.
- After step 5: if SFT shows no gain, fix the data once and retrain once. If there is still no gain, publish that and skip to step 7.
- Step 6 is optional. Steps 1-5, 7 and 8 already make a complete project.

**Reuse.** GanitGuru's `train_lora.py` (time budget, smoke mode, resume), `merge.py` and `train_grpo.py` are the starting point. They have not been run on a GPU yet, so step 1 also tests them.

## Layout

```
finetune/            data, training, merge and evaluation scripts, configs, its own requirements file
finetune/notebooks/  thin Colab notebooks that only call those scripts
results/finetune/    metrics and run_info.json for each run
```

Weights and datasets stay out of git. Training packages stay out of ToolForge's main requirements.

## Resume line, filled in only with measured numbers

> Fine-tuned a 1.7B open model for tool calling with QLoRA: __% to __% on BFCL live single-turn, served with vLLM at __ ms p95.

## Sources

- [BFCL code and instructions](https://github.com/ShishirPatil/gorilla/tree/main/berkeley-function-call-leaderboard), [BFCL data](https://huggingface.co/datasets/gorilla-llm/Berkeley-Function-Calling-Leaderboard)
- [ToolACE](https://huggingface.co/datasets/Team-ACE/ToolACE), [When2Call](https://huggingface.co/datasets/nvidia/When2Call), [xLAM 60k](https://huggingface.co/datasets/Salesforce/xlam-function-calling-60k)
- [Qwen3-1.7B scores on BenchmarkList](https://benchmarklist.com/models/qwen3-1.7b-5/)
- Unsloth: [VRAM table](https://unsloth.ai/docs/get-started/fine-tuning-for-beginners/unsloth-requirements.md), [GRPO](https://unsloth.ai/blog/grpo)
