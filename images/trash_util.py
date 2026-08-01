"""Move files to macOS Trash or a user-specified folder."""

from __future__ import annotations

import errno
import shutil
import subprocess
from pathlib import Path

_trash_dir: Path | None = None


def configure_trash_dir(path: Path | None) -> None:
    global _trash_dir
    _trash_dir = path.expanduser().resolve() if path is not None else None


def move_to_trash(path: Path) -> None:
    if _trash_dir is not None:
        _trash_dir.mkdir(parents=True, exist_ok=True)
        destination = _unique_destination(_trash_dir, path)
        try:
            path.rename(destination)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            shutil.move(str(path), str(destination))
        return

    try:
        subprocess.run(["/usr/bin/trash", str(path)], check=True)
    except subprocess.CalledProcessError as exc:
        raise OSError(exc.returncode, f"trash failed for {path}") from exc


def _unique_destination(directory: Path, path: Path) -> Path:
    destination = directory / path.name
    counter = 1
    while destination.exists():
        destination = directory / f"{path.stem}.{counter}{path.suffix}"
        counter += 1
    return destination
