#!/usr/bin/env bash
# Shared helpers for the local-bin install script.

local_bin_config_dir() {
    printf '%s/.config/local-bin\n' "$HOME"
}

# Managed PATH block markers used in ~/.zshrc.
LOCAL_BIN_PATH_BEGIN="# BEGIN local-bin"
LOCAL_BIN_PATH_END="# END local-bin"
LOCAL_BIN_PATH_EXPORT='export PATH="${HOME}/.local/bin:${PATH}"'

# Ensure ~/.local/bin is on PATH for the current process.
export_local_bin_to_path() {
    case ":${PATH}:" in
        *":${HOME}/.local/bin:"*) ;;
        *) export PATH="${HOME}/.local/bin:${PATH}" ;;
    esac
}

# Ensure ~/.zshrc has a managed block exporting ~/.local/bin on PATH.
#
# Delegates to zsh-profile (qwts/zsh-functions) when it resolves on PATH
# and keeps the awk below as fallback for bootstrap order. Markers and the
# block body are byte-identical on both paths — the unguarded export form
# is deliberate (matching what lives on machines today), so delegation uses
# ensure-block with the literal body, never ensure-path-block's guarded
# form. Prints a one-line note if ~/.bin still appears in ~/.zshrc outside
# the managed block.
ensure_local_bin_in_zshrc() {
    local zshrc="${1:-${HOME}/.zshrc}"
    local outside tmp stripped
    outside="$(mktemp)"
    tmp="$(mktemp)"
    stripped="$(mktemp)"
    # shellcheck disable=SC2064
    trap 'rm -f "$outside" "$tmp" "$stripped"' RETURN

    mkdir -p "$(dirname "$zshrc")"
    [[ -f "$zshrc" ]] || : >"$zshrc"

    awk -v b="$LOCAL_BIN_PATH_BEGIN" -v e="$LOCAL_BIN_PATH_END" '
        $0 == b { skip = 1; next }
        $0 == e { skip = 0; next }
        !skip { print }
    ' "$zshrc" >"$outside"

    if grep -qF '.bin' "$outside"; then
        echo "note: ~/.bin still referenced in $zshrc outside the managed block — remove it manually if you no longer want ~/.bin on PATH" >&2
    fi

    if command -v zsh-profile >/dev/null 2>&1; then
        printf '%s\n' "$LOCAL_BIN_PATH_EXPORT" \
            | zsh-profile ensure-block --file "$zshrc" --name local-bin >/dev/null
        echo "ensured ~/.local/bin on PATH in $zshrc"
        return 0
    fi

    # Fallback: strip the old block, then re-append with a single blank
    # separator (no separator for an empty remainder), so repeated runs
    # never grow whitespace. Matches zsh-profile's output byte-for-byte.
    awk 'BEGIN { n = 0 } { lines[n++] = $0 } END { while (n > 0 && lines[n-1] ~ /^[ \t]*$/) n--; for (i = 0; i < n; i++) print lines[i] }' "$outside" >"$stripped"
    {
        if [[ -s "$stripped" ]]; then
            cat "$stripped"
            printf '\n'
        fi
        printf '%s\n%s\n%s\n' "$LOCAL_BIN_PATH_BEGIN" "$LOCAL_BIN_PATH_EXPORT" "$LOCAL_BIN_PATH_END"
    } >"$tmp"
    mv "$tmp" "$zshrc"
    echo "ensured ~/.local/bin on PATH in $zshrc"
}
