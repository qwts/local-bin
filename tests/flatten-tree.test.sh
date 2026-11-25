#!/usr/bin/env bash
# flatten-tree must leave an already-flat file alone and still resolve real
# name collisions between a nested file and an existing root file.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_DIR="$(mktemp -d)"
trap 'rm -rf "$TEST_DIR"' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }

cd "$TEST_DIR"
mkdir -p d1/d2
printf 'a\n' >d1/d2/f.txt
printf 'b\n' >root.txt

"$ROOT/files/flatten-tree" >/dev/null

[[ -f root.txt ]] || fail "root-level file was renamed"
[[ ! -e root_1.txt ]] || fail "root-level file got a _1 suffix"
[[ -f d1.d2.f.txt ]] || fail "nested file was not flattened"
[[ ! -e d1/d2/f.txt ]] || fail "nested file was left behind"

# --- re-running is a no-op on an already flat tree ---------------------------
"$ROOT/files/flatten-tree" >/dev/null
[[ -f root.txt ]] || fail "second run renamed the root-level file"
[[ ! -e root_1.txt ]] || fail "second run added a _1 suffix"
[[ -f d1.d2.f.txt ]] || fail "second run renamed the flattened file"

# --- a nested file still avoids overwriting an existing root file ------------
mkdir -p e1/e2
printf 'c\n' >e1/e2/g.txt
printf 'd\n' >e1.e2.g.txt
"$ROOT/files/flatten-tree" >/dev/null
[[ -f e1.e2.g.txt ]] || fail "existing collision target disappeared"
[[ -f e1.e2.g_1.txt ]] || fail "collision was not resolved with a suffix"

echo 'flatten-tree tests passed'
