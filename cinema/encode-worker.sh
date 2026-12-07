#!/usr/bin/env bash
# Encode worker for a separate (faster) machine. For each queue line it pulls the source from
# the media host, encodes it with crt-cinema-encode.py, pushes the result to the media host's
# CRT folder and deletes the local copies. Resumable: items already on the media host are skipped.
#
# MEDIA_READ and MEDIA_WRITE are SSH host aliases (ideally restricted rsync-only keys) whose
# roots are the media library and the CRT output folder respectively.
#
# Queue file: tab-separated  <source path under the library>  <output name>  [extra encoder args]
#   Film/Example Film (1950)/Example Film (1950).mkv<TAB>Example Film (1950)
#   TV/Example Series/Season 1/<file><TAB>Example Series/S01E01<TAB>--series "Example Series" --season 1 --episode 1
#
#   MEDIA_READ=media-read MEDIA_WRITE=media-write WORK=/scratch/crt-cinema bash encode-worker.sh queue.tsv
# Settings (defaults): MEDIA_READ (media-read), MEDIA_WRITE (media-write), WORK
#   (~/crt-cinema-work), CRT_LIB ($WORK/src), CRT_OUT ($WORK/out), CRT_CPUS and CRT_THREADS (4).
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
queue=${1:?usage: encode-worker.sh QUEUE.tsv}
read_host=${MEDIA_READ:-media-read}
write_host=${MEDIA_WRITE:-media-write}
work=${WORK:-$HOME/crt-cinema-work}
# A second worker can run alongside (e.g. on the reversed queue) with its own CRT_LIB/CRT_OUT.
export CRT_LIB=${CRT_LIB:-$work/src}
export CRT_OUT=${CRT_OUT:-$work/out}
export CRT_CPUS=${CRT_CPUS:-4}
export CRT_THREADS=${CRT_THREADS:-4}
mkdir -p "$CRT_LIB" "$CRT_OUT" "$work/locks"
log() { echo "$(date '+%F %T') $*"; }

while IFS=$'\t' read -r -u 3 src name extra || [[ -n ${src:-} ]]; do
  [[ -z $src || $src == \#* ]] && continue
  if rsync --list-only "$write_host:/$name/crt.json" >/dev/null 2>&1; then
    log "skip $name (already on the media host)"
    continue
  fi
  lock=$work/locks/$(printf '%s' "$name" | md5sum | cut -c1-16)
  if ! mkdir "$lock" 2>/dev/null; then
    log "skip $name (another worker has it)"
    continue
  fi
  log "pull $src"
  mkdir -p "$CRT_LIB/$(dirname "$src")"
  if ! rsync -a --partial "$read_host:/$src" "$CRT_LIB/$src"; then
    log "FAILED pull $name"; continue
  fi
  args=()
  # Extra arguments come from your own queue file; they are word-split like a shell command line.
  [[ -n ${extra:-} ]] && eval "args=($extra)"
  log "encode $name"
  if python3 "$here/crt-cinema-encode.py" "${args[@]}" --name "$name" "$CRT_LIB/$src" < /dev/null; then
    log "push $name"
    if rsync -a --mkpath --exclude='.*.partial.mkv' "$CRT_OUT/$name/" "$write_host:/$name/"; then
      log "done $name"
      rm -rf -- "${CRT_OUT:?}/$name"
    else
      log "FAILED push $name (kept in $CRT_OUT/$name)"
    fi
  else
    log "FAILED encode $name (see $CRT_OUT/$name/encode.log)"
  fi
  rm -f -- "${CRT_LIB:?}/$src"
done 3< "$queue"
log "queue finished"
