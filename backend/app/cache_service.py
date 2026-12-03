"""Cache inspection, selective cache clearing, and XMLTV backup management."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from .profiles import ensure_profile_dirs, list_config_backups


def _dir_stats(directory: Path, pattern: str = "*") -> Dict[str, Any]:
    count = 0
    total_bytes = 0
    if directory.exists():
        for p in directory.glob(pattern):
            if p.is_file():
                count += 1
                try:
                    total_bytes += p.stat().st_size
                except OSError:
                    pass
    return {"files": count, "size_bytes": total_bytes}


def get_cache_overview(profile_id: str) -> Dict[str, Any]:
    paths = ensure_profile_dirs(profile_id)

    guide_stats = _dir_stats(paths["guide_dir"], "*.json.gz")
    series_stats = _dir_stats(paths["series_dir"], "*.json")
    movies_stats = _dir_stats(paths["movies_dir"], "*.json")
    log_stats = _dir_stats(paths["log_dir"], "*")

    xmltv_file = paths["xmltv_file"]
    xmltv_size = xmltv_file.stat().st_size if xmltv_file.exists() else 0

    xmltv_backups = list_xmltv_backups(profile_id)
    xmltv_backup_bytes = sum(b["size_bytes"] for b in xmltv_backups)

    config_backups = list_config_backups(profile_id)
    config_backup_bytes = sum(b["size_bytes"] for b in config_backups)

    total_bytes = (
        guide_stats["size_bytes"]
        + series_stats["size_bytes"]
        + movies_stats["size_bytes"]
        + xmltv_size
        + xmltv_backup_bytes
        + log_stats["size_bytes"]
        + config_backup_bytes
    )

    return {
        "profile_id": profile_id,
        "total_size_bytes": total_bytes,
        "guide": guide_stats,
        "series": series_stats,
        "movies": movies_stats,
        "logs": log_stats,
        "xmltv": {
            "exists": xmltv_file.exists(),
            "size_bytes": xmltv_size,
        },
        "xmltv_backups": {
            "files": len(xmltv_backups),
            "size_bytes": xmltv_backup_bytes,
            "items": xmltv_backups,
        },
        "config_backups": {
            "files": len(config_backups),
            "size_bytes": config_backup_bytes,
            "items": config_backups,
        },
    }


def list_xmltv_backups(profile_id: str) -> List[Dict[str, Any]]:
    paths = ensure_profile_dirs(profile_id)
    items: List[Dict[str, Any]] = []
    for p in sorted(paths["cache_dir"].glob("xmltv.xml.*"), reverse=True):
        if p.is_file():
            st = p.stat()
            items.append(
                {
                    "filename": p.name,
                    "size_bytes": st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(
                        timespec="seconds"
                    ),
                }
            )
    return items


def _resolve_xmltv_backup(profile_id: str, filename: str) -> Path:
    if Path(filename).name != filename or not filename.startswith("xmltv.xml."):
        raise ValueError("Invalid XMLTV backup filename")
    paths = ensure_profile_dirs(profile_id)
    target = (paths["cache_dir"] / filename).resolve()
    if not str(target).startswith(str(paths["cache_dir"].resolve())) or not target.is_file():
        raise FileNotFoundError(f"XMLTV backup '{filename}' not found")
    return target


def get_xmltv_backup_path(profile_id: str, filename: str) -> Path:
    return _resolve_xmltv_backup(profile_id, filename)


def restore_xmltv_backup(profile_id: str, filename: str) -> Dict[str, Any]:
    paths = ensure_profile_dirs(profile_id)
    backup = _resolve_xmltv_backup(profile_id, filename)
    xmltv_file = paths["xmltv_file"]
    if xmltv_file.exists():
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(xmltv_file, paths["cache_dir"] / f"xmltv.xml.{ts}")
    shutil.copy2(backup, xmltv_file)
    return {"restored": filename, "size_bytes": xmltv_file.stat().st_size}


def delete_xmltv_backup(profile_id: str, filename: str) -> None:
    backup = _resolve_xmltv_backup(profile_id, filename)
    backup.unlink()


def clear_cache(profile_id: str, scope: str) -> Dict[str, Any]:
    """Clear selected cache scope: guide | details | backups | all."""
    paths = ensure_profile_dirs(profile_id)
    removed_files = 0
    freed_bytes = 0

    def _purge(files: List[Path]) -> None:
        nonlocal removed_files, freed_bytes
        for p in files:
            if p.is_file():
                try:
                    sz = p.stat().st_size
                    p.unlink()
                    removed_files += 1
                    freed_bytes += sz
                except OSError:
                    pass

    if scope == "guide":
        _purge(list(paths["guide_dir"].glob("*.json.gz")))
    elif scope == "details":
        _purge(list(paths["series_dir"].glob("*.json")) + list(paths["movies_dir"].glob("*.json")))
    elif scope == "backups":
        _purge(list(paths["cache_dir"].glob("xmltv.xml.*")))
    elif scope == "all":
        _purge(
            list(paths["guide_dir"].glob("*.json.gz"))
            + list(paths["series_dir"].glob("*.json"))
            + list(paths["movies_dir"].glob("*.json"))
        )
    else:
        raise ValueError("Invalid scope. Must be one of: guide, details, backups, all")

    return {"scope": scope, "removed_files": removed_files, "freed_bytes": freed_bytes}
