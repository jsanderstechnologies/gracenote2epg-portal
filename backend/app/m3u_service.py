"""M3U playlist parsing, multi-profile EPG auto-matching, and combined M3U + XMLTV generation."""

from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse
from xml.sax.saxutils import escape as xml_escape

import requests

from .channel_aliases import (
    CALLSIGN_SUFFIX_RE,
    COUNTRY_PREFIX_RE,
    GENERIC_AFFILIATE_TOKENS,
    NOISE_WORDS_RE,
    callsign_variants as _callsign_variants,
    canonical_keys_for_text,
    clean_channel_name,
    detect_feed_preferences,
    extract_embedded_callsigns,
    is_epg_hd_feed,
    is_epg_west_feed,
    norm_token as _norm_token,
    significant_words,
)
from .database import get_db
from .profiles import profile_paths, validate_profile_id
from .settings import get_settings
from .stalker_service import (
    StalkerClient,
    invalidate_stalker_token,
    normalize_stalker_config,
)
from .xmltv_service import browse_xmltv_channels, channel_number_sort_key

SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s,]+))')

M3U_FETCH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; Gracenote2EPG-Portal/1.4)",
    "Accept": "*/*",
}


def validate_source_id(source_id: str) -> str:
    clean = re.sub(r"[^a-z0-9_-]+", "-", (source_id or "").strip().lower()).strip("-_")
    if not clean or not SOURCE_ID_RE.match(clean):
        raise ValueError(
            "Source ID must start with a lowercase letter or digit and contain only "
            "lowercase letters, digits, hyphens, or underscores (max 48 chars)."
        )
    return clean


def _m3u_storage_dir() -> Path:
    d = get_settings().portal_dir / "m3u"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _m3u_file_path(source_id: str) -> Path:
    validate_source_id(source_id)
    return _m3u_storage_dir() / f"{source_id}.m3u"


def _make_channel_key(tvg_id: str, stream_url: str, name: str) -> str:
    """Stable identifier so re-importing/refreshing preserves user EPG mappings."""
    seed = f"{stream_url.strip()}|{tvg_id.strip().lower()}|{name.strip().lower()}"
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]


def parse_m3u_content(raw_text: str) -> List[Dict[str, Any]]:
    """Parse an M3U/M3U8 playlist into structured channel dicts."""
    if not raw_text or not raw_text.strip():
        raise ValueError("M3U playlist is empty.")

    lines = raw_text.splitlines()
    channels: List[Dict[str, Any]] = []
    pending_extinf: Optional[str] = None
    pending_extras: List[str] = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.upper().startswith("#EXTM3U"):
            continue
        if line.startswith("#EXTINF:"):
            pending_extinf = line
            pending_extras = []
            continue
        if line.startswith("#"):
            # Preserve player hints like #EXTVLCOPT: or #KODIPROP:
            if pending_extinf is not None and (
                line.upper().startswith("#EXTVLCOPT:")
                or line.upper().startswith("#KODIPROP:")
                or line.upper().startswith("#EXTGRP:")
            ):
                pending_extras.append(line)
            continue

        # Non-comment line = stream URL
        stream_url = line
        attrs: Dict[str, str] = {}
        display_name = ""

        if pending_extinf is not None:
            # Split header vs trailing comma display name safely (ignoring commas inside quotes)
            in_quotes = False
            quote_char = ""
            split_idx = -1
            for i, ch in enumerate(pending_extinf):
                if ch in ('"', "'"):
                    if not in_quotes:
                        in_quotes = True
                        quote_char = ch
                    elif ch == quote_char:
                        in_quotes = False
                elif ch == "," and not in_quotes:
                    split_idx = i
                    break

            header_part = pending_extinf[:split_idx] if split_idx != -1 else pending_extinf
            display_name = pending_extinf[split_idx + 1 :].strip() if split_idx != -1 else ""

            for m in ATTR_RE.finditer(header_part):
                k = m.group(1).lower()
                v = m.group(2) if m.group(2) is not None else (
                    m.group(3) if m.group(3) is not None else (m.group(4) or "")
                )
                attrs[k] = v.strip()

        extgrp = ""
        cleaned_extras: List[str] = []
        for ex in pending_extras:
            if ex.upper().startswith("#EXTGRP:"):
                extgrp = ex.split(":", 1)[1].strip()
            else:
                cleaned_extras.append(ex)

        tvg_id = attrs.get("tvg-id") or attrs.get("channel-id") or ""
        tvg_name = attrs.get("tvg-name") or ""
        tvg_logo = attrs.get("tvg-logo") or ""
        tvg_chno = attrs.get("tvg-chno") or attrs.get("channel-number") or attrs.get("ch-number") or ""
        group_title = attrs.get("group-title") or extgrp or ""
        name = display_name or tvg_name or tvg_id or stream_url

        channels.append(
            {
                "channel_key": _make_channel_key(tvg_id, stream_url, name),
                "name": name,
                "tvg_id": tvg_id,
                "tvg_name": tvg_name,
                "tvg_logo": tvg_logo,
                "tvg_chno": tvg_chno,
                "group_title": group_title,
                "stream_url": stream_url,
                "extra_lines": cleaned_extras,
            }
        )
        pending_extinf = None
        pending_extras = []

    if not channels:
        raise ValueError("No channels found in M3U playlist.")
    return channels


def fetch_m3u_from_url(url: str, timeout: int = 20) -> str:
    clean_url = (url or "").strip()
    if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
        raise ValueError("M3U URL must start with http:// or https://")
    resp = requests.get(clean_url, headers=M3U_FETCH_HEADERS, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"M3U URL returned HTTP {resp.status_code}")
    return resp.text


def create_or_update_m3u_source(
    source_id: str,
    name: str,
    source_type: str,
    url: str = "",
    raw_content: Optional[str] = None,
    auto_match: Optional[bool] = None,
) -> Dict[str, Any]:
    clean_id = validate_source_id(source_id)
    if source_type == "url":
        text = fetch_m3u_from_url(url)
    else:
        if not raw_content:
            raise ValueError("M3U content is required for uploaded/pasted playlists.")
        text = raw_content

    parsed = parse_m3u_content(text)
    _m3u_file_path(clean_id).write_text(text, encoding="utf-8")

    db = get_db()
    existing = db.get_m3u_source(clean_id)
    preserved_cfg = dict((existing or {}).get("source_config") or {})
    db.upsert_m3u_source(
        source_id=clean_id,
        name=(name or clean_id).strip(),
        source_type=source_type,
        url=url.strip(),
        enabled=True,
        source_config=preserved_cfg,
    )
    sync_stats = db.sync_m3u_channels(clean_id, parsed)
    should_auto_match = (
        db.get_m3u_output_config().get("auto_match_on_import", True)
        if auto_match is None
        else bool(auto_match)
    )
    auto_match_result = auto_match_m3u_channels(source_id=clean_id) if should_auto_match else None
    source = db.get_m3u_source(clean_id)
    return {"source": source, "sync": sync_stats, "auto_match": auto_match_result}


def create_or_update_stalker_source(
    source_id: str,
    name: str,
    stalker_config: Dict[str, Any],
    auto_match: Optional[bool] = None,
) -> Dict[str, Any]:
    """Connect to a Stalker / Ministra portal, fetch channels, save source, and optionally auto-match EPG."""
    clean_id = validate_source_id(source_id)
    cfg = normalize_stalker_config(stalker_config)

    client = StalkerClient(cfg)
    parsed, meta = client.fetch_channels(clean_id)
    if meta.get("api_endpoint"):
        cfg["api_endpoint"] = meta["api_endpoint"]

    db = get_db()
    existing = db.get_m3u_source(clean_id)
    existing_disabled = ((existing or {}).get("source_config") or {}).get("disabled_groups")
    if isinstance(existing_disabled, list) and existing_disabled:
        cfg["disabled_groups"] = existing_disabled

    db.upsert_m3u_source(
        source_id=clean_id,
        name=(name or clean_id).strip(),
        source_type="stalker",
        url=cfg["portal_url"],
        enabled=True,
        source_config=cfg,
    )
    invalidate_stalker_token(clean_id)
    sync_stats = db.sync_m3u_channels(clean_id, parsed)
    should_auto_match = (
        db.get_m3u_output_config().get("auto_match_on_import", True)
        if auto_match is None
        else bool(auto_match)
    )
    auto_match_result = auto_match_m3u_channels(source_id=clean_id) if should_auto_match else None
    source = db.get_m3u_source(clean_id)
    return {
        "source": source,
        "sync": sync_stats,
        "auto_match": auto_match_result,
        "stalker": meta,
    }


def refresh_m3u_source(source_id: str) -> Dict[str, Any]:
    db = get_db()
    src = db.get_m3u_source(source_id)
    if not src:
        raise FileNotFoundError(f"M3U source '{source_id}' not found")
    if src["source_type"] == "stalker":
        cfg = normalize_stalker_config(src.get("source_config") or {"portal_url": src.get("url", "")})
        client = StalkerClient(cfg)
        parsed, meta = client.fetch_channels(source_id)
        if meta.get("api_endpoint") and meta["api_endpoint"] != cfg.get("api_endpoint"):
            merged_cfg = dict(src.get("source_config") or {})
            merged_cfg.update(cfg)
            merged_cfg["api_endpoint"] = meta["api_endpoint"]
            db.update_m3u_source(source_id, source_config=merged_cfg)
        invalidate_stalker_token(source_id)
        sync_stats = db.sync_m3u_channels(source_id, parsed)
        auto_match_result = None
        if db.get_m3u_output_config().get("auto_match_on_import", True):
            auto_match_result = auto_match_m3u_channels(source_id=source_id)
        return {
            "source": db.get_m3u_source(source_id),
            "sync": sync_stats,
            "auto_match": auto_match_result,
            "stalker": meta,
        }
    if src["source_type"] != "url" or not src.get("url"):
        raise ValueError("Only URL and Stalker sources can be refreshed automatically.")
    text = fetch_m3u_from_url(src["url"])
    parsed = parse_m3u_content(text)
    _m3u_file_path(source_id).write_text(text, encoding="utf-8")
    sync_stats = db.sync_m3u_channels(source_id, parsed)
    auto_match_result = None
    if db.get_m3u_output_config().get("auto_match_on_import", True):
        auto_match_result = auto_match_m3u_channels(source_id=source_id)
    return {
        "source": db.get_m3u_source(source_id),
        "sync": sync_stats,
        "auto_match": auto_match_result,
    }


def delete_m3u_source(source_id: str) -> None:
    db = get_db()
    if not db.delete_m3u_source(source_id):
        raise FileNotFoundError(f"M3U source '{source_id}' not found")
    invalidate_stalker_token(source_id)
    p = _m3u_file_path(source_id)
    if p.exists():
        p.unlink(missing_ok=True)


def get_all_epg_catalog() -> Dict[str, Any]:
    """Return all available EPG channels grouped by profile_id."""
    db = get_db()
    profiles = db.list_profiles()
    catalog: List[Dict[str, Any]] = []
    for prof in profiles:
        pid = prof["id"]
        channels = browse_xmltv_channels(pid)
        catalog.append(
            {
                "profile_id": pid,
                "profile_name": prof["name"],
                "channel_count": len(channels),
                "channels": channels,
            }
        )
    return {"profiles": catalog}


def _norm_chno(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    # Normalize "05.1" -> "5.1", "5.0" -> "5"
    try:
        f = float(s)
        if f.is_integer():
            return str(int(f))
        return str(f)
    except ValueError:
        return s.lstrip("0") or s


GENERIC_LOGO_STEMS = {
    "logo",
    "icon",
    "default",
    "channel",
    "image",
    "img",
    "thumb",
    "noimage",
    "placeholder",
    "tv",
    "live",
}


def extract_logo_asset_id(logo_url: str) -> str:
    """Extract Gracenote / TMS numeric station asset ID from logo URLs (e.g. '.../s10101_h3_aa.png' -> '10101')."""
    raw = (logo_url or "").strip()
    if not raw:
        return ""
    path = unquote(urlparse(raw).path or raw)
    m = re.search(r"/s(\d{4,7})(?:[_.?]|$)", path, flags=re.IGNORECASE)
    if m:
        return m.group(1)
    return ""


def extract_logo_hint(logo_url: str) -> str:
    """Extract a clean channel/station hint from a logo URL filename, ignoring generic names and hashes."""
    raw = (logo_url or "").strip()
    if not raw:
        return ""
    asset_id = extract_logo_asset_id(raw)
    if asset_id:
        return f"s{asset_id}"
    path = unquote(urlparse(raw).path or "").rstrip("/")
    if not path:
        return ""
    fname = path.rsplit("/", 1)[-1]
    stem = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", fname).strip()
    if not stem or len(stem) < 2 or len(stem) > 48:
        return ""
    low = stem.lower()
    if low in GENERIC_LOGO_STEMS or low.isdigit():
        return ""
    # Skip random hex hashes (MD5/SHA1/UUIDs)
    hex_only = re.sub(r"[-_]", "", low)
    if len(hex_only) >= 16 and re.fullmatch(r"[0-9a-f]+", hex_only):
        return ""
    return stem


def extract_tvg_id_parts(tvg_id: str) -> Tuple[List[str], str]:
    """Extract candidate ID tokens and optional embedded channel number from tvg-id.

    Handles formats like '10101.gracenote2epg', 'I206.30303.zap2it.com', 'KGTV.us', 'espn2.hd'.
    """
    tid = (tvg_id or "").strip()
    if not tid:
        return [], ""
    low = tid.lower()
    tokens: List[str] = [low]
    embedded_chno = ""

    # Zap2it / SchedulesDirect format: I<chno>.<station_id>.zap2it.com or I<chno>.<station_id>.schedulesdirect.org
    m_zap = re.match(r"^i(\d+(?:\.\d+)?)\.(\d{4,8})\.", low)
    if m_zap:
        embedded_chno = _norm_chno(m_zap.group(1))
        tokens.append(m_zap.group(2))

    for part in re.split(r"[.\s@:/]+", low):
        part = part.strip()
        if not part or part in ("com", "org", "net", "tv", "us", "ca", "uk", "hd", "sd", "gracenote2epg", "zap2it", "schedulesdirect"):
            continue
        if part not in tokens:
            tokens.append(part)

    return tokens, embedded_chno


def _pick_best_epg_candidate(
    candidates: List[Tuple[str, str, Dict[str, Any]]],
    wants_west: bool,
    wants_east: bool,
    wants_hd: bool,
    preferred_chno: str = "",
    ch_words: Optional[set[str]] = None,
) -> Tuple[str, str]:
    """Select the single best EPG candidate when multiple profiles/feeds match the same key."""
    if len(candidates) == 1:
        return (candidates[0][0], candidates[0][1])

    best_score = -10_000.0
    best_target = (candidates[0][0], candidates[0][1])
    for idx, (pid_c, cid_c, meta_c) in enumerate(candidates):
        score = 0.0
        epg_west = is_epg_west_feed(meta_c)
        epg_hd = is_epg_hd_feed(meta_c)

        # Feed region preference: match West if requested; otherwise prefer East / non-West
        if wants_west:
            score += 4.0 if epg_west else -2.0
        elif wants_east:
            score += 3.0 if not epg_west else -3.0
        else:
            score += 1.5 if not epg_west else -1.0

        # Prefer HD feeds by default (or when channel explicitly mentions HD/FHD/4K)
        if wants_hd:
            score += 1.5 if epg_hd else 0.0
        else:
            score += 0.5 if epg_hd else 0.0

        # Channel number tie-breaker
        if preferred_chno and _norm_chno(meta_c.get("channel_number", "")) == preferred_chno:
            score += 2.0

        # Word overlap tie-breaker (city, affiliate, categories)
        if ch_words:
            epg_bag = set(
                significant_words(
                    " ".join(
                        [
                            meta_c.get("call_sign", ""),
                            meta_c.get("affiliate", ""),
                            *(meta_c.get("display_names") or []),
                            *(meta_c.get("sample_categories") or []),
                            *(meta_c.get("sample_titles") or []),
                        ]
                    )
                )
            )
            score += min(2.0, len(ch_words & epg_bag) * 0.5)

        # Preserve profile priority order on ties
        score -= idx * 0.01

        if score > best_score:
            best_score = score
            best_target = (pid_c, cid_c)

    return best_target


def _build_auto_match_index(target_profiles: List[str]) -> Dict[str, Any]:
    """Build multi-candidate EPG lookup indexes across target profiles in priority order."""
    by_exact_id: Dict[str, Tuple[str, str]] = {}
    by_logo_asset: Dict[str, Tuple[str, str]] = {}
    by_callsign: Dict[str, List[Tuple[str, str, Dict[str, Any]]]] = {}
    by_canonical: Dict[str, List[Tuple[str, str, Dict[str, Any]]]] = {}
    by_name: Dict[str, List[Tuple[str, str, Dict[str, Any]]]] = {}
    by_chno: Dict[str, List[Tuple[str, str, Dict[str, Any]]]] = {}
    epg_word_index: List[Tuple[str, str, Dict[str, Any], set[str], set[str], set[str]]] = []

    for pid in target_profiles:
        for ch in browse_xmltv_channels(pid):
            cid = ch["channel_id"]
            sid = ch["station_id"]
            target = (pid, cid)
            entry = (pid, cid, ch)
            by_exact_id.setdefault(cid.lower(), target)
            by_exact_id.setdefault(sid.lower(), target)

            epg_asset = extract_logo_asset_id(ch.get("icon", ""))
            if epg_asset:
                by_logo_asset.setdefault(epg_asset, target)
                by_exact_id.setdefault(epg_asset, target)

            call_sign = (ch.get("call_sign") or "").strip()
            for cs_tok in _callsign_variants(call_sign):
                if len(cs_tok) >= 2 and cs_tok not in GENERIC_AFFILIATE_TOKENS:
                    by_callsign.setdefault(cs_tok, []).append(entry)

            for ckey in canonical_keys_for_text(call_sign):
                by_canonical.setdefault(ckey, []).append(entry)

            all_dns = [d.strip() for d in (ch.get("display_names") or []) if d and d.strip()]
            for dn in all_dns:
                # Skip bare channel number display-names from name index
                if dn.replace(".", "", 1).replace("-", "", 1).isdigit():
                    continue
                for ckey in canonical_keys_for_text(dn):
                    if entry not in by_canonical.get(ckey, []):
                        by_canonical.setdefault(ckey, []).append(entry)

                for tok in _callsign_variants(dn):
                    if len(tok) >= 2 and tok not in GENERIC_AFFILIATE_TOKENS:
                        by_name.setdefault(tok, []).append(entry)
                # Also index without leading channel number (e.g. "5.1 KGTV" -> "kgtv")
                no_num = re.sub(r"^\s*\d+(?:[.\-]\d+)?\s+", "", dn).strip()
                if no_num and no_num != dn:
                    for tok in _callsign_variants(no_num):
                        if len(tok) >= 2 and tok not in GENERIC_AFFILIATE_TOKENS:
                            by_name.setdefault(tok, []).append(entry)

            # Index non-generic affiliate names (e.g. "Turner Classic Movies", "ESPN", NOT bare "ABC"/"CBS"/"NBC"/"FOX")
            aff = (ch.get("affiliate") or "").strip()
            if aff:
                for ckey in canonical_keys_for_text(aff):
                    if entry not in by_canonical.get(ckey, []):
                        by_canonical.setdefault(ckey, []).append(entry)
                for tok in _callsign_variants(aff):
                    if len(tok) >= 3 and tok not in GENERIC_AFFILIATE_TOKENS:
                        by_name.setdefault(tok, []).append(entry)

            chno = _norm_chno(ch.get("channel_number", ""))
            if chno:
                by_chno.setdefault(chno, []).append(entry)

            # Precompute word sets for safe token-set matching
            name_words = set(
                significant_words(
                    " ".join(
                        [
                            call_sign,
                            aff if aff.lower() not in GENERIC_AFFILIATE_TOKENS else "",
                            *[
                                re.sub(r"^\s*\d+(?:[.\-]\d+)?\s+", "", dn)
                                for dn in all_dns
                                if not dn.replace(".", "", 1).replace("-", "", 1).isdigit()
                            ],
                        ]
                    )
                )
            )
            num_tokens = {w for w in name_words if any(c.isdigit() for c in w)}
            context_words = set(
                significant_words(
                    " ".join(
                        [
                            call_sign,
                            aff,
                            *all_dns,
                            *(ch.get("sample_categories") or []),
                            *(ch.get("sample_titles") or []),
                        ]
                    )
                )
            )
            epg_word_index.append((pid, cid, ch, name_words, num_tokens, context_words))

    return {
        "by_exact_id": by_exact_id,
        "by_logo_asset": by_logo_asset,
        "by_callsign": by_callsign,
        "by_canonical": by_canonical,
        "by_name": by_name,
        "by_chno": by_chno,
        "epg_word_index": epg_word_index,
    }


def _match_channel_against_index(
    ch: Dict[str, Any],
    eff_group: str,
    idx: Dict[str, Any],
    match_by_number: bool = True,
) -> Optional[Tuple[str, str]]:
    """Run the 6-tier matching cascade for one channel against a prebuilt EPG index."""
    by_exact_id = idx["by_exact_id"]
    by_logo_asset = idx["by_logo_asset"]
    by_callsign = idx["by_callsign"]
    by_canonical = idx["by_canonical"]
    by_name = idx["by_name"]
    by_chno = idx["by_chno"]
    epg_word_index = idx["epg_word_index"]

    found: Optional[Tuple[str, str]] = None
    raw_name = (ch.get("custom_name") or ch.get("name") or "").strip()
    tvg_name = (ch.get("tvg_name") or "").strip()
    tvg_id = (ch.get("tvg_id") or "").strip()
    logo_hint = extract_logo_hint(ch.get("custom_logo") or ch.get("tvg_logo") or "")
    if logo_hint.startswith("s") and logo_hint[1:].isdigit():
        logo_hint = ""  # checked as numeric asset ID in Tier 2

    wants_west, wants_east, wants_hd = detect_feed_preferences(f"{raw_name} {tvg_name} {eff_group}")
    tid_tokens, tid_chno = extract_tvg_id_parts(tvg_id)
    pref_chno = _norm_chno(ch.get("custom_chno") or ch.get("tvg_chno") or tid_chno or "")
    ch_words = set(significant_words(f"{raw_name} {tvg_name} {logo_hint} {eff_group}"))

    # 1. Exact tvg-id / Zap2it station ID match
    for tok in tid_tokens:
        if tok in by_exact_id:
            found = by_exact_id[tok]
            break

    # 2. Exact Gracenote/TMS logo asset ID match (e.g. s10101_h3_aa.png -> station 10101)
    if not found:
        for logo_val in (ch.get("custom_logo"), ch.get("tvg_logo")):
            asset_id = extract_logo_asset_id(logo_val or "")
            if asset_id and asset_id in by_logo_asset:
                found = by_logo_asset[asset_id]
                break
            if asset_id and asset_id in by_exact_id:
                found = by_exact_id[asset_id]
                break

    # 3. Embedded 4-letter broadcast callsigns (e.g. "US: ABC 10 KAKE Wichita", "CBS 12 WRDW")
    if not found:
        for field_val in (raw_name, ch.get("name"), tvg_name, tvg_id, logo_hint):
            if not field_val:
                continue
            for cs in extract_embedded_callsigns(field_val):
                cs_low = cs.lower()
                if cs_low in by_callsign:
                    found = _pick_best_epg_candidate(
                        by_callsign[cs_low], wants_west, wants_east, wants_hd, pref_chno, ch_words
                    )
                    break
            if found:
                break

    # 4. Exact callsign, canonical TV alias (150+ networks), or exact display-name match
    if not found:
        for candidate in (
            ch.get("custom_name"),
            ch.get("name"),
            tvg_name,
            tvg_id,
            logo_hint,
        ):
            if not candidate:
                continue
            # 4a. Canonical alias match (e.g. "US: Fox News FHD" -> FNCHD, "Animal Planet" -> APLHD)
            for ckey in canonical_keys_for_text(candidate):
                if ckey in by_canonical:
                    found = _pick_best_epg_candidate(
                        by_canonical[ckey], wants_west, wants_east, wants_hd, pref_chno, ch_words
                    )
                    break
            if found:
                break

            # 4b. Direct callsign / non-generic display-name variants
            cleaned = clean_channel_name(candidate)
            cands = [cleaned]
            no_num = re.sub(r"^\s*\d+(?:[.\-]\d+)?\s+", "", cleaned).strip()
            if no_num and no_num != cleaned:
                cands.append(no_num)
            for paren in re.findall(r"[\(\[]([^\)\]]+)[\)\]]", candidate):
                cands.append(paren)

            for c_str in cands:
                for tok in _callsign_variants(c_str):
                    if len(tok) < 2 or tok in GENERIC_AFFILIATE_TOKENS:
                        continue
                    if tok in by_callsign:
                        found = _pick_best_epg_candidate(
                            by_callsign[tok], wants_west, wants_east, wants_hd, pref_chno, ch_words
                        )
                        break
                    if tok in by_name:
                        found = _pick_best_epg_candidate(
                            by_name[tok], wants_west, wants_east, wants_hd, pref_chno, ch_words
                        )
                        break
                if found:
                    break
            if found:
                break

    # 5. Safe multi-word token-set match (strict number parity so ESPN != ESPN 2 and HBO != HBO 2)
    if not found:
        name_only_words = set(significant_words(f"{raw_name} {tvg_name}")) - GENERIC_AFFILIATE_TOKENS
        if len(name_only_words) >= 2:
            ch_nums = {w for w in significant_words(f"{raw_name} {tvg_name}") if any(c.isdigit() for c in w)}
            scored_fuzzy: List[Tuple[float, Tuple[str, str, Dict[str, Any]]]] = []
            for pid_e, cid_e, meta_e, e_words, e_nums, _ in epg_word_index:
                e_non_gen = e_words - GENERIC_AFFILIATE_TOKENS
                if not e_non_gen:
                    continue
                if ch_nums != e_nums and (ch_nums or e_nums):
                    continue
                inter = name_only_words & e_non_gen
                if len(inter) < 2:
                    continue
                dice = (2.0 * len(inter)) / (len(name_only_words) + len(e_non_gen))
                if dice >= 0.85:
                    scored_fuzzy.append((dice, (pid_e, cid_e, meta_e)))
            if scored_fuzzy:
                max_dice = max(s for s, _ in scored_fuzzy)
                top_entries = [e for s, e in scored_fuzzy if s >= max_dice - 0.02]
                found = _pick_best_epg_candidate(
                    top_entries, wants_west, wants_east, wants_hd, pref_chno, ch_words
                )

    # 6. Safe channel number fallback (custom_chno / tvg_chno / embedded Zap2it tvg-id chno)
    if not found and match_by_number and pref_chno and pref_chno in by_chno:
        cno_candidates = by_chno[pref_chno]
        is_subchannel = "." in pref_chno or "-" in pref_chno
        is_zap2it_num = bool(tid_chno)
        is_generic_name = (
            not raw_name
            or bool(re.fullmatch(r"(?:ch(?:annel)?|feed|stream)?\s*\d+(?:[.\-]\d+)?", raw_name, re.IGNORECASE))
        )
        if is_subchannel or is_zap2it_num or is_generic_name:
            found = _pick_best_epg_candidate(
                cno_candidates, wants_west, wants_east, wants_hd, pref_chno, ch_words
            )
        else:
            ch_bag = set(significant_words(f"{raw_name} {tvg_name} {logo_hint} {eff_group}"))
            compatible: List[Tuple[str, str, Dict[str, Any]]] = []
            for pid_c, cid_c, meta_c in cno_candidates:
                epg_bag = set(
                    significant_words(
                        " ".join(
                            [
                                meta_c.get("call_sign", ""),
                                meta_c.get("affiliate", ""),
                                *(meta_c.get("display_names") or []),
                                *(meta_c.get("sample_categories") or []),
                            ]
                        )
                    )
                )
                if ch_bag & epg_bag:
                    compatible.append((pid_c, cid_c, meta_c))
            if compatible:
                found = _pick_best_epg_candidate(
                    compatible, wants_west, wants_east, wants_hd, pref_chno, ch_words
                )

    return found


def auto_match_single_channel(
    channel_id: int,
    profile_ids: Optional[List[str]] = None,
    match_by_number: bool = True,
) -> Optional[Tuple[str, str]]:
    """Find the best EPG (profile_id, channel_id) match for a single M3U/Stalker channel."""
    db = get_db()
    ch = db.get_m3u_channel(channel_id)
    if not ch:
        return None
    all_profiles = [p["id"] for p in db.list_profiles()]
    target_profiles = [pid for pid in (profile_ids or all_profiles) if pid in all_profiles]
    if not target_profiles:
        return None
    eff_group = (
        (ch.get("custom_group") or "").strip()
        or (ch.get("group_title") or "").strip()
        or "Uncategorized"
    )
    idx = _build_auto_match_index(target_profiles)
    return _match_channel_against_index(ch, eff_group, idx, match_by_number=match_by_number)


def auto_match_m3u_channels(
    source_id: Optional[str] = None,
    profile_ids: Optional[List[str]] = None,
    match_by_number: bool = True,
    overwrite_existing: bool = False,
    groups: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Automatically match M3U/Stalker channels in enabled groups using all available fields & TV aliases."""
    db = get_db()
    all_profiles = [p["id"] for p in db.list_profiles()]
    target_profiles = [pid for pid in (profile_ids or all_profiles) if pid in all_profiles]

    idx = _build_auto_match_index(target_profiles)

    # Track per-source disabled groups so auto-match NEVER matches disabled groups
    disabled_groups_by_source: Dict[str, set[str]] = {}
    for src in db.list_m3u_sources():
        d_list = (src.get("source_config") or {}).get("disabled_groups") or []
        disabled_groups_by_source[src["id"]] = {
            str(g).strip() for g in d_list if str(g).strip()
        }

    group_filter_set = {g.strip() for g in (groups or []) if g and g.strip()}

    # Scan all channels from enabled sources in enabled groups (unmapped channels start disabled
    # until an EPG is assigned, so we filter by disabled_groups rather than channel.enabled).
    channels = db.list_m3u_channels(
        source_id=source_id,
        only_enabled_sources=True,
        only_enabled_channels=False,
    )
    matched = 0
    already_mapped = 0
    unmatched = 0
    total_scanned = 0
    scanned_groups: set[str] = set()

    for ch in channels:
        eff_group = (
            (ch.get("custom_group") or "").strip()
            or (ch.get("group_title") or "").strip()
            or "Uncategorized"
        )
        if eff_group in disabled_groups_by_source.get(ch["source_id"], set()):
            continue
        if group_filter_set and eff_group not in group_filter_set:
            continue

        total_scanned += 1
        scanned_groups.add(eff_group)

        if not overwrite_existing and ch.get("epg_profile_id") and ch.get("epg_channel_id"):
            already_mapped += 1
            continue

        found = _match_channel_against_index(ch, eff_group, idx, match_by_number=match_by_number)
        if found:
            db.update_m3u_channel(
                ch["id"],
                {"epg_profile_id": found[0], "epg_channel_id": found[1]},
            )
            matched += 1
        else:
            unmatched += 1

    return {
        "matched": matched,
        "already_mapped": already_mapped,
        "unmatched": unmatched,
        "total_scanned": total_scanned,
        "enabled_groups_scanned": len(scanned_groups),
    }


def combined_channel_id(profile_id: str, epg_channel_id: str) -> str:
    """Collision-free XMLTV channel ID shared between /playlist.m3u and /xmltv/combined.xml."""
    return f"{profile_id}.{epg_channel_id}"


def _sort_m3u_output_channels(channels: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def _key(ch: Dict[str, Any]):
        chno = (ch.get("custom_chno") or ch.get("tvg_chno") or "").strip()
        return (
            channel_number_sort_key(chno),
            (ch.get("custom_name") or ch.get("name") or "").lower(),
            ch.get("sort_order", 0),
            ch.get("id", 0),
        )

    return sorted(channels, key=_key)


def sort_m3u_channels_by_number(channels: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Order M3U channels naturally by effective output channel number.

    Uses custom_chno > mapped EPG channel_number (when use_epg_channel_number is enabled) > tvg_chno.
    Unnumbered channels appear after numbered channels ordered by display name and playlist order.
    """
    if not channels:
        return []
    db = get_db()
    out_cfg = db.get_m3u_output_config()
    epg_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    if out_cfg.get("use_epg_channel_number"):
        ref_profiles = {
            c["epg_profile_id"] for c in channels if c.get("epg_profile_id") and c.get("epg_channel_id")
        }
        if ref_profiles:
            epg_map = _epg_meta_lookup(ref_profiles)

    def _key(ch: Dict[str, Any]):
        if (ch.get("custom_chno") or "").strip():
            eff_chno = ch["custom_chno"].strip()
        else:
            pid = ch.get("epg_profile_id")
            ecid = (ch.get("epg_channel_id") or "").strip()
            epg_meta = epg_map.get((pid, ecid)) if (pid and ecid) else None
            if out_cfg.get("use_epg_channel_number") and epg_meta and epg_meta.get("channel_number"):
                eff_chno = str(epg_meta["channel_number"]).strip()
            else:
                eff_chno = (ch.get("tvg_chno") or "").strip()
        return (
            channel_number_sort_key(eff_chno),
            (ch.get("custom_name") or ch.get("name") or "").lower(),
            ch.get("sort_order", 0),
            ch.get("id", 0),
        )

    return sorted(channels, key=_key)


def _escape_m3u_attr(value: str) -> str:
    return (value or "").replace('"', "'").replace("\r", " ").replace("\n", " ").strip()


def _epg_meta_lookup(profile_ids: set[str]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    meta: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for pid in profile_ids:
        for ch in browse_xmltv_channels(pid):
            meta[(pid, ch["channel_id"])] = ch
    return meta


def format_epg_channel_name(epg_meta: Dict[str, Any], style: str = "clean") -> str:
    """Derive a clean display name from EPG channel metadata."""
    primary = (epg_meta.get("primary_name") or "").strip()
    call_sign = (epg_meta.get("call_sign") or "").strip()
    ch_num = (epg_meta.get("channel_number") or "").strip()
    display_names = [d.strip() for d in (epg_meta.get("display_names") or []) if d and d.strip()]

    if style == "primary":
        return primary or call_sign or epg_meta.get("channel_id", "")
    if style == "callsign":
        return call_sign or primary or epg_meta.get("channel_id", "")

    # "clean": remove duplicate leading channel number; include affiliate if distinct
    base = call_sign
    if not base and primary:
        base = re.sub(rf"^{re.escape(ch_num)}\s+", "", primary).strip() if ch_num else primary
    if not base:
        base = primary or epg_meta.get("channel_id", "")

    # Look for affiliate name (gracenote2epg writes [num+callsign, affiliate, callsign, num])
    affiliate = ""
    for dn in display_names:
        if dn == ch_num or dn == primary or dn.lower() == base.lower():
            continue
        if dn.replace(".", "", 1).isdigit():
            continue
        affiliate = dn
        break

    if affiliate and affiliate.lower() not in base.lower() and base.lower() not in affiliate.lower():
        return f"{base} ({affiliate})"
    return base


def resolve_output_channels() -> List[Dict[str, Any]]:
    """Return enabled M3U channels filtered & enriched according to M3U Output Settings.

    - When `only_mapped_channels` is True (default), ONLY channels matched to an
      existing channel in their linked EPG profile's xmltv.xml are included.
    - When `use_epg_channel_number` / `use_epg_channel_name` / `use_epg_logo`
      are True (default), EPG metadata populates the output channel number, name,
      and logo unless the user entered an explicit manual override on the channel.
    """
    db = get_db()
    out_cfg = db.get_m3u_output_config()
    raw_channels = db.list_m3u_channels(only_enabled_sources=True, only_enabled_channels=True)

    referenced_profiles = {
        c["epg_profile_id"] for c in raw_channels if c.get("epg_profile_id") and c.get("epg_channel_id")
    }
    epg_map = _epg_meta_lookup(referenced_profiles)

    resolved: List[Dict[str, Any]] = []
    for ch in raw_channels:
        pid = ch.get("epg_profile_id")
        epg_cid = (ch.get("epg_channel_id") or "").strip()
        epg_meta = epg_map.get((pid, epg_cid)) if (pid and epg_cid) else None

        if out_cfg["only_mapped_channels"] and epg_meta is None:
            continue

        tvg_id = combined_channel_id(pid, epg_cid) if (pid and epg_cid and epg_meta is not None) else (
            combined_channel_id(pid, epg_cid) if (pid and epg_cid) else (ch.get("tvg_id") or "")
        )

        # Effective channel number: manual override > EPG chno (if enabled) > M3U chno
        if (ch.get("custom_chno") or "").strip():
            eff_chno = ch["custom_chno"].strip()
        elif out_cfg["use_epg_channel_number"] and epg_meta and epg_meta.get("channel_number"):
            eff_chno = str(epg_meta["channel_number"]).strip()
        else:
            eff_chno = (ch.get("tvg_chno") or "").strip()

        # Effective channel name: manual override > EPG name (if enabled) > M3U name
        if (ch.get("custom_name") or "").strip():
            eff_name = ch["custom_name"].strip()
        elif out_cfg["use_epg_channel_name"] and epg_meta:
            eff_name = format_epg_channel_name(epg_meta, style=out_cfg["epg_name_style"])
        else:
            eff_name = (ch.get("name") or f"Channel {ch['id']}").strip()

        # Effective logo: manual override > EPG icon (if enabled) > M3U logo
        if (ch.get("custom_logo") or "").strip():
            eff_logo = ch["custom_logo"].strip()
        elif out_cfg["use_epg_logo"] and epg_meta and epg_meta.get("icon"):
            eff_logo = str(epg_meta["icon"]).strip()
        else:
            eff_logo = (ch.get("tvg_logo") or (epg_meta.get("icon") if epg_meta else "") or "").strip()

        eff_group = (
            ch.get("custom_group") or ch.get("group_title") or ch.get("source_name") or "Uncategorized"
        ).strip()

        item = dict(ch)
        item["effective_tvg_id"] = tvg_id
        item["effective_chno"] = eff_chno
        item["effective_name"] = eff_name
        item["effective_logo"] = eff_logo
        item["effective_group"] = eff_group
        item["epg_meta"] = epg_meta
        resolved.append(item)

    def _sort_resolved(c: Dict[str, Any]):
        return (
            channel_number_sort_key(c.get("effective_chno")),
            c.get("effective_name", "").lower(),
            c.get("id", 0),
        )

    resolved.sort(key=_sort_resolved)
    return resolved


def get_combined_summary() -> Dict[str, Any]:
    db = get_db()
    sources = db.list_m3u_sources()
    disabled_by_source: Dict[str, set[str]] = {}
    for src in sources:
        d_list = (src.get("source_config") or {}).get("disabled_groups") or []
        disabled_by_source[src["id"]] = {str(g).strip() for g in d_list if str(g).strip()}

    all_source_channels = db.list_m3u_channels(only_enabled_sources=True, only_enabled_channels=False)
    enabled_channels = [c for c in all_source_channels if c["enabled"]]
    mapped_channels = [
        c for c in enabled_channels if c.get("epg_profile_id") and c.get("epg_channel_id")
    ]
    unmapped_count = 0
    for c in all_source_channels:
        if c.get("epg_profile_id") and c.get("epg_channel_id"):
            continue
        eff_grp = (
            (c.get("custom_group") or "").strip()
            or (c.get("group_title") or "").strip()
            or "Uncategorized"
        )
        if eff_grp in disabled_by_source.get(c["source_id"], set()):
            continue
        unmapped_count += 1
    output_channels = resolve_output_channels()
    linked_profiles = sorted({c["epg_profile_id"] for c in mapped_channels if c.get("epg_profile_id")})
    return {
        "sources_count": len(sources),
        "enabled_sources_count": sum(1 for s in sources if s["enabled"]),
        "enabled_channels_count": len(enabled_channels),
        "mapped_channels_count": len(mapped_channels),
        "unmapped_channels_count": unmapped_count,
        "output_channels_count": len(output_channels),
        "linked_profiles": linked_profiles,
        "output_config": db.get_m3u_output_config(),
    }


def generate_combined_m3u(
    epg_url: str = "",
    base_url: str = "",
    api_key: str = "",
    xtream_creds: Optional[Tuple[str, str]] = None,
) -> str:
    """Build custom combined M3U playlist using resolved EPG filtering & metadata."""
    channels = resolve_output_channels()
    clean_base = (base_url or "").rstrip("/")

    header = (
        f'#EXTM3U url-tvg="{_escape_m3u_attr(epg_url)}" x-tvg-url="{_escape_m3u_attr(epg_url)}"'
        if epg_url
        else "#EXTM3U"
    )
    lines = [header]

    for ch in channels:
        tvg_id = ch["effective_tvg_id"]
        name = ch["effective_name"]
        chno = ch["effective_chno"]
        group = ch["effective_group"]
        logo = ch["effective_logo"]

        attr_parts = []
        if tvg_id:
            attr_parts.append(f'tvg-id="{_escape_m3u_attr(tvg_id)}"')
        if name:
            attr_parts.append(f'tvg-name="{_escape_m3u_attr(name)}"')
        if chno:
            attr_parts.append(f'tvg-chno="{_escape_m3u_attr(chno)}"')
            attr_parts.append(f'channel-number="{_escape_m3u_attr(chno)}"')
        if logo:
            attr_parts.append(f'tvg-logo="{_escape_m3u_attr(logo)}"')
        if group:
            attr_parts.append(f'group-title="{_escape_m3u_attr(group)}"')

        attr_str = (" " + " ".join(attr_parts)) if attr_parts else ""
        lines.append(f"#EXTINF:-1{attr_str},{name}")
        for extra in ch.get("extra_lines") or []:
            if extra.strip():
                lines.append(extra.strip())

        stream_url = ch["stream_url"]
        if stream_url.startswith("stalker://"):
            if xtream_creds:
                u, p = xtream_creds
                stream_url = f"{clean_base}/live/{u}/{p}/{ch['id']}.ts"
            else:
                suffix = f"?key={api_key}" if api_key else ""
                stream_url = f"{clean_base}/stalker/play/{ch['id']}.ts{suffix}"
        lines.append(stream_url)

    return "\n".join(lines) + "\n"


_COMBINED_XMLTV_CACHE: Dict[str, Tuple[str, bytes]] = {}
_COMBINED_XMLTV_LOCK = threading.Lock()


def _combined_xmltv_fingerprint(scope: str, mapped_channels: List[Dict[str, Any]], use_all: bool) -> str:
    """Compute a fast cache key from involved xmltv.xml mtime/sizes + M3U mapping state."""
    db = get_db()
    parts: List[str] = [
        scope,
        "all" if use_all else "mapped",
        json.dumps(db.get_m3u_output_config(), sort_keys=True),
    ]
    if use_all:
        profile_ids = [p["id"] for p in db.list_profiles()]
    else:
        profile_ids = sorted({c["epg_profile_id"] for c in mapped_channels if c.get("epg_profile_id")})
        for c in mapped_channels:
            parts.append(
                f"{c['id']}:{c.get('epg_profile_id')}:{c.get('epg_channel_id')}:{c.get('custom_name')}:{c.get('custom_chno')}:{c.get('custom_logo')}:{c.get('updated_at')}"
            )
    for pid in profile_ids:
        try:
            xml_path = profile_paths(pid)["xmltv_file"]
            if xml_path.exists():
                st = xml_path.stat()
                parts.append(f"f:{pid}:{st.st_mtime_ns}:{st.st_size}")
            else:
                parts.append(f"f:{pid}:missing")
        except ValueError:
            continue
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def generate_combined_xmltv(scope: str = "mapped") -> bytes:
    """Build combined XMLTV guide matching mapped M3U channels (or merging all profiles).

    Cached in memory by constituent xmltv.xml mtimes + mapping fingerprint so
    repeated client refreshes complete in milliseconds.
    """
    db = get_db()
    out_cfg = db.get_m3u_output_config()
    enabled_channels = db.list_m3u_channels(only_enabled_sources=True, only_enabled_channels=True)
    mapped_channels = [
        c for c in enabled_channels if c.get("epg_profile_id") and c.get("epg_channel_id")
    ]

    use_all = (
        scope == "all"
        or len(enabled_channels) == 0
        or (not out_cfg["only_mapped_channels"] and len(mapped_channels) == 0)
    )
    cache_key = "all" if use_all else "mapped"
    fp = _combined_xmltv_fingerprint(scope, mapped_channels, use_all)

    cached = _COMBINED_XMLTV_CACHE.get(cache_key)
    if cached and cached[0] == fp:
        return cached[1]

    with _COMBINED_XMLTV_LOCK:
        cached = _COMBINED_XMLTV_CACHE.get(cache_key)
        if cached and cached[0] == fp:
            return cached[1]

        buf = io.BytesIO()
        buf.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
        buf.write(b'<tv generator-info-name="gracenote2epg-portal-combined">\n')

        def _elem_chno(elem: ET.Element) -> str:
            dns = [(d.text or "").strip() for d in elem.findall("display-name") if (d.text or "").strip()]
            for dn in dns:
                if re.match(r"^\d+(?:[.\-]\d+)?$", dn):
                    return dn
            for dn in dns:
                m_num = re.match(r"^(\d+(?:[.\-]\d+)?)\s+", dn)
                if m_num:
                    return m_num.group(1)
            return ""

        if use_all:
            # Merge every profile that has an xmltv.xml
            profiles = db.list_profiles()
            channel_chunks: List[Tuple[Any, bytes]] = []
            prog_chunks: List[bytes] = []

            for prof in profiles:
                pid = prof["id"]
                xml_path = profile_paths(pid)["xmltv_file"]
                if not xml_path.exists():
                    continue
                try:
                    root = None
                    for event, elem in ET.iterparse(str(xml_path), events=("start", "end")):
                        if event == "start":
                            if root is None:
                                root = elem
                            continue
                        if elem.tag == "channel":
                            orig_id = elem.attrib.get("id", "")
                            new_id = combined_channel_id(pid, orig_id)
                            elem.attrib["id"] = new_id
                            skey = (channel_number_sort_key(_elem_chno(elem)), new_id.lower())
                            channel_chunks.append((skey, ET.tostring(elem, encoding="utf-8")))
                            elem.clear()
                            if root is not None:
                                root.clear()
                        elif elem.tag == "programme":
                            orig_ch = elem.attrib.get("channel", "")
                            elem.attrib["channel"] = combined_channel_id(pid, orig_ch)
                            prog_chunks.append(ET.tostring(elem, encoding="utf-8"))
                            elem.clear()
                            if root is not None:
                                root.clear()
                except ET.ParseError:
                    continue

            channel_chunks.sort(key=lambda pair: pair[0])
            for _, chunk in channel_chunks:
                buf.write(b"  ")
                buf.write(chunk)
                buf.write(b"\n")
            for chunk in prog_chunks:
                buf.write(b"  ")
                buf.write(chunk)
                buf.write(b"\n")
        else:
            # Collect unique (profile_id, epg_channel_id) pairs + preferred M3U display overrides
            wanted_by_profile: Dict[str, Dict[str, Dict[str, Any]]] = {}
            for ch in sort_m3u_channels_by_number(mapped_channels):
                pid = ch["epg_profile_id"]
                ecid = ch["epg_channel_id"]
                wanted_by_profile.setdefault(pid, {}).setdefault(ecid, ch)

            channel_chunks = []
            prog_chunks = []

            for pid, wanted_map in wanted_by_profile.items():
                try:
                    validate_profile_id(pid)
                    xml_path = profile_paths(pid)["xmltv_file"]
                except ValueError:
                    continue
                if not xml_path.exists():
                    continue

                try:
                    root = None
                    for event, elem in ET.iterparse(str(xml_path), events=("start", "end")):
                        if event == "start":
                            if root is None:
                                root = elem
                            continue
                        if elem.tag == "channel":
                            orig_id = elem.attrib.get("id", "")
                            if orig_id in wanted_map:
                                m3u_ch = wanted_map[orig_id]
                                new_id = combined_channel_id(pid, orig_id)
                                elem.attrib["id"] = new_id

                                custom_name = (m3u_ch.get("custom_name") or "").strip()
                                custom_chno = (m3u_ch.get("custom_chno") or "").strip()
                                epg_chno = _elem_chno(elem)
                                eff_chno = (
                                    custom_chno
                                    or (epg_chno if out_cfg.get("use_epg_channel_number") else "")
                                    or (m3u_ch.get("tvg_chno") or "").strip()
                                    or epg_chno
                                )
                                if custom_name:
                                    dn = ET.Element("display-name")
                                    dn.text = custom_name
                                    elem.insert(0, dn)
                                if custom_chno:
                                    dn_no = ET.Element("display-name")
                                    dn_no.text = custom_chno
                                    elem.append(dn_no)
                                custom_logo = (m3u_ch.get("custom_logo") or m3u_ch.get("tvg_logo") or "").strip()
                                if custom_logo and elem.find("icon") is None:
                                    ic = ET.Element("icon")
                                    ic.attrib["src"] = custom_logo
                                    elem.append(ic)

                                skey = (
                                    channel_number_sort_key(eff_chno),
                                    (custom_name or m3u_ch.get("name") or "").lower(),
                                    new_id.lower(),
                                )
                                channel_chunks.append((skey, ET.tostring(elem, encoding="utf-8")))
                            elem.clear()
                            if root is not None:
                                root.clear()
                        elif elem.tag == "programme":
                            orig_ch = elem.attrib.get("channel", "")
                            if orig_ch in wanted_map:
                                elem.attrib["channel"] = combined_channel_id(pid, orig_ch)
                                prog_chunks.append(ET.tostring(elem, encoding="utf-8"))
                            elem.clear()
                            if root is not None:
                                root.clear()
                except ET.ParseError:
                    continue

            channel_chunks.sort(key=lambda pair: pair[0])
            for _, chunk in channel_chunks:
                buf.write(b"  ")
                buf.write(chunk)
                buf.write(b"\n")
            for chunk in prog_chunks:
                buf.write(b"  ")
                buf.write(chunk)
                buf.write(b"\n")

        buf.write(b"</tv>\n")
        result = buf.getvalue()
        _COMBINED_XMLTV_CACHE[cache_key] = (fp, result)
        return result
