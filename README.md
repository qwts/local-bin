# home-bin

Personal `~/.bin` scripts for image-pipeline work, file renaming, rsync helpers, and miscellaneous automation.

---

## Setup

```bash
git clone git@github.com:qwts/home-bin.git ~/.bin
```

Add `~/.bin` to your `PATH` in `~/.zshrc` or `~/.zprofile`:

```bash
export PATH="$HOME/.bin:$PATH"
```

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
~/.bin/new-machine/setup-proton-pass
```

`setup-brew` installs Homebrew if missing (the installer wires `brew shellenv` into your shell when needed). `setup-git-hooks` installs gitleaks via brew, then sets `core.hooksPath` to `new-machine/git-hooks/` so pre-commit runs `gitleaks protect --staged` before each commit. `setup-zsh` installs starter `~/.zshenv`, `~/.zprofile`, and `~/.zshrc` (adds `~/.bin` to `PATH`) only when each file is missing; existing files are never overwritten. `setup-gh` installs the GitHub CLI via brew, sets `git_protocol` to SSH, generates a per-machine RSA 4096 key at `~/.ssh/id_rsa_github` when missing, appends that public key to `new-machine/ssh/authorized_keys` (commit/push so other machines see it), syncs that file into a managed block in `~/.ssh/authorized_keys`, wires `Host github.com` in `~/.ssh/config`, runs `gh auth login` only if needed, uploads the public key for both authentication and signing, sets global `user.name` to your GitHub login (not display name) and `user.email` to the private `{id}+{login}@users.noreply.github.com` address, and configures global Git SSH commit/tag signing (`gpg.format=ssh`, `commit.gpgsign=true`). `setup-proton-pass` installs the [Proton Pass CLI](https://proton.me/pass/cli) via Proton's official install script when missing. All setup scripts are safe to re-run.

### exiftool (required by rename scripts)

```bash
brew install exiftool
```

---

## Image Pipeline

Scripts for detecting, cleaning, and syncing images. They share `trash_util.py` for macOS Trash / custom-quarantine-dir support.

| Script | Description |
|---|---|
| `detect-grey-block-corruption` | Detect images with horizontal grey-block corruption (JPEG, PNG, WebP, TIFF, AVIF, HEIC/HEIF, RAW). Prints results to stdout; exits non-zero if any corrupt files are found. Fails fast when HEIC files are present and `pillow-heif` is missing. |
| `clean-corrupt-images` | Scan a directory tree and move grey-block corrupt images (and their XMP sidecars) to the Trash. Supports `--dry-run`, `--resume` via state file, and `--trash-dir` for external-drive quarantine. |
| `clean-orphan-sidecars` | Move XMP and `lm-sort-images` JSON sidecars to the Trash when no matching media file exists in the same folder. |
| `junk-filter-images` | Relocate likely junk images (tiny thumbnails, tracking pixels, blank placeholders, video stills, corrupt files) into a review folder using weighted heuristics. Supports `--dry-run`, `--mode copy`, and `--workers`. |
| `rsync-clean-images` | Rsync only images that pass the grey-block corruption check. Processes each immediate subfolder independently before moving on. |
| `trash_util.py` | Shared module: move files to macOS Trash (`/usr/bin/trash`) or a user-specified directory. Imported by the other pipeline scripts. |

---

## LM Studio Photo Sorting

Scripts that classify and sort images using a local [LM Studio](https://lmstudio.ai) vision model running at `http://127.0.0.1:1234`.

| Script | Description |
|---|---|
| `lm-sort-images` | Policy-driven organizer: sorts by album-level media type, capture context, and visual style instead of narrow subject labels. Reuses existing albums by catalog ID, writes XMP sidecars and an audit log. Supports `--dry-run`, `--recursive`, `--resume`, `--sleep`, `--limit`. |
| `move-keyworded-images` | Move images whose co-located XMP sidecar has keywords written by `lm-sort-images` (image + `.xmp` and `.lm-sort-images.json` sidecars travel together). Supports `--dry-run`, `--recursive`, `--dest`, `--flat`, `--copy`, `--match KEYWORD`, and `--any-keywords`. |

Default model is `gemma-4-e4b`. Override with `--model <name>`.

---

## Vision / media utilities

| Script | Description |
|---|---|
| `ollama-vl` | Query a local Ollama vision-language model via its OpenAI-compatible API. Stdlib only. |
| `m3u8_grabber.py` | Tkinter GUI that uses `yt-dlp` to grab videos from page URLs (clipboard watch, gallery of related pages, VLC playback). Requires `ffmpeg`, `vlc`, and `yt-dlp` via brew. |

---

## Renaming

| Script | Description |
|---|---|
| `rename-to-uuid` | Rename image/video files to UUID-based filenames, write XMP sidecars preserving the original name, and optionally fix extensions based on actual file type (`--fix-extension`). Non-media files go to `lost+found/`. Requires `exiftool`. |
| `rename_date.sh` | Rename files to `<exif-date>_<uuid>.<ext>` using exiftool. Shallow scan (depth 1 in current directory). |
| `rename_to_sha256.sh` | Rename files to their SHA-256 hash with corrected extension, then move to `./completed/`. Handles RAW formats that `file` misidentifies. |

---

## Rsync / Move

| Script | Description |
|---|---|
| `rmv.sh` | Rsync-move: copy files from source to destination with `--checksum`, then delete source files only after each transfer is verified. Handles `Ctrl-C` safely (source files are never deleted unless the rsync succeeded). |
| `rsync-clean-images` | See Image Pipeline above. |

---

## Files / directory tree

| Script | Description |
|---|---|
| `flatten-tree` | Flatten a directory tree by encoding path segments into filenames (`dir1/dir2/file.jpg` → `dir1.dir2.file.jpg`). Pass `dry` as the first argument for a dry run. |
| `unflatten-tree` | Reverse `flatten-tree`: restore nested folders from dot-separated names (`Author.Book.Title.epub` → `Author/Book/Title.epub`). Optional args: extension (default `epub`), output directory (default `./restored_library`). |

---

## Dependencies summary

| Dependency | Used by |
|---|---|
| Python 3.11+ | All `.py` scripts and extensionless Python scripts |
| [Pillow](https://python-pillow.org) | `detect-grey-block-corruption`, `clean-corrupt-images`, `rsync-clean-images`, `lm-sort-images`, `junk-filter-images` |
| [pillow-heif](https://github.com/bigcat88/pillow_heif) | HEIC/HEIF support in the above |
| [rawpy](https://letmaik.github.io/rawpy) | RAW format support (ARW, NEF, DNG, CR2, …) |
| [numpy](https://numpy.org) | Grey-block detection algorithm |
| [requests](https://docs.python-requests.org) | `lm-sort-images` |
| [exiftool](https://exiftool.org) | `rename-to-uuid`, `rename_date.sh`, `rename_to_sha256.sh` |
| [LM Studio](https://lmstudio.ai) | `lm-sort-images` |
| [Ollama](https://ollama.com) | `ollama-vl` |
| ffmpeg, vlc, yt-dlp | `m3u8_grabber.py` |
