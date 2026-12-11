#!/usr/bin/env bash
# CPU only, 4 threads, 4 GiB cap, no swap, 90 min limit. Saves the code state beside the results.
# Usage: fbqa_fresh.sh NAME N
cd "$(dirname "$0")/../../.." || exit 1
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 CUDA_VISIBLE_DEVICES="" TOKENIZERS_PARALLELISM=false PYTHONPATH=src
name=${1:?name} n=${2:?count}
O=experiments/paper1/results/foodbench_qa
git rev-parse HEAD > "$O/$name.code_head"
git diff HEAD -- src tests > "$O/$name.code.diff"
{ git ls-files -o --exclude-standard src tests; ls experiments/paper1/scripts/fbqa*; } | tar -czf "$O/$name.code_new_files.tar.gz" -T -
echo running > "$O/$name.done"
systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 -p CPUQuota=400% timeout 5400 \
  uv run --offline --no-sync python experiments/paper1/scripts/fbqa_fresh_run.py "$O/$name.json" "$n" >> "$O/$name.log" 2>&1
echo $? > "$O/$name.done"
