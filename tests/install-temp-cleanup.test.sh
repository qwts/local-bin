#!/usr/bin/env bash
# install must not leave its temp files behind: every mktemp it creates is
# logged here, and none of them may survive the run.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_DIR="$(mktemp -d)"
trap 'rm -rf "$TEST_DIR"' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }

mkdir -p "$TEST_DIR/home" "$TEST_DIR/bin"

# Log every temp path install asks for, then behave like the real mktemp.
cat >"$TEST_DIR/bin/mktemp" <<'EOF'
#!/usr/bin/env bash
path="$(/usr/bin/mktemp "$@")"
printf '%s\n' "$path" >>"${MKTEMP_LOG:?}"
printf '%s\n' "$path"
EOF
chmod +x "$TEST_DIR/bin/mktemp"

export MKTEMP_LOG="$TEST_DIR/mktemp.log"
export HOME="$TEST_DIR/home"
: >"$MKTEMP_LOG"

PATH="$TEST_DIR/bin:$PATH" "$ROOT/install" >/dev/null

saw=0
leaked=0
while IFS= read -r temp; do
    saw=$((saw + 1))
    if [[ -e "$temp" ]]; then
        echo "leaked temp file: $temp" >&2
        leaked=$((leaked + 1))
    fi
done <"$MKTEMP_LOG"

(( saw > 0 )) || fail "install did not call the logged mktemp"
(( leaked == 0 )) || fail "$leaked temp file(s) survived install"

echo 'install temp cleanup tests passed'
