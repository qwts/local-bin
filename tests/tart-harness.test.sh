#!/usr/bin/env bash
# Tests for utils/tart-harness (runs on macOS Bash 3.2 and Linux Bash).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT="$ROOT/utils/tart-harness"
TEST_DIR="$(mktemp -d /tmp/tart-harness-test.XXXXXX)"
trap 'rm -rf "$TEST_DIR"' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }

# Create a fake HOME, fake /Applications, fake LaunchAgents, and a fake tart stub.
FAKE_HOME="$TEST_DIR/users/alice"
FAKE_APPS="$TEST_DIR/apps"
FAKE_WORK="$TEST_DIR/work/my-repo"
FAKE_CFG="$FAKE_HOME/.config/tart-harness"
FAKE_LAUNCH_A="$FAKE_HOME/Library/LaunchAgents"
FAKE_LAUNCH_B="$TEST_DIR/sys-launch-daemons"
FAKE_BIN="$TEST_DIR/bin"
TART_LOG="$TEST_DIR/tart.log"

mkdir -p "$FAKE_HOME/.qwen" "$FAKE_HOME/.kimi" "$FAKE_HOME/.ssh/sub" \
    "$FAKE_APPS/Trae.app" "$FAKE_WORK" "$FAKE_LAUNCH_A" "$FAKE_LAUNCH_B" "$FAKE_BIN"

ln -s "$FAKE_HOME/.ssh" "$FAKE_HOME/.sneaky"
ln -s "$FAKE_APPS/Trae.app" "$FAKE_APPS/Linked.app"
touch "$FAKE_LAUNCH_A/com.example.trae.agent.plist"
touch "$FAKE_LAUNCH_B/com.example.other.daemon.plist"
ln -s "/nonexistent/dangling.plist" "$FAKE_LAUNCH_A/com.example.trae.broken.plist"

# Log one invocation as: CMD|<arg1>|<arg2>|... so argument boundaries are exact.
cat >"$FAKE_BIN/tart" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
printf 'CMD' >>"$TART_LOG"
for a in "$@"; do
    printf '|%s' "$a" >>"$TART_LOG"
done
printf '\n' >>"$TART_LOG"
if [ "${1:-}" = "list" ]; then
    printf '%s\n' "${FAKE_TART_VMS:-}"
fi
if [ "${1:-}" = "run" ] && [ -n "${FAKE_TART_RUN_RC:-}" ]; then
    exit "$FAKE_TART_RUN_RC"
fi
STUB
chmod +x "$FAKE_BIN/tart"

run_th() {
    HOME="$FAKE_HOME" \
    TART_BIN="$FAKE_BIN/tart" \
    TART_LOG="$TART_LOG" \
    TART_HARNESS_CONFIG_DIR="$FAKE_CFG" \
    TART_HARNESS_APPS_DIR="$FAKE_APPS" \
    TART_HARNESS_LAUNCH_DIRS="$FAKE_LAUNCH_A:$FAKE_LAUNCH_B" \
    "$SCRIPT" "$@" </dev/null
}

# 1. No args exits 2; --help / subcommand --help are pure (no tart calls, no FS writes)
set +e
run_th >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -eq 2 ] || fail "no-args expected rc=2, got $rc"

for help_args in "--help" "init --help" "run --help" "audit-host-daemons --help"; do
    rm -f "$TART_LOG"
    # shellcheck disable=SC2086
    out="$(run_th $help_args)"
    grep -q 'usage: tart-harness' <<<"$out" || fail "$help_args missing usage"
    [ ! -e "$TART_LOG" ] || fail "$help_args invoked tart"
done

# 2. guest-snippet outputs zsh-safe find/case logic without touching filesystem
out="$(run_th guest-snippet)"
grep -q '/Volumes/My Shared Files' <<<"$out" || fail "guest-snippet missing mount path"
grep -q 'find ' <<<"$out" || fail "guest-snippet missing find"
grep -q 'ln -sfn' <<<"$out" || fail "guest-snippet missing ln -sfn"
[ ! -e "$FAKE_CFG" ] || fail "guest-snippet mutated config dir"

# 2b. Execute guest-snippet: links new/symlinked targets, skips real directories (no nested link)
GUEST_HOME="$TEST_DIR/guest-home"
GUEST_APPS="$TEST_DIR/guest-apps"
GUEST_SHARED="$TEST_DIR/guest-shared"
mkdir -p "$GUEST_HOME/.existing-real" "$GUEST_APPS/Existing.app" \
    "$GUEST_SHARED/dot_.fresh" "$GUEST_SHARED/dot_.relink" "$GUEST_SHARED/dot_.existing-real" \
    "$GUEST_SHARED/app_Fresh.app" "$GUEST_SHARED/app_Existing.app"
ln -s "$TEST_DIR/old-target" "$GUEST_HOME/.relink"

snippet_file="$TEST_DIR/guest-snippet.sh"
printf '%s\n' "$out" >"$snippet_file"
snippet_err="$TEST_DIR/guest-snippet.err"
HOME="$GUEST_HOME" TART_SHARED_DIR="$GUEST_SHARED" TART_GUEST_APPS_DIR="$GUEST_APPS" \
    bash "$snippet_file" 2>"$snippet_err"

[ -L "$GUEST_HOME/.fresh" ] || fail "guest-snippet did not link new dotdir"
[ "$(readlink "$GUEST_HOME/.fresh")" = "$GUEST_SHARED/dot_.fresh" ] || fail "guest-snippet wrong target for .fresh"
[ -L "$GUEST_HOME/.relink" ] || fail "guest-snippet did not preserve symlink for .relink"
[ "$(readlink "$GUEST_HOME/.relink")" = "$GUEST_SHARED/dot_.relink" ] || fail "guest-snippet did not update .relink"
[ ! -L "$GUEST_HOME/.existing-real" ] || fail "guest-snippet clobbered real dotdir"
[ ! -e "$GUEST_HOME/.existing-real/dot_.existing-real" ] || fail "guest-snippet created nested symlink inside real dotdir"
[ -L "$GUEST_APPS/Fresh.app" ] || fail "guest-snippet did not link new app"
[ ! -L "$GUEST_APPS/Existing.app" ] || fail "guest-snippet clobbered real app bundle"
[ ! -e "$GUEST_APPS/Existing.app/app_Existing.app" ] || fail "guest-snippet created nested symlink inside real app bundle"
grep -q 'skipping .*/\.existing-real' "$snippet_err" || fail "guest-snippet did not warn on real dotdir conflict"
grep -q 'skipping .*/Existing\.app' "$snippet_err" || fail "guest-snippet did not warn on real app conflict"

if command -v zsh >/dev/null 2>&1; then
    HOME="$GUEST_HOME" TART_SHARED_DIR="$GUEST_SHARED" TART_GUEST_APPS_DIR="$GUEST_APPS" \
        zsh "$snippet_file" 2>/dev/null
    [ ! -e "$GUEST_HOME/.existing-real/dot_.existing-real" ] || fail "guest-snippet (zsh) created nested symlink"
fi

# 3. config-init creates template files idempotently and refuses symlinks
run_th config-init >/dev/null
[ -f "$FAKE_CFG/dotdirs" ] || fail "config-init did not create dotdirs"
[ -f "$FAKE_CFG/apps" ] || fail "config-init did not create apps"
printf '\n.qwen\n# comment\n  .missing_dot  \n' >>"$FAKE_CFG/dotdirs"
printf '\nTrae.app\n' >>"$FAKE_CFG/apps"
run_th config-init >/dev/null
grep -qx '\.qwen' "$FAKE_CFG/dotdirs" || fail "config-init overwrote existing dotdirs"

ln -s "$TEST_DIR/symlinked-cfg-target" "$TEST_DIR/symlinked-cfg"
set +e
HOME="$FAKE_HOME" TART_HARNESS_CONFIG_DIR="$TEST_DIR/symlinked-cfg" "$SCRIPT" config-init >/dev/null 2>&1 </dev/null
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "config-init should refuse symlinked config dir"

# 4. init --dry-run and argument validation
rm -f "$TART_LOG"
out="$(run_th init --vm my-vm --cpu 6 --memory 12288 --display 1920x1080 --dry-run)"
grep -q 'clone ghcr.io/cirruslabs/macos-sequoia-base:latest my-vm' <<<"$out" || fail "init dry-run missing clone: $out"
grep -q 'set my-vm --cpu 6 --memory 12288 --display 1920x1080' <<<"$out" || fail "init dry-run missing set: $out"
[ ! -e "$TART_LOG" ] || fail "init --dry-run invoked tart"

for bad_init in \
    "--cpu 0" "--cpu abc" "--memory -1" "--display 1440" "--image -bad" "--vm -flag"; do
    set +e
    # shellcheck disable=SC2086
    run_th init $bad_init --dry-run >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "init accepted invalid option: $bad_init"
done

# Newline injection rejected in vm, cpu, image
set +e
run_th init --vm $'good\n-bad' --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "init accepted newline in --vm"

set +e
run_th init --image $'ghcr.io/a/b\n-x' --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "init accepted newline in --image"

# 5. init refuses existing VM without --force, recreates with --force
rm -f "$TART_LOG"
set +e
out="$(FAKE_TART_VMS="cn-vm" run_th init 2>&1)"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "init should fail when VM already exists"
grep -q 'already exists' <<<"$out" || fail "init missing already-exists message: $out"

rm -f "$TART_LOG"
FAKE_TART_VMS="cn-vm" run_th init --force >/dev/null
grep -qx 'CMD|delete|cn-vm' "$TART_LOG" || fail "init --force did not delete existing VM"
grep -qx 'CMD|clone|ghcr.io/cirruslabs/macos-sequoia-base:latest|cn-vm' "$TART_LOG" || fail "init --force did not clone"

# 6. run --dry-run builds hardened defaults + config dotdirs/apps + workdir, skipping missing
rm -f "$TART_LOG"
err_file="$TEST_DIR/run.err"
out="$(run_th run --dot .kimi "$FAKE_WORK" --dry-run 2>"$err_file")"
grep -q -- '--net-softnet' <<<"$out" || fail "run missing --net-softnet: $out"
grep -q -- '--no-clipboard' <<<"$out" || fail "run missing --no-clipboard: $out"
grep -q -- '--no-audio' <<<"$out" || fail "run missing --no-audio: $out"
grep -q -- "--dir=work:" <<<"$out" || fail "run missing work dir: $out"
grep -q -- "--dir=dot_.qwen:" <<<"$out" || fail "run missing config dotdir: $out"
grep -q -- "--dir=dot_.kimi:" <<<"$out" || fail "run missing cli dotdir: $out"
grep -q -- "--dir=app_Trae.app:" <<<"$out" || fail "run missing ro app mount: $out"
grep -q 'skipping missing host dotdir' "$err_file" || fail "missing dotdir did not warn"
[ ! -e "$TART_LOG" ] || fail "run --dry-run invoked tart"

# 7. run options: --work-ro, --no-softnet (warns), --clipboard, --audio, non-dry-run exec
rm -f "$TART_LOG"
err_file="$TEST_DIR/opts.err"
run_th run --no-config --work-ro --no-softnet --clipboard --audio "$FAKE_WORK" 2>"$err_file"
grep -q 'warning: --no-softnet' "$err_file" || fail "--no-softnet did not warn"
resolved_work="$(cd "$FAKE_WORK" && pwd -P)"
grep -qx "CMD|run|cn-vm|--dir=work:${resolved_work}:ro" "$TART_LOG" || fail "exec path args wrong: $(cat "$TART_LOG")"

# 8. run refuses sensitive dotdirs (case-insensitive) and symlinks
for bad_dot in .ssh .SSH .aws .AWS .gnupg .config .claude .bash_history .sneaky .. .foo/bar; do
    set +e
    run_th run --no-config --no-work --dot "$bad_dot" --dry-run >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "run accepted unsafe dotdir: $bad_dot"
done

# Refuses symlinked app
set +e
run_th run --no-config --no-work --app Linked.app --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "run accepted symlinked app"

# 9. run refuses $HOME, /, ancestor of $HOME, system dirs, and sensitive paths under $HOME as workdir
for bad_work in "$FAKE_HOME" "/" "$TEST_DIR/users" "$FAKE_HOME/.ssh" "$FAKE_HOME/.ssh/sub" "/etc" "/var"; do
    set +e
    run_th run --no-config "$bad_work" --dry-run >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "run accepted unsafe workdir: $bad_work"
done

# 10. run handles workdir starting with '-' via '--' and resists CDPATH
DASH_WORK="$TEST_DIR/work/-dash-repo"
mkdir -p "$DASH_WORK"
rm -f "$TART_LOG"
CDPATH="$TEST_DIR" run_th run --no-config -- "$DASH_WORK"
resolved_dash="$(cd -- "$DASH_WORK" && pwd -P)"
grep -q "|--dir=work:${resolved_dash}" "$TART_LOG" || fail "dash workdir failed: $(cat "$TART_LOG")"

# --no-work + positional workdir is refused
set +e
run_th run --no-config --no-work "$FAKE_WORK" --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "--no-work with positional workdir should fail"

# 11. run refuses colon in workdir path and missing tart binary
COLON_WORK="$TEST_DIR/bad:dir"
mkdir -p "$COLON_WORK"
set +e
run_th run --no-config "$COLON_WORK" --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "run accepted workdir containing colon"

set +e
HOME="$FAKE_HOME" TART_BIN="/nonexistent/tart-bin" TART_HARNESS_CONFIG_DIR="$FAKE_CFG" \
    "$SCRIPT" run --no-config --no-work >/dev/null 2>&1 </dev/null
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "missing tart binary should fail"

# 12. run --ephemeral clones, runs, propagates non-zero exit code, stops and deletes in order
rm -f "$TART_LOG"
set +e
FAKE_TART_RUN_RC=42 run_th run --no-config --no-work --ephemeral
rc=$?
set -e
[ "$rc" -eq 42 ] || fail "ephemeral did not propagate run rc=42 (got $rc)"
line1="$(sed -n '1p' "$TART_LOG")"
line2="$(sed -n '2p' "$TART_LOG")"
line3="$(sed -n '3p' "$TART_LOG")"
line4="$(sed -n '4p' "$TART_LOG")"
printf '%s\n' "$line1" | grep -Eq '^CMD\|clone\|cn-vm\|cn-vm-ephemeral-[0-9]+$' || fail "ephemeral step 1 wrong: $line1"
printf '%s\n' "$line2" | grep -Eq '^CMD\|run\|cn-vm-ephemeral-[0-9]+\|--net-softnet\|--no-clipboard\|--no-audio$' || fail "ephemeral step 2 wrong: $line2"
printf '%s\n' "$line3" | grep -Eq '^CMD\|stop\|cn-vm-ephemeral-[0-9]+$' || fail "ephemeral step 3 wrong: $line3"
printf '%s\n' "$line4" | grep -Eq '^CMD\|delete\|cn-vm-ephemeral-[0-9]+$' || fail "ephemeral step 4 wrong: $line4"

# 13. audit-host-daemons: matches valid & broken symlinks, handles '-v' pattern safely, fails on invalid regex
out="$(run_th audit-host-daemons --match trae)"
grep -q 'com.example.trae.agent.plist' <<<"$out" || fail "audit missed matching plist"
grep -q 'com.example.trae.broken.plist' <<<"$out" || fail "audit missed broken symlink plist"
if grep -q 'com.example.other.daemon.plist' <<<"$out"; then
    fail "audit included non-matching plist"
fi

# Pattern starting with '-' must not be treated as a grep flag
out="$(run_th audit-host-daemons --match -v)"
grep -q 'Matched 0 item(s)' <<<"$out" || fail "audit --match -v failed: $out"

# Invalid regex must fail closed (non-zero)
set +e
run_th audit-host-daemons --match '(' >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "audit accepted invalid regex '('"

echo 'tart-harness tests passed'
