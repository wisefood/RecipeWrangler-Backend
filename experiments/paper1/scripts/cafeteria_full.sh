#!/usr/bin/env bash
# CPU-only, 4 threads, 4 GiB cap, no swap; samples host memory/load every 5 s into full.mon (stops itself).
cd "$(dirname "$0")/../../.."
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 CUDA_VISIBLE_DEVICES="" TOKENIZERS_PARALLELISM=false
O=experiments/paper1/results/cafeteria
rm -f $O/full.done
( while [ ! -f $O/full.done ]; do echo "$(date +%T) $(awk '/MemAvailable/{printf "%.1f",$2/1048576}' /proc/meminfo) $(cut -d' ' -f1 /proc/loadavg)"; sleep 5; done > $O/full.mon ) &
systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 uv run --offline --no-sync python experiments/paper1/scripts/cafeteria_run.py $O/${1:-full948}.csv ${2:-0} ${3:-none} > $O/full.log 2>&1
touch $O/full.done
