#!/bin/bash
# After training: merge, then run BFCL on the base model (thinking on and off) and the fine-tuned one.
#   bash finetune/score_all.sh [sft]  (from the folder that holds finetune/)
# Needs two extra Python environments, because bfcl-eval and vLLM pin different packages:
#   EVAL_PY (bfcl-eval==2026.3.23, soundfile) and VLLM (vllm==0.35.0).
# Finished runs are skipped, so it can be started again after a disconnect.
set -uo pipefail
EVAL_PY=${EVAL_PY:-/content/ev/bin/python}
VLLM=${VLLM:-/content/vl/bin/vllm}
BASE=${BASE:-Qwen/Qwen3-1.7B}
OUT="$PWD/finetune/out"
RUN=${1:-sft}                 # the training run to score: finetune/out/$RUN/final
MERGED="$OUT/merged-$RUN"
mkdir -p "$OUT/logs"
say() { echo "$(date +%H:%M:%S) $*"; }

serve() { # model
  "$VLLM" serve "$1" --port 1053 --dtype half --gpu-memory-utilization 0.88 --max-model-len 16384 \
    --max-num-seqs 64 > "$OUT/logs/vllm.log" 2>&1 &
  server=$!
  for _ in $(seq 1 120); do
    curl -sf localhost:1053/v1/models > /dev/null && return 0
    kill -0 $server 2> /dev/null || break
    sleep 5
  done
  say "server for $1 did not start"; tail -n 25 "$OUT/logs/vllm.log"; return 1
}
stop() { kill $server 2> /dev/null; wait $server 2> /dev/null; sleep 5; }

score() { # label model
  [ -f "$OUT/done.$1" ] && { say "$1 already scored"; return; }
  local began=$SECONDS
  if "$EVAL_PY" -m finetune.bfcl "$1" --model "$2" > "$OUT/logs/$1.log" 2>&1; then
    touch "$OUT/done.$1"; say "$1 scored in $((SECONDS - began)) s"
  else say "$1 FAILED"; tail -n 25 "$OUT/logs/$1.log"; return 1; fi
}

if [ ! -f "$MERGED/config.json" ]; then
  python -m finetune.merge "$OUT/$RUN/final" "$MERGED" 2> "$OUT/logs/merge.log" || { tail -n 25 "$OUT/logs/merge.log"; exit 1; }
fi
serve "$MERGED" && score "$RUN" "$MERGED"; stop
if [ ! -f "$OUT/done.base" ] || [ ! -f "$OUT/done.base-thinking" ]; then
  serve "$BASE" && score base "$BASE" && score base-thinking "$BASE"; stop
fi
for before in base base-thinking; do
  "$EVAL_PY" -m finetune.bfcl --compare $before "$RUN" > "$OUT/compare_${before}_$RUN.json" && say "compared $before with $RUN"
done
tar -czf "$OUT/bfcl.tar.gz" -C "$OUT" bfcl logs $(cd "$OUT" && ls compare_*.json)
say "finished"
