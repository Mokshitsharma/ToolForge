# Plan 2: the thinking model's accuracy at the fast model's speed

Written on 25 December 2026, before any training for it. It follows [the first results](tool-calling-model-results.md): on BFCL live calls, Qwen3-1.7B scores 74.8% when it thinks first and 66.1% when it answers directly.

**Goal.** Train the direct-answer mode on answers the same model reaches by thinking, so it needs no thinking text at run time.

## Data

Prompts come from the same public training rows as run 2 (ToolACE, When2Call), with the same overlaps with BFCL removed.

- **Calls:** the base model answers each prompt 4 times with thinking on. An answer is kept when at least 3 of the 4 agree. The thinking text is dropped; only the call is learned.
- **No tool fits:** When2Call refusals, plus ToolACE questions paired with another row's tools. A row is kept only if the model, thinking, also decides not to call.

## Rules, fixed before training

1. **Gate, before any training.** On ToolACE questions with a known correct call, thinking must beat direct answers by at least 4 points and write at least 2 times as many tokens. If not, stop here: there is nothing to transfer.
2. **Choices** (data mix, settings) use the validation split only.
3. **Success** needs all three: on BFCL live calls, at least half of the 8.7-point gap is recovered and the interval for the gain is above zero; accuracy when no tool fits drops by at most 2 points against the base model with thinking off; median response time is at least 2 times better than with thinking on.
4. **A second public benchmark,** not used in any run so far, is scored for base, base with thinking, and the final model. BFCL has already guided run 2, so the second one is the cleaner test. Chosen on 25 December 2026, before any plan 2 result: **ACEBench** (MIT licence), English files only, the single-turn, atom and similar-API calls plus the "irrelevant" and "incomplete" questions. ACEBench and ToolACE have authors in common, so training rows that overlap with it are removed first, as was done for BFCL.
5. One final model is scored. The result is published either way.
