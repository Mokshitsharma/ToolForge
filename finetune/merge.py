"""Merge the trained adapter into the base model, so any server can load it as one folder.

    python -m finetune.merge finetune/out/sft/final finetune/out/merged
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("adapter", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()

    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    info = json.loads((a.adapter / "run_info.json").read_text(encoding="utf-8"))
    # Merge into the full-precision weights: merging into the 4-bit ones would add rounding error.
    device = "cuda" if torch.cuda.is_available() else "cpu"
    base = AutoModelForCausalLM.from_pretrained(info["model"], revision=info["model_commit"] or "main", dtype=torch.float32).to(device)
    merged = PeftModel.from_pretrained(base, str(a.adapter)).merge_and_unload()
    merged.to("cpu", torch.float16).save_pretrained(str(a.out))
    AutoTokenizer.from_pretrained(str(a.adapter)).save_pretrained(str(a.out))
    print(f"merged {a.adapter} into {info['model']} at {a.out}")


if __name__ == "__main__":
    main()
