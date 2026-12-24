#!/bin/bash
# After score_all.sh: response time, and ToolForge's own tester agent, for the fine-tuned and base models.
#   bash finetune/extras.sh [sft]  (from the folder that holds finetune/, src/ and benchmarks/)
# TF_PY is a Python environment with ToolForge's dependencies. Finished steps are skipped.
set -uo pipefail
TF_PY=${TF_PY:-/content/tf/bin/python}
VLLM=${VLLM:-/content/vl/bin/vllm}
BASE=${BASE:-Qwen/Qwen3-1.7B}
OUT="$PWD/finetune/out"
RUN=${1:-sft}
mkdir -p "$OUT/logs" "$OUT/extras"
say() { echo "$(date +%H:%M:%S) $*"; }

step() { # output-name command...
  local name=$1; shift
  [ -s "$OUT/extras/$name.json" ] && { say "$name already done"; return; }
  if "$@" > "$OUT/logs/$name.log" 2>&1; then say "$name done"; else say "$name FAILED"; tail -n 15 "$OUT/logs/$name.log"; fi
}
bench() { "$TF_PY" -m finetune.bench --model "$1" > "$OUT/extras/$2.part" && mv "$OUT/extras/$2.part" "$OUT/extras/$2.json"; }

run() { # label model
  "$VLLM" serve "$2" --port 1053 --dtype half --gpu-memory-utilization 0.88 --max-model-len 32768 \
    --max-num-seqs 64 --enable-auto-tool-choice --tool-call-parser hermes > "$OUT/logs/vllm-extras.log" 2>&1 &
  local server=$! up=""
  for _ in $(seq 1 120); do
    curl -sf localhost:1053/v1/models > /dev/null && { up=1; break; }
    kill -0 $server 2> /dev/null || break
    sleep 5
  done
  if [ -n "$up" ]; then
    step "bench_$1" bench "$2" "bench_$1"
    for n in 1 2; do
      step "tester_$1_$n" "$TF_PY" -m finetune.tester_check "$1" --model "$2" --out "$OUT/extras/tester_$1_$n.json"
    done
  else say "server for $2 did not start"; tail -n 25 "$OUT/logs/vllm-extras.log"; fi
  kill $server 2> /dev/null; wait $server 2> /dev/null; sleep 5
}

run "$RUN" "$OUT/merged-$RUN"
run base "$BASE"
tar -czf "$OUT/extras.tar.gz" -C "$OUT" extras logs
say "extras finished"
