"""QLoRA fine-tune of a small model on the prepared tool-calling data (needs a GPU).

    python -m finetune.train                          # full run, writes finetune/out/sft
    python -m finetune.train --resume                 # carry on after a disconnect
    python -m finetune.train --max-steps 20 --out finetune/out/check

Only the last assistant reply of each row is trained on. The run saves checkpoints as it goes,
stops cleanly at --hours, keeps the checkpoint with the lowest validation loss, and writes
run_info.json with the settings, versions, timings and losses.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from importlib.metadata import version
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
MODEL = "Qwen/Qwen3-1.7B"
IGNORE = -100


def render(tokenizer: Any, row: dict[str, Any]) -> tuple[str, str]:
    """The prompt the model will see when served, and the reply to learn (ends at the stop token)."""
    messages, tools = json.loads(row["messages"]), json.loads(row["tools"]) or None
    options = {"tools": tools, "tokenize": False, "enable_thinking": False}
    prompt = tokenizer.apply_chat_template(messages[:-1], add_generation_prompt=True, **options)
    full = tokenizer.apply_chat_template(messages, **options)
    if not full.startswith(prompt):
        raise ValueError("the chat template renders the prompt differently once the reply is added")
    return prompt, full[len(prompt) :].rstrip("\n")


def encode(tokenizer: Any, row: dict[str, Any]) -> dict[str, list[int]]:
    prompt, reply = render(tokenizer, row)
    head = tokenizer(prompt, add_special_tokens=False)["input_ids"]
    tail = tokenizer(reply, add_special_tokens=False)["input_ids"]
    if tail[-1] != tokenizer.eos_token_id:
        raise ValueError("the reply does not end with the stop token")
    return {"input_ids": head + tail, "attention_mask": [1] * (len(head) + len(tail)), "labels": [IGNORE] * len(head) + tail}


def load(tokenizer: Any, path: Path, max_length: int, limit: int | None = None) -> tuple[list[dict], int]:
    """Encoded rows, and how many were too long. Long rows are dropped, never cut: a cut tool list
    would teach the model to call tools it can't see."""
    with path.open(encoding="utf-8") as lines:
        encoded = [encode(tokenizer, json.loads(line)) for i, line in enumerate(lines) if limit is None or i < limit]
    kept = [e for e in encoded if len(e["input_ids"]) <= max_length]
    return kept, len(encoded) - len(kept)


def score_replies_only(batch: dict[str, Any]) -> dict[str, Any]:
    """Ask the model for next-token scores from the first reply onwards, not over the whole prompt.

    The loss is the same, because prompt positions are ignored anyway, but scoring a 150,000-word
    vocabulary at every prompt position runs a 16 GB GPU out of memory. Needs right padding.
    """
    labels = batch["labels"]
    # One position earlier: the token before a reply predicts the reply's first token.
    start = max(int((labels != IGNORE).any(dim=0).nonzero()[0]) - 1, 0)
    return {**batch, "labels": labels[:, start:], "logits_to_keep": labels.shape[1] - start}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("--model", default=MODEL)
    p.add_argument("--revision", default="main", help="model commit; the resolved one is saved in run_info.json")
    p.add_argument("--data", type=Path, default=HERE / "data")
    p.add_argument("--out", type=Path, default=HERE / "out" / "sft")
    p.add_argument("--max-length", type=int, default=1536)
    p.add_argument("--batch", type=int, default=4)
    p.add_argument("--accumulate", type=int, default=4)
    p.add_argument("--epochs", type=float, default=1)
    p.add_argument("--max-steps", type=int, default=-1)
    p.add_argument("--limit", type=int, help="use only the first N training rows")
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--rank", type=int, default=16)
    p.add_argument("--hours", type=float, default=0, help="stop and save after this long (0 = no limit)")
    p.add_argument("--save-steps", type=int, default=100)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--no-4bit", action="store_true", help="plain LoRA; for CPU tests")
    return p.parse_args(argv)


def run(a: argparse.Namespace) -> dict[str, Any]:
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        DataCollatorForSeq2Seq,
        Trainer,
        TrainerCallback,
        TrainingArguments,
    )
    from transformers.trainer_utils import get_last_checkpoint

    began = time.time()
    cuda = torch.cuda.is_available()
    # A T4 only emulates bf16, slowly, so ask for native support.
    bf16 = cuda and torch.cuda.is_bf16_supported(including_emulation=False)
    dtype = torch.bfloat16 if bf16 else torch.float16 if cuda else torch.float32

    tokenizer = AutoTokenizer.from_pretrained(a.model, revision=a.revision)
    train, long_train = load(tokenizer, a.data / "train.jsonl", a.max_length, a.limit)
    val, long_val = load(tokenizer, a.data / "val.jsonl", a.max_length, a.limit)

    options: dict[str, Any] = {"dtype": dtype, "revision": a.revision}
    if not a.no_4bit:
        options["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=dtype
        )
        options["device_map"] = {"": 0}
    model = AutoModelForCausalLM.from_pretrained(a.model, **options)
    model.config.use_cache = False
    if not a.no_4bit:
        model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs={"use_reentrant": False})
    layers = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]
    model = get_peft_model(
        model, LoraConfig(r=a.rank, lora_alpha=2 * a.rank, lora_dropout=0.05, target_modules=layers, task_type="CAUSAL_LM")
    )

    pad = DataCollatorForSeq2Seq(tokenizer, label_pad_token_id=IGNORE, pad_to_multiple_of=8)
    tokenizer.padding_side = "right"
    step_seconds: list[float] = []

    class Clock(TrainerCallback):
        def on_step_begin(self, args, state, control, **kwargs):
            self.start = time.perf_counter()

        def on_step_end(self, args, state, control, **kwargs):
            step_seconds.append(time.perf_counter() - self.start)
            if a.hours and time.time() - began > a.hours * 3600:
                control.should_evaluate = control.should_save = control.should_training_stop = True
            return control

    short = a.max_steps > 0
    trainer = Trainer(
        model=model,
        args=TrainingArguments(
            output_dir=str(a.out),
            num_train_epochs=a.epochs,
            max_steps=a.max_steps,
            per_device_train_batch_size=a.batch,
            per_device_eval_batch_size=a.batch,
            gradient_accumulation_steps=a.accumulate,
            learning_rate=a.lr,
            lr_scheduler_type="cosine",
            warmup_steps=2 if short else 30,
            max_grad_norm=1.0,
            logging_steps=1 if short else 10,
            eval_strategy="no" if short else "steps",
            eval_steps=a.save_steps,
            save_strategy="no" if short else "steps",
            save_steps=a.save_steps,
            save_total_limit=2,
            load_best_model_at_end=not short,
            metric_for_best_model="eval_loss",
            greater_is_better=False,
            prediction_loss_only=True,
            bf16=bf16,
            fp16=cuda and not bf16,
            gradient_checkpointing=not a.no_4bit,
            gradient_checkpointing_kwargs={"use_reentrant": False},
            train_sampling_strategy="group_by_length",  # less padding; the longest batch comes first
            seed=a.seed,
            report_to="none",
        ),
        train_dataset=train,
        eval_dataset=val,
        data_collator=lambda rows: score_replies_only(pad(rows)),
        callbacks=[Clock()],
    )
    last = get_last_checkpoint(str(a.out)) if a.resume and a.out.is_dir() else None
    trainer.train(resume_from_checkpoint=last)

    final = a.out / "final"
    trainer.save_model(str(final))
    tokenizer.save_pretrained(str(final))
    history = trainer.state.log_history
    info = {
        "model": a.model,
        "model_commit": getattr(model.config, "_commit_hash", None),
        "settings": {k: str(v) if isinstance(v, Path) else v for k, v in vars(a).items()},
        "precision": str(dtype).removeprefix("torch."),
        "gpu": torch.cuda.get_device_name(0) if cuda else None,
        "peak_vram_gb": round(torch.cuda.max_memory_reserved() / 2**30, 2) if cuda else None,
        "rows": {"train": len(train), "val": len(val), "too_long": long_train + long_val},
        "steps": trainer.state.global_step,
        "resumed_from": last,
        "minutes_this_session": round((time.time() - began) / 60, 1),
        "median_step_seconds": round(statistics.median(step_seconds), 2) if step_seconds else None,
        "best_checkpoint": trainer.state.best_model_checkpoint,
        "train_loss": [[h["step"], h["loss"]] for h in history if "loss" in h],
        "val_loss": [[h["step"], h["eval_loss"]] for h in history if "eval_loss" in h],
        "versions": {p: version(p) for p in ("torch", "transformers", "peft", "accelerate", "bitsandbytes")},
    }
    (final / "run_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


if __name__ == "__main__":
    print(json.dumps(run(parse_args()), indent=2))
