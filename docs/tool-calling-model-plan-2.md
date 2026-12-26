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

## Gate result: passed (25 December 2026)

Sampling was cut off at 4 hours, after all validation prompts and about a third of the training prompts. On the 486 validation questions with a known correct call:

| | Direct | Thinking | |
|---|---|---|---|
| Matches the known call | 52.9% | 58.0% | +5.1 points (95% interval 1.6 to 8.7), rule: at least 4 |
| Mean tokens written, all prompts | 88.5 | 412.9 | 4.7 times as many, rule: at least 2 |

The training questions agree: +6.3 points on 3,448. The match is strict, so a correct call worded differently counts as wrong.

- **Speed, one request at a time on a T4:** median 1.3 s direct, 6.3 s thinking, on 40 questions.
- **A warning for the "no tool fits" rule:** thinking helps when the tools are unrelated (85.0% to 96.0% on 200 validation questions), but on 290 When2Call training refusals it calls a tool more often than the direct mode does (93.4% to 84.1%). Rows where the thinking model calls a tool are therefore left out, as planned.

Next: a second sampling round on the training prompts not reached, then training. Files: `results/finetune/plan2/`.

## How the final model is chosen (written before any training)

Two versions are trained with run 2's settings, on the same prompts:

- **A:** calls that at least 3 of 4 thinking samples agree on.
- **B:** the same, but only calls that also match the public answer.

Both use the same "no call" rows. The choice uses the validation prompts only, in direct mode against the base model's direct mode. Among versions that lose at most 2 points where no call is right, the one with more matching calls wins. If both lose more, the one that loses less wins. Only the winner is scored on BFCL and ACEBench.

**ACEBench scoring** (`finetune/acebench.py`) uses its own checker on 550 call questions and 100 where no call is right. The checker accepts 549 of the 550 published answers. Tools go through the model's native tool format, and any reply without a call counts as right on the 100, so the numbers are not comparable with the official leaderboard. Only 3 training rows shared a tool name with these questions, and none shared a question; the 3 are removed.

## Result: the success rule was not met (26 December 2026)

Validation chose version B. The first training attempt ran out of GPU memory; the run that counts started again from zero with 2 rows x 8 steps instead of 4 x 4, for both versions.

| Questions | Base | Base, thinking on | Final model | Change against base | p |
|---|---|---|---|---|---|
| BFCL live calls (1,351) | 66.1% | **74.8%** | 68.1% | +2.0 [0.0, 4.0] | 0.056 |
| BFCL non-live Python calls (1,000) | 87.5% | 89.7% | **91.3%** | +3.8 [2.2, 5.4] | < 0.001 |
| BFCL, no tool fits (1,124) | **80.9%** | 75.0% | 65.4% | **-15.5** [-17.8, -13.2] | < 0.001 |
| ACEBench calls (550) | 60.9% | 67.8% | **70.0%** | +9.1 [5.4, 12.8] | < 0.001 |
| ACEBench, no call is right (100) | 56.0% | **64.0%** | 44.0% | -12.0 [-20.9, -3.1] | 0.017 |

Against rule 3:

1. **Live calls: missed.** 2.0 of the 8.7 points were recovered (at least half was needed), and p is above 0.05.
2. **No tool fits: missed.** The drop is 15.5 points; 2 were allowed.
3. **Speed: met.** Median 1.3 s against 6.3 s with thinking on, one request at a time.

On ACEBench calls the model beats its base by 9.1 points and is level with the base model thinking (+2.2, interval -1.7 to 6.0). It gets there by calling tools too readily, so it is not a better model overall. The cause and the fix are in [plan 3](tool-calling-model-plan-3.md). Files: `results/finetune/plan2/`.
