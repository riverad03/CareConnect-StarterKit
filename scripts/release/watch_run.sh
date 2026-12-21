#!/bin/zsh
# Live progress for a running smoke test, gold run or measure run. Reads the harness log only and never touches the run.
# Prints counts, check IDs and outcomes only (the harness never logs patient data or model text).
# Usage: scripts/release/watch_run.sh [log file]   (default: the newest /tmp/*.log the harness is writing)
# Stop it with Ctrl-C; the run keeps going.
log=${1:-$(ls -t /tmp/ms_measure*.log /tmp/*smoke*.log /tmp/*gold*.log 2>/dev/null | head -1)}
[[ -f $log ]] || { echo "no log found; pass the log file as the first argument"; exit 1; }
start=$(date +%s)
while true; do
  done_line=$(grep -E "runs done" "$log" | tail -1 | tr -s ' ')
  done=${${done_line## }%% of*}
  total=$(echo "$done_line" | awk '{print $3}')
  passes=$(grep -cE '^\s+PASS' "$log"); fails=$(grep -cE '^\s+FAIL' "$log")
  elapsed=$(( $(date +%s) - start ))
  clear
  echo "watching $log   ($(date '+%H:%M:%S'); log written $(stat -f '%Sm' -t '%H:%M:%S' "$log"))"
  if [[ -n $done && -n $total && $total -gt 0 ]]; then
    width=40; filled=$(( done * width / total ))
    bar=$(printf '%*s' $filled '' | tr ' ' '#')$(printf '%*s' $(( width - filled )) '' | tr ' ' '.')
    echo "runs  [$bar] $done of $total ($(( done * 100 / total ))%)"
  fi
  echo "checks passed: $passes   failed: $fails"
  grep -E '^\s+FAIL' "$log" | tail -3 | cut -c1-120
  grep -E "smoke test:|gold totals|measure:" "$log" | tail -2 | cut -c1-140
  if ! pgrep -f "e_investigation.py" >/dev/null; then echo; echo "the run has finished"; break; fi
  sleep 5
done
