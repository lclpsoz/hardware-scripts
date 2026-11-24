#!/usr/bin/env bash
# Render the SVG sources to the 192 px PNGs that ntfy shows (ntfy only accepts PNG or JPEG).
# Usage: bash render.sh [outdir]   (default: ../../proxy/www/ntfy-icons). Needs ImageMagick (convert).
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
OUT=${1:-$HERE/../../proxy/www/ntfy-icons}
mkdir -p "$OUT"
for f in "$HERE"/*.svg; do
  convert -background none -density 384 "$f" -resize 192x192 "$OUT/$(basename "${f%.svg}").png"
done
ls -l "$OUT"
