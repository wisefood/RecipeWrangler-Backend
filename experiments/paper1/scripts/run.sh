#!/usr/bin/env bash
set -euo pipefail
export CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false HF_HUB_OFFLINE=1 HF_HUB_DISABLE_PROGRESS_BARS=1
ulimit -t 900
arm=$1
run() {
    /usr/bin/time -f 'elapsed=%e peak_rss_kib=%M exit=%x' -o "experiments/paper1/results/run_gate_$arm.time" timeout 30m taskset -c 0,1 uv run --offline --no-sync python experiments/paper1/scripts/sweep.py "$arm"
}
export -f run
export arm
setsid bash -c run &
job=$!
while kill -0 "$job" 2>/dev/null; do
    available=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
    swap=$(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
    pressure=$(awk '/^full / {print $2}' /proc/pressure/memory)
    printf '%s available_kib=%s swap_free_kib=%s %s\n' "$(date -Is)" "$available" "$swap" "$pressure" >> "experiments/paper1/results/run_gate_$arm.host"
    if [[ "$available" -lt 11534336 ]] || awk -v p="${pressure#avg10=}" 'BEGIN {exit !(p >= 1)}'; then
        kill -TERM -- "-$job"
        break
    fi
    sleep 5
done
wait "$job"
