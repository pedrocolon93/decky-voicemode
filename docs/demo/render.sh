#!/usr/bin/env bash
# Turn demo.html into docs/demo.gif. Needs Chrome (or CHROME=path) and ffmpeg.
set -euo pipefail
cd "$(dirname "$0")"
chrome="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
"$chrome" --headless=new --user-data-dir="$tmp/profile" --dump-dom "file://$PWD/demo.html#frames=20" 2>/dev/null |
  sed -n 's/.*data:image\/png;base64,//p' |
  { i=0; while IFS= read -r frame; do printf '%s' "$frame" | base64 -d > "$tmp/$(printf %04d $i).png"; i=$((i + 1)); done; }
ffmpeg -v error -y -framerate 20 -i "$tmp/%04d.png" -filter_complex \
  "scale=800:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" \
  ../demo.gif
ls -lh ../demo.gif
