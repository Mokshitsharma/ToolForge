# Results: the small tool-calling model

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

Result: pending.
