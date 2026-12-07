#!/bin/bash
# Encode films listed in a queue file (one film directory name under $CRT_LIB/Film per line).
# Skips films that already have crt.json, so it can be re-run after an interruption.
#   CRT_LIB=/srv/media/videos CRT_OUT=/srv/media/videos/CRT nohup ./encode-queue.sh queue.txt > queue.log 2>&1 &
# Settings (defaults): CRT_LIB (/srv/media/videos), CRT_OUT ($CRT_LIB/CRT), plus the encoder's own.
set -u
cd "$(dirname "$0")" || exit 1
queue=${1:?usage: encode-queue.sh QUEUE_FILE}
lib=${CRT_LIB:-/srv/media/videos}
out=${CRT_OUT:-$lib/CRT}
# Read the queue on fd 3: docker run -i would otherwise swallow the rest of it from stdin.
while IFS= read -r -u 3 name || [[ -n $name ]]; do
  [[ -z $name || $name == \#* ]] && continue
  if [[ -f $out/$name/crt.json ]]; then
    echo "$(date '+%F %T') skip $name (done)"
    continue
  fi
  echo "$(date '+%F %T') start $name"
  if python3 crt-cinema-encode.py "$lib/Film/$name" < /dev/null; then
    echo "$(date '+%F %T') done $name"
  else
    echo "$(date '+%F %T') FAILED $name"
  fi
done 3< "$queue"
echo "$(date '+%F %T') queue finished"
