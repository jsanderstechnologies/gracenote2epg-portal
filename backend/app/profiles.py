"""Profile management and gracenote2epg v9 XML configuration CRUD."""

from __future__ import annotations

import re
import shutil
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

from .database import get_db
from .settings import get_settings

PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")

CONFIG_VERSION = "9"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "zipcode": "92101",
    "lineupid": "auto",
    "days": 7,
    "slist": "",
    "stitle": False,
    "xdetails": True,
    "xdesc": True,
    "langdetect": True,
    "epgenre": "3",
    "epicon": "1",
    "tvhoff": False,
    "tvhurl": "127.0.0.1",
    "tvhport": "9981",
    "tvhmatch": True,
    "chmatch": True,
    "usern": "",
    "passw": "",
    "redays": 7,
    "refresh": 48,
    "logrotate": "true",
    "relogs": "30",
    "rexmltv": "7",
    "reconf": "10",
    "dlworkers": "1",
    "dlthreshold": "auto",
}

DEFAULT_IMAGE_SOURCES: List[Dict[str, Any]] = [
    {"url": "https://tmsimg.fancybits.co/assets", "enabled": True},
    {"url": "https://www.tvtv.ca/gn/pi/assets", "enabled": False},
    {"url": "https://zap2it.tmsimg.com/assets", "enabled": False},
    {"url": "https://dshm.tmsimg.com/assets", "enabled": False},
]

BOOL_KEYS = {"stitle", "xdetails", "xdesc", "langdetect", "tvhoff", "tvhmatch", "chmatch"}
INT_KEYS = {"days", "redays", "refresh"}
DISABLED_STATUSES = {"disabled", "off", "false", "0", "no"}

SECTIONS: List[Tuple[str, List[str]]] = [
    ("Basic guide settings", ["zipcode", "lineupid", "days"]),
    ("Station filtering", ["slist", "stitle"]),
    ("Extended details and language detection", ["xdetails", "xdesc", "langdetect"]),
    ("Display options", ["epgenre", "epicon"]),
    (
        "TVheadend integration",
        ["tvhoff", "tvhurl", "tvhport", "tvhmatch", "chmatch", "usern", "passw"],
    ),
    (
        "Cache and retention policies",
        ["redays", "refresh", "logrotate", "relogs", "rexmltv", "reconf"],
    ),
    ("Download performance", ["dlworkers", "dlthreshold"]),
]


def validate_profile_id(profile_id: str) -> str:
    clean = (profile_id or "").strip().lower()
    if not PROFILE_ID_RE.match(clean):
        raise ValueError(
            "Profile ID must start with a lowercase letter or digit and contain only "
            "lowercase letters, digits, hyphens, or underscores (max 48 chars)."
        )
    return clean


def profile_paths(profile_id: str) -> Dict[str, Path]:
    validate_profile_id(profile_id)
    settings = get_settings()
    base_dir = (settings.profiles_dir / profile_id).resolve()
    if not str(base_dir).startswith(str(settings.profiles_dir.resolve())):
        raise ValueError("Invalid profile path")
    return {
        "base_dir": base_dir,
        "conf_dir": base_dir / "conf",
        "cache_dir": base_dir / "cache",
        "guide_dir": base_dir / "cache" / "guide",
        "series_dir": base_dir / "cache" / "series",
        "movies_dir": base_dir / "cache" / "movies",
        "log_dir": base_dir / "log",
        "config_file": base_dir / "conf" / "gracenote2epg.xml",
        "xmltv_file": base_dir / "cache" / "xmltv.xml",
        "log_file": base_dir / "log" / "gracenote2epg.log",
    }


def ensure_profile_dirs(profile_id: str) -> Dict[str, Path]:
    paths = profile_paths(profile_id)
    for key in ("base_dir", "conf_dir", "cache_dir", "guide_dir", "series_dir", "movies_dir", "log_dir"):
        paths[key].mkdir(parents=True, exist_ok=True)
    if not paths["config_file"].exists():
        write_config_xml(paths["config_file"], dict(DEFAULT_SETTINGS), list(DEFAULT_IMAGE_SOURCES), backup=False)
    return paths


def ensure_default_profile() -> Dict[str, Any]:
    db = get_db()
    settings = get_settings()
    existing = db.get_profile("default")
    if not existing:
        existing = db.create_profile(
            profile_id="default",
            name="Default Lineup",
            description="Primary gracenote2epg configuration served at /xmltv.xml",
            default_cron=settings.default_cron,
        )
    ensure_profile_dirs("default")
    return existing


def create_new_profile(
    profile_id: str,
    name: str,
    description: str = "",
    clone_from: Optional[str] = None,
) -> Dict[str, Any]:
    clean_id = validate_profile_id(profile_id)
    db = get_db()
    if db.get_profile(clean_id):
        raise ValueError(f"Profile '{clean_id}' already exists")
    settings = get_settings()
    profile = db.create_profile(
        profile_id=clean_id,
        name=name.strip() or clean_id,
        description=description.strip(),
        default_cron=settings.default_cron,
    )
    paths = ensure_profile_dirs(clean_id)
    if clone_from:
        src_id = validate_profile_id(clone_from)
        if not db.get_profile(src_id):
            raise ValueError(f"Source profile '{src_id}' not found")
        src_paths = profile_paths(src_id)
        if src_paths["config_file"].exists():
            shutil.copy2(src_paths["config_file"], paths["config_file"])
    return profile


def delete_existing_profile(profile_id: str) -> None:
    clean_id = validate_profile_id(profile_id)
    if clean_id == "default":
        raise ValueError("The default profile cannot be deleted")
    db = get_db()
    if not db.get_profile(clean_id):
        raise ValueError(f"Profile '{clean_id}' not found")
    db.delete_profile(clean_id)
    paths = profile_paths(clean_id)
    if paths["base_dir"].exists():
        shutil.rmtree(paths["base_dir"], ignore_errors=True)


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def _parse_int(value: Any, default: int) -> int:
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return default


def read_config(profile_id: str) -> Dict[str, Any]:
    paths = ensure_profile_dirs(profile_id)
    cfg_file = paths["config_file"]
    raw_xml = cfg_file.read_text(encoding="utf-8")
    settings_dict, image_sources, version = parse_config_xml(raw_xml)
    return {
        "profile_id": profile_id,
        "version": version,
        "config_path": str(cfg_file),
        "settings": settings_dict,
        "image_sources": image_sources,
        "raw_xml": raw_xml,
    }


def parse_config_xml(raw_xml: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]], str]:
    root = ET.fromstring(raw_xml)
    version = root.attrib.get("version", CONFIG_VERSION)
    parsed: Dict[str, Any] = dict(DEFAULT_SETTINGS)

    for el in root.findall("setting"):
        key = el.get("id")
        if not key:
            continue
        val = el.get("value")
        if val is None:
            val = el.text if el.text is not None else ""
        val_str = val.strip()
        if key in BOOL_KEYS:
            parsed[key] = _parse_bool(val_str, DEFAULT_SETTINGS.get(key, False))
        elif key in INT_KEYS:
            parsed[key] = _parse_int(val_str, DEFAULT_SETTINGS.get(key, 0))
        else:
            parsed[key] = val_str

    image_sources: List[Dict[str, Any]] = []
    block = root.find("imagesources")
    if block is not None:
        for src in block.findall("source"):
            url = (src.text or "").strip()
            if not url:
                continue
            status = (src.get("status") or "enabled").strip().lower()
            image_sources.append({"url": url, "enabled": status not in DISABLED_STATUSES})
    if not image_sources:
        image_sources = [dict(item) for item in DEFAULT_IMAGE_SOURCES]

    return parsed, image_sources, version


def validate_config_values(settings: Dict[str, Any], image_sources: List[Dict[str, Any]]) -> List[str]:
    """Validate gracenote2epg settings; returns list of error strings (empty if valid)."""
    errors: List[str] = []
    zipcode = str(settings.get("zipcode", "")).strip()
    lineupid = str(settings.get("lineupid", "auto")).strip() or "auto"

    clean_zip = zipcode.replace(" ", "").upper()
    is_us = clean_zip.isdigit() and len(clean_zip) == 5
    is_ca = bool(re.match(r"^[A-Z][0-9][A-Z][0-9][A-Z][0-9]$", clean_zip))

    if not zipcode:
        errors.append("ZIP / postal code is required.")
    elif lineupid.lower() == "auto" and not (is_us or is_ca):
        errors.append(
            f'Invalid zipcode "{zipcode}" for auto-detection. Expected 5-digit US ZIP (e.g. 92101) or Canadian postal code (e.g. J3B1M4).'
        )

    if lineupid.lower() != "auto":
        m = re.match(r"^(CAN|USA)-OTA([A-Z0-9]+)(?:-DEFAULT)?$", lineupid, re.IGNORECASE)
        if m and clean_zip:
            extracted = m.group(2).upper()
            if extracted != clean_zip:
                errors.append(
                    f'Zipcode "{zipcode}" conflicts with OTA lineupid "{lineupid}" (contains {extracted}).'
                )

    days = _parse_int(settings.get("days", 7), -1)
    if days < 1 or days > 14:
        errors.append("Days must be an integer between 1 and 14.")

    redays = _parse_int(settings.get("redays", 7), -1)
    if redays < 1 or redays > 30:
        errors.append("Cache retention days (redays) must be between 1 and 30.")

    refresh = _parse_int(settings.get("refresh", 48), -1)
    if refresh < 0 or refresh > 168:
        errors.append("Refresh window (hours) must be between 0 and 168.")

    if str(settings.get("epgenre", "3")) not in ("0", "1", "2", "3"):
        errors.append("Genre mode (epgenre) must be 0, 1, 2, or 3.")

    if str(settings.get("epicon", "1")) not in ("0", "1", "2"):
        errors.append("Icon mode (epicon) must be 0, 1, or 2.")

    logrotate = str(settings.get("logrotate", "true")).strip().lower()
    if logrotate not in ("true", "false", "daily", "weekly", "monthly"):
        errors.append("Log rotation must be true, false, daily, weekly, or monthly.")

    for ret_key in ("relogs", "rexmltv"):
        val = str(settings.get(ret_key, "")).strip().lower()
        if val not in ("weekly", "monthly", "quarterly", "unlimited") and not (
            val.isdigit() and int(val) >= 0
        ):
            errors.append(f"{ret_key} must be a non-negative number of days or weekly/monthly/quarterly/unlimited.")

    reconf = str(settings.get("reconf", "10")).strip().lower()
    if reconf != "unlimited" and not (reconf.isdigit() and int(reconf) >= 0):
        errors.append("reconf must be a non-negative integer or 'unlimited'.")

    dlworkers = str(settings.get("dlworkers", "auto")).strip().lower()
    if dlworkers != "auto" and not (dlworkers.isdigit() and 1 <= int(dlworkers) <= 8):
        errors.append("Download workers (dlworkers) must be 'auto' or an integer from 1 to 8.")

    dlthreshold = str(settings.get("dlthreshold", "auto")).strip().lower()
    if dlthreshold != "auto" and not (dlthreshold.isdigit() and int(dlthreshold) >= 1):
        errors.append("Download threshold (dlthreshold) must be 'auto' or a positive integer.")

    for src in image_sources:
        url = str(src.get("url", "")).strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            errors.append(f"Image source URL must start with http:// or https://: {url}")

    return errors


def _format_setting_value(key: str, value: Any) -> str:
    if key in BOOL_KEYS:
        return "true" if _parse_bool(value) else "false"
    if value is None:
        return ""
    return str(value).strip()


def render_config_xml(settings: Dict[str, Any], image_sources: List[Dict[str, Any]]) -> str:
    merged = dict(DEFAULT_SETTINGS)
    merged.update(settings)
    # Keep redays >= days automatically (matching gracenote2epg behavior)
    days = _parse_int(merged.get("days", 7), 7)
    redays = _parse_int(merged.get("redays", days), days)
    if redays < days:
        merged["redays"] = days

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        f'<settings version="{CONFIG_VERSION}">',
    ]
    written = set()

    for section_title, keys in SECTIONS:
        lines.append(f"\n  <!-- {section_title} -->")
        for key in keys:
            val_str = xml_escape(_format_setting_value(key, merged.get(key, "")))
            lines.append(f'  <setting id="{xml_escape(key)}">{val_str}</setting>')
            written.add(key)

    extra_keys = sorted(k for k in merged.keys() if k not in written)
    if extra_keys:
        lines.append("\n  <!-- Other settings -->")
        for key in extra_keys:
            val_str = xml_escape(_format_setting_value(key, merged.get(key, "")))
            lines.append(f'  <setting id="{xml_escape(key)}">{val_str}</setting>')

    sources = image_sources or DEFAULT_IMAGE_SOURCES
    lines.append("\n  <!-- Image source host (first 'enabled' is used; mirrors serve the same images) -->")
    lines.append("  <imagesources>")
    for src in sources:
        url = xml_escape(str(src.get("url", "")).strip())
        if not url:
            continue
        status = "enabled" if src.get("enabled", False) else "disabled"
        lines.append(f'    <source status="{status}">{url}</source>')
    lines.append("  </imagesources>")
    lines.append("</settings>\n")
    return "\n".join(lines)


def create_config_backup(config_file: Path, max_backups: int = 10) -> Optional[Path]:
    if not config_file.exists():
        return None
    existing = sorted(config_file.parent.glob(f"{config_file.name}.backup.*"))
    current_bytes = config_file.read_bytes()
    if existing and existing[-1].read_bytes() == current_bytes:
        return existing[-1]
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = config_file.parent / f"{config_file.name}.backup.{ts}"
    shutil.copy2(config_file, backup_path)

    if max_backups > 0:
        backups = sorted(config_file.parent.glob(f"{config_file.name}.backup.*"), reverse=True)
        seen = set()
        for b in backups:
            try:
                content = b.read_bytes()
            except OSError:
                continue
            if content not in seen and len(seen) < max_backups:
                seen.add(content)
            else:
                try:
                    b.unlink()
                except OSError:
                    pass
    return backup_path


def write_config_xml(
    config_file: Path,
    settings: Dict[str, Any],
    image_sources: List[Dict[str, Any]],
    backup: bool = True,
) -> str:
    if backup and config_file.exists():
        reconf_raw = str(settings.get("reconf", "10")).strip().lower()
        max_b = 0 if reconf_raw == "unlimited" else _parse_int(reconf_raw, 10)
        create_config_backup(config_file, max_backups=max_b)
    rendered = render_config_xml(settings, image_sources)
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config_file.write_text(rendered, encoding="utf-8")
    return rendered


def save_config(
    profile_id: str,
    settings: Dict[str, Any],
    image_sources: List[Dict[str, Any]],
) -> Dict[str, Any]:
    errors = validate_config_values(settings, image_sources)
    if errors:
        raise ValueError("; ".join(errors))
    paths = ensure_profile_dirs(profile_id)
    write_config_xml(paths["config_file"], settings, image_sources, backup=True)
    return read_config(profile_id)


def save_raw_config_xml(profile_id: str, raw_xml: str) -> Dict[str, Any]:
    try:
        parsed_settings, parsed_sources, _ = parse_config_xml(raw_xml)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid XML syntax: {exc}") from exc
    errors = validate_config_values(parsed_settings, parsed_sources)
    if errors:
        raise ValueError("; ".join(errors))
    paths = ensure_profile_dirs(profile_id)
    if paths["config_file"].exists():
        create_config_backup(paths["config_file"])
    paths["config_file"].write_text(raw_xml, encoding="utf-8")
    return read_config(profile_id)


def update_station_filter(profile_id: str, station_ids: List[str]) -> Dict[str, Any]:
    cfg = read_config(profile_id)
    clean_ids = []
    seen = set()
    for sid in station_ids:
        s = str(sid).strip()
        if s and s not in seen:
            seen.add(s)
            clean_ids.append(s)
    cfg["settings"]["slist"] = ",".join(clean_ids)
    return save_config(profile_id, cfg["settings"], cfg["image_sources"])


def list_config_backups(profile_id: str) -> List[Dict[str, Any]]:
    paths = ensure_profile_dirs(profile_id)
    cfg_file = paths["config_file"]
    items = []
    for path in sorted(cfg_file.parent.glob(f"{cfg_file.name}.backup.*"), reverse=True):
        if path.is_file():
            st = path.stat()
            items.append(
                {
                    "filename": path.name,
                    "size_bytes": st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                }
            )
    return items


def _resolve_config_backup(profile_id: str, filename: str) -> Path:
    if Path(filename).name != filename or not filename.startswith("gracenote2epg.xml.backup."):
        raise ValueError("Invalid backup filename")
    paths = ensure_profile_dirs(profile_id)
    backup_file = (paths["conf_dir"] / filename).resolve()
    if not str(backup_file).startswith(str(paths["conf_dir"].resolve())) or not backup_file.is_file():
        raise FileNotFoundError(f"Backup '{filename}' not found")
    return backup_file


def get_config_backup_path(profile_id: str, filename: str) -> Path:
    return _resolve_config_backup(profile_id, filename)


def delete_config_backup(profile_id: str, filename: str) -> None:
    backup_file = _resolve_config_backup(profile_id, filename)
    backup_file.unlink()


def create_manual_config_backup(profile_id: str) -> Dict[str, Any]:
    paths = ensure_profile_dirs(profile_id)
    cfg_file = paths["config_file"]
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = cfg_file.parent / f"{cfg_file.name}.backup.{ts}"
    counter = 1
    while backup_path.exists():
        backup_path = cfg_file.parent / f"{cfg_file.name}.backup.{ts}_{counter}"
        counter += 1
    shutil.copy2(cfg_file, backup_path)
    st = backup_path.stat()
    return {
        "filename": backup_path.name,
        "size_bytes": st.st_size,
        "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
    }


def restore_config_backup(profile_id: str, filename: str) -> Dict[str, Any]:
    backup_file = _resolve_config_backup(profile_id, filename)
    raw_xml = backup_file.read_text(encoding="utf-8")
    return save_raw_config_xml(profile_id, raw_xml)
