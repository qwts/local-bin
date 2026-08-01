#!/usr/bin/env zsh

find . -type f -depth 1 ! -path "./.*" | while read -r file; do
  uuid=$(uuidgen)

  raw=$(exiftool -s3 \
    -DateTimeOriginal \
    -CreateDate \
    -ProfileDateTime \
    "$file" | head -n1)

  ts=""

  if [[ "$raw" != "" && "$raw" != "0000:00:00 00:00:00" ]]; then
    ts=$(date -j -f "%Y:%m:%d %H:%M:%S" "$raw" "+%Y-%m-%d_%H%M%S" 2>/dev/null)
  fi

  if [[ -z "$ts" ]]; then
    ts=$(date -r "$file" "+%Y-%m-%d_%H%M%S%z" 2>/dev/null)
  fi

  if [[ -z "$ts" ]]; then
    ts="unknown_$(date +%s)"
  fi

  ext=$(exiftool -s3 -FileTypeExtension "$file")

  if [[ -z "$ext" ]]; then
    ext="${file##*.}"
  fi

  if [[ "$ext" == "$file" ]]; then
    ext="bin"
  fi

  ext="${ext:l}"

  mv "$file" "${ts}_${(L)uuid}.${ext}"
done
