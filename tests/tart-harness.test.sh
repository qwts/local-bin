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

for help_args in "--help" "init --help" "run --help" "disk-create --help" "audit-host-daemons --help"; do
    rm -f "$TART_LOG"
    # shellcheck disable=SC2086
    out="$(run_th $help_args)"
    grep -q 'usage: tart-harness' <<<"$out" || fail "$help_args missing usage"
    [ ! -e "$TART_LOG" ] || fail "$help_args invoked tart"
done

# 2. guest-snippet outputs zsh-safe find/case logic without touching filesystem
out="$(run_th guest-snippet)"
grep -q '/Volumes/My Shared Files' <<<"$out" || fail "guest-snippet missing mount path"
grep -q '\.tart-disk' <<<"$out" || fail "guest-snippet missing .tart-disk support"
grep -q 'find ' <<<"$out" || fail "guest-snippet missing find"
grep -q 'ln -sfn' <<<"$out" || fail "guest-snippet missing ln -sfn"
[ ! -e "$FAKE_CFG" ] || fail "guest-snippet mutated config dir"

# 2b. Execute guest-snippet: links shared dirs + .tart-disk volumes, skips real dirs (no nested link)
GUEST_HOME="$TEST_DIR/guest-home"
GUEST_APPS="$TEST_DIR/guest-apps"
GUEST_SHARED="$TEST_DIR/guest-shared"
GUEST_VOLS="$TEST_DIR/guest-vols"
mkdir -p "$GUEST_HOME/.existing-real" "$GUEST_APPS/Existing.app" \
    "$GUEST_SHARED/dot_.fresh" "$GUEST_SHARED/dot_.relink" "$GUEST_SHARED/dot_.existing-real" \
    "$GUEST_SHARED/app_Fresh.app" "$GUEST_SHARED/app_Existing.app" \
    "$GUEST_VOLS/zcode/Applications/Zcode.app" \
    "$GUEST_VOLS/zcode/Home/.zcode" \
    "$GUEST_VOLS/zcode/ApplicationSupport/Zcode" \
    "$GUEST_VOLS/zcode/Preferences" \
    "$GUEST_VOLS/go-tools/bin" \
    "$GUEST_VOLS/unmarked/Home/.should-not-link"
touch "$GUEST_VOLS/zcode/.tart-disk" "$GUEST_VOLS/zcode/Preferences/com.zcode.plist" \
    "$GUEST_VOLS/go-tools/.tart-disk"
printf 'export TART_TEST_ENV=from_go_tools\n' >"$GUEST_VOLS/go-tools/env.sh"
ln -s "$TEST_DIR/old-target" "$GUEST_HOME/.relink"

snippet_file="$TEST_DIR/guest-snippet.sh"
printf '%s\n' "$out" >"$snippet_file"
snippet_err="$TEST_DIR/guest-snippet.err"
env_check="$(
    HOME="$GUEST_HOME" TART_SHARED_DIR="$GUEST_SHARED" \
    TART_GUEST_APPS_DIR="$GUEST_APPS" TART_VOLUMES_DIR="$GUEST_VOLS" \
    bash -c 'source "$1"; printf "%s|%s\n" "${TART_TEST_ENV:-}" "$PATH"' _ "$snippet_file" 2>"$snippet_err"
)"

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

# Verify .tart-disk volume wiring (Applications, Home, ApplicationSupport, Preferences, bin, env.sh)
[ "$(readlink "$GUEST_APPS/Zcode.app")" = "$GUEST_VOLS/zcode/Applications/Zcode.app" ] || fail "guest-snippet did not link .tart-disk app"
[ "$(readlink "$GUEST_HOME/.zcode")" = "$GUEST_VOLS/zcode/Home/.zcode" ] || fail "guest-snippet did not link .tart-disk Home dotdir"
[ "$(readlink "$GUEST_HOME/Library/Application Support/Zcode")" = "$GUEST_VOLS/zcode/ApplicationSupport/Zcode" ] || fail "guest-snippet did not link ApplicationSupport"
[ "$(readlink "$GUEST_HOME/Library/Preferences/com.zcode.plist")" = "$GUEST_VOLS/zcode/Preferences/com.zcode.plist" ] || fail "guest-snippet did not link Preferences"
[ ! -e "$GUEST_HOME/.should-not-link" ] || fail "guest-snippet linked volume without .tart-disk marker"
grep -q '^from_go_tools|' <<<"$env_check" || fail "guest-snippet did not source env.sh: $env_check"
grep -q "$GUEST_VOLS/go-tools/bin" <<<"$env_check" || fail "guest-snippet did not add bin to PATH: $env_check"

if command -v zsh >/dev/null 2>&1; then
    zsh_check="$(
        HOME="$GUEST_HOME" TART_SHARED_DIR="$GUEST_SHARED" \
        TART_GUEST_APPS_DIR="$GUEST_APPS" TART_VOLUMES_DIR="$GUEST_VOLS" \
        zsh -c 'source "$1"; printf "%s\n" "${TART_TEST_ENV:-}"' _ "$snippet_file" 2>/dev/null
    )"
    [ "$zsh_check" = "from_go_tools" ] || fail "guest-snippet (zsh) env.sh failed: $zsh_check"
    [ ! -e "$GUEST_HOME/.existing-real/dot_.existing-real" ] || fail "guest-snippet (zsh) created nested symlink"
fi

# 3. config-init creates dotdirs, apps, and disks template files idempotently and refuses symlinks
run_th config-init >/dev/null
[ -f "$FAKE_CFG/dotdirs" ] || fail "config-init did not create dotdirs"
[ -f "$FAKE_CFG/apps" ] || fail "config-init did not create apps"
[ -f "$FAKE_CFG/disks" ] || fail "config-init did not create disks"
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

# 4. disk-create creates sparse raw image, refuses existing/symlinks/bad sizes, supports --dry-run
DISK_DIR="$FAKE_HOME/tart-disks"
out="$(run_th disk-create '~/tart-disks/dry.img' --size 2G --dry-run)"
grep -q "would create sparse disk image: $DISK_DIR/dry.img" <<<"$out" || fail "disk-create --dry-run missing expanded path: $out"
[ ! -e "$DISK_DIR/dry.img" ] || fail "disk-create --dry-run created file"

run_th disk-create "$DISK_DIR/go-tools.img" --size 256M >/dev/null
[ -f "$DISK_DIR/go-tools.img" ] || fail "disk-create did not create go-tools.img"
disk_sz="$(python3 -c 'import os,sys; print(os.path.getsize(sys.argv[1]))' "$DISK_DIR/go-tools.img")"
[ "$disk_sz" -eq $((256 * 1024 * 1024)) ] || fail "disk-create wrong logical size: $disk_sz"

run_th disk-create "$DISK_DIR/zcode.img" --size 1G >/dev/null
run_th disk-create "$DISK_DIR/qwen.img" --size 1G >/dev/null

# Refuses overwriting existing image or invalid sizes
set +e
run_th disk-create "$DISK_DIR/zcode.img" --size 1G >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "disk-create overwrote existing file"

for bad_sz in "0G" "-4G" "4T" "abc" "" "99999999999999999999G"; do
    set +e
    run_th disk-create "$DISK_DIR/bad.img" --size "$bad_sz" --dry-run >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "disk-create accepted bad size: '$bad_sz'"
done

# 5. init --dry-run and argument validation (default VM is now 'base')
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

# 6. init refuses existing VM without --force, recreates with --force
rm -f "$TART_LOG"
set +e
out="$(FAKE_TART_VMS="base" run_th init 2>&1)"
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "init should fail when VM already exists"
grep -q 'already exists' <<<"$out" || fail "init missing already-exists message: $out"

rm -f "$TART_LOG"
FAKE_TART_VMS="base" run_th init --force >/dev/null
grep -qx 'CMD|delete|base' "$TART_LOG" || fail "init --force did not delete existing VM"
grep -qx 'CMD|clone|ghcr.io/cirruslabs/macos-sequoia-base:latest|base' "$TART_LOG" || fail "init --force did not clone"

# 7. run --dry-run builds hardened defaults + config dotdirs/apps/disks + multiple CLI --disk
printf '\n~/tart-disks/go-tools.img:ro\n' >>"$FAKE_CFG/disks"
rm -f "$TART_LOG"
err_file="$TEST_DIR/run.err"
out="$(run_th run --dot .kimi --disk "$DISK_DIR/zcode.img" --disk "$DISK_DIR/qwen.img" "$FAKE_WORK" --dry-run 2>"$err_file")"
grep -q -- '--net-softnet' <<<"$out" || fail "run missing --net-softnet: $out"
if grep -q -- '--no-clipboard' <<<"$out"; then
    fail "run should enable clipboard by default: $out"
fi
grep -q -- '--no-audio' <<<"$out" || fail "run missing --no-audio: $out"
grep -q -- "--dir=work:" <<<"$out" || fail "run missing work dir: $out"
grep -q -- "--dir=dot_.qwen:" <<<"$out" || fail "run missing config dotdir: $out"
grep -q -- "--dir=dot_.kimi:" <<<"$out" || fail "run missing cli dotdir: $out"
grep -q -- "--dir=app_Trae.app:" <<<"$out" || fail "run missing ro app mount: $out"
grep -q -- "go-tools.img:ro" <<<"$out" || fail "run missing config ro disk: $out"
grep -q -- "zcode.img" <<<"$out" || fail "run missing cli disk zcode: $out"
grep -q -- "qwen.img" <<<"$out" || fail "run missing cli disk qwen: $out"
grep -q 'skipping missing host dotdir' "$err_file" || fail "missing dotdir did not warn"
[ ! -e "$TART_LOG" ] || fail "run --dry-run invoked tart"

# 7b. --disk validation: rejects missing, symlink, directory, sensitive paths, inside workdir, duplicate, extra colon
ln -s "$DISK_DIR/zcode.img" "$DISK_DIR/linked.img"
touch "$FAKE_HOME/.ssh/id_ed25519" "$FAKE_HOME/Library/Keychains-fake.db" "$FAKE_WORK/in-work.img"
for bad_disk in \
    "$DISK_DIR/does-not-exist.img" \
    "$DISK_DIR/linked.img" \
    "$DISK_DIR" \
    "$FAKE_HOME/.ssh/id_ed25519" \
    "$FAKE_HOME/Library/Keychains-fake.db" \
    "$DISK_DIR/zcode.img:ro,sync=none" \
    ""; do
    set +e
    run_th run --no-config --no-work --disk "$bad_disk" --dry-run >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "run accepted unsafe --disk: '$bad_disk'"
done

# Reject --disk inside mounted workdir
set +e
run_th run --no-config --disk "$FAKE_WORK/in-work.img" "$FAKE_WORK" --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "run accepted --disk inside workdir"

# Duplicate --disk (even RW + RO, or hard link to same backing file) is refused
set +e
run_th run --no-config --no-work --disk "$DISK_DIR/zcode.img" --disk "$DISK_DIR/zcode.img:ro" --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "run accepted duplicate --disk"

ln "$DISK_DIR/zcode.img" "$DISK_DIR/zcode-hardlink.img"
set +e
run_th run --no-config --no-work --disk "$DISK_DIR/zcode.img" --disk "$DISK_DIR/zcode-hardlink.img" --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "run accepted hard-linked duplicate --disk"

# 8. run options: --work-ro, --no-softnet (warns), --no-clipboard, --audio, multiple --disk exec
rm -f "$TART_LOG"
err_file="$TEST_DIR/opts.err"
run_th run --no-config --work-ro --no-softnet --no-clipboard --audio \
    --disk "$DISK_DIR/go-tools.img:ro" --disk "$DISK_DIR/zcode.img" "$FAKE_WORK" 2>"$err_file"
grep -q 'warning: --no-softnet' "$err_file" || fail "--no-softnet did not warn"
resolved_work="$(cd "$FAKE_WORK" && pwd -P)"
resolved_disk_dir="$(cd "$DISK_DIR" && pwd -P)"
grep -qx "CMD|run|base|--no-clipboard|--dir=work:${resolved_work}:ro|--disk=${resolved_disk_dir}/go-tools.img:ro|--disk=${resolved_disk_dir}/zcode.img" "$TART_LOG" \
    || fail "exec path args wrong: $(cat "$TART_LOG")"

# 9. run refuses sensitive dotdirs (case-insensitive) and symlinks
# AI harness dotfolders are explicitly allowed via --dot
for good_dot in .claude .codex .cursor .gemini; do
    mkdir -p "$FAKE_HOME/$good_dot"
    out="$(run_th run --no-config --no-work --dot "$good_dot" --dry-run)" || fail "run rejected harness dotdir: $good_dot"
    grep -qF -- "--dir=dot_${good_dot}:" <<<"$out" || fail "run missing mount for harness dotdir: $good_dot"
done

for bad_dot in .ssh .SSH .aws .AWS .gnupg .config .bash_history .sneaky .. .foo/bar; do
    set +e
    run_th run --no-config --no-work --dot "$bad_dot" --dry-run >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "run accepted unsafe dotdir: $bad_dot"
done

set +e
run_th run --no-config --no-work --app Linked.app --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "run accepted symlinked app"

# 10. run refuses $HOME, /, ancestor of $HOME, system dirs, and sensitive paths under $HOME as workdir
for bad_work in "$FAKE_HOME" "/" "$TEST_DIR/users" "$FAKE_HOME/.ssh" "$FAKE_HOME/.ssh/sub" "/etc" "/var"; do
    set +e
    run_th run --no-config "$bad_work" --dry-run >/dev/null 2>&1
    rc=$?
    set -e
    [ "$rc" -ne 0 ] || fail "run accepted unsafe workdir: $bad_work"
done

# 11. run handles workdir starting with '-' via '--' and resists CDPATH
DASH_WORK="$TEST_DIR/work/-dash-repo"
mkdir -p "$DASH_WORK"
rm -f "$TART_LOG"
CDPATH="$TEST_DIR" run_th run --no-config -- "$DASH_WORK"
resolved_dash="$(cd -- "$DASH_WORK" && pwd -P)"
grep -q "|--dir=work:${resolved_dash}" "$TART_LOG" || fail "dash workdir failed: $(cat "$TART_LOG")"

set +e
run_th run --no-config --no-work "$FAKE_WORK" --dry-run >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "--no-work with positional workdir should fail"

# 12. run refuses colon in workdir path and missing tart binary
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

# 13. run --ephemeral clones, runs, propagates non-zero exit code, stops and deletes in order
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
printf '%s\n' "$line1" | grep -Eq '^CMD\|clone\|base\|base-ephemeral-[0-9]+$' || fail "ephemeral step 1 wrong: $line1"
printf '%s\n' "$line2" | grep -Eq '^CMD\|run\|base-ephemeral-[0-9]+\|--net-softnet\|--no-audio$' || fail "ephemeral step 2 wrong: $line2"
printf '%s\n' "$line3" | grep -Eq '^CMD\|stop\|base-ephemeral-[0-9]+$' || fail "ephemeral step 3 wrong: $line3"
printf '%s\n' "$line4" | grep -Eq '^CMD\|delete\|base-ephemeral-[0-9]+$' || fail "ephemeral step 4 wrong: $line4"

# 14. audit-host-daemons: matches valid & broken symlinks, handles '-v' pattern safely, fails on invalid regex
out="$(run_th audit-host-daemons --match trae)"
grep -q 'com.example.trae.agent.plist' <<<"$out" || fail "audit missed matching plist"
grep -q 'com.example.trae.broken.plist' <<<"$out" || fail "audit missed broken symlink plist"
if grep -q 'com.example.other.daemon.plist' <<<"$out"; then
    fail "audit included non-matching plist"
fi

out="$(run_th audit-host-daemons --match -v)"
grep -q 'Matched 0 item(s)' <<<"$out" || fail "audit --match -v failed: $out"

set +e
run_th audit-host-daemons --match '(' >/dev/null 2>&1
rc=$?
set -e
[ "$rc" -ne 0 ] || fail "audit accepted invalid regex '('"

echo 'tart-harness tests passed'
