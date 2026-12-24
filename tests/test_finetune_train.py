"""What the fine-tune trains on, checked with a stand-in tokenizer (no torch or download needed)."""

from __future__ import annotations

import json

import pytest

from finetune import train


class CharTokenizer:
    """One token per character; '$' is the stop token."""

    eos_token_id = ord("$")

    def __init__(self, drift: bool = False) -> None:
        self.drift = drift

    def __call__(self, text, add_special_tokens):
        assert add_special_tokens is False
        return {"input_ids": [ord(c) for c in text]}

    def apply_chat_template(self, messages, tools, tokenize, enable_thinking, add_generation_prompt=False):
        text = "?" if self.drift and not add_generation_prompt else ""
        text += f"T{len(tools or [])}|" + "".join(f"{m['role'][0]}:{m['content']}$\n" for m in messages)
        return text + ("a:" if add_generation_prompt else "")


def _row(question: str = "hi", reply: str = "yes") -> dict:
    messages = [{"role": "user", "content": question}, {"role": "assistant", "content": reply}]
    return {"tools": "[]", "messages": json.dumps(messages)}


def test_only_the_reply_and_its_stop_token_are_trained_on():
    row = train.encode(CharTokenizer(), _row())
    learned = "".join(chr(t) for t in row["labels"] if t != train.IGNORE)
    assert learned == "yes$"
    assert len(row["labels"]) == len(row["input_ids"]) == len(row["attention_mask"])
    assert "".join(map(chr, row["input_ids"])) == "T0|u:hi$\na:yes$"


def test_a_template_that_changes_the_prompt_is_an_error():
    with pytest.raises(ValueError, match="differently"):
        train.encode(CharTokenizer(drift=True), _row())


def test_long_rows_are_dropped_not_cut(tmp_path):
    path = tmp_path / "rows.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in (_row(), _row("x" * 100))), encoding="utf-8")
    kept, dropped = train.load(CharTokenizer(), path, max_length=50)
    assert (len(kept), dropped) == (1, 1)
    assert len(train.load(CharTokenizer(), path, max_length=500, limit=1)[0]) == 1


def test_scores_start_one_token_before_the_first_reply():
    torch = pytest.importorskip("torch")
    x = train.IGNORE
    labels = torch.tensor([[x, x, x, 7, 8, x], [x, x, x, x, 9, 9]])
    batch = train.score_replies_only({"input_ids": labels, "labels": labels})
    assert batch["logits_to_keep"] == 4
    assert batch["labels"].tolist() == [[x, 7, 8, x], [x, x, 9, 9]]
    assert batch["input_ids"].shape == (2, 6)
