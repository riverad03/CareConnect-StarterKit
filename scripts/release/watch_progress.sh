#!/bin/zsh
# Live view of a workflow's progress file. A workflow writes one line per step to the file and rewrites a line when the
# step's state changes; this shows them as a checklist with a bar. Read-only: Ctrl-C stops the view, the work goes on.
#
# File format (build/progress/current.txt by default), one step per line:
#   <state>|<step title>|<short note>
# state: todo, now, done, failed, waiting (waiting = the maintainer is needed)
#
# Usage: scripts/release/watch_progress.sh [progress file]
file=${1:-$(cd "$(dirname "$0")/../.." && pwd)/build/progress/current.txt}
while true; do
  clear
  if [[ ! -f $file ]]; then echo "waiting for $file ($(date '+%H:%M:%S'))"; sleep 5; continue; fi
  total=0; finished=0; current=""
  lines=("${(@f)$(cat "$file")}")
  for l in $lines; do [[ -z $l ]] && continue; total=$((total+1)); [[ ${l%%|*} == done ]] && finished=$((finished+1)); done
  width=40; filled=$(( total > 0 ? finished * width / total : 0 ))
  bar=$(printf '%*s' $filled '' | tr ' ' '#')$(printf '%*s' $(( width - filled )) '' | tr ' ' '.')
  echo "progress  ($(date '+%H:%M:%S'); updated $(stat -f '%Sm' -t '%H:%M:%S' "$file"))"
  echo "[$bar] $finished of $total steps"
  echo
  for l in $lines; do
    [[ -z $l ]] && continue
    state=${l%%|*}; rest=${l#*|}; title=${rest%%|*}; note=${rest#*|}; [[ $note == $rest ]] && note=""
    case $state in
      done) m="[x]";; now) m="[>]";; failed) m="[!]";; waiting) m="[?]";; *) m="[ ]";;
    esac
    printf '%s %s%s\n' "$m" "$title" "${note:+  ($note)}"
  done
  # Keep watching after the last step: the next workflow may take the file over (Ctrl-C to stop).
  [[ $total -gt 0 && $finished -eq $total ]] && { echo; echo "all steps done (still watching for the next workflow; Ctrl-C to stop)"; }
  sleep 5
done
