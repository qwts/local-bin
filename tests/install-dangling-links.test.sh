#!/usr/bin/env bash
# install reports dangling ~/.local/bin links and removes them only when asked.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_DIR="$(mktemp -d)"
trap 'rm -rf "$TEST_DIR"' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }

export HOME="$TEST_DIR/home"
mkdir -p "$HOME/.local/bin"
ln -s "$TEST_DIR/does-not-exist/tool" "$HOME/.local/bin/old-tool"

# --- default run reports the dangling link and leaves it in place ------------
PATH="/usr/bin:/bin:/usr/sbin:/sbin" "$ROOT/install" >"$TEST_DIR/out" 2>"$TEST_DIR/err"
grep -q 'old-tool' "$TEST_DIR/err" || fail "dangling link was not reported: $(cat "$TEST_DIR/err")"
grep -q 'prune-dangling' "$TEST_DIR/out" || fail "no hint about --prune-dangling"
[[ -L "$HOME/.local/bin/old-tool" ]] || fail "dangling link was removed without the flag"

# healthy links created by the same run stay valid
[[ -e "$HOME/.local/bin/epoch-to-iso" ]] || fail "normal link missing"

# --- --prune-dangling removes only the dangling link -------------------------
PATH="/usr/bin:/bin:/usr/sbin:/sbin" "$ROOT/install" --prune-dangling >"$TEST_DIR/out2" 2>"$TEST_DIR/err2"
[[ ! -e "$HOME/.local/bin/old-tool" && ! -L "$HOME/.local/bin/old-tool" ]] \
  || fail "dangling link survived --prune-dangling"
[[ -e "$HOME/.local/bin/epoch-to-iso" ]] || fail "healthy link was pruned"

# --- an unknown argument is refused ------------------------------------------
set +e
PATH="/usr/bin:/bin:/usr/sbin:/sbin" "$ROOT/install" --nope >/dev/null 2>&1
status=$?
set -e
[[ $status -ne 0 ]] || fail "unknown argument was accepted"

echo 'install dangling-link tests passed'
