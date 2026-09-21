#!/usr/bin/env bash
# ensure_local_bin_in_zshrc delegates to zsh-profile when present and falls
# back to awk otherwise; both paths emit the identical block with no
# whitespace growth.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_DIR="$(mktemp -d)"
trap 'rm -rf "$TEST_DIR"' EXIT

export HOME="$TEST_DIR/home"
mkdir -p "$HOME"

fail() { echo "FAIL: $1" >&2; exit 1; }

EXPECTED_BODY='export PATH="${HOME}/.local/bin:${PATH}"'

# --- fallback: fresh file gets the block with no leading blank ---------------
PATH="/usr/bin:/bin" /bin/bash -c 'source "$0/lib/install.sh"; ensure_local_bin_in_zshrc "$1" >/dev/null' \
  "$ROOT" "$HOME/.zshrc-fresh"
printf '# BEGIN local-bin\n%s\n# END local-bin\n' "$EXPECTED_BODY" \
  | cmp - "$HOME/.zshrc-fresh" || fail "fresh fallback output wrong"

# --- fallback: repeated runs never grow blank lines ---------------------------
printf 'alias a=1\n\n\n\n' >"$HOME/.zshrc-rot"
PATH="/usr/bin:/bin" /bin/bash -c 'source "$0/lib/install.sh"; ensure_local_bin_in_zshrc "$1" >/dev/null' \
  "$ROOT" "$HOME/.zshrc-rot"
cp "$HOME/.zshrc-rot" "$TEST_DIR/before"
PATH="/usr/bin:/bin" /bin/bash -c 'source "$0/lib/install.sh"; ensure_local_bin_in_zshrc "$1" >/dev/null' \
  "$ROOT" "$HOME/.zshrc-rot"
cmp -s "$TEST_DIR/before" "$HOME/.zshrc-rot" || fail "fallback re-run changed the file"
[[ "$(grep -c '^# BEGIN local-bin$' "$HOME/.zshrc-rot")" == "1" ]] || fail "fallback duplicated the block"

# --- delegation: fixture zsh-profile is used, same block bytes ----------------
mkdir -p "$TEST_DIR/fakebin"
cat >"$TEST_DIR/fakebin/zsh-profile" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
file=""; name=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --file) file="$2"; shift 2 ;;
        --name) name="$2"; shift 2 ;;
        *) shift ;;
    esac
done
printf 'ensure-block --file %s --name %s\n' "$file" "$name" >>"${ZSH_PROFILE_LOG:-/dev/null}"
body_file="$(mktemp)"
cat >"$body_file"
awk -v b="# BEGIN $name" -v e="# END $name" -v bodyfile="$body_file" '
    BEGIN { nbody = 0; while ((getline l < bodyfile) > 0) body[nbody++] = l }
    $0 == b { skip = 1; found = 1; next }
    $0 == e { skip = 0; print b; for (i = 0; i < nbody; i++) print body[i]; print e; next }
    !skip { print }
    END { if (!found) { print ""; print b; for (i = 0; i < nbody; i++) print body[i]; print e } }
' "$file" >"$file.new"
rm -f "$body_file"
mv "$file.new" "$file"
EOF
chmod +x "$TEST_DIR/fakebin/zsh-profile"
export ZSH_PROFILE_LOG="$TEST_DIR/zsh-profile.log"
rm -f "$ZSH_PROFILE_LOG"
printf 'alias a=1\n' >"$HOME/.zshrc-delegated"
PATH="$TEST_DIR/fakebin:/usr/bin:/bin" /bin/bash -c 'source "$0/lib/install.sh"; ensure_local_bin_in_zshrc "$1" >/dev/null' \
  "$ROOT" "$HOME/.zshrc-delegated"
grep -Fq 'ensure-block' "$ZSH_PROFILE_LOG" || fail "zsh-profile not delegated to"
grep -qxF "$EXPECTED_BODY" "$HOME/.zshrc-delegated" || fail "delegated body differs"
unset ZSH_PROFILE_LOG

# --- both paths agree on block bytes ------------------------------------------
extract_block() {
    awk '/^# BEGIN local-bin$/{ p = 1 } p { print } /^# END local-bin$/{ exit }' "$1"
}
extract_block "$HOME/.zshrc-rot" >"$TEST_DIR/block-fallback"
extract_block "$HOME/.zshrc-delegated" >"$TEST_DIR/block-delegated"
cmp -s "$TEST_DIR/block-fallback" "$TEST_DIR/block-delegated" \
  || fail "block bytes differ between paths"

echo 'install-zsh-block tests passed'
