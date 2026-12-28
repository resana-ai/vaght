#!/usr/bin/env bash
# Turns the Playwright demo videos (apps/web/test-results/videos/<name>.webm, saved by demo.spec.ts)
# into docs/media/<name>.gif and .mp4: 960 px wide, 12 fps (handbook §19.3).
set -euo pipefail
shopt -s nullglob
mkdir -p docs/media
for video in apps/web/test-results/videos/*.webm; do
  name=$(basename "$video" .webm)
  ffmpeg -y -loglevel error -i "$video" \
    -vf "fps=12,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4" \
    -loop 0 "docs/media/${name}.gif"
  ffmpeg -y -loglevel error -i "$video" -c:v libx264 -crf 28 -preset slow -pix_fmt yuv420p \
    -movflags +faststart "docs/media/${name}.mp4"
  echo "docs/media/${name}.gif"
done
