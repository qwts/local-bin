#!/usr/bin/env bash
set -u

SRC="${1%/}"
DST="${2%/}"

RSYNC_OPTS=(-ah --progress --inplace --checksum )
DRY_RUN=""

trap 'echo ""; echo "Interrupted — already transferred files may have been removed; remaining source files are untouched."; exit 1' INT TERM

if [[ -z "${1:-}" || -z "${2:-}" ]]; then
    echo "Usage: rmv <source_dir> <destination_dir> [rsync options]"
    exit 1
fi

if [[ ! -d "$SRC" ]]; then
    echo "Error: '$SRC' is not a directory"
    exit 1
fi

for arg in "${@:3}"; do
    if [[ "$arg" == "--dry-run" || "$arg" == "-n" ]]; then
        DRY_RUN="yes"
    fi
    RSYNC_OPTS+=("$arg")
done

if [[ -n "$DRY_RUN" ]]; then
    echo "*** DRY RUN — no files will be moved or deleted ***"
    echo ""
fi

SUCCESS=0
FAILED=0

while IFS= read -r -d '' file; do
    rel="${file#$SRC/}"
    dest="$DST/$rel"

    mkdir -p "$(dirname "$dest")"

    echo rsync "${RSYNC_OPTS[@]}" "$file" "$dest"   
     echo "$file  =>  $dest"
   
    if rsync "${RSYNC_OPTS[@]}" "$file" "$dest"; then
        if [[ -z "$DRY_RUN" ]]; then
            rm -- "$file"
            ((SUCCESS++)) || true
            echo "✔ done"
        else
            echo "✔ would move"
        fi
    else
        echo "✘ FAILED kept in source"
        ((FAILED++)) || true
    fi

    echo ""
done < <(find "$SRC" -type f -print0)

if [[ -z "$DRY_RUN" ]]; then
    find "$SRC" -type d -empty -delete 2>/dev/null || true
    echo "Done: $SUCCESS transferred, $FAILED failed"
else
    echo "Dry run complete — nothing was moved"
fi
