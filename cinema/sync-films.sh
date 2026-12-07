#!/bin/bash
# Copy finished CRT films and episodes from the encoding/media host to the CRT Pi, relayed
# through the machine you run this on (so the Pi needs no SSH access to the media host).
# Items are <film>/ or <series>/<SxxEyy>/ folders holding crt.json. Copies only items the Pi
# doesn't already have, skips test clips ("[clip]" in the name), writes into a temporary
# directory and renames it into place once complete.
#   MEDIA_HOST=media-server CRT_HOST=crt-pi MEDIA_CRT_DIR=/srv/media/videos/CRT ./sync-films.sh
# Settings (defaults): MEDIA_HOST (media-server), CRT_HOST (crt-pi),
#   MEDIA_CRT_DIR (/srv/media/videos/CRT), CRT_LIBRARY on the Pi (/var/lib/crt-cinema/films).
set -euo pipefail
media=${MEDIA_HOST:-media-server}
pi=${CRT_HOST:-crt-pi}
src=${MEDIA_CRT_DIR:-/srv/media/videos/CRT}
dst=${CRT_LIBRARY:-/var/lib/crt-cinema/films}
list='find . -mindepth 2 -maxdepth 3 -name crt.json -not -path "*/.*" -not -path "*\[clip\]*" -printf "%h\n" | sed "s|^\./||" | sort'
have=$(ssh "$pi" "cd $dst && $list" || true)
ssh "$media" "cd $src && $list" |
while IFS= read -r item; do
  if grep -Fxq -- "$item" <<< "$have"; then
    echo "have:   $item"
    continue
  fi
  echo "copy:   $item"
  q=$(printf '%q' "$item")
  qp=$(printf '%q' "$(dirname "$item")")
  ssh -n "$media" "cd $src && tar -cf - --exclude=encode.log --exclude='.*.partial.mkv' $q" |
    ssh "$pi" "set -e; t=\$(mktemp -d $dst/.incoming.XXXX); tar -xf - -C \"\$t\"; mkdir -p $dst/$qp; rm -rf $dst/$q; mv \"\$t\"/$q $dst/$q; rm -rf \"\$t\""
  echo "ready:  $item"
done
