"""Bookkeeping for smaller copies stored beside an archived video.

An archive folder holds one main video, which index.json and stats.json point
to, plus optional smaller copies listed in metadata.json:

    "delivery_copies": [{"file": "clip.18mb.mp4", "target_mb": 18.5, "size_mb": 18.1, "short_side": 720}]

Only names listed there count as copies; the main video is never renamed.
"""
import json
import logging
import os

logger = logging.getLogger("AlYankoVid.DeliveryCopies")

METADATA_NAME = "metadata.json"
KEY = "delivery_copies"


def _read_metadata(folder):
    """The folder's metadata, {} when there is none, or None when it is unreadable."""
    path = os.path.join(folder, METADATA_NAME)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning(f"Could not read {path}: {e}")
        return None
    return data if isinstance(data, dict) else None


def _write_metadata(folder, metadata):
    path = os.path.join(folder, METADATA_NAME)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=4, ensure_ascii=False)
    os.replace(tmp_path, path)


def _entries(metadata):
    entries = (metadata or {}).get(KEY)
    if not isinstance(entries, list):
        return []
    # A copy always lives in its own folder, so reject anything that is not a bare filename.
    return [e for e in entries if isinstance(e, dict) and isinstance(e.get("file"), str)
            and e["file"] and os.path.basename(e["file"]) == e["file"]]


def list_copies(folder):
    return _entries(_read_metadata(folder))


def record_copy(folder, entry, url=None):
    """Add or replace a copy's entry, keeping all other metadata as it was."""
    metadata = _read_metadata(folder)
    if metadata is None:
        logger.warning(f"Not recording {entry['file']}: metadata in {folder} is unreadable.")
        return False
    if not metadata and url:
        metadata["original_url"] = url
    metadata[KEY] = [e for e in _entries(metadata) if e["file"] != entry["file"]] + [entry]
    _write_metadata(folder, metadata)
    return True


def discard_copies(folder):
    """Delete all copies so they are rebuilt from the main video. Returns how many were listed."""
    metadata = _read_metadata(folder)
    entries = _entries(metadata)
    if not entries:
        return 0
    for entry in entries:
        try:
            os.remove(os.path.join(folder, entry["file"]))
        except FileNotFoundError:
            pass
    del metadata[KEY]
    _write_metadata(folder, metadata)
    return len(entries)
