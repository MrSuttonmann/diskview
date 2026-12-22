#!/bin/sh
# Builds a made-up home folder for the demo recording. Files are allocated with
# fallocate so they use real disk space (diskview shows disk usage by default).
set -eu
root=${1:?usage: make-tree.sh DIR}

file() { mkdir -p "$(dirname "$root/$1")" && fallocate -l "$2" "$root/$1"; }

file "Videos/holiday-2025.mp4" 640M
file "Videos/wedding-edit-final.mov" 410M
file "Videos/screen-recordings/standup.webm" 85M
file "Downloads/ubuntu-26.04-desktop-amd64.iso" 520M
file "Downloads/game-setup.exe" 160M
file "Downloads/invoice-1182.pdf" 240K
for y in 2023 2024 2025; do
  for i in $(seq -w 1 40); do file "Pictures/$y/IMG_$y$i.jpg" "$((2 + ${i#0} % 5))M"; done
done
for p in left-pad lodash react typescript webpack esbuild; do
  for i in $(seq 1 12); do file "Projects/webapp/node_modules/$p/dist/chunk$i.js" "$((300 + i * 37))K"; done
done
file "Projects/webapp/src/index.ts" 12K
for i in $(seq 1 30); do file "Projects/ml-notes/data/batch-$i.parquet" 6M; done
file ".cache/pip/http/wheels.bin" 210M
file ".cache/thumbnails/large.db" 48M
file "Documents/taxes-2025.pdf" 2M
file "Documents/notes.md" 8K
