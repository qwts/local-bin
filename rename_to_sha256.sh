#!/usr/bin/env zsh

# rename_to_sha256.zsh - Improved RAW support
# Renames files to <sha256>.<correct_ext>, updates metadata, then moves to ./completed/

if [[ $# -eq 0 ]]; then
  target_dir="."
else
  target_dir="$1"
fi

if [[ ! -d "$target_dir" ]]; then
  echo "Error: '$target_dir' is not a valid directory." >&2
  exit 1
fi

completed_dir="${target_dir}/completed"
mkdir -p "$completed_dir"

echo "🔍 Processing files in: $target_dir"
echo "📁 Renamed files will be moved to: $completed_dir"

has_exiftool=$(command -v exiftool &> /dev/null && echo true || echo false)

# Common RAW extensions that file command often misidentifies as tif/tiff
raw_extensions=(nef arw dng cr2 cr3 raf rw2 pef orf sr2 srf nrw dcr kdc mrw)

find "$target_dir" -type f -print0 | while IFS= read -r -d '' file; do
  # Skip files already in completed folder
  if [[ "$file" == "$completed_dir"/* ]]; then
    continue
  fi

#  # Skip files that already have sha256 naming
#  if [[ "${file:t}" =~ ^[0-9a-f]{64}\..+$ ]]; then
#    continue
#  fi

  # 1. Compute SHA256
  if command -v sha256sum &> /dev/null; then
    hash=$(sha256sum "$file" | awk '{print $1}')
  elif command -v shasum &> /dev/null; then
    hash=$(shasum -a 256 "$file" | awk '{print $1}')
  else
    echo "⚠️  No SHA256 tool found. Skipping: $file" >&2
    continue
  fi

  # 2. Determine best extension
  orig_ext="${file:e:l}"   # original extension, lowercased

  # Prefer original extension if it's a known RAW format
  if (( ${raw_extensions[(Ie)$orig_ext]} )); then
    ext="$orig_ext"
  else
    # Use file command for everything else
    ext=$(file -b --extension "$file" 2>/dev/null | cut -d'/' -f1)
    if [[ -z "$ext" || "$ext" == "???" ]]; then
      ext="${orig_ext:-bin}"
    fi
  fi

  ext="${ext:l}"
  new_name="${hash}.${ext}"
  new_path="${file:h}/${new_name}"

  # 3. Original filename (without extension) for metadata
  original_desc="${file:t:r}"

  # 4. Update metadata if exiftool is available
  if [[ "$has_exiftool" == true ]]; then
    exiftool -q -overwrite_original \
      -Description="$original_desc" \
      -Title="$original_desc" \
      -ImageDescription="$original_desc" \
      "$file" 2>/dev/null || true
  fi

  # 5. Rename if needed
  if [[ "$file" != "$new_path" ]]; then
    if [[ -e "$new_path" ]]; then
      echo "⚠️  Collision (target exists). Skipping: $file" >&2
      continue
    fi

    if ! mv -v "$file" "$new_path"; then
      echo "❌ Failed to rename: $file" >&2
      continue
    fi

    echo "✅ Renamed: $file → $new_path"
    file="$new_path"
  fi

  # 6. Move to ./completed/
  final_path="${completed_dir}/${new_name}"

  if [[ -e "$final_path" ]]; then
    echo "⚠️  File already exists in completed/: $final_path" >&2
    continue
  fi

  if mv -v "$file" "$final_path"; then
    echo "   → Moved to: $final_path"
  else
    echo "❌ Failed to move: $file" >&2
  fi

done

echo "\n🎉 Processing complete!"

if [[ "$has_exiftool" != true ]]; then
  echo "💡 Tip: Install exiftool for better metadata support:"
  echo "   macOS: brew install exiftool"
  echo "   Linux: sudo apt install libimage-exiftool-perl"
fi
