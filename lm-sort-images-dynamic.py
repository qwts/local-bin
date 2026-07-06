#!/usr/bin/env python3
"""
Classify and sort images in a photo library using an LM Studio vision model.

This version organizes by album-level media type, capture context, and visual
style instead of narrow subject labels. It deliberately avoids folders such as
"dog_naps", "porsche", "guitars", or "Internet/<category>". Subject details are
kept in sidecar metadata and the audit log.

Typical use:
  cd /path/to/images
  python3 lm-sort-images-photo-library.py --dry-run --recursive --limit 30
  python3 lm-sort-images-photo-library.py --recursive
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import requests
from PIL import Image, ImageStat, UnidentifiedImageError


LM_STUDIO_URL = "http://127.0.0.1:1234/v1/chat/completions"
DEFAULT_MODEL = "gemma-4-e4b"
MAX_SIDE = 640
JPEG_QUALITY = 84
MAX_TOKENS = 520
SCRIPT_VERSION = "2026-06-08.photo-library.1"

CLASSIFICATIONS_DIR = Path("./classifications")
DEFAULT_REVIEW_FOLDER = "_needs_review"
DEFAULT_DUPLICATES_FOLDER = "_duplicates"
DEFAULT_NO_CONTENT_FOLDER = "_needs_review/no_content"
DEFAULT_CORRUPT_FOLDER = "_needs_review/corrupt"
DEFAULT_UNCERTAIN_FOLDER = "_needs_review/uncertain_album"

CATEGORY_SLUG_PATTERN = re.compile(r"[^a-z0-9_]+")
FILENAME_SAFE_PATTERN = re.compile(r"[^A-Za-z0-9._ -]+")
EXISTING_ALBUM_ID_PATTERN = re.compile(r"^a\d{3,5}$")

IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".gif",
    ".tif",
    ".tiff",
    ".heic",
    ".heif",
}

# These are not final folders. They are source/inbox/container names that should
# not be used as album parents unless the user explicitly overrides the policy.
SOURCE_CONTAINER_TERMS = {
    "archive",
    "archives",
    "browser",
    "browsers",
    "camera_roll",
    "capture",
    "captures",
    "download",
    "downloaded",
    "downloads",
    "dump",
    "external",
    "from_web",
    "holding",
    "image_dump",
    "import",
    "imported",
    "imports",
    "inbox",
    "incoming",
    "internet",
    "library",
    "media",
    "online",
    "photo_library",
    "photos",
    "pictures",
    "raw",
    "save",
    "saved",
    "saved_images",
    "source",
    "sources",
    "staging",
    "tmp",
    "temp",
    "unsorted",
    "web",
    "web_images",
    "wrong_extension",
}

MANAGED_TOP_LEVEL_NAMES = {
    CLASSIFICATIONS_DIR.name,
    DEFAULT_REVIEW_FOLDER,
    DEFAULT_DUPLICATES_FOLDER,
}

# Canonical roots are stable library sections. They are intentionally about
# medium/context/style rather than subject identity.
CANONICAL_ROOTS = {
    "personal_photos",
    "adult_explicit",
    "screen_media",
    "software_screenshots",
    "documents_scans",
    "artwork_graphics",
    "events_performances",
    "sports_action",
    "vehicle_photography",
    "nature_landscapes",
    "architecture_places",
    "object_reference",
    "food_lifestyle",
    "reference_images",
}

ROOT_SYNONYMS = {
    "personal_photos": {
        "camera",
        "camera_photos",
        "casual_photos",
        "domestic_photos",
        "family",
        "family_photos",
        "iphone_photos",
        "personal",
        "personal_photo",
        "personal_photos",
        "personal_snapshots",
        "photos_personal",
        "snapshots",
    },
    "adult_explicit": {
        "adult",
        "adult_content",
        "adult_explicit",
        "adult_photos",
        "explicit",
        "explicit_adult",
        "nsfw",
        "porn",
        "pornography",
        "sexual_content",
    },
    "screen_media": {
        "animation_stills",
        "anime",
        "cartoon",
        "cartoon_stills",
        "film_stills",
        "movie_stills",
        "screen_media",
        "stills",
        "streaming_stills",
        "tv_stills",
        "video_stills",
    },
    "software_screenshots": {
        "app_screenshots",
        "computer_screenshots",
        "desktop_screenshots",
        "phone_screenshots",
        "screens",
        "screenshots",
        "software",
        "software_screenshots",
        "ui_screenshots",
    },
    "documents_scans": {
        "documents",
        "document_scans",
        "documents_scans",
        "forms",
        "paperwork",
        "receipts",
        "scanned_documents",
        "scans",
    },
    "artwork_graphics": {
        "album_art",
        "art",
        "artwork",
        "artwork_graphics",
        "covers",
        "digital_art",
        "drawings",
        "graphics",
        "illustrations",
        "posters",
    },
    "events_performances": {
        "concerts",
        "event_photos",
        "events",
        "events_performances",
        "live_events",
        "live_performances",
        "performances",
        "stage",
        "stage_performances",
    },
    "sports_action": {
        "action_sports",
        "athletics",
        "combat_sports",
        "motorsport",
        "motorsports",
        "racing",
        "sports",
        "sports_action",
    },
    "vehicle_photography": {
        "auto_photos",
        "automotive",
        "car_photos",
        "cars",
        "vehicle_photos",
        "vehicle_photography",
        "vehicles",
    },
    "nature_landscapes": {
        "landscape_photos",
        "landscapes",
        "nature",
        "nature_landscapes",
        "outdoor_nature",
        "wildlife",
    },
    "architecture_places": {
        "architecture",
        "architecture_places",
        "buildings",
        "cityscapes",
        "places",
        "urban_photos",
    },
    "object_reference": {
        "gear_photos",
        "objects",
        "object_reference",
        "product_photos",
        "reference_objects",
        "still_life",
        "things",
    },
    "food_lifestyle": {
        "drink_photos",
        "food",
        "food_drink",
        "food_lifestyle",
        "food_photos",
        "restaurant_photos",
    },
    "reference_images": {
        "reference",
        "reference_images",
        "visual_reference",
        "web_reference",
    },
}

ROOT_BY_SYNONYM = {
    synonym: root
    for root, synonyms in ROOT_SYNONYMS.items()
    for synonym in synonyms | {root}
}

# Leaf names must contain at least one of these tokens unless the path is an
# existing album explicitly allowed by the user. This blocks subject-only leafs
# such as dog_naps, porsche, guitars, etc.
STYLE_TOKENS = {
    "ad",
    "ads",
    "adult",
    "album",
    "animation",
    "anime",
    "architecture",
    "art",
    "artwork",
    "candid",
    "cartoon",
    "closeup",
    "closeups",
    "comic",
    "concert",
    "concerts",
    "cover",
    "covers",
    "digital",
    "document",
    "documents",
    "domestic",
    "drawing",
    "drawings",
    "event",
    "events",
    "explicit",
    "family",
    "field",
    "film",
    "food",
    "gear",
    "graphic",
    "graphics",
    "illustration",
    "illustrations",
    "indoor",
    "indoors",
    "landscape",
    "landscapes",
    "live",
    "macro",
    "media",
    "meme",
    "memes",
    "motorsport",
    "movie",
    "nature",
    "night",
    "object",
    "objects",
    "outdoor",
    "outdoors",
    "performance",
    "performances",
    "pet",
    "pets",
    "photo",
    "photographic",
    "photography",
    "photos",
    "portrait",
    "portraits",
    "poster",
    "posters",
    "product",
    "racing",
    "reference",
    "road",
    "scan",
    "scanned",
    "scans",
    "screen",
    "screenshot",
    "screenshots",
    "snapshot",
    "snapshots",
    "sports",
    "stage",
    "still",
    "stills",
    "studio",
    "travel",
    "tv",
    "ui",
    "urban",
    "vehicle",
    "vehicles",
    "wildlife",
}

# Subject-specific terms are allowed as metadata keywords, but not as the whole
# album concept. A path can include one of these only if it also has style tokens.
SUBJECT_ONLY_TERMS = {
    "audi",
    "bird",
    "birds",
    "bmw",
    "cat",
    "cats",
    "chevy",
    "child",
    "children",
    "dog",
    "dogs",
    "drums",
    "eagle",
    "eagles",
    "fender",
    "ferrari",
    "gibson",
    "guitar",
    "guitars",
    "hawk",
    "hawks",
    "honda",
    "kitten",
    "kittens",
    "lamborghini",
    "man",
    "men",
    "mustang",
    "person",
    "people",
    "porsche",
    "puppy",
    "puppies",
    "toyota",
    "woman",
    "women",
}

BROAD_BAD_LEAFS = {
    "archive",
    "archives",
    "assorted",
    "dump",
    "general",
    "image",
    "images",
    "internet",
    "library",
    "media",
    "misc",
    "miscellaneous",
    "mixed",
    "other",
    "photo",
    "photos",
    "pictures",
    "random",
    "stuff",
    "things",
    "uncategorized",
    "unknown",
    "unsorted",
    "web",
}

SYSTEM_PROMPT = (
    "You are a photo-library album organizer. Return only valid JSON matching "
    "the requested schema. Organize by media type, capture context, and visual "
    "style. Do not create narrow subject-only folders."
)

RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "folder_action",
        "existing_album_id",
        "album_path",
        "confidence",
        "reason",
        "album_traits",
        "metadata",
    ],
    "properties": {
        "folder_action": {
            "type": "string",
            "enum": ["reuse_existing", "create_new", "review"],
            "description": (
                "reuse_existing = strong fit to an existing album; "
                "create_new = create a practical album-level folder; "
                "review = corrupt, blank, unsafe to classify, or genuinely ambiguous."
            ),
        },
        "existing_album_id": {
            "type": "string",
            "description": "Album id such as a001 when reusing an existing album; otherwise empty string.",
        },
        "album_path": {
            "type": "string",
            "description": (
                "Album-level snake_case path relative to the base directory, usually two segments. "
                "Must describe media/capture/style, not a single object, breed, person, brand, or model."
            ),
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"type": "string"},
        "album_traits": {
            "type": "object",
            "additionalProperties": False,
            "required": ["media_kind", "capture_context", "visual_style", "source_type"],
            "properties": {
                "media_kind": {"type": "string", "description": "photo, screenshot, scan, cartoon_still, artwork, adult_explicit, etc."},
                "capture_context": {"type": "string", "description": "domestic, outdoor racing, studio, stage, software UI, scanned paperwork, etc."},
                "visual_style": {"type": "string", "description": "candid snapshot, professional portrait, screen still, product/reference photo, etc."},
                "source_type": {"type": "string", "description": "camera_personal, web_saved, screen_capture, document_scan, unknown, etc."},
            },
        },
        "metadata": {
            "type": "object",
            "additionalProperties": False,
            "required": ["description", "keywords"],
            "properties": {
                "description": {"type": "string"},
                "keywords": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
}


@dataclass(frozen=True)
class ExistingAlbum:
    album_id: str
    path: Path
    relative_path: str
    slug_path: str
    image_count: int
    eligible: bool
    reason: str = ""
    source_root: str = ""


@dataclass(frozen=True)
class FolderCatalog:
    albums: dict[str, ExistingAlbum]
    by_slug_path: dict[str, ExistingAlbum]
    all_existing_paths: set[Path]
    album_roots_to_skip: set[Path]
    source_roots: set[Path]
    omitted: list[ExistingAlbum]


@dataclass(frozen=True)
class PreparedImage:
    mime_type: str
    image_b64: str
    brightness: float


@dataclass(frozen=True)
class Classification:
    target_relative_path: str
    confidence: float
    reason: str
    metadata: dict[str, Any]
    album_traits: dict[str, str]
    folder_action: str = "create_new"
    existing_album_id: str = ""
    raw_album_path: str = ""
    raw_response: str = ""
    validation_error: str = ""


@dataclass(frozen=True)
class SidecarResult:
    path: Path | None
    kind: str


def path_is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def is_hidden_or_special_dir(path: Path) -> bool:
    return path.name.startswith(".") or path.name.startswith("__")


def relative_posix(path: Path, base_directory: Path) -> str:
    return path.resolve().relative_to(base_directory.resolve()).as_posix()


def slugify_segment(text: str, *, max_chars: int) -> str:
    normalized = text.strip().lower().replace("-", "_").replace(" ", "_")
    normalized = CATEGORY_SLUG_PATTERN.sub("_", normalized)
    normalized = re.sub(r"_+", "_", normalized).strip("_")
    if max_chars > 0:
        normalized = normalized[:max_chars].strip("_")
    return normalized


def normalize_folder_path(raw_path: str, *, max_depth: int, max_segment_chars: int) -> tuple[str, str | None]:
    candidate = str(raw_path or "").strip()
    if not candidate:
        return "", "folder path is empty"
    if "\x00" in candidate:
        return "", "folder path contains a NUL byte"
    if candidate.startswith(("/", "~")):
        return "", "absolute and home-relative paths are not allowed"
    if re.match(r"^[A-Za-z]:", candidate):
        return "", "drive-qualified paths are not allowed"

    candidate = candidate.replace("\\", "/")
    while candidate.startswith("./"):
        candidate = candidate[2:]
    pure = PurePosixPath(candidate)
    parts: list[str] = []
    for part in pure.parts:
        if part in ("", "."):
            continue
        if part == "..":
            return "", "parent-directory traversal is not allowed"
        if part.startswith(".") or part.startswith("__"):
            return "", "hidden and special folders are not allowed"
        slug = slugify_segment(part, max_chars=max_segment_chars)
        if not slug:
            return "", f"folder segment {part!r} normalizes to an empty value"
        parts.append(slug)

    if not parts:
        return "", "folder path has no usable segments"
    if len(parts) > max_depth:
        return "", f"folder path is too deep; max depth is {max_depth}"
    return "/".join(parts), None


def canonicalize_album_path(path: str) -> str:
    parts = [part for part in path.split("/") if part]
    if not parts:
        return path
    root = ROOT_BY_SYNONYM.get(parts[0], parts[0])
    if root in CANONICAL_ROOTS:
        parts[0] = root
    return "/".join(parts)


def text_blob(*values: Any) -> str:
    fragments: list[str] = []
    for value in values:
        if isinstance(value, str):
            fragments.append(value)
        elif isinstance(value, dict):
            fragments.extend(str(v) for v in value.values() if isinstance(v, str))
        elif isinstance(value, list):
            fragments.extend(str(v) for v in value if isinstance(v, str))
    return " ".join(fragments).replace("_", " ").lower()


def tokens_for_path(path: str) -> list[str]:
    return [token for token in re.split(r"[_/]+", path.lower()) if token]


def album_path_policy_reason(path: str, *, allow_source_parent: bool = False) -> str | None:
    parts = [part for part in path.split("/") if part]
    if not parts:
        return "album path is empty"

    if parts[0] in SOURCE_CONTAINER_TERMS and not allow_source_parent:
        return f"top-level folder {parts[0]!r} is a source/container, not an album section"

    root = ROOT_BY_SYNONYM.get(parts[0], parts[0])
    if len(parts) == 1:
        # Existing folders named family, screenshots, art, etc. can be useful albums,
        # but new paths should usually be two segments. This is enforced in
        # validate_model_decision; policy here only catches source/generic/specific junk.
        leaf = parts[0]
    else:
        leaf = parts[-1]

    if leaf in BROAD_BAD_LEAFS:
        return f"album leaf {leaf!r} is too broad"
    if len(leaf) < 3:
        return "album leaf is too short"

    all_tokens = tokens_for_path(path)
    leaf_tokens = [token for token in leaf.split("_") if token]
    has_style_token = any(token in STYLE_TOKENS for token in all_tokens)
    subject_tokens = [token for token in leaf_tokens if token in SUBJECT_ONLY_TERMS]

    if leaf in SUBJECT_ONLY_TERMS:
        return f"album leaf {leaf!r} is subject-only; keep it as metadata, not a folder"
    if subject_tokens and not has_style_token:
        return f"album leaf {leaf!r} is subject-specific without capture/style terms"
    if not has_style_token and root not in CANONICAL_ROOTS:
        return "album path lacks media/capture/style terms"
    if len(parts) > 1 and parts[0] not in CANONICAL_ROOTS and parts[0] not in ROOT_BY_SYNONYM:
        return f"top-level folder {parts[0]!r} is not a recognized library section"
    return None


def is_probably_source_root(slug_path: str) -> bool:
    parts = [part for part in slug_path.split("/") if part]
    return len(parts) == 1 and parts[0] in SOURCE_CONTAINER_TERMS


def is_subject_micro_album(slug_path: str) -> bool:
    parts = [part for part in slug_path.split("/") if part]
    if not parts:
        return True
    leaf = parts[-1]
    leaf_tokens = [token for token in leaf.split("_") if token]
    if leaf in SUBJECT_ONLY_TERMS:
        return True
    if leaf_tokens and any(token in SUBJECT_ONLY_TERMS for token in leaf_tokens) and not any(token in STYLE_TOKENS for token in leaf_tokens):
        return True
    # Typical failure names from over-specific object/scene classification.
    micro_state_terms = {"nap", "naps", "sleeping", "sitting", "standing", "couch", "sofa", "car", "blanket"}
    if any(token in SUBJECT_ONLY_TERMS for token in leaf_tokens) and any(token in micro_state_terms for token in leaf_tokens):
        return True
    return False


def sanitize_filename(name: str) -> str:
    clean = FILENAME_SAFE_PATTERN.sub("_", name).strip(" ._")
    return clean or f"image_{uuid.uuid4().hex}"


def count_images_shallow(directory: Path) -> int:
    try:
        return sum(
            1
            for child in directory.iterdir()
            if child.is_file() and child.suffix.lower() in IMAGE_EXTENSIONS
        )
    except OSError:
        return 0


def build_managed_roots(
    base_directory: Path,
    *,
    review_folder: str,
    duplicates_folder: str,
    no_content_folder: str,
    corrupt_folder: str,
    uncertain_folder: str,
) -> set[Path]:
    roots = {
        base_directory / CLASSIFICATIONS_DIR,
        base_directory / review_folder,
        base_directory / duplicates_folder,
        base_directory / no_content_folder,
        base_directory / corrupt_folder,
        base_directory / uncertain_folder,
    }
    return {root.resolve() for root in roots}


def is_managed_path(path: Path, managed_roots: Iterable[Path]) -> bool:
    return any(path_is_relative_to(path, root) for root in managed_roots)


def collect_existing_albums(
    base_directory: Path,
    *,
    max_depth: int,
    max_segment_chars: int,
    managed_roots: Iterable[Path],
    include_subject_albums: bool,
    include_source_roots_as_albums: bool,
) -> FolderCatalog:
    managed_roots = {root.resolve() for root in managed_roots}
    candidates: list[Path] = []
    all_existing_paths: set[Path] = set()
    source_roots: set[Path] = set()

    def should_descend(path: Path) -> bool:
        if is_hidden_or_special_dir(path):
            return False
        if path.name in MANAGED_TOP_LEVEL_NAMES:
            return False
        if is_managed_path(path, managed_roots):
            return False
        return True

    for current_dir, dirnames, _filenames in os.walk(base_directory):
        current_path = Path(current_dir)
        try:
            rel_parts = current_path.resolve().relative_to(base_directory.resolve()).parts
        except ValueError:
            dirnames[:] = []
            continue

        current_depth = len(rel_parts)
        if current_depth >= max_depth:
            dirnames[:] = []
            continue

        kept: list[str] = []
        for dirname in sorted(dirnames, key=str.lower):
            child = current_path / dirname
            if not should_descend(child):
                continue
            kept.append(dirname)
            resolved_child = child.resolve()
            all_existing_paths.add(resolved_child)
            candidates.append(child)
            child_rel = relative_posix(child, base_directory)
            child_slug, _ = normalize_folder_path(
                child_rel,
                max_depth=max_depth,
                max_segment_chars=max_segment_chars,
            )
            if is_probably_source_root(child_slug):
                source_roots.add(resolved_child)
        dirnames[:] = kept

    albums: dict[str, ExistingAlbum] = {}
    by_slug_path: dict[str, ExistingAlbum] = {}
    omitted: list[ExistingAlbum] = []
    album_roots_to_skip: set[Path] = set()
    album_index = 1
    omitted_index = 1

    for path in sorted(set(candidates), key=lambda p: relative_posix(p, base_directory).lower()):
        relative_path = relative_posix(path, base_directory)
        slug_path, error = normalize_folder_path(
            relative_path,
            max_depth=max_depth,
            max_segment_chars=max_segment_chars,
        )
        if error:
            omitted.append(
                ExistingAlbum(
                    album_id=f"x{omitted_index:03d}",
                    path=path,
                    relative_path=relative_path,
                    slug_path=relative_path,
                    image_count=count_images_shallow(path),
                    eligible=False,
                    reason=error,
                )
            )
            omitted_index += 1
            continue

        parts = [part for part in slug_path.split("/") if part]
        source_root = parts[0] if parts and parts[0] in SOURCE_CONTAINER_TERMS else ""
        reason = album_path_policy_reason(slug_path, allow_source_parent=include_source_roots_as_albums)
        if len(parts) == 1 and parts[0] in CANONICAL_ROOTS:
            reason = "library section root; create/reuse a more specific child album instead"
        elif is_probably_source_root(slug_path) and not include_source_roots_as_albums:
            reason = "source/container root; scanable input, not a destination album"
        elif is_subject_micro_album(slug_path) and not include_subject_albums:
            reason = "legacy subject/micro-scene folder; omitted so it does not attract new files"

        image_count = count_images_shallow(path)
        if reason:
            omitted.append(
                ExistingAlbum(
                    album_id=f"x{omitted_index:03d}",
                    path=path,
                    relative_path=relative_path,
                    slug_path=slug_path,
                    image_count=image_count,
                    eligible=False,
                    reason=reason,
                    source_root=source_root,
                )
            )
            omitted_index += 1
            continue

        album_id = f"a{album_index:03d}"
        album = ExistingAlbum(
            album_id=album_id,
            path=path,
            relative_path=relative_path,
            slug_path=slug_path,
            image_count=image_count,
            eligible=True,
            source_root=source_root,
        )
        albums[album_id] = album
        by_slug_path.setdefault(slug_path, album)
        album_roots_to_skip.add(path.resolve())
        album_index += 1

    return FolderCatalog(
        albums=albums,
        by_slug_path=by_slug_path,
        all_existing_paths=all_existing_paths,
        album_roots_to_skip=album_roots_to_skip,
        source_roots=source_roots,
        omitted=omitted,
    )


def format_existing_album_prompt(catalog: FolderCatalog, *, max_items: int) -> str:
    if not catalog.albums:
        return (
            "Existing album catalog: none eligible. "
            f"{len(catalog.omitted)} source/container/legacy-subject folder(s) are not destination albums."
        )

    lines = [
        "Existing album catalog. Reuse one only when it is a strong match by media type, capture context, and visual style:",
        "Do not choose an album only because it shares an object, animal, car make, instrument, or brand.",
    ]
    albums = sorted(catalog.albums.values(), key=lambda album: album.relative_path.lower())
    for album in albums[:max_items]:
        count = f", images={album.image_count}" if album.image_count else ""
        source = f", source_root={album.source_root}" if album.source_root else ""
        lines.append(f"- {album.album_id}: {album.relative_path} (slug_path={album.slug_path}{count}{source})")
    if len(albums) > max_items:
        lines.append(f"- ... {len(albums) - max_items} more album(s) omitted from prompt")
    if catalog.omitted:
        examples = ", ".join(f"{album.relative_path} [{album.reason}]" for album in catalog.omitted[:8])
        suffix = "" if len(catalog.omitted) <= 8 else f", ... +{len(catalog.omitted) - 8} more"
        lines.append(
            f"Not destination albums: {examples}{suffix}. Do not create new folders under these omitted roots."
        )
    return "\n".join(lines)


def infer_source_context(path: Path, base_directory: Path, catalog: FolderCatalog) -> str:
    try:
        rel = relative_posix(path, base_directory)
    except ValueError:
        return "outside_base"
    first = rel.split("/", 1)[0]
    slug_first = slugify_segment(first, max_chars=64)
    if slug_first in SOURCE_CONTAINER_TERMS:
        return f"source_container:{slug_first}"
    if any(path_is_relative_to(path, root) for root in catalog.source_roots):
        return "source_container_descendant"
    if path.parent.resolve() == base_directory.resolve():
        return "top_level_import"
    return "nested_folder"


def build_classification_prompt(
    *,
    source_relative_path: str,
    source_context: str,
    catalog: FolderCatalog,
    catalog_prompt_limit: int,
    max_new_depth: int,
) -> str:
    album_prompt = format_existing_album_prompt(catalog, max_items=catalog_prompt_limit)
    return f"""
Organize this image into a photo-library album.

Source path context: {source_relative_path}
Source-folder context: {source_context}
Use source path only as weak evidence for source type. Never use a source/container folder such as Internet, Downloads, Imports, Saved, Photos, Library, or Wrong Extension as a destination parent.

{album_prompt}

Core album rule:
- Folder paths must describe the kind/style/context of image, not the exact object or brand.
- Good album basis: family/domestic snapshot, adult explicit photo, cartoon still, TV/movie still, software screenshot, scanned document, live stage photo, outdoor motorsport action, studio portrait, landscape photo, product/reference photo.
- Bad album basis: dog, dog_naps, dog_on_couch, cat, guitar, gibson_guitars, porsche, porsche_911, person_name, random object.
- Object/brand/species details belong in metadata.keywords, not in the folder path.

Decision policy:
1. If an existing album has the same media type + capture context + visual style, return folder_action="reuse_existing" and its existing_album_id.
2. Otherwise return folder_action="create_new" with a practical album path, usually exactly two snake_case segments.
3. Use folder_action="review" only for blank/corrupt/unsafe-to-classify/genuinely ambiguous images. Do not send normal photos to review merely because no existing folder fits.

Preferred stable top-level sections, used for consistency rather than fixed content categories:
- personal_photos: real-life camera/candid/domestic/family/travel/pet/portrait snapshots.
- adult_explicit: nudity, pornography, or explicit sexual images.
- screen_media: movie, TV, anime, cartoon, streaming, meme, or video stills.
- software_screenshots: software UI, phone/computer screenshots, terminal/code/editor captures.
- documents_scans: receipts, forms, IDs, scanned paperwork, photographed documents.
- artwork_graphics: drawings, album covers, posters, digital art, illustrations, graphic design.
- events_performances: concerts, live stage performances, public events.
- sports_action: field/court/combat/race-track/action sports, including outdoor motorsport.
- vehicle_photography: parked vehicles, automotive detail photos, non-racing vehicle photography.
- nature_landscapes: landscapes, wildlife/nature photography, macro nature.
- architecture_places: buildings, interiors, landmarks, city/street/place photography.
- object_reference: product, gear, object, still-life, or reference photos.
- food_lifestyle: food, drinks, restaurant/table lifestyle photos.
- reference_images: general saved reference images when no stronger media/style section fits.

Examples:
- Dog sleeping on a couch -> personal_photos/domestic_pet_snapshots; keywords include dog, couch, blanket.
- Dog inside a car -> personal_photos/domestic_pet_snapshots or personal_photos/travel_candid_snapshots; keywords include dog, car.
- Family or friends in a living room -> personal_photos/family_candid_snapshots.
- Adult pornography -> adult_explicit/photographic_porn.
- Cartoon/anime frame -> screen_media/cartoon_animation_stills.
- Movie/TV frame -> screen_media/movie_tv_stills.
- Outdoor race-track car action -> sports_action/outdoor_motorsport.
- Parked Porsche photo -> vehicle_photography/parked_vehicle_photos; keywords include Porsche if visible.
- Guitar/amp/gear product image -> object_reference/music_gear_photos; keywords include guitar, amp, brand if visible.

Path constraints:
- Max new path depth: {max_new_depth}.
- Prefer two segments: section/album_style.
- Do not create paths under Internet, Downloads, Photos, Images, Library, Imports, Inbox, Saved, Web, or Wrong Extension.
- Do not create subject-only folders. Add subject details to metadata.keywords.

Return ONLY valid JSON in this exact shape:
{{
  "folder_action": "reuse_existing|create_new|review",
  "existing_album_id": "a001 or empty string",
  "album_path": "section/album_style or empty string",
  "confidence": 0.90,
  "reason": "brief visible-content explanation",
  "album_traits": {{
    "media_kind": "photo|screenshot|scan|cartoon_still|movie_tv_still|artwork|adult_explicit|unknown",
    "capture_context": "domestic|outdoor|race_track|studio|stage|software_ui|document|etc",
    "visual_style": "candid_snapshot|screen_still|product_reference_photo|studio_portrait|action_photo|etc",
    "source_type": "camera_personal|web_saved|screen_capture|document_scan|unknown"
  }},
  "metadata": {{
    "description": "one concise sentence describing visible content",
    "keywords": ["specific", "searchable", "subject", "style", "terms"]
  }}
}}
""".strip()


def describe_scan(directory: Path, recursive: bool, image_count: int) -> None:
    scope = "recursively" if recursive else "top-level only"
    print(f"lm-sort-images {SCRIPT_VERSION}")
    print(f"Scanning {directory} ({scope}); found {image_count} image(s) to process.")
    if image_count == 0 and not recursive:
        print("No top-level images found. If your images are in subfolders, rerun with --recursive.")


def iter_images(directory: Path, recursive: bool, excluded_roots: Iterable[Path] = ()) -> Iterable[Path]:
    excluded = [root.resolve() for root in excluded_roots if root.exists()]
    if recursive:
        for current_dir, dirnames, filenames in os.walk(directory):
            current_path = Path(current_dir)
            dirnames[:] = [
                dirname
                for dirname in sorted(dirnames, key=str.lower)
                if not is_hidden_or_special_dir(current_path / dirname)
                and not any(path_is_relative_to(current_path / dirname, root) for root in excluded)
            ]
            for filename in sorted(filenames, key=str.lower):
                path = current_path / filename
                if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
                    yield path
        return

    for path in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
            yield path


def encode_resized_image(path: Path, max_side: int) -> PreparedImage:
    try:
        with Image.open(path) as image:
            image.load()
            image = image.convert("RGB")
            brightness = float(ImageStat.Stat(image.convert("L")).mean[0])
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    except (OSError, UnidentifiedImageError) as exc:
        raise RuntimeError(f"could not open image: {exc}") from exc

    return PreparedImage(
        mime_type="image/jpeg",
        image_b64=base64.b64encode(output.getvalue()).decode("ascii"),
        brightness=brightness,
    )


def extract_message_text(message: dict[str, Any]) -> str:
    content = message.get("content", "")
    if isinstance(content, str) and content.strip():
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
        joined = "\n".join(part for part in parts if part.strip()).strip()
        if joined:
            return joined
    for key in ("reasoning_content", "reasoning", "analysis"):
        value = message.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def parse_json_object(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return {}
        try:
            value = json.loads(text[start : end + 1])
            return value if isinstance(value, dict) else {}
        except json.JSONDecodeError:
            return {}


def clamp_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, confidence))


def normalize_existing_album_id(value: Any) -> str:
    album_id = str(value or "").strip().lower()
    return album_id if EXISTING_ALBUM_ID_PATTERN.match(album_id) else ""


def clean_metadata(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {"description": "", "keywords": []}
    description = value.get("description")
    if not isinstance(description, str):
        description = ""
    raw_keywords = value.get("keywords")
    keywords: list[str] = []
    if isinstance(raw_keywords, list):
        for keyword in raw_keywords:
            if isinstance(keyword, str) and keyword.strip():
                keywords.append(keyword.strip())
    return {"description": description.strip(), "keywords": keywords[:40]}


def clean_traits(value: Any) -> dict[str, str]:
    defaults = {
        "media_kind": "unknown",
        "capture_context": "unknown",
        "visual_style": "unknown",
        "source_type": "unknown",
    }
    if not isinstance(value, dict):
        return defaults
    cleaned = dict(defaults)
    for key in defaults:
        raw = value.get(key)
        if isinstance(raw, str) and raw.strip():
            cleaned[key] = slugify_segment(raw, max_chars=64) or "unknown"
    return cleaned


def classification_for(
    *,
    target_relative_path: str,
    confidence: float,
    reason: str,
    metadata: dict[str, Any] | None = None,
    album_traits: dict[str, str] | None = None,
    folder_action: str = "create_new",
    existing_album_id: str = "",
    raw_album_path: str = "",
    raw_response: str = "",
    validation_error: str = "",
) -> Classification:
    return Classification(
        target_relative_path=target_relative_path,
        confidence=confidence,
        reason=reason,
        metadata=metadata or {"description": reason, "keywords": []},
        album_traits=album_traits or {
            "media_kind": "unknown",
            "capture_context": "unknown",
            "visual_style": "unknown",
            "source_type": "unknown",
        },
        folder_action=folder_action,
        existing_album_id=existing_album_id,
        raw_album_path=raw_album_path,
        raw_response=raw_response,
        validation_error=validation_error,
    )


def folder_for_uncertain(
    reason: str,
    *,
    uncertain_folder: str,
    confidence: float,
    metadata: dict[str, Any] | None = None,
    album_traits: dict[str, str] | None = None,
    raw_response: str = "",
    validation_error: str = "",
) -> Classification:
    return classification_for(
        target_relative_path=uncertain_folder,
        confidence=confidence,
        reason=reason,
        metadata=metadata or {"description": reason, "keywords": ["needs_review", "uncertain_album"]},
        album_traits=album_traits,
        folder_action="review",
        raw_response=raw_response,
        validation_error=validation_error,
    )


def contains_any(blob: str, terms: Iterable[str]) -> bool:
    return any(term in blob for term in terms)


def infer_fallback_album(
    *,
    metadata: dict[str, Any],
    traits: dict[str, str],
    raw_album_path: str,
    source_context: str,
) -> str:
    keywords = metadata.get("keywords", [])
    description = metadata.get("description", "")
    blob = text_blob(description, keywords, traits, raw_album_path, source_context)

    # Safety/medium-specific routes first.
    if contains_any(blob, {"porn", "pornography", "nude", "nudity", "explicit", "sexual", "adult"}):
        return "adult_explicit/photographic_porn"
    if contains_any(blob, {"software ui", "screenshot", "screen capture", "terminal", "code editor", "desktop", "mobile app", "browser", "settings screen"}):
        return "software_screenshots/software_ui_screenshots"
    if contains_any(blob, {"receipt", "invoice", "form", "paperwork", "document", "scan", "scanned", "id card", "license", "text document"}):
        return "documents_scans/scanned_documents"
    if contains_any(blob, {"cartoon", "anime", "animation", "animated", "comic panel"}):
        return "screen_media/cartoon_animation_stills"
    if contains_any(blob, {"movie still", "tv still", "film still", "streaming", "video still", "television", "screenshot from a movie"}):
        return "screen_media/movie_tv_stills"
    if contains_any(blob, {"meme", "advertisement", "ad graphic", "web graphic", "social media post"}):
        return "screen_media/memes_ads_web_graphics"
    if contains_any(blob, {"album cover", "poster", "illustration", "digital art", "drawing", "painting", "graphic design", "cover art"}):
        return "artwork_graphics/illustrations_posters"

    # Context/style routes.
    if contains_any(blob, {"concert", "live stage", "stage lighting", "performing", "performance", "band on stage", "musician performing"}):
        return "events_performances/live_stage_performances"
    if contains_any(blob, {"race track", "racetrack", "motorsport", "motor sport", "racing", "race car", "outdoor car racing", "track action"}):
        return "sports_action/outdoor_motorsport"
    if contains_any(blob, {"boxing", "mma", "martial arts", "octagon", "fight", "combat sport", "wrestling ring"}):
        return "sports_action/combat_sports"
    if contains_any(blob, {"basketball", "football", "soccer", "baseball", "tennis", "hockey", "field sport", "court sport"}):
        return "sports_action/field_court_sports"
    if contains_any(blob, {"studio portrait", "headshot", "professional portrait", "modeling photo", "studio lighting"}):
        return "personal_photos/portraits_studio"
    if contains_any(blob, {"family", "child", "children", "living room", "home", "domestic", "candid", "snapshot", "vacation", "personal photo", "camera personal"}):
        if contains_any(blob, {"dog", "dogs", "cat", "cats", "pet", "pets", "puppy", "kitten"}):
            return "personal_photos/domestic_pet_snapshots"
        if contains_any(blob, {"travel", "vacation", "road trip", "hotel", "airport", "beach"}):
            return "personal_photos/travel_candid_snapshots"
        return "personal_photos/family_candid_snapshots"
    if contains_any(blob, {"dog", "dogs", "cat", "cats", "pet", "pets", "puppy", "kitten"}):
        return "personal_photos/domestic_pet_snapshots"
    if contains_any(blob, {"landscape", "mountain", "forest", "sky", "sunset", "nature", "wildlife", "bird", "macro flower", "outdoor nature"}):
        return "nature_landscapes/outdoor_nature_photos"
    if contains_any(blob, {"building", "architecture", "city", "street", "landmark", "interior", "room", "urban"}):
        return "architecture_places/architecture_place_photos"
    if contains_any(blob, {"food", "drink", "restaurant", "plate", "meal", "coffee", "bar", "table setting"}):
        return "food_lifestyle/food_drink_photos"
    if contains_any(blob, {"car", "cars", "vehicle", "vehicles", "porsche", "ferrari", "truck", "motorcycle", "automotive"}):
        if contains_any(blob, {"detail", "closeup", "wheel", "engine", "interior"}):
            return "vehicle_photography/vehicle_detail_photos"
        return "vehicle_photography/parked_vehicle_photos"
    if contains_any(blob, {"guitar", "guitars", "amp", "amplifier", "drum", "keyboard", "instrument", "music gear", "pedal"}):
        return "object_reference/music_gear_photos"
    if contains_any(blob, {"product", "object", "still life", "gear", "equipment", "reference photo"}):
        return "object_reference/product_reference_photos"

    if "source_container:internet" in source_context or contains_any(blob, {"web saved", "web_saved", "reference image"}):
        return "reference_images/general_visual_reference"
    return "personal_photos/general_candid_snapshots"


def validate_or_fallback_album_path(
    *,
    candidate_path: str,
    metadata: dict[str, Any],
    traits: dict[str, str],
    source_context: str,
    max_new_depth: int,
    max_segment_chars: int,
    uncertain_folder: str,
    confidence: float,
    reason: str,
    raw_response: str,
    allow_source_parent: bool,
    strict_review: bool,
) -> Classification:
    normalized, error = normalize_folder_path(
        candidate_path,
        max_depth=max_new_depth,
        max_segment_chars=max_segment_chars,
    )
    if not error:
        normalized = canonicalize_album_path(normalized)
        # Force new paths to at least section/album_style unless the model chose
        # an already canonical singleton, in which case enrich it from traits.
        if "/" not in normalized:
            normalized = infer_fallback_album(
                metadata=metadata,
                traits=traits,
                raw_album_path=normalized,
                source_context=source_context,
            )
        policy_error = album_path_policy_reason(normalized, allow_source_parent=allow_source_parent)
        if not policy_error:
            return classification_for(
                target_relative_path=normalized,
                confidence=confidence,
                reason=reason,
                metadata=metadata,
                album_traits=traits,
                folder_action="create_new",
                raw_album_path=candidate_path,
                raw_response=raw_response,
            )
        error = policy_error

    fallback_path = infer_fallback_album(
        metadata=metadata,
        traits=traits,
        raw_album_path=candidate_path,
        source_context=source_context,
    )
    fallback_policy_error = album_path_policy_reason(fallback_path, allow_source_parent=False)
    if not fallback_policy_error and not strict_review:
        return classification_for(
            target_relative_path=fallback_path,
            confidence=max(confidence, 0.50),
            reason=f"Album path normalized to style-level fallback. Original model reason: {reason}",
            metadata=metadata,
            album_traits=traits,
            folder_action="fallback_album",
            raw_album_path=candidate_path,
            raw_response=raw_response,
            validation_error=f"model album path rejected: {error}",
        )

    return folder_for_uncertain(
        f"Could not derive a safe album-level destination. Original model reason: {reason}",
        uncertain_folder=uncertain_folder,
        confidence=confidence,
        metadata=metadata,
        album_traits=traits,
        raw_response=raw_response,
        validation_error=f"model album path rejected: {error}; fallback_error={fallback_policy_error}",
    )


def validate_model_decision(
    parsed: dict[str, Any],
    *,
    catalog: FolderCatalog,
    source_context: str,
    max_new_depth: int,
    max_segment_chars: int,
    uncertain_folder: str,
    raw_response: str,
    allow_source_parent: bool,
    strict_review: bool,
) -> tuple[Classification, bool]:
    action = str(parsed.get("folder_action", "")).strip().lower()
    confidence = clamp_confidence(parsed.get("confidence", 0))
    reason = str(parsed.get("reason", "")).strip() or "Model did not provide a reason."
    metadata = clean_metadata(parsed.get("metadata", {}))
    traits = clean_traits(parsed.get("album_traits", {}))
    existing_album_id = normalize_existing_album_id(parsed.get("existing_album_id", ""))
    raw_album_path = str(parsed.get("album_path", "")).strip()

    if action not in {"reuse_existing", "create_new", "review"}:
        fallback = infer_fallback_album(
            metadata=metadata,
            traits=traits,
            raw_album_path=raw_album_path,
            source_context=source_context,
        )
        return (
            classification_for(
                target_relative_path=fallback,
                confidence=max(confidence, 0.45),
                reason=f"Invalid action from model; using inferred album fallback. Original reason: {reason}",
                metadata=metadata,
                album_traits=traits,
                folder_action="fallback_album",
                raw_album_path=raw_album_path,
                raw_response=raw_response,
                validation_error=f"invalid folder_action {action!r}",
            ),
            False,
        )

    if action == "reuse_existing":
        album = catalog.albums.get(existing_album_id)
        if album is not None:
            return (
                classification_for(
                    target_relative_path=album.relative_path,
                    confidence=confidence,
                    reason=reason,
                    metadata=metadata,
                    album_traits=traits,
                    folder_action="reuse_existing",
                    existing_album_id=existing_album_id,
                    raw_album_path=raw_album_path,
                    raw_response=raw_response,
                ),
                True,
            )
        # Unknown existing id should not become review-heavy; infer style fallback.
        result = validate_or_fallback_album_path(
            candidate_path=raw_album_path,
            metadata=metadata,
            traits=traits,
            source_context=source_context,
            max_new_depth=max_new_depth,
            max_segment_chars=max_segment_chars,
            uncertain_folder=uncertain_folder,
            confidence=confidence,
            reason=reason,
            raw_response=raw_response,
            allow_source_parent=allow_source_parent,
            strict_review=strict_review,
        )
        return (replace(result, validation_error=(result.validation_error or f"unknown existing_album_id {existing_album_id!r}")), False)

    if action == "review":
        # The model often uses review as a crutch. Unless strict_review is set,
        # send normal images to a fallback album when traits/metadata give enough signal.
        if strict_review:
            return (
                folder_for_uncertain(
                    reason,
                    uncertain_folder=uncertain_folder,
                    confidence=confidence,
                    metadata=metadata,
                    album_traits=traits,
                    raw_response=raw_response,
                ),
                True,
            )
        fallback_path = infer_fallback_album(
            metadata=metadata,
            traits=traits,
            raw_album_path=raw_album_path,
            source_context=source_context,
        )
        if fallback_path != DEFAULT_UNCERTAIN_FOLDER:
            return (
                classification_for(
                    target_relative_path=fallback_path,
                    confidence=max(confidence, 0.45),
                    reason=f"Model chose review, but metadata supports a normal album fallback. Original: {reason}",
                    metadata=metadata,
                    album_traits=traits,
                    folder_action="fallback_album",
                    raw_album_path=raw_album_path,
                    raw_response=raw_response,
                    validation_error="model returned review; fallback album applied",
                ),
                True,
            )
        return (
            folder_for_uncertain(
                reason,
                uncertain_folder=uncertain_folder,
                confidence=confidence,
                metadata=metadata,
                album_traits=traits,
                raw_response=raw_response,
            ),
            True,
        )

    # create_new
    normalized, error = normalize_folder_path(
        raw_album_path,
        max_depth=max_new_depth,
        max_segment_chars=max_segment_chars,
    )
    if not error:
        normalized = canonicalize_album_path(normalized)
        existing_match = catalog.by_slug_path.get(normalized)
        if existing_match:
            return (
                classification_for(
                    target_relative_path=existing_match.relative_path,
                    confidence=confidence,
                    reason=f"Model proposed an existing album path; reusing it. {reason}",
                    metadata=metadata,
                    album_traits=traits,
                    folder_action="reuse_existing",
                    existing_album_id=existing_match.album_id,
                    raw_album_path=raw_album_path,
                    raw_response=raw_response,
                ),
                True,
            )

    return (
        validate_or_fallback_album_path(
            candidate_path=raw_album_path,
            metadata=metadata,
            traits=traits,
            source_context=source_context,
            max_new_depth=max_new_depth,
            max_segment_chars=max_segment_chars,
            uncertain_folder=uncertain_folder,
            confidence=confidence,
            reason=reason,
            raw_response=raw_response,
            allow_source_parent=allow_source_parent,
            strict_review=strict_review,
        ),
        error is None,
    )


def post_lm_studio(*, endpoint: str, payload: dict[str, Any], timeout: int, retries: int) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(max(1, retries + 1)):
        try:
            response = requests.post(endpoint, json=payload, timeout=timeout)
            if response.ok:
                return response.json()
            body = response.text.strip()
            if len(body) > 1200:
                body = body[:1200] + "..."
            raise RuntimeError(f"LM Studio returned HTTP {response.status_code}: {body or response.reason}")
        except (requests.RequestException, RuntimeError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt >= retries:
                break
            time.sleep(min(2.0 * (attempt + 1), 6.0))
    raise RuntimeError(str(last_error) if last_error else "LM Studio request failed")


def classify_image(
    image_b64: str,
    mime_type: str,
    *,
    source_relative_path: str,
    source_context: str,
    catalog: FolderCatalog,
    model: str,
    endpoint: str,
    max_tokens: int,
    timeout: int,
    retries: int,
    debug_model_output: bool,
    catalog_prompt_limit: int,
    max_new_depth: int,
    max_segment_chars: int,
    uncertain_folder: str,
    allow_source_parent: bool,
    strict_review: bool,
) -> Classification:
    base_prompt = build_classification_prompt(
        source_relative_path=source_relative_path,
        source_context=source_context,
        catalog=catalog,
        catalog_prompt_limit=catalog_prompt_limit,
        max_new_depth=max_new_depth,
    )
    last_result = folder_for_uncertain(
        "Model did not return a usable album decision.",
        uncertain_folder=uncertain_folder,
        confidence=0,
    )
    retry_detail = ""

    for attempt in range(2):
        prompt = base_prompt
        if attempt > 0:
            prompt = (
                f"{base_prompt}\n\n"
                "Your previous answer was invalid or too subject-specific. Correct it now. "
                "Return an album-level media/style/context path. Do not use object/brand/species-only folders. "
                f"Validation issue: {retry_detail}"
            )

        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": max_tokens,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "photo_library_album_decision",
                    "strict": True,
                    "schema": RESPONSE_SCHEMA,
                },
            },
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_b64}"}},
                    ],
                },
            ],
        }

        data = post_lm_studio(endpoint=endpoint, payload=payload, timeout=timeout, retries=retries)
        choices = data.get("choices", [])
        message = choices[0].get("message", {}) if choices and isinstance(choices[0], dict) else {}
        content = extract_message_text(message)
        raw_response = content or json.dumps(message, sort_keys=True)
        parsed = parse_json_object(content)
        result, valid = validate_model_decision(
            parsed,
            catalog=catalog,
            source_context=source_context,
            max_new_depth=max_new_depth,
            max_segment_chars=max_segment_chars,
            uncertain_folder=uncertain_folder,
            raw_response=raw_response,
            allow_source_parent=allow_source_parent,
            strict_review=strict_review,
        )
        last_result = result
        retry_detail = result.validation_error or "decision was too narrow, broad, or invalid"

        if debug_model_output:
            print(
                "MODEL "
                f"attempt={attempt + 1} "
                f"action={result.folder_action!r} "
                f"existing_id={result.existing_album_id!r} "
                f"target={result.target_relative_path!r} "
                f"confidence={result.confidence:.2f} "
                f"valid={valid} "
                f"validation_error={result.validation_error!r}: {raw_response}"
            )
        if valid or result.folder_action == "fallback_album":
            return result

    return last_result


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sidecar_for_image(path: Path) -> Path:
    return path.with_suffix(".xmp")


def json_sidecar_for_image(path: Path) -> Path:
    return path.with_suffix(".lm-sort-images.json")


def sidecars_for_image(path: Path) -> list[Path]:
    sidecars: list[Path] = []
    for sidecar in (sidecar_for_image(path), json_sidecar_for_image(path)):
        if sidecar.is_file():
            sidecars.append(sidecar)
    return sidecars


def sidecar_destination(source_sidecar: Path, source: Path, destination: Path) -> Path:
    if source_sidecar == sidecar_for_image(source):
        return sidecar_for_image(destination)
    if source_sidecar == json_sidecar_for_image(source):
        return json_sidecar_for_image(destination)
    return destination.parent / source_sidecar.name


def handle_source_sidecars(
    source: Path,
    destination: Path,
    *,
    action: str,
    dry_run: bool,
) -> list[Path]:
    """Move or remove co-located sidecars so the image move does not leave orphans."""
    affected: list[Path] = []
    for sidecar in sidecars_for_image(source):
        if action == "move":
            target = sidecar_destination(sidecar, source, destination)
            if dry_run:
                affected.append(target)
                continue
            try:
                if target.exists():
                    target.unlink()
                shutil.move(str(sidecar), str(target))
                affected.append(target)
            except OSError as exc:
                print(f"Warning: could not move sidecar {sidecar} -> {target}: {exc}", file=sys.stderr)
        elif action == "remove":
            if dry_run:
                affected.append(sidecar)
                continue
            try:
                sidecar.unlink()
                affected.append(sidecar)
            except OSError as exc:
                print(f"Warning: could not remove sidecar {sidecar}: {exc}", file=sys.stderr)
    return affected


def has_lm_sort_sidecar(path: Path) -> bool:
    sidecars = [sidecar_for_image(path), json_sidecar_for_image(path)]
    for sidecar in sidecars:
        if not sidecar.is_file():
            continue
        try:
            text = sidecar.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            print(f"Warning: could not read sidecar {sidecar}: {exc}", file=sys.stderr)
            continue
        if "lm-sort-images" in text:
            return True
    return False


def build_duplicate_index(*, roots: Iterable[Path], source_paths: Iterable[Path]) -> dict[str, dict[str, Any]]:
    source_set = {path.resolve() for path in source_paths}
    duplicate_index: dict[str, dict[str, Any]] = {}
    for root in sorted({path.resolve() for path in roots if path.is_dir()}, key=lambda path: str(path)):
        for existing in iter_images(root, recursive=True):
            if existing.resolve() in source_set:
                continue
            try:
                file_hash = hash_file(existing)
            except OSError as exc:
                print(f"Warning: could not hash existing image {existing}: {exc}", file=sys.stderr)
                continue
            duplicate_index.setdefault(file_hash, {"destination": existing, "target_dir": existing.parent})
    return duplicate_index


def add_duplicate_anchor(duplicate_index: dict[str, dict[str, Any]], path: Path) -> None:
    try:
        file_hash = hash_file(path)
    except OSError as exc:
        print(f"Warning: could not hash existing image {path}: {exc}", file=sys.stderr)
        return
    duplicate_index.setdefault(file_hash, {"destination": path, "target_dir": path.parent})


def duplicate_classification(duplicate_of: Path, *, duplicates_folder: str) -> Classification:
    return classification_for(
        target_relative_path=duplicates_folder,
        confidence=1.0,
        reason=f"Exact SHA-256 duplicate of {duplicate_of}.",
        metadata={"description": "Exact duplicate image file.", "keywords": ["duplicate", "sha256_match"]},
        album_traits={"media_kind": "duplicate", "capture_context": "duplicate", "visual_style": "duplicate", "source_type": "duplicate"},
        folder_action="duplicate",
    )


def no_content_classification(*, no_content_folder: str, brightness: float, threshold: float) -> Classification:
    return classification_for(
        target_relative_path=no_content_folder,
        confidence=1.0,
        reason=f"Average brightness {brightness:.2f} is below threshold {threshold:.2f}; likely blank or low-information.",
        metadata={"description": "Nearly all-black or low-information image.", "keywords": ["no_content", "blank", "dark", "low_information"]},
        album_traits={"media_kind": "no_content", "capture_context": "low_information", "visual_style": "blank", "source_type": "unknown"},
        folder_action="no_content",
    )


def corrupt_classification(*, corrupt_folder: str, error: str) -> Classification:
    return classification_for(
        target_relative_path=corrupt_folder,
        confidence=1.0,
        reason=f"Image could not be opened for classification: {error}",
        metadata={"description": "Image file could not be decoded for visual classification.", "keywords": ["corrupt", "decode_error", "needs_review"]},
        album_traits={"media_kind": "corrupt", "capture_context": "decode_error", "visual_style": "corrupt", "source_type": "unknown"},
        folder_action="corrupt",
    )


def display_category(relative_path: str) -> str:
    return relative_path.replace("/", " | ").replace("_", " ").strip().title()


def metadata_description(classification: Classification) -> str:
    description = classification.metadata.get("description")
    if isinstance(description, str) and description.strip():
        return description.strip()
    return classification.reason


def metadata_keywords(classification: Classification, original_path: Path) -> list[str]:
    raw_keywords = classification.metadata.get("keywords", [])
    keywords: list[str] = [
        classification.target_relative_path,
        display_category(classification.target_relative_path),
        classification.folder_action,
        *classification.album_traits.values(),
    ]
    if isinstance(raw_keywords, list):
        for keyword in raw_keywords:
            if isinstance(keyword, str):
                keywords.append(keyword)
    keywords.extend([original_path.suffix.lower().lstrip("."), f"lm-sort-images:{classification.target_relative_path}"])

    seen: set[str] = set()
    cleaned: list[str] = []
    for keyword in keywords:
        normalized = " ".join(str(keyword).replace("_", " ").replace("/", " ").split())
        key = normalized.casefold()
        if normalized and key not in seen:
            seen.add(key)
            cleaned.append(normalized)
    return cleaned


def run_exiftool(args: list[str]) -> None:
    exiftool = shutil.which("exiftool")
    if not exiftool:
        raise RuntimeError("exiftool is not installed")
    result = subprocess.run(
        [exiftool, *args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"exiftool failed: {details}")


def write_json_sidecar(
    *,
    destination: Path,
    original_path: Path,
    file_hash: str,
    classification: Classification,
    duplicate_of: Path | None,
) -> SidecarResult:
    sidecar = json_sidecar_for_image(destination)
    payload = {
        "creator_tool": f"lm-sort-images {SCRIPT_VERSION}",
        "metadata_date": datetime.now(timezone.utc).isoformat(),
        "original_path": str(original_path),
        "destination": str(destination),
        "sha256": file_hash,
        "duplicate_of": str(duplicate_of) if duplicate_of else None,
        "classification": {
            "target_relative_path": classification.target_relative_path,
            "folder_action": classification.folder_action,
            "existing_album_id": classification.existing_album_id,
            "confidence": classification.confidence,
            "reason": classification.reason,
            "album_traits": classification.album_traits,
            "metadata": classification.metadata,
            "validation_error": classification.validation_error,
            "raw_album_path": classification.raw_album_path,
        },
    }
    sidecar.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return SidecarResult(path=sidecar, kind="json")


def write_xmp_sidecar(
    *,
    destination: Path,
    original_path: Path,
    file_hash: str,
    classification: Classification,
    duplicate_of: Path | None,
) -> SidecarResult:
    sidecar = sidecar_for_image(destination)
    category = display_category(classification.target_relative_path)
    description = metadata_description(classification)
    keywords = metadata_keywords(classification, original_path)
    trait_text = ", ".join(f"{key}={value}" for key, value in classification.album_traits.items())
    instructions = (
        f"{classification.reason} Confidence: {classification.confidence:.2f}. "
        f"Action: {classification.folder_action}. Traits: {trait_text}. SHA-256: {file_hash}."
    )
    if duplicate_of:
        instructions = f"{instructions} Duplicate of: {duplicate_of}."
    if classification.validation_error:
        instructions = f"{instructions} Validation issue: {classification.validation_error}."

    args = [
        "-o",
        str(sidecar),
        f"-XMP-dc:Title={original_path.stem}",
        f"-XMP-dc:Description={description}",
        f"-XMP-dc:Source={original_path}",
        f"-XMP-dc:Identifier=sha256:{file_hash}",
        f"-XMP-xmp:Label={category}",
        f"-XMP-xmp:CreatorTool=lm-sort-images {SCRIPT_VERSION}",
        f"-XMP-xmp:MetadataDate={datetime.now(timezone.utc).isoformat()}",
        f"-XMP-photoshop:Instructions={instructions}",
        f"-XMP-lr:HierarchicalSubject={category}",
    ]
    if duplicate_of:
        args.append(f"-XMP-dc:Relation=duplicate_of:{duplicate_of}")
    for keyword in keywords:
        args.append(f"-XMP-dc:Subject={keyword}")
        args.append(f"-XMP-lr:HierarchicalSubject={category}|{keyword}")
    args.append(str(destination))
    run_exiftool(args)
    return SidecarResult(path=sidecar, kind="xmp")


def write_metadata_sidecar(
    *,
    destination: Path,
    original_path: Path,
    file_hash: str,
    classification: Classification,
    duplicate_of: Path | None,
    dry_run: bool,
    sidecar_format: str,
) -> SidecarResult:
    if dry_run or sidecar_format == "none":
        return SidecarResult(path=None, kind="none")
    if sidecar_format in {"xmp", "auto"}:
        try:
            return write_xmp_sidecar(
                destination=destination,
                original_path=original_path,
                file_hash=file_hash,
                classification=classification,
                duplicate_of=duplicate_of,
            )
        except RuntimeError as exc:
            if sidecar_format == "xmp":
                raise
            print(f"Warning: could not write XMP sidecar for {destination}: {exc}; writing JSON sidecar instead.", file=sys.stderr)
    return write_json_sidecar(
        destination=destination,
        original_path=original_path,
        file_hash=file_hash,
        classification=classification,
        duplicate_of=duplicate_of,
    )


def log_classification(
    *,
    base_directory: Path,
    source: Path,
    destination: Path,
    file_hash: str,
    classification: Classification,
    duplicate_of: Path | None,
    dry_run: bool,
) -> None:
    if dry_run:
        return
    log_dir = base_directory / CLASSIFICATIONS_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "script_version": SCRIPT_VERSION,
        "source": str(source),
        "destination": str(destination),
        "sha256": file_hash,
        "duplicate_of": str(duplicate_of) if duplicate_of else None,
        "classification": {
            "target_relative_path": classification.target_relative_path,
            "folder_action": classification.folder_action,
            "existing_album_id": classification.existing_album_id,
            "raw_album_path": classification.raw_album_path,
            "confidence": classification.confidence,
            "reason": classification.reason,
            "album_traits": classification.album_traits,
            "metadata": classification.metadata,
            "validation_error": classification.validation_error,
        },
    }
    with (log_dir / "classifications.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, sort_keys=True) + "\n")


def unique_destination(target_dir: Path, source: Path, *, rename_mode: str) -> Path:
    suffix = source.suffix.lower()
    if rename_mode == "uuid":
        for _ in range(10_000):
            candidate = target_dir / f"{uuid.uuid4()}{suffix}"
            if not candidate.exists():
                return candidate
        raise RuntimeError(f"could not find unique destination for {source.name}")

    base_name = sanitize_filename(source.stem)
    extension = suffix or source.suffix
    first = target_dir / f"{base_name}{extension}"
    if not first.exists():
        return first
    for index in range(1, 10_000):
        candidate = target_dir / f"{base_name}_{index:04d}{extension}"
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"could not find unique destination for {source.name}")


def target_dir_for_classification(classification: Classification, base_directory: Path) -> Path:
    target_path = Path(classification.target_relative_path)
    if target_path.is_absolute() or ".." in target_path.parts:
        raise RuntimeError(f"unsafe target relative path: {classification.target_relative_path}")
    return base_directory / target_path


def move_image(source: Path, target_dir: Path, *, dry_run: bool, rename_mode: str) -> Path:
    destination = unique_destination(target_dir, source, rename_mode=rename_mode)
    if not dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))
    return destination


def validate_lm_studio_endpoint(endpoint: str) -> bool:
    try:
        requests.get(endpoint, timeout=2)
    except requests.RequestException as exc:
        print(f"Cannot reach LM Studio endpoint: {endpoint}", file=sys.stderr)
        print(f"  {exc}", file=sys.stderr)
        print("Start LM Studio's local server or pass --endpoint with the correct URL.", file=sys.stderr)
        return False
    return True


def lm_studio_settings(
    *,
    catalog: FolderCatalog,
    catalog_prompt_limit: int,
    max_new_depth: int,
    source_relative_path: str = "example.jpg",
    source_context: str = "top_level_import",
) -> dict[str, Any]:
    return {
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt": build_classification_prompt(
            source_relative_path=source_relative_path,
            source_context=source_context,
            catalog=catalog,
            catalog_prompt_limit=catalog_prompt_limit,
            max_new_depth=max_new_depth,
        ),
        "response_schema": RESPONSE_SCHEMA,
    }


def add_album_to_catalog_if_eligible(
    *,
    catalog: FolderCatalog,
    target_dir: Path,
    base_directory: Path,
    max_depth: int,
    max_segment_chars: int,
    include_source_roots_as_albums: bool,
) -> None:
    try:
        rel = relative_posix(target_dir, base_directory)
    except ValueError:
        return
    slug_path, error = normalize_folder_path(rel, max_depth=max_depth, max_segment_chars=max_segment_chars)
    if error:
        return
    slug_path = canonicalize_album_path(slug_path)
    if slug_path in catalog.by_slug_path:
        return
    if album_path_policy_reason(slug_path, allow_source_parent=include_source_roots_as_albums):
        return
    album_id = f"a{len(catalog.albums) + 1:03d}"
    album = ExistingAlbum(
        album_id=album_id,
        path=target_dir,
        relative_path=rel,
        slug_path=slug_path,
        image_count=1,
        eligible=True,
    )
    catalog.albums[album_id] = album
    catalog.by_slug_path[slug_path] = album
    catalog.album_roots_to_skip.add(target_dir.resolve())


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Organize images into photo-library albums by media type, capture context, and visual style."
    )
    parser.add_argument("--version", action="version", version=f"lm-sort-images {SCRIPT_VERSION}")
    parser.add_argument("directory", nargs="?", default=".", help="Directory to process. Defaults to current directory.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"LM Studio model name. Default: {DEFAULT_MODEL}")
    parser.add_argument("--endpoint", default=LM_STUDIO_URL, help=f"LM Studio chat completions URL. Default: {LM_STUDIO_URL}")
    parser.add_argument("--max-side", type=int, default=MAX_SIDE, help=f"Resize longest image side to this many pixels. Default: {MAX_SIDE}")
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS, help=f"Maximum output tokens per classification. Default: {MAX_TOKENS}")
    parser.add_argument("--min-confidence", type=float, default=0.25, help="Below this, use a fallback album unless --strict-review is active. Default: 0.25")
    parser.add_argument("--dark-threshold", type=float, default=8.0, help="Route images with average brightness below this value to no_content. Default: 8")
    parser.add_argument("--recursive", action="store_true", help="Process subdirectories recursively.")
    parser.add_argument(
        "--include-album-folders",
        action="store_true",
        help="When --recursive is used, also process images inside detected destination album folders. Default: skip albums to avoid re-sorting organized folders.",
    )
    parser.add_argument(
        "--skip-source-folders",
        action="store_true",
        help="When --recursive is used, skip source/container folders such as Internet or Downloads. Default: process them as input but never as destination parents.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print decisions without moving files or writing sidecars.")
    parser.add_argument("--limit", type=int, default=0, help="Stop after this many images. Default: no limit.")
    parser.add_argument("--timeout", type=int, default=120, help="HTTP timeout per image in seconds. Default: 120")
    parser.add_argument("--retries", type=int, default=1, help="Retry failed LM Studio requests this many times. Default: 1")
    parser.add_argument("--sleep", type=float, default=0.0, help="Seconds to sleep between model calls. Default: 0")
    parser.add_argument("--debug-model-output", action="store_true", help="Print raw model responses and parsed album decisions.")
    parser.add_argument("--folder-catalog-depth", type=int, default=3, help="Maximum existing-folder depth to consider as albums. Default: 3")
    parser.add_argument("--catalog-prompt-limit", type=int, default=150, help="Maximum existing albums listed in the prompt. Default: 150")
    parser.add_argument("--max-new-depth", type=int, default=2, help="Maximum depth for model-created album paths. Default: 2")
    parser.add_argument("--max-segment-chars", type=int, default=48, help="Maximum characters per normalized folder segment. Default: 48")
    parser.add_argument(
        "--include-subject-albums",
        action="store_true",
        help="Include legacy subject/micro-scene folders such as dog_naps or porsche as reusable albums. Default: omit them.",
    )
    parser.add_argument(
        "--allow-source-parent",
        action="store_true",
        help="Allow albums under source/container parents such as Internet. Default: refuse this.",
    )
    parser.add_argument(
        "--strict-review",
        action="store_true",
        help="Respect model review decisions and low-confidence review routing. Default: use style-level fallback albums for normal images.",
    )
    parser.add_argument("--review-folder", default=DEFAULT_REVIEW_FOLDER, help=f"Review folder. Default: {DEFAULT_REVIEW_FOLDER}")
    parser.add_argument("--duplicates-folder", default=DEFAULT_DUPLICATES_FOLDER, help=f"Duplicate output folder. Default: {DEFAULT_DUPLICATES_FOLDER}")
    parser.add_argument("--no-content-folder", default=DEFAULT_NO_CONTENT_FOLDER, help=f"Blank/low-content output folder. Default: {DEFAULT_NO_CONTENT_FOLDER}")
    parser.add_argument("--corrupt-folder", default=DEFAULT_CORRUPT_FOLDER, help=f"Unreadable/corrupt-image output folder. Default: {DEFAULT_CORRUPT_FOLDER}")
    parser.add_argument("--uncertain-folder", default=DEFAULT_UNCERTAIN_FOLDER, help=f"Uncertain album output folder. Default: {DEFAULT_UNCERTAIN_FOLDER}")
    parser.add_argument(
        "--sidecar-format",
        choices=["auto", "xmp", "json", "none"],
        default="auto",
        help="Metadata sidecar format. auto writes XMP with exiftool when available, else JSON. Default: auto",
    )
    parser.add_argument(
        "--rename",
        choices=["uuid", "keep"],
        default="uuid",
        help="Destination filename policy. uuid avoids collisions and leaking original names; keep preserves a sanitized filename. Default: uuid",
    )
    parser.add_argument(
        "--print-lm-studio-settings",
        action="store_true",
        help="Print the system prompt, user prompt, and JSON schema for LM Studio, then exit.",
    )
    args = parser.parse_args()

    directory = Path(args.directory).expanduser().resolve()
    if not directory.is_dir():
        print(f"Not a directory: {directory}", file=sys.stderr)
        return 2

    managed_roots = build_managed_roots(
        directory,
        review_folder=args.review_folder,
        duplicates_folder=args.duplicates_folder,
        no_content_folder=args.no_content_folder,
        corrupt_folder=args.corrupt_folder,
        uncertain_folder=args.uncertain_folder,
    )
    catalog = collect_existing_albums(
        directory,
        max_depth=max(1, args.folder_catalog_depth),
        max_segment_chars=max(8, args.max_segment_chars),
        managed_roots=managed_roots,
        include_subject_albums=args.include_subject_albums,
        include_source_roots_as_albums=args.allow_source_parent,
    )

    if args.print_lm_studio_settings:
        print(
            json.dumps(
                lm_studio_settings(
                    catalog=catalog,
                    catalog_prompt_limit=args.catalog_prompt_limit,
                    max_new_depth=max(1, args.max_new_depth),
                ),
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    scan_excluded_roots: set[Path] = set(managed_roots)
    if args.recursive and not args.include_album_folders:
        scan_excluded_roots.update(catalog.album_roots_to_skip)
    if args.recursive and args.skip_source_folders:
        scan_excluded_roots.update(catalog.source_roots)

    image_paths = list(iter_images(directory, args.recursive, excluded_roots=scan_excluded_roots))
    sidecar_state = {path: has_lm_sort_sidecar(path) for path in image_paths}
    already_processed_paths = [path for path, processed in sidecar_state.items() if processed]
    processable_paths = [path for path in image_paths if not sidecar_state[path]]

    duplicate_roots = set(catalog.all_existing_paths)
    duplicate_roots.update(managed_roots)
    duplicate_index = build_duplicate_index(roots=duplicate_roots, source_paths=processable_paths)
    for path in already_processed_paths:
        add_duplicate_anchor(duplicate_index, path)

    describe_scan(directory, args.recursive, len(processable_paths))
    print(
        f"Existing album catalog: {len(catalog.albums)} reusable album(s); "
        f"{len(catalog.omitted)} source/container/legacy-subject folder(s) withheld as destinations."
    )
    if catalog.source_roots and not args.allow_source_parent:
        formatted = ", ".join(str(path) for path in sorted(catalog.source_roots)[:8])
        suffix = "" if len(catalog.source_roots) <= 8 else f", ... +{len(catalog.source_roots) - 8} more"
        print(f"Source folders will not be destination parents: {formatted}{suffix}")
    if args.recursive and scan_excluded_roots:
        existing_excluded_roots = sorted(path for path in scan_excluded_roots if path.is_dir())
        if existing_excluded_roots:
            formatted = ", ".join(str(path) for path in existing_excluded_roots[:12])
            suffix = "" if len(existing_excluded_roots) <= 12 else f", ... +{len(existing_excluded_roots) - 12} more"
            print(f"Skipping managed/existing-album folder(s): {formatted}{suffix}")
    if already_processed_paths:
        print(f"Skipping {len(already_processed_paths)} already-processed image(s) with lm-sort-images sidecars.")
    if duplicate_index:
        print(f"Loaded {len(duplicate_index)} existing image hash(es) for duplicate checks.")

    endpoint_checked = False
    processed = moved = duplicates = reviewed = fallbacks = errors = 0
    already_processed = len(already_processed_paths)

    for path in processable_paths:
        if args.limit and processed >= args.limit:
            break
        processed += 1
        duplicate_of: Path | None = None

        try:
            file_hash = hash_file(path)
            duplicate = duplicate_index.get(file_hash)
            source_context = infer_source_context(path, directory, catalog)
            try:
                source_relative_path = relative_posix(path, directory)
            except ValueError:
                source_relative_path = path.name

            if duplicate:
                duplicate_of = duplicate["destination"]
                result = duplicate_classification(duplicate_of, duplicates_folder=args.duplicates_folder)
                duplicates += 1
            else:
                try:
                    prepared = encode_resized_image(path, args.max_side)
                except RuntimeError as exc:
                    result = corrupt_classification(corrupt_folder=args.corrupt_folder, error=str(exc))
                else:
                    if prepared.brightness < args.dark_threshold:
                        result = no_content_classification(
                            no_content_folder=args.no_content_folder,
                            brightness=prepared.brightness,
                            threshold=args.dark_threshold,
                        )
                    else:
                        if not endpoint_checked:
                            if not validate_lm_studio_endpoint(args.endpoint):
                                return 2
                            endpoint_checked = True
                        result = classify_image(
                            prepared.image_b64,
                            prepared.mime_type,
                            source_relative_path=source_relative_path,
                            source_context=source_context,
                            catalog=catalog,
                            model=args.model,
                            endpoint=args.endpoint,
                            max_tokens=args.max_tokens,
                            timeout=args.timeout,
                            retries=max(0, args.retries),
                            debug_model_output=args.debug_model_output,
                            catalog_prompt_limit=args.catalog_prompt_limit,
                            max_new_depth=max(1, args.max_new_depth),
                            max_segment_chars=max(8, args.max_segment_chars),
                            uncertain_folder=args.uncertain_folder,
                            allow_source_parent=args.allow_source_parent,
                            strict_review=args.strict_review,
                        )

            if result.confidence < args.min_confidence and result.folder_action not in {"duplicate", "no_content", "corrupt"}:
                if args.strict_review:
                    result = folder_for_uncertain(
                        f"Low-confidence model decision routed to review. Original: {result.reason}",
                        uncertain_folder=args.uncertain_folder,
                        confidence=result.confidence,
                        metadata=result.metadata,
                        album_traits=result.album_traits,
                        raw_response=result.raw_response,
                        validation_error=f"confidence {result.confidence:.2f} below threshold {args.min_confidence:.2f}",
                    )
                else:
                    fallback_path = infer_fallback_album(
                        metadata=result.metadata,
                        traits=result.album_traits,
                        raw_album_path=result.raw_album_path or result.target_relative_path,
                        source_context=source_context,
                    )
                    result = replace(
                        result,
                        target_relative_path=fallback_path,
                        confidence=max(result.confidence, 0.45),
                        folder_action="fallback_album",
                        reason=f"Low-confidence decision normalized to fallback album. Original: {result.reason}",
                        validation_error=f"confidence {result.confidence:.2f} below threshold {args.min_confidence:.2f}",
                    )

            if result.folder_action == "review":
                reviewed += 1
            if result.folder_action == "fallback_album":
                fallbacks += 1

            target_dir = target_dir_for_classification(result, directory)
            destination = move_image(path, target_dir, dry_run=args.dry_run, rename_mode=args.rename)
            sidecar_action = "move" if args.sidecar_format == "none" else "remove"
            relocated_sidecars = handle_source_sidecars(
                path,
                destination,
                action=sidecar_action,
                dry_run=args.dry_run,
            )
            sidecar = write_metadata_sidecar(
                destination=destination,
                original_path=path,
                file_hash=file_hash,
                classification=result,
                duplicate_of=duplicate_of,
                dry_run=args.dry_run,
                sidecar_format=args.sidecar_format,
            )
            log_classification(
                base_directory=directory,
                source=path,
                destination=destination,
                file_hash=file_hash,
                classification=result,
                duplicate_of=duplicate_of,
                dry_run=args.dry_run,
            )
            moved += 1

            if not duplicate:
                duplicate_index[file_hash] = {"target_dir": target_dir, "destination": destination}
                if not args.dry_run and target_dir.is_dir() and not is_managed_path(target_dir, managed_roots):
                    add_album_to_catalog_if_eligible(
                        catalog=catalog,
                        target_dir=target_dir,
                        base_directory=directory,
                        max_depth=max(args.folder_catalog_depth, args.max_new_depth),
                        max_segment_chars=max(8, args.max_segment_chars),
                        include_source_roots_as_albums=args.allow_source_parent,
                    )

            action = "WOULD MOVE" if args.dry_run else "MOVED"
            duplicate_detail = f" duplicate_of={duplicate_of}" if duplicate_of else ""
            sidecar_detail = f" sidecar={sidecar.path}" if sidecar.path else " sidecar=none"
            if relocated_sidecars:
                verb = "relocate" if sidecar_action == "move" else "remove"
                sidecar_detail += f" {verb}_source_sidecars={','.join(str(p) for p in relocated_sidecars)}"
            validation_detail = f" validation={result.validation_error!r}" if result.validation_error else ""
            traits_detail = ",".join(f"{k}={v}" for k, v in result.album_traits.items())
            print(
                f"{action} {result.folder_action} {result.confidence:.2f}: "
                f"{path} -> {destination}{sidecar_detail}{duplicate_detail}{validation_detail} "
                f"traits=[{traits_detail}] ({result.reason})"
            )

            if args.sleep:
                time.sleep(args.sleep)
        except KeyboardInterrupt:
            print("\nInterrupted.", file=sys.stderr)
            return 130
        except Exception as exc:
            errors += 1
            print(f"ERROR: {path}: {exc}", file=sys.stderr)

    print(
        f"Done. processed={processed} moved={moved} reviewed={reviewed} fallbacks={fallbacks} "
        f"already_processed={already_processed} duplicates={duplicates} errors={errors}"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
