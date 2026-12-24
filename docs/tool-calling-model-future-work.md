# Future work: the small tool-calling model

What is measured so far is in [the results](tool-calling-model-results.md).

## Unfinished steps from the plan

1. **Run 2 (the one planned retrain).** The data is ready. On a free Colab T4: `python -m finetune.train --out finetune/out/sft2 --save-steps 50`, then `bash finetune/score_all.sh sft2` and `bash finetune/extras.sh sft2`. Every step skips finished work, so it can be started again after a disconnect. The first attempt ended at about step 60 of 635 when Colab closed the session.
2. **Base model with thinking on.** The leaderboard's own setting. It answers whether fine-tuning a fast no-thinking model is worth it at all. `score_all.sh` runs it.
3. **Speed.** p50/p95 response time and throughput at 1, 4 and 8 parallel requests (`finetune/bench.py`).
4. **ToolForge check.** The tester agent on the ten live-API servers, base against fine-tuned, run close together (`finetune/tester_check.py`).
5. **GRPO** (optional), rewarding calls that match the reference call.
6. **`openai/gpt-oss-120b` on Groq** on the same questions, as a large-model reference.
7. **GGUF file for a normal CPU,** with the accuracy lost to quantization.

## Ideas beyond the plan

- **A behaviour check on validation data.** Validation loss improved while tool calling got worse. Counting how often the model asks or refuses when it should call, on the validation split, would have caught run 1 before the benchmark did.
- **Better examples of asking.** Asking is right when a *required* detail is missing. Build such rows from public data by removing a required value from the request, and pair each with the original request so both cases are learned.
- **A second, unseen benchmark.** Run 1's mistakes on BFCL guided the data fix, so a different public benchmark would give a cleaner test.
- **Multi-turn calls,** where small models are weakest.
