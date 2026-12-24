"""Does the model train on this GPU, and how long would a full run take?

    python -m finetune.gpu_check        # writes finetune/out/gpu_check.json

Runs 20 real training steps, longest rows first, so running out of memory shows up here.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from finetune import train

HERE = Path(__file__).parent


def main() -> None:
    import torch

    if not torch.cuda.is_available():
        sys.exit("No GPU. In Colab: Runtime > Change runtime type > T4 GPU, then run again.")
    gpu = torch.cuda.get_device_properties(0)
    report = {
        "gpu": gpu.name,
        "vram_gb": round(gpu.total_memory / 2**30, 2),
        "cuda": torch.version.cuda,
        "torch": torch.__version__,
        "native_bf16": torch.cuda.is_bf16_supported(including_emulation=False),
    }
    print(json.dumps(report, indent=2), flush=True)
    full = train.parse_args([])
    info = train.run(train.parse_args(["--max-steps", "20", "--out", str(HERE / "out" / "check")]))
    losses = [loss for _, loss in info["train_loss"]]
    steps = info["rows"]["train"] * full.epochs / (full.batch * full.accumulate)
    report |= {
        "peak_vram_gb": info["peak_vram_gb"],
        "median_step_seconds": info["median_step_seconds"],
        "loss_first_5": round(sum(losses[:5]) / 5, 3),
        "loss_last_5": round(sum(losses[-5:]) / 5, 3),
        "rows": info["rows"],
        "full_run_steps": round(steps),
        "full_run_hours_estimate": round(steps * info["median_step_seconds"] / 3600, 1),
        "versions": info["versions"],
    }
    out = HERE / "out" / "gpu_check.json"
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
