# Future work: the small tool-calling model

What is measured so far is in [the results](tool-calling-model-results.md).

## Unfinished steps from the plan

1. **GRPO** (optional), rewarding calls that match the reference call, and refusals when no tool fits.
2. **`openai/gpt-oss-120b` on Groq** on the same questions, as a large-model reference.
3. **GGUF file for a normal CPU,** with the accuracy lost to quantization.

## The main problem to solve

Run 2 calls a tool when none fits (75.2% right, base 80.9%). Run 1 had the opposite problem. The next data mix needs both: plain refusals, and questions only when a *required* detail is missing. Because BFCL mistakes guided run 2, tune the mix on validation data and judge it on a benchmark not used so far.

## Ideas beyond the plan

- **Train with thinking on.** The base model gains 8.7 points on live calls just by thinking, more than this fine-tune gave.
- **Coverage in the tester agent.** The fine-tuned model repeats calls to a few tools instead of trying all of them; multi-turn training rows could teach it to move on.
- **A behaviour check on validation data.** Validation loss improved while tool calling got worse. Counting how often the model asks or refuses when it should call, on the validation split, would have caught run 1 before the benchmark did.
- **Better examples of asking.** Asking is right when a *required* detail is missing. Build such rows from public data by removing a required value from the request, and pair each with the original request so both cases are learned.
- **A second, unseen benchmark.** Run 1's mistakes on BFCL guided the data fix, so a different public benchmark would give a cleaner test.
- **Multi-turn calls,** where small models are weakest.
