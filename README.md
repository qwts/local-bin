# home-bin

Personal `~/.bin` scripts for image-pipeline work, file renaming, rsync helpers, and miscellaneous automation.

Scripts live in category directories inside this repo. The [`install`](install) script symlinks the command-line tools into `~/.local/bin` (the only directory it puts on `PATH`), so command names are **kebab-case** with no extensions (except importable Python modules like `trash_util.py`).

| Directory | Purpose |
|---|---|
| `images/` | Detect/clean/sync images; LM Studio photo sorting |
| `rename/` | Rename media by UUID, date, or SHA-256 |
| `files/` | Directory-tree flatten/unflatten; verified rsync-move |
| `media/` | Ollama vision CLI; m3u8/video grabber GUI |
| `new-machine/` | Fresh-Mac bootstrap (not on `PATH`; run by full path) |

---

## Setup

Clone anywhere you like; the conventional location is `~/.bin`:

```bash
git clone git@github.com:qwts/home-bin.git ~/.bin
~/.bin/install
```

`install` is idempotent and safe to re-run. It:

1. Creates `~/.local/bin` if missing.
2. Symlinks every executable under `images/`, `rename/`, `files/`, `media/` into `~/.local/bin` (skipping library modules like `trash_util.py`).
3. Prunes stale managed links whose target still points into this repo but whose command was renamed or removed (tracked via `~/.config/home-bin/linked-commands`).
4. Ensures a managed block in `~/.zshrc` exports `~/.local/bin` on `PATH` (rewrites the block in place; never touches lines outside the markers, and prints a note if `~/.bin` still appears in `~/.zshrc` outside the block).
5. Writes a `home-bin-run` shim into `~/.local/bin`.

Open a new shell afterwards (or `export PATH="${HOME}/.local/bin:${PATH}"`) so the new links resolve.

### External volumes

If you keep the repo on an external drive (e.g. `/Volumes/added_storage/home-bin`) to save root-disk space, `install` verifies the volume is mounted before linking and exits with a clear message if it is not. At run time, invoke commands through the shim so a missing mount tells you instead of failing with a dangling-symlink error:

```bash
home-bin-run rsync-move /src /dst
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

### New machine bootstrap

After cloning on a fresh Mac:

```bash
~/.bin/new-machine/setup-brew
~/.bin/new-machine/setup-zsh
~/.bin/new-machine/setup-git-hooks
~/.bin/new-machine/setup-gh
~/.bin/new-machine/setup-bin
~/.bin/new-machine/setup-proton-pass
~/.bin/new-machine/setup-devin
```

`setup-brew` installs Homebrew if missing (the installer wires `brew shellenv` into your shell when needed). `setup-git-hooks` installs gitleaks via brew, then sets `core.hooksPath` to `new-machine/git-hooks/` so pre-commit runs `gitleaks protect --staged` before each commit. `setup-zsh` installs starter `~/.zshenv`, `~/.zprofile`, and `~/.zshrc` only when each file is missing; existing files are never overwritten — `install` (or `setup-bin`) is what keeps `~/.local/bin` on `PATH` on living machines. `setup-gh` installs the GitHub CLI via brew, sets `git_protocol` to SSH, generates a per-machine RSA 4096 key at `~/.ssh/id_rsa_github` when missing, appends that public key to `new-machine/ssh/authorized_keys` (commit/push so other machines see it), syncs that file into a managed block in `~/.ssh/authorized_keys`, wires `Host github.com` in `~/.ssh/config`, runs `gh auth login` (or `gh auth refresh` when already logged in) requesting `admin:public_key` and `admin:ssh_signing_key` so key upload works on first run, uploads the public key for both authentication and signing, sets global `user.name` to your GitHub login (not display name) and `user.email` to the private `{id}+{login}@users.noreply.github.com` address, and configures global Git SSH commit/tag signing (`gpg.format=ssh`, `commit.gpgsign=true`). `setup-bin` runs `install`. `setup-proton-pass` installs the [Proton Pass CLI](https://proton.me/pass/cli) via Proton's official install script when missing (it lands in `~/.local/bin`). `setup-devin` installs the [Devin CLI](https://docs.devin.ai/cli) via Cognition's official install script when missing (it lands in `~/.local/bin`). All setup scripts are safe to re-run.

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

- **Directories** group by use (`images`, `rename`, `files`, `media`, `new-machine`).
- **Commands** are kebab-case verbs/nouns with no `.sh` / `.py` suffix so they read as CLI tools; `install` symlinks them into `~/.local/bin`.
- **Libraries** keep a language extension (`trash_util.py`) and are skipped by `install`.
- **Bootstrap** scripts stay under `new-machine/` and are invoked by full path.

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
