#!/usr/bin/env bash
# Turns a screen recording of `kira run` into:
#   - <out>.mp4 : LinkedIn-ready video (1920x1080, H.264), recording sped up by SPEED,
#                 optionally followed by a few seconds of a results chart (end card)
#   - <out>.gif : smaller looping GIF for the GitHub README
#
# usage: scripts/make-video.sh <recording.mov> [chart.png] [out-basename]
#   SPEED=4 END_CARD_SECONDS=5 GIF_WIDTH=960 scripts/make-video.sh rec.mov results/compare-*/compare.png media/kira-demo
#
# The terminal clock printed by `kira run` shows REAL elapsed time, so a sped-up video
# stays honest; still, write "video sped up Nx" in the post.
set -euo pipefail

REC="${1:?usage: make-video.sh <recording.mov> [chart.png] [out-basename]}"
CHART="${2:-}"
OUT="${3:-media/kira-demo}"
SPEED="${SPEED:-4}"
END_CARD_SECONDS="${END_CARD_SECONDS:-5}"
GIF_WIDTH="${GIF_WIDTH:-960}"

command -v ffmpeg >/dev/null || { echo "ffmpeg not found: brew install ffmpeg"; exit 1; }
mkdir -p "$(dirname "${OUT}")"

FIT="scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=30,format=yuv420p"
FIT_WHITE="scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=white,setsar=1,fps=30,format=yuv420p"

if [ -n "${CHART}" ]; then
  ffmpeg -y -loglevel error -i "${REC}" -loop 1 -t "${END_CARD_SECONDS}" -i "${CHART}" -filter_complex \
    "[0:v]setpts=PTS/${SPEED},${FIT}[v0];[1:v]${FIT_WHITE}[v1];[v0][v1]concat=n=2:v=1:a=0[out]" \
    -map "[out]" -c:v libx264 -crf 20 -preset veryfast -movflags +faststart "${OUT}.mp4"
else
  ffmpeg -y -loglevel error -i "${REC}" -vf "setpts=PTS/${SPEED},${FIT}" -an \
    -c:v libx264 -crf 20 -preset veryfast -movflags +faststart "${OUT}.mp4"
fi

# GIF for the README: recording only (no end card), lower fps, optimised palette.
ffmpeg -y -loglevel error -i "${REC}" -vf \
  "setpts=PTS/${SPEED},fps=8,scale=${GIF_WIDTH}:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4" \
  -loop 0 "${OUT}.gif"

echo "Video: ${OUT}.mp4 ($(du -h "${OUT}.mp4" | cut -f1))"
echo "GIF:   ${OUT}.gif ($(du -h "${OUT}.gif" | cut -f1))"
