#!/usr/bin/env python

import os
import re
import sys
from pathlib import Path

def sanitize_name(name: str) -> str:
    """
    Convert to MacOS-friendly, low non-alphanumeric format:
    - lowercase
    - spaces → _
    - most special chars → . or removed
    - keep only: a-z 0-9 _ . ,
    """
    # Remove extension temporarily
    name = name.lower().strip()
    
    # Replace common separators
    #name = re.sub(r'\s*-\s*', '.', name)          # " - " → "."
    #name = re.sub(r'\s*:\s*', '.', name)          # ":" → "."
    #name = re.sub(r'\s*\[\s*', '.', name)         # "[" → "."
    #name = re.sub(r'\s*\]\s*', '', name)          # "]" → remove
    #name = re.sub(r'\s*\(\s*', '.', name)         # "(" → "."
    #name = re.sub(r'\s*\)\s*', '', name)          # ")" → remove
    
    # Replace remaining spaces and unwanted chars
    name = re.sub(r'[^a-z0-9.,_]', '_', name)     # only alnum + , . _
    name = re.sub(r'_{2,}', '_', name)            # multiple _ → single
    name = re.sub(r'\.{2,}', '_', name)           # multiple . → single (except at end)
    name = re.sub(r'_*\._*', '_', name)           # clean "_." combinations
    
    # Clean leading/trailing junk
    name = name.strip('._- ')
    
    return name


def rename_music_zips(directory: str, dry_run: bool = True):
    dir_path = Path(directory)
    if not dir_path.exists():
        print(f"Directory not found: {directory}")
        return

    renamed_count = 0
    skipped = []

    print(f"Scanning: {dir_path}\n")
    if dry_run:
        print("=== DRY RUN - No files will be changed ===\n")

    for file in dir_path.iterdir():
        if not file.is_file() or file.suffix.lower() != '.zip':
            continue

        old_name = file.name
        stem = file.stem  # without .zip

        # Add "cd." prefix
        new_stem = "" + sanitize_name(stem)
        new_name = new_stem + ".zip"

        # Prevent accidental double "cd.cd."
        new_name = new_name.replace("cd.cd.", "cd.")

        new_path = file.parent / new_name

        # Safety: avoid overwriting existing files
        if new_path.exists() and new_path != file:
            counter = 1
            while new_path.exists():
                new_path = file.parent / f"{new_stem}_{counter}.zip"
                counter += 1

        if old_name != new_name:
            print(f"{'Would rename' if dry_run else 'Renaming'}:")
            print(f"  {old_name}")
            print(f"→ {new_path.name}\n")
            
            if not dry_run:
                try:
                    file.rename(new_path)
                    renamed_count += 1
                except Exception as e:
                    print(f"  ERROR renaming: {e}")
                    skipped.append(old_name)
        else:
            print(f"Already good: {old_name}\n")

    print("=" * 60)
    if dry_run:
        print(f"DRY RUN COMPLETE — {renamed_count} files would be renamed.")
        print("Run again with dry_run=False to actually rename.")
    else:
        print(f"DONE! {renamed_count} files renamed.")
    if skipped:
        print(f"Skipped {len(skipped)} files due to errors.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python rename_zips.py <directory> [--execute]")
        print("Example: python rename_zips.py /path/to/music")
        sys.exit(1)

    folder = sys.argv[1]
    dry = "--execute" not in sys.argv

    rename_music_zips(folder, dry_run=dry)
