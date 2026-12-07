#!/usr/bin/env bash
# Every check that runs without a Pi, a TV or the network. From a fresh checkout:
#   tests/run-headless.sh   (about a minute)
# Needs python3, cc, ffmpeg/ffprobe with libx264 and node. shellcheck is used when installed.
# Set CRT_TEST_BUILD to keep generated files outside the checkout (default: build/).
set -euo pipefail
cd "$(dirname "$0")/.."
build=${CRT_TEST_BUILD:-$PWD/build}
mkdir -p "$build"
export PYTHONPYCACHEPREFIX=$build/pycache
step() { printf '\n== %s\n' "$*"; }

step 'Python syntax'
git ls-files '*.py' display/crt-test | xargs python3 -m py_compile
echo ok

step 'JavaScript syntax'
for f in $(git ls-files '*.js'); do node --check "$f"; done
echo ok

step 'Shell scripts'
shell=(display/crt-mode display/vc4-interlace/check-module display/vc4-interlace/build-module renderer/start-576i airplay/uxplay-crt airplay/crt-idle
       cinema/*.sh tests/run-headless.sh)
for f in "${shell[@]}"; do bash -n "$f"; done
if command -v shellcheck >/dev/null; then shellcheck -S warning "${shell[@]}"; echo 'shellcheck ok'; else echo 'shellcheck not installed; syntax only'; fi

step 'Boot presets and test patterns'
[[ $(CRT_MODE_FILE=$build/none.txt display/crt-mode status) == hdmi ]]
display/crt-mode list | tr '\n' ' '; echo
for p in display/presets/*.txt; do grep -q "^# crt-mode preset: $(basename "$p" .txt)$" "$p"; done
for pattern in grid overscan bars black-level; do
  bytes=$(python3 display/crt-test "$pattern" --ppm --size 720x576 | wc -c)
  [[ $bytes -eq $((15 + 720 * 576 * 3)) ]] || { echo "crt-test $pattern: $bytes bytes"; exit 1; }
done
echo 'presets and patterns ok'

step 'Renderer, slideshow, player, controller and encoder'
CRT_TEST_BUILD=$build python3 tests/test_headless.py 2>&1 | tail -n 20

