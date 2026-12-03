"""Log file inspection, filtering, and download utilities."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from .profiles import ensure_profile_dirs


def list_log_files(profile_id: str) -> List[Dict[str, Any]]:
    paths = ensure_profile_dirs(profile_id)
    log_dir = paths["log_dir"]
    files: List[Dict[str, Any]] = []
    if log_dir.exists():
        for p in sorted(log_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file():
                st = p.stat()
                files.append(
                    {
                        "filename": p.name,
                        "size_bytes": st.st_size,
                        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(
                            timespec="seconds"
                        ),
                    }
                )
    return files


def resolve_log_file(profile_id: str, filename: str) -> Path:
    if not filename or Path(filename).name != filename:
        raise ValueError("Invalid log filename")
    paths = ensure_profile_dirs(profile_id)
    target = (paths["log_dir"] / filename).resolve()
    if not str(target).startswith(str(paths["log_dir"].resolve())) or not target.is_file():
        raise FileNotFoundError(f"Log file '{filename}' not found")
    return target


def read_log_tail(
    profile_id: str,
    filename: str = "gracenote2epg.log",
    lines: int = 500,
    level: str = "",
    search: str = "",
) -> Dict[str, Any]:
    lines = max(10, min(lines, 5000))
    paths = ensure_profile_dirs(profile_id)
    if filename == "gracenote2epg.log" and not paths["log_file"].exists():
        return {
            "filename": filename,
            "exists": False,
            "total_lines": 0,
            "returned_lines": 0,
            "lines": [],
        }

    target = resolve_log_file(profile_id, filename)
    lvl = (level or "").strip().upper()
    q = (search or "").strip().lower()

    ring: deque[str] = deque(maxlen=lines)
    total = 0

    with open(target, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            total += 1
            line = raw.rstrip("\r\n")
            if lvl and lvl not in line.upper():
                continue
            if q and q not in line.lower():
                continue
            ring.append(line)

    out_lines = list(ring)
    return {
        "filename": filename,
        "exists": True,
        "total_lines": total,
        "returned_lines": len(out_lines),
        "lines": out_lines,
    }
