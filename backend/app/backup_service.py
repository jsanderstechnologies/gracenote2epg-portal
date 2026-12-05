"""Full portal configuration backup export, preview, and restore service."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import __version__ as portal_version
from .database import get_db
from .profiles import (
    create_new_profile,
    delete_existing_profile,
    parse_config_xml,
    read_config,
    save_raw_config_xml,
    validate_config_values,
    validate_profile_id,
)
from .runner import get_runner
from .scheduler import get_scheduler, validate_cron

BACKUP_FORMAT = "gracenote2epg-portal-backup"
BACKUP_SCHEMA_VERSION = 1


def export_portal_backup(profile_id: Optional[str] = None) -> Dict[str, Any]:
    """Export all profiles (or a single profile) with gracenote2epg.xml and schedules."""
    db = get_db()
    if profile_id:
        prof = db.get_profile(profile_id)
        if not prof:
            raise FileNotFoundError(f"Profile '{profile_id}' not found")
        profiles = [prof]
    else:
        profiles = db.list_profiles()

    exported_profiles: List[Dict[str, Any]] = []
    for prof in profiles:
        pid = prof["id"]
        cfg = read_config(pid)
        sched = db.get_schedule(pid)
        exported_profiles.append(
            {
                "id": pid,
                "name": prof["name"],
                "description": prof.get("description", ""),
                "config_xml": cfg["raw_xml"],
                "schedule": {
                    "enabled": bool(sched["enabled"]) if sched else False,
                    "cron_expr": sched["cron_expr"] if sched else "0 3 * * *",
                    "run_on_startup": bool(sched["run_on_startup"]) if sched else False,
                    "log_level": (sched.get("log_level") or "default") if sched else "default",
                    "refresh_override": (sched.get("refresh_override") or "") if sched else "",
                },
            }
        )

    exported_m3u: List[Dict[str, Any]] = []
    if not profile_id:
        for src in db.list_m3u_sources():
            sid = src["id"]
            chs = db.list_m3u_channels(source_id=sid)
            exported_m3u.append(
                {
                    "id": sid,
                    "name": src["name"],
                    "source_type": src["source_type"],
                    "url": src.get("url", ""),
                    "source_config": src.get("source_config", {}),
                    "enabled": bool(src["enabled"]),
                    "channels": [
                        {
                            "channel_key": c["channel_key"],
                            "enabled": bool(c["enabled"]),
                            "name": c["name"],
                            "custom_name": c["custom_name"],
                            "tvg_id": c["tvg_id"],
                            "tvg_name": c["tvg_name"],
                            "tvg_logo": c["tvg_logo"],
                            "custom_logo": c["custom_logo"],
                            "tvg_chno": c["tvg_chno"],
                            "custom_chno": c["custom_chno"],
                            "group_title": c["group_title"],
                            "custom_group": c["custom_group"],
                            "stream_url": c["stream_url"],
                            "extra_lines": c["extra_lines"],
                            "epg_profile_id": c["epg_profile_id"],
                            "epg_channel_id": c["epg_channel_id"],
                        }
                        for c in chs
                    ],
                }
            )

    return {
        "format": BACKUP_FORMAT,
        "schema_version": BACKUP_SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "portal_version": portal_version,
        "profiles": exported_profiles,
        "m3u_sources": exported_m3u,
        "xtream": db.get_xtream_config() if not profile_id else None,
        "m3u_output": db.get_m3u_output_config() if not profile_id else None,
        "ai_match": db.get_ai_match_config(include_secret=True) if not profile_id else None,
    }


def parse_and_validate_backup(raw_bytes: bytes) -> Dict[str, Any]:
    """Parse and thoroughly validate a backup JSON bundle before preview or restore."""
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Backup file is not valid UTF-8 JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("Backup file root must be a JSON object.")

    if payload.get("format") != BACKUP_FORMAT:
        raise ValueError(
            f"Unrecognized backup format '{payload.get('format')}'. Expected '{BACKUP_FORMAT}'."
        )

    schema_ver = payload.get("schema_version")
    if schema_ver != BACKUP_SCHEMA_VERSION:
        raise ValueError(f"Unsupported backup schema_version '{schema_ver}'.")

    raw_profiles = payload.get("profiles")
    if not isinstance(raw_profiles, list) or len(raw_profiles) == 0:
        raise ValueError("Backup file contains no profiles to restore.")

    validated_profiles: List[Dict[str, Any]] = []
    seen_ids = set()

    for idx, item in enumerate(raw_profiles):
        if not isinstance(item, dict):
            raise ValueError(f"Profile entry #{idx + 1} is not an object.")
        pid = validate_profile_id(str(item.get("id", "")))
        if pid in seen_ids:
            raise ValueError(f"Duplicate profile ID '{pid}' in backup file.")
        seen_ids.add(pid)

        name = str(item.get("name") or pid).strip() or pid
        description = str(item.get("description") or "").strip()
        config_xml = item.get("config_xml")
        if not isinstance(config_xml, str) or not config_xml.strip():
            raise ValueError(f"Profile '{pid}' is missing config_xml.")

        try:
            parsed_settings, parsed_sources, _ = parse_config_xml(config_xml)
        except ET.ParseError as exc:
            raise ValueError(f"Profile '{pid}' has invalid XML: {exc}") from exc

        cfg_errors = validate_config_values(parsed_settings, parsed_sources)
        if cfg_errors:
            raise ValueError(f"Profile '{pid}' configuration invalid: {'; '.join(cfg_errors)}")

        sched_raw = item.get("schedule") or {}
        if not isinstance(sched_raw, dict):
            raise ValueError(f"Profile '{pid}' has invalid schedule object.")

        cron_expr = str(sched_raw.get("cron_expr") or "0 3 * * *").strip()
        if not validate_cron(cron_expr):
            raise ValueError(f"Profile '{pid}' has invalid cron expression '{cron_expr}'.")

        log_level = str(sched_raw.get("log_level") or "default").strip().lower()
        if log_level not in ("default", "debug", "warning"):
            log_level = "default"

        refresh_override = str(sched_raw.get("refresh_override") or "").strip().lower()
        if refresh_override not in ("", "norefresh") and not (
            refresh_override.isdigit() and 0 <= int(refresh_override) <= 168
        ):
            refresh_override = ""

        validated_profiles.append(
            {
                "id": pid,
                "name": name,
                "description": description,
                "config_xml": config_xml,
                "zipcode": str(parsed_settings.get("zipcode", "")),
                "lineupid": str(parsed_settings.get("lineupid", "auto")),
                "days": parsed_settings.get("days", 7),
                "slist_count": len(
                    [s for s in str(parsed_settings.get("slist", "")).split(",") if s.strip()]
                ),
                "schedule": {
                    "enabled": bool(sched_raw.get("enabled", False)),
                    "cron_expr": cron_expr,
                    "run_on_startup": bool(sched_raw.get("run_on_startup", False)),
                    "log_level": log_level,
                    "refresh_override": refresh_override,
                },
            }
        )

    raw_m3u = payload.get("m3u_sources") or []
    if not isinstance(raw_m3u, list):
        raw_m3u = []

    return {
        "format": BACKUP_FORMAT,
        "schema_version": BACKUP_SCHEMA_VERSION,
        "exported_at": payload.get("exported_at"),
        "portal_version": payload.get("portal_version"),
        "profiles": validated_profiles,
        "m3u_sources": raw_m3u,
        "xtream": payload.get("xtream") if isinstance(payload.get("xtream"), dict) else None,
        "m3u_output": payload.get("m3u_output") if isinstance(payload.get("m3u_output"), dict) else None,
        "ai_match": payload.get("ai_match") if isinstance(payload.get("ai_match"), dict) else None,
    }


def preview_portal_backup(raw_bytes: bytes) -> Dict[str, Any]:
    """Return a dry-run preview of what restoring this backup will do."""
    parsed = parse_and_validate_backup(raw_bytes)
    db = get_db()
    existing_ids = {p["id"] for p in db.list_profiles()}
    incoming_ids = {p["id"] for p in parsed["profiles"]}

    profile_previews = []
    for p in parsed["profiles"]:
        profile_previews.append(
            {
                "id": p["id"],
                "name": p["name"],
                "description": p["description"],
                "action": "update" if p["id"] in existing_ids else "create",
                "zipcode": p["zipcode"],
                "lineupid": p["lineupid"],
                "days": p["days"],
                "slist_count": p["slist_count"],
                "schedule": p["schedule"],
            }
        )

    would_delete_on_replace = sorted(
        pid for pid in existing_ids if pid != "default" and pid not in incoming_ids
    )

    return {
        "exported_at": parsed["exported_at"],
        "portal_version": parsed["portal_version"],
        "profile_count": len(profile_previews),
        "profiles": profile_previews,
        "would_delete_on_replace": would_delete_on_replace,
    }


def restore_portal_backup(raw_bytes: bytes, mode: str = "merge") -> Dict[str, Any]:
    """Restore profiles, XML configs, and schedules from a validated backup bundle."""
    if mode not in ("merge", "replace"):
        raise ValueError("Restore mode must be 'merge' or 'replace'.")

    parsed = parse_and_validate_backup(raw_bytes)
    db = get_db()
    runner = get_runner()

    # Refuse restore if any targeted or to-be-deleted profile is actively grabbing
    active_ids = {item["profile_id"] for item in runner.list_active()}
    if active_ids:
        raise RuntimeError(
            f"Cannot restore backup while grabs are running for: {', '.join(sorted(active_ids))}"
        )

    created: List[str] = []
    updated: List[str] = []
    deleted: List[str] = []

    incoming_ids = {p["id"] for p in parsed["profiles"]}

    for p in parsed["profiles"]:
        pid = p["id"]
        if db.get_profile(pid):
            db.update_profile(pid, p["name"], p["description"])
            updated.append(pid)
        else:
            create_new_profile(pid, p["name"], p["description"])
            created.append(pid)

        # save_raw_config_xml automatically backs up existing gracenote2epg.xml first
        save_raw_config_xml(pid, p["config_xml"])

        sched = p["schedule"]
        db.upsert_schedule(
            profile_id=pid,
            enabled=sched["enabled"],
            cron_expr=sched["cron_expr"],
            run_on_startup=sched["run_on_startup"],
            log_level=sched["log_level"],
            refresh_override=sched["refresh_override"],
        )

    if mode == "replace":
        for existing in db.list_profiles():
            epid = existing["id"]
            if epid != "default" and epid not in incoming_ids:
                delete_existing_profile(epid)
                deleted.append(epid)

    # Restore optional M3U sources & channel mappings if included in backup
    restored_m3u = 0
    for src in parsed.get("m3u_sources") or []:
        if not isinstance(src, dict) or not src.get("id"):
            continue
        sid = str(src["id"]).strip().lower()
        db.upsert_m3u_source(
            source_id=sid,
            name=str(src.get("name") or sid),
            source_type=str(src.get("source_type") or "upload"),
            url=str(src.get("url") or ""),
            enabled=bool(src.get("enabled", True)),
            source_config=src.get("source_config") if isinstance(src.get("source_config"), dict) else {},
        )
        chs = src.get("channels") or []
        if isinstance(chs, list) and chs:
            # Ensure referenced epg_profile_id exists so FK succeeds
            valid_pids = {p["id"] for p in db.list_profiles()}
            clean_chs = []
            for c in chs:
                if not isinstance(c, dict) or not c.get("stream_url"):
                    continue
                c_copy = dict(c)
                if c_copy.get("epg_profile_id") not in valid_pids:
                    c_copy["epg_profile_id"] = None
                    c_copy["epg_channel_id"] = ""
                clean_chs.append(c_copy)
            db.sync_m3u_channels(sid, clean_chs)
            # Re-apply custom overrides & EPG mappings for restored rows
            live_rows = {r["channel_key"]: r["id"] for r in db.list_m3u_channels(source_id=sid)}
            for c in clean_chs:
                row_id = live_rows.get(c.get("channel_key"))
                if row_id is not None:
                    db.update_m3u_channel(
                        row_id,
                        {
                            "enabled": c.get("enabled", True),
                            "custom_name": c.get("custom_name", ""),
                            "custom_logo": c.get("custom_logo", ""),
                            "custom_chno": c.get("custom_chno", ""),
                            "custom_group": c.get("custom_group", ""),
                            "epg_profile_id": c.get("epg_profile_id"),
                            "epg_channel_id": c.get("epg_channel_id", ""),
                        },
                    )
        restored_m3u += 1

    xtream_data = parsed.get("xtream")
    if isinstance(xtream_data, dict) and xtream_data.get("username") and xtream_data.get("password"):
        try:
            db.save_xtream_config(
                enabled=bool(xtream_data.get("enabled", True)),
                username=str(xtream_data["username"]),
                password=str(xtream_data["password"]),
                stream_mode=str(xtream_data.get("stream_mode") or "redirect"),
            )
        except ValueError:
            pass

    m3u_out_data = parsed.get("m3u_output")
    if isinstance(m3u_out_data, dict):
        try:
            db.save_m3u_output_config(m3u_out_data)
        except ValueError:
            pass

    ai_data = parsed.get("ai_match")
    if isinstance(ai_data, dict):
        try:
            db.save_ai_match_config(ai_data)
        except ValueError:
            pass

    get_scheduler().reload()

    return {
        "mode": mode,
        "created": created,
        "updated": updated,
        "deleted": deleted,
        "total_restored": len(created) + len(updated),
        "m3u_sources_restored": restored_m3u,
    }
