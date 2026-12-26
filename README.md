# local-bin

Personal `~/.bin` scripts for image-pipeline work, file renaming, rsync helpers, DNS management, and miscellaneous automation.

Scripts live in category directories inside this repo. The [`install`](install) script symlinks the command-line tools into `~/.local/bin` (the only directory it puts on `PATH`), so command names are **kebab-case** with no extensions (except importable Python modules like `trash_util.py`).

| Directory | Purpose |
|---|---|
| `images/` | Detect/clean/sync images; LM Studio photo sorting |
| `rename/` | Rename media by UUID, date, or SHA-256 |
| `files/` | Directory-tree flatten/unflatten; verified rsync-move |
| `media/` | Ollama vision CLI; m3u8/video grabber GUI; SDR→HDR, Apple TV encode, A/V merge |
| `utils/` | Small standalone utilities (epoch conversion, Tart VM harness wrapper) |
| `dns/` | DNS provider automation |

> Fresh-Mac bootstrap (Homebrew, zsh dotfiles, GitHub CLI/SSH identity, fleet `authorized_keys`, Proton Pass, Devin) lives in a separate repo: [`qwts/managed-machine`](https://github.com/qwts/managed-machine). It clones local-bin at a pinned ref and runs `install` for you.

---

## Setup

Clone anywhere you like; the conventional location is `~/.bin`:

```bash
git clone git@github.com:qwts/local-bin.git ~/.bin
~/.bin/install
```

`install` is idempotent and safe to re-run. It:

1. Creates `~/.local/bin` if missing.
2. Symlinks every executable under `images/`, `rename/`, `files/`, `media/`, `utils/`, and `dns/` into `~/.local/bin` (skipping library modules like `trash_util.py`).
3. Prunes stale managed links whose target still points into this repo but whose command was renamed or removed (tracked via `~/.config/local-bin/linked-commands`).
4. Ensures a managed block in `~/.zshrc` exports `~/.local/bin` on `PATH` (rewrites the block in place; never touches lines outside the markers, and prints a note if `~/.bin` still appears in `~/.zshrc` outside the block).
5. Writes a `local-bin-run` shim into `~/.local/bin`.

It also reports any `~/.local/bin` symlink whose target no longer exists (for example a command an older formula provided); pass `--prune-dangling` to remove them.

Open a new shell afterwards (or `export PATH="${HOME}/.local/bin:${PATH}"`) so the new links resolve.

### External volumes

If you keep the repo on an external drive (e.g. `/Volumes/added_storage/local-bin`) to save root-disk space, `install` verifies the volume is mounted before linking and exits with a clear message if it is not. At run time, invoke commands through the shim so a missing mount tells you instead of failing with a dangling-symlink error:

```bash
local-bin-run rsync-move /src /dst
```

The shim resolves the symlink, checks the target exists, and prints `Mount the external drive and try again.` when the repo's volume is not mounted.

### Update / migrate an existing machine

```bash
git -C ~/.bin pull
~/.bin/install
```

Re-running `install` after a pull refreshes the symlinks and prunes any renamed-away commands (e.g. the old `rmv` → `rsync-move` rename). There is no separate `migrate-machine` step — `install` is the migration path.

### Python venv (required by the image pipeline scripts)

```bash
python3 -m venv ~/.bin/.lm-sort-images-venv
source ~/.bin/.lm-sort-images-venv/bin/activate
pip install -r ~/.bin/requirements.txt
```

Activate the venv before running any Python image-pipeline script, or prefix with `source ~/.bin/.lm-sort-images-venv/bin/activate &&`.

### Repo-local git hooks (optional)

```bash
~/.bin/setup-git-hooks
```

Installs gitleaks via brew (if missing) and sets `core.hooksPath=git-hooks` so pre-commit runs `gitleaks protect --staged` before each commit. Re-runnable.

### exiftool (required by rename scripts)

```bash
brew install exiftool
```

---

## `images/` — Image pipeline

Scripts for detecting, cleaning, and syncing images. They share `trash_util.py` for macOS Trash / custom-quarantine-dir support.

| Script | Description |
|---|---|
| `detect-grey-block-corruption` | Detect images with horizontal grey-block corruption (JPEG, PNG, WebP, TIFF, AVIF, HEIC/HEIF, RAW). Prints results to stdout; exits non-zero if any corrupt files are found. Fails fast when HEIC files are present and `pillow-heif` is missing. |
| `clean-corrupt-images` | Scan a directory tree and move grey-block corrupt images (and their XMP sidecars) to the Trash. Supports `--dry-run`, `--resume` via state file, and `--trash-dir` for external-drive quarantine. |
| `clean-orphan-sidecars` | Move XMP and `lm-sort-images` JSON sidecars to the Trash when no matching media file exists in the same folder. |
| `junk-filter-images` | Relocate likely junk images (tiny thumbnails, tracking pixels, blank placeholders, video stills, corrupt files) into a review folder using weighted heuristics. Supports `--dry-run`, `--mode copy`, and `--workers`. |
| `rsync-clean-images` | Rsync only images that pass the grey-block corruption check. Processes each immediate subfolder independently before moving on. |
| `trash_util.py` | Shared module: move files to macOS Trash (`/usr/bin/trash`) or a user-specified directory. Imported by the other pipeline scripts (not meant to be run directly). |

### LM Studio photo sorting

Scripts that classify and sort images using a local [LM Studio](https://lmstudio.ai) vision model running at `http://127.0.0.1:1234`.

| Script | Description |
|---|---|
| `lm-sort-images` | Policy-driven organizer: sorts by album-level media type, capture context, and visual style instead of narrow subject labels. Reuses existing albums by catalog ID, writes XMP sidecars and an audit log. Supports `--dry-run`, `--recursive`, `--resume`, `--sleep`, `--limit`. |
| `move-keyworded-images` | Move images whose co-located XMP sidecar has keywords written by `lm-sort-images` (image + `.xmp` and `.lm-sort-images.json` sidecars travel together). Supports `--dry-run`, `--recursive`, `--dest`, `--flat`, `--copy`, `--match KEYWORD`, and `--any-keywords`. |

Default model is `gemma-4-e4b`. Override with `--model <name>`.

---

## `media/` — Vision / media utilities

| Script | Description |
|---|---|
| `ollama-vl` | Query a local Ollama vision-language model via its OpenAI-compatible API. Stdlib only. |
| `m3u8-grabber` | Tkinter GUI that uses `yt-dlp` to grab videos from page URLs (clipboard watch, gallery of related pages, VLC playback). Requires `ffmpeg`, `vlc`, and `yt-dlp` via brew. |
| `sdr-to-hdr` | Convert an SDR video to a HDR MP4 (Rec.2020 / SMPTE ST 2084) with ffmpeg + libx265. Writes `<basename>.hdr.mp4` next to the input. |
| `encode-for-apple-tv` | Re-encode a video for Apple TV (H.264 High@5.1, AAC stereo 48 kHz). Writes `<basename>-2.<ext>` next to the input. |
| `merge-audio-video` | Merge separated `<base>.video.*` + `<base>.audio.*` streams into `<base>.mp4` and delete the sources on success. Requires `ffmpeg`. |

---

## `utils/` — Small standalone utilities

| Script | Description |
|---|---|
| `epoch-to-iso` | Convert a Unix epoch timestamp to ISO 8601 (UTC). Use `-d`/`--day` to print the weekday name instead. |
| `macos-service-account` | Add, modify, remove, list, or inspect macOS local service accounts via OpenDirectory (`dscl` / `dseditgroup`). Auto-allocates service UIDs/GIDs (400–499), sets `IsHidden=1` and `/usr/bin/false` by default, supports `--dry-run` and `--json`, and guards against removing system or standard login accounts. |
| `tart-harness` | Manage a persistent or ephemeral, hardened macOS Tart VM for untrusted AI harnesses (`init`, `run`, `disk-create`, `config-init`, `guest-snippet`, `audit-host-daemons`). Uses `--net-softnet` and `--no-audio` by default (clipboard sharing enabled by default; pass `--no-clipboard` to disable), repeatable `--disk <path[:ro]>` swappable disk images, selective host dotfolder mounts, and refuses sensitive dotdirs (`.ssh`, `.aws`, `.config`, etc.) or mounting `/` / `$HOME` as `work`. |

---

## `dns/` — DNS automation

| Script | Description |
|---|---|
| `cloudflare-dns` | Inspect or idempotently ensure a Cloudflare DNS record through the v4 API. Reads `CLOUDFLARE_API_TOKEN` (or `CF_API_TOKEN`); the token needs `Zone:Read` and `DNS:Edit` for the target zone. Legacy keys are supported with `CLOUDFLARE_API_KEY`/`CF_API_KEY` and `CLOUDFLARE_EMAIL`/`CF_API_EMAIL`. |

New records use Cloudflare's automatic TTL by default. Pass `--ttl` to enforce
a specific TTL on either a new or matching existing record.

Example — ensure an apex TXT value exists without replacing other apex TXT records:

```bash
export CLOUDFLARE_API_TOKEN='...'
cloudflare-dns ensure \
  --zone example.com \
  --type TXT \
  --name @ \
  --content 'sl-verification=example-token'
```

MX and URI records require an explicit priority:

```bash
cloudflare-dns ensure \
  --zone example.com \
  --type MX \
  --name @ \
  --priority 10 \
  --content 'mx1.simplelogin.co'
```

For CNAMEs that must stay DNS-only, explicitly disable Cloudflare proxying:

```bash
cloudflare-dns ensure \
  --zone example.com \
  --type CNAME \
  --name 'dkim._domainkey' \
  --proxied false \
  --content 'dkim._domainkey.simplelogin.co'
```

---

## `rename/` — Renaming

| Script | Description |
|---|---|
| `rename-to-uuid` | Rename image/video files to UUID-based filenames, write XMP sidecars preserving the original name, and optionally fix extensions based on actual file type (`--fix-extension`). Non-media files go to `lost+found/`. Requires `exiftool`. |
| `rename-by-date` | Rename files to `<exif-date>_<uuid>.<ext>` using exiftool. Shallow scan (depth 1 in current directory). |
| `rename-to-sha256` | Rename files to their SHA-256 hash with corrected extension, then move to `./completed/`. Handles RAW formats that `file` misidentifies. |

---

## `files/` — Files / directory tree

| Script | Description |
|---|---|
| `flatten-tree` | Flatten a directory tree by encoding path segments into filenames (`dir1/dir2/file.jpg` → `dir1.dir2.file.jpg`). Pass `dry` as the first argument for a dry run. |
| `unflatten-tree` | Reverse `flatten-tree`: restore nested folders from dot-separated names (`Author.Book.Title.epub` → `Author/Book/Title.epub`). Optional args: extension (default `epub`), output directory (default `./restored_library`). |
| `rsync-move` | Rsync-move: copy files from source to destination with `--checksum`, then delete source files only after each transfer is verified. Handles `Ctrl-C` safely (source files are never deleted unless the rsync succeeded). |

---

## Naming convention

- **Directories** group by use (`images`, `rename`, `files`, `media`).
- **Commands** are kebab-case verbs/nouns with no `.sh` / `.py` suffix so they read as CLI tools; `install` symlinks them into `~/.local/bin`.
- **Libraries** keep a language extension (`trash_util.py`) and are skipped by `install`.

### Renames in this layout

| Old name | New name |
|---|---|
| `rename_date.sh` | `rename/rename-by-date` |
| `rename_to_sha256.sh` | `rename/rename-to-sha256` |
| `rmv.sh` | `files/rsync-move` |
| `m3u8_grabber.py` | `media/m3u8-grabber` |

---

## Dependencies summary

| Dependency | Used by |
|---|---|
| Python 3.11+ | All `.py` modules and extensionless Python scripts |
| [Pillow](https://python-pillow.org) | `detect-grey-block-corruption`, `clean-corrupt-images`, `rsync-clean-images`, `lm-sort-images`, `junk-filter-images` |
| [pillow-heif](https://github.com/bigcat88/pillow_heif) | HEIC/HEIF support in the above |
| [rawpy](https://letmaik.github.io/rawpy) | RAW format support (ARW, NEF, DNG, CR2, …) |
| [numpy](https://numpy.org) | Grey-block detection algorithm |
| [requests](https://docs.python-requests.org) | `lm-sort-images` |
| [exiftool](https://exiftool.org) | `rename-to-uuid`, `rename-by-date`, `rename-to-sha256` |
| [LM Studio](https://lmstudio.ai) | `lm-sort-images` |
| [Ollama](https://ollama.com) | `ollama-vl` |
| ffmpeg, vlc, yt-dlp | `m3u8-grabber` |
| ffmpeg (libx265 + zscale) | `sdr-to-hdr` |
| ffmpeg (libx264) | `encode-for-apple-tv` |
| ffmpeg | `merge-audio-video` |
