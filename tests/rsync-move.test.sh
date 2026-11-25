#!/usr/bin/env bash
# rsync-move must refuse a destination inside its source and leave the tree
# untouched; a sibling destination still moves the files.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_DIR="$(mktemp -d)"
trap 'rm -rf "$TEST_DIR"' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }

mkdir -p "$TEST_DIR/src/a"
printf 'one\n' >"$TEST_DIR/src/a/one.txt"

# --- destination inside the source is refused, before any transfer -----------
set +e
out="$("$ROOT/files/rsync-move" "$TEST_DIR/src" "$TEST_DIR/src/sub" 2>&1)"
status=$?
set -e
[[ $status -ne 0 ]] || fail "dst-inside-src exit status was 0"
grep -q 'inside source' <<<"$out" || fail "no refusal message: $out"
[[ -f "$TEST_DIR/src/a/one.txt" ]] || fail "source file was moved anyway"
[[ ! -e "$TEST_DIR/src/sub" ]] || fail "destination was created anyway"

# --- destination equal to the source is refused ------------------------------
set +e
"$ROOT/files/rsync-move" "$TEST_DIR/src" "$TEST_DIR/src" >/dev/null 2>&1
status=$?
set -e
[[ $status -ne 0 ]] || fail "dst-equal-src exit status was 0"

# --- ".." in a not-yet-created destination cannot hide it inside the source --
set +e
"$ROOT/files/rsync-move" "$TEST_DIR/src" "$TEST_DIR/new/../src/sub" >/dev/null 2>&1
status=$?
set -e
[[ $status -ne 0 ]] || fail "dot-segment destination was accepted"
[[ ! -e "$TEST_DIR/new" ]] || fail "destination directories were created anyway"
[[ -d "$TEST_DIR/src/a" ]] || fail "source tree was modified anyway"

# --- "/" is a valid destination, not the working directory -------------------
mkdir -p "$TEST_DIR/empty"
( cd "$TEST_DIR/empty" && "$ROOT/files/rsync-move" "$TEST_DIR/empty" "/" >/dev/null 2>&1 ) \
  || fail "root destination was refused"

# --- a sibling destination still moves the file ------------------------------
"$ROOT/files/rsync-move" "$TEST_DIR/src" "$TEST_DIR/out" >/dev/null 2>&1
[[ -f "$TEST_DIR/out/a/one.txt" ]] || fail "file not transferred"
[[ ! -e "$TEST_DIR/src/a/one.txt" ]] || fail "source file not removed"

echo 'rsync-move tests passed'
