#!/usr/bin/env bash
# unflatten-tree must rebuild nested directories from dotted names instead of
# folding the levels into one space-joined directory name.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_DIR="$(mktemp -d)"
trap 'rm -rf "$TEST_DIR"' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }

cd "$TEST_DIR"
printf 'x\n' >Author.Series.Book.Title.epub

"$ROOT/files/unflatten-tree" epub out >/dev/null

[[ -f out/Author/Series/Book/Title.epub ]] || fail "nested path was not restored"
[[ ! -e "out/Author Series Book" ]] || fail "levels were joined into one directory"
[[ ! -e Author.Series.Book.Title.epub ]] || fail "source file was not moved"

# --- a single level still nests one directory --------------------------------
printf 'y\n' >Author.Solo.epub
"$ROOT/files/unflatten-tree" epub out >/dev/null
[[ -f out/Author/Solo.epub ]] || fail "single-level path was not restored"

# --- a name without dots is skipped, not moved -------------------------------
printf 'z\n' >Loose.epub
"$ROOT/files/unflatten-tree" epub out >/dev/null
[[ -f Loose.epub ]] || fail "dotless file was moved"
[[ ! -e out/Loose.epub ]] || fail "dotless file was restored"

echo 'unflatten-tree tests passed'
