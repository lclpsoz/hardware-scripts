#!/usr/bin/env bash
# Render the SVG sources to the 192 px PNGs that ntfy shows (ntfy only accepts PNG or JPEG).
# Usage: bash render.sh [outdir]   (default: ./png). Needs ImageMagick (convert).
# The proxy that serves them (www/ntfy-icons) moved to the owner's private home-lan repo on 2026-12-19:
# render into its proxy/www/ntfy-icons, then deploy from there.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
OUT=${1:-$HERE/png}
mkdir -p "$OUT"
for f in "$HERE"/*.svg; do
  convert -background none -density 384 "$f" -resize 192x192 "$OUT/$(basename "${f%.svg}").png"
done
ls -l "$OUT"
