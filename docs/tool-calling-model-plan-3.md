# Plan 3: teach the model when a needed detail is missing

Written on 26 December 2026, before any training for it. It follows [plan 2](tool-calling-model-plan-2.md), whose model makes better calls but calls a tool when it should not.

## What went wrong in plan 2

Of the 175 BFCL live questions that plan 2's model newly gets wrong when no tool fits, the ones read by hand mostly offer a tool that looks right while a detail it requires is missing. The model makes the detail up: asked for "something interesting to do", it searches for music events in New York. On ACEBench's 50 "incomplete" questions it always calls a tool (0% right; base 32%).

The training data explains it. Three quarters of its "no call" rows paired a question with another question's tools, which is easy to spot. None taught the model to notice a missing detail: those rows were all removed after run 1, because many asked for details that were not needed. The validation set had the same gap, so it showed a gain of 9.8 points where no call is right.

## Data

Built by `finetune/near_miss.py` on a CPU; counts are in `finetune/near_miss_report.json`. The calls are plan 2's version B, unchanged. The "no call" rows are now:

- **Ask:** When2Call replies that ask for a detail, kept only when the tool requires it and has no default. 459 training rows pass, after overlaps with the test sets are removed.
- **Refuse:** When2Call replies that say no offered tool can do it.
- **Flip:** a ToolACE call whose tool now also requires an argument the user never gave. The question stays the same, so the model has to read the tool.
- **Swapped:** 600 of plan 2's rows with unrelated tools.

| Version | Calls | Ask | Refuse | Flip | Swapped |
|---|---|---|---|---|---|
| C | 5,119 | 459 | 600 | 0 | 600 |
| D | 5,119 | 459 | 1,500 | 300 | 600 |

## Rules, fixed before training

1. **Gate.** The new validation set must show the fault: plan 2's model has to score below the base model on the average of "ask" and "refuse". If it does not, validation still cannot see the problem, so stop before training.
2. **Choice of version,** on validation only: among versions whose call accuracy is at most 3 points below plan 2's model, the one with the higher average of "ask" and "refuse". If none qualifies, the one with the higher call accuracy.
3. **Success** needs all three, against the base model with thinking off:
   - BFCL live calls: the interval for the gain is above zero;
   - BFCL, no tool fits: a drop of at most 2 points;
   - ACEBench calls: the interval for the gain is above zero.
4. **When2Call's test questions** are scored too and reported, not used as a rule. No model here has been scored on them. They are built from BFCL's live questions and come from the makers of the "ask" and "refuse" rows, so a gain there is weaker evidence than one on BFCL or ACEBench. Calls are judged by the tool's name only.
5. One final model is scored on the benchmarks. The result is published either way, and this is the last run on this data and model size.

**Not a blind test.** Mistakes on BFCL and ACEBench guided this plan, so both have now influenced the training data. No question from either is in it.
