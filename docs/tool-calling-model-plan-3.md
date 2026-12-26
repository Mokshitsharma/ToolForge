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

## Result: two of the three rules met (26 December 2026)

The gate passed: plan 2's model scored 46.4 on the average of "ask" and "refuse", the base model 64.6. Validation then chose version C over D by 0.1 points (94.2 against 94.1).

| Questions | Base | Base, thinking on | Plan 3 model | Change against base | p |
|---|---|---|---|---|---|
| BFCL live calls (1,351) | 66.1% | **74.8%** | 67.6% | +1.5 [-0.5, 3.5] | 0.17 |
| BFCL non-live Python calls (1,000) | 87.5% | **89.7%** | 83.7% | -3.8 [-6.1, -1.5] | 0.001 |
| BFCL, no tool fits (1,124) | 80.9% | 75.0% | **81.9%** | +1.0 [-1.1, 3.1] | 0.40 |
| ACEBench calls (550) | 60.9% | 67.8% | **75.1%** | +14.2 [10.1, 18.2] | < 0.001 |
| ACEBench, no call is right (100) | 56.0% | **64.0%** | 61.0% | +5.0 [-3.9, 13.9] | 0.38 |

Against rule 3:

1. **BFCL live calls: missed.** The interval includes zero.
2. **BFCL, no tool fits: met.** Plan 2's 15.5-point drop is gone.
3. **ACEBench calls: met.** The model also beats the base model with thinking on, by 7.3 points [3.3, 11.3].

**The success rule needed all three, so it was not met.**

**When2Call's test questions,** reported but not used as a rule:

| Right answer | Base | Plan 2 | Plan 3 |
|---|---|---|---|
| Ask for a detail (1,062) | 29.4% | 5.3% | 29.5% |
| No tool can do it (1,295) | 66.8% | 57.5% | 67.2% |
| Call the right tool (1,295) | 87.8% | **93.3%** | 89.5% |

**What the new rows did.** They repaired the damage plan 2 had done, but did not make the model better than its base at noticing a missing detail. On validation it reached 92.3% on such questions, against 29.5% here and 30.0% on ACEBench's "incomplete" ones (base 32.0%). It learned what those When2Call rows look like, not the general skill. The "flip" validation questions had shown this (2.9% right), but the rule for choosing a version did not count them.

**What they cost.** On the non-live Python questions the model asks a question instead of calling 65 times; the base model never does. Some of these are needless: asked for the angle of the clock hands at 6:30 PM, it asks for the time.

As fixed before training, this is the last run on this data and model size.
