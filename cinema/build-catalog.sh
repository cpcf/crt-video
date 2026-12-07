#!/bin/bash
# Optional: build the remote's catalogue (titles, synopses, posters) from a Jellyfin server and
# install it on the CRT Pi at $CRT_LIBRARY/.catalog. Runs on a third machine and relays
# media host -> Pi. Posters are resized with sips (macOS) or ffmpeg. Safe to re-run; the Pi swaps
# the new catalogue in atomically. Without a catalogue the remote lists prepared titles only.
#   MEDIA_HOST=media-server CRT_HOST=crt-pi JELLYFIN_CONFIG=/srv/appdata/jellyfin ./build-catalog.sh
# Settings (defaults): MEDIA_HOST (media-server), CRT_HOST (crt-pi), CRT_LIBRARY on the Pi
#   (/var/lib/crt-cinema/films), JELLYFIN_CONFIG (/srv/appdata/jellyfin), JELLYFIN_LIBRARY, the
#   library path as Jellyfin's container sees it (/data/videos/).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
media=${MEDIA_HOST:-media-server}
pi=${CRT_HOST:-crt-pi}
dst=${CRT_LIBRARY:-/var/lib/crt-cinema/films}
work=$(mktemp -d "${TMPDIR:-/tmp}/crt-catalog.XXXX")
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/raw" "$work/out/art"

remote=$(ssh "$media" 'mktemp -d /tmp/crt-catalog.XXXX')
ssh "$media" "cat > $remote/export.py" < "$here/jellyfin-export.py"
ssh "$media" "JELLYFIN_CONFIG=${JELLYFIN_CONFIG:-/srv/appdata/jellyfin} JELLYFIN_LIBRARY=${JELLYFIN_LIBRARY:-/data/videos/} python3 $remote/export.py $remote/out"
ssh "$media" "cat $remote/out/catalog.json" > "$work/out/catalog.json"
ssh "$media" "cat $remote/out/art.tar" | tar -xf - -C "$work/raw"
ssh "$media" "rm -rf $remote"

# Posters: 450 px tall JPEG is sharp on a 3x phone at the sizes the remote draws them.
for f in "$work/raw"/*; do
  [[ -e $f ]] || continue
  name=$(basename "${f%.*}")
  if command -v sips >/dev/null; then
    sips -s format jpeg -s formatOptions 70 -Z 450 "$f" --out "$work/out/art/$name.jpg" >/dev/null
  else
    ffmpeg -v error -y -i "$f" -vf "scale='min(450,iw)':-2" -q:v 5 "$work/out/art/$name.jpg"
  fi
done
echo "$(find "$work/out/art" -name '*.jpg' | wc -l | tr -d ' ') posters, $(du -sh "$work/out" | cut -f1)"

COPYFILE_DISABLE=1 tar -cf - -C "$work/out" . | ssh "$pi" "set -e; t=\$(mktemp -d $dst/.catalog-new.XXXX); tar -xf - -C \"\$t\";
  chmod 755 \"\$t\"; rm -rf $dst/.catalog-old; [ -d $dst/.catalog ] && mv $dst/.catalog $dst/.catalog-old;
  mv \"\$t\" $dst/.catalog; rm -rf $dst/.catalog-old"
echo "catalogue installed on $pi"
