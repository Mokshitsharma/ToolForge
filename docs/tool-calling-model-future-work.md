# Future work: the small tool-calling model

What is measured so far is in [the results](tool-calling-model-results.md).

## Unfinished steps from the plan

1. **GRPO** (optional), rewarding calls that match the reference call, and refusals when no tool fits.
2. **`openai/gpt-oss-120b` on Groq** on the same questions, as a large-model reference.
3. **GGUF file for a normal CPU,** with the accuracy lost to quantization.

## The main problem to solve

Knowing when a *required* detail is missing. Plan 3 fixed the needless calls of plan 2, but did not beat the base model on missing details (about 30% right for both), and it now asks needless questions on simple Python functions. Its rows came from one source and taught that source's style. A next attempt needs such rows from several sources, each paired with a version where the detail is given, and a validation set from a source that is not trained on. BFCL and ACEBench have both guided the data by now, so it also needs a new benchmark.

## Ideas beyond the plan

- **Train with thinking on.** The base model gains 8.7 points on live calls just by thinking, more than this fine-tune gave.
- **Coverage in the tester agent.** The fine-tuned model repeats calls to a few tools instead of trying all of them; multi-turn training rows could teach it to move on.
- **A behaviour check on validation data.** Validation loss improved while tool calling got worse. Counting how often the model asks or refuses when it should call, on the validation split, would have caught run 1 before the benchmark did.
- **Better examples of asking.** Asking is right when a *required* detail is missing. Build such rows from public data by removing a required value from the request, and pair each with the original request so both cases are learned.
- **A second, unseen benchmark.** Run 1's mistakes on BFCL guided the data fix, so a different public benchmark would give a cleaner test.
- **Multi-turn calls,** where small models are weakest.
