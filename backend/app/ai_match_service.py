"""AI-assisted EPG channel matching service (Gemini, xAI Grok, OpenAI, and local OpenAI-compatible/Ollama)."""

from __future__ import annotations

import difflib
import json
import math
import re
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from .channel_aliases import (
    CANONICAL_TO_TOKENS,
    COUNTRY_PREFIX_RE,
    GENERIC_AFFILIATE_TOKENS,
    NOISE_WORDS_RE,
    canonical_keys_for_text,
    clean_channel_name,
    detect_feed_preferences,
    extract_acronym,
    extract_embedded_callsigns,
    is_epg_hd_feed,
    is_epg_west_feed,
    significant_words,
)
from .database import get_db
from .m3u_service import (
    _callsign_variants,
    _norm_chno,
    auto_match_single_channel,
    extract_logo_asset_id,
    extract_logo_hint,
    extract_tvg_id_parts,
    format_epg_channel_name,
)
from .profiles import read_config
from .xmltv_service import browse_xmltv_channels

ALIAS_EXPANSIONS: Dict[str, Tuple[str, ...]] = {
    "tcm": ("turner", "classic", "movies"),
    "fs1": ("fox", "sports", "1"),
    "fs2": ("fox", "sports", "2"),
    "hmm": ("hallmark", "mystery", "movies"),
    "syfy": ("scifi", "sci", "fi"),
    "scifi": ("syfy",),
    "id": ("investigation", "discovery"),
    "hgtv": ("home", "garden"),
    "natgeo": ("national", "geographic"),
    "ngc": ("national", "geographic"),
    "fxm": ("fx", "movie"),
    "cnni": ("cnn", "international"),
    "nfl": ("nfl", "network"),
    "mlb": ("mlb", "network"),
    "nba": ("nba", "tv"),
    "nhl": ("nhl", "network"),
    "a&e": ("aetv", "arts", "entertainment"),
    "aetv": ("a&e", "ae"),
    "own": ("oprah", "winfrey"),
    "cc": ("comedy", "central"),
    "bbca": ("bbc", "america"),
    "espn2": ("espn", "2"),
    "espnu": ("espn", "u"),
    "espnews": ("espn", "news"),
    "sec": ("sec", "network"),
    "acc": ("acc", "network"),
    "btn": ("big", "ten"),
    "cbssn": ("cbs", "sports", "network"),
    "nbcsn": ("nbc", "sports"),
    "paramount": ("par", "paramount", "network"),
    "hallmark": ("hall", "hallmark"),
    "lifetime": ("life", "lifetime"),
    "lmn": ("lifetime", "movie"),
    "bravo": ("bravo",),
    "msnbc": ("msnbc",),
    "cnbc": ("cnbc",),
    "foxbusiness": ("fbn", "fox", "business"),
    "fbn": ("fox", "business"),
    "foxnews": ("fnc", "fox", "news"),
    "fnc": ("fox", "news"),
}

NETWORK_HINTS = {
    "abc",
    "cbs",
    "nbc",
    "fox",
    "cw",
    "pbs",
    "ion",
    "my",
    "univision",
    "telemundo",
    "espn",
    "hbo",
    "showtime",
    "starz",
    "cinemax",
    "amc",
    "tnt",
    "tbs",
    "usa",
    "cnn",
    "msnbc",
    "cnbc",
    "discovery",
    "history",
    "hgtv",
    "food",
    "bravo",
    "fx",
    "fxx",
    "syfy",
    "lifetime",
    "hallmark",
    "disney",
    "nickelodeon",
    "nick",
    "cartoon",
    "mtv",
    "vh1",
    "bet",
    "cmt",
    "tlc",
    "trutv",
    "tcm",
    "nfl",
    "nba",
    "mlb",
    "nhl",
    "golf",
    "tennis",
}


class AiMatchError(RuntimeError):
    """Raised when an AI provider call fails or is misconfigured."""


def _tokenize_words(text: str) -> List[str]:
    s = clean_channel_name(text)
    s = NOISE_WORDS_RE.sub(" ", s.lower())
    raw_words = re.findall(r"[a-z0-9&]+", s)
    expanded: List[str] = []
    for w in raw_words:
        expanded.append(w)
        if w in ALIAS_EXPANSIONS:
            expanded.extend(ALIAS_EXPANSIONS[w])
    # Also expand any canonical alias tokens so e.g. "Animal Planet" includes "apl" & "Fox News" includes "fnc"
    for ckey in canonical_keys_for_text(text):
        for tok in CANONICAL_TO_TOKENS.get(ckey, ()):
            if tok not in expanded:
                expanded.append(tok)
    return expanded


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    cleaned = (raw_text or "").strip()
    if not cleaned:
        raise AiMatchError("AI provider returned an empty response.")
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise AiMatchError(f"AI provider did not return valid JSON (got: {cleaned[:180]})")


RETRYABLE_HTTP_STATUSES = {429, 500, 502, 503, 504}
GEMINI_FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash")


def _retry_sleep_seconds(resp: Optional[requests.Response], attempt: int) -> float:
    if resp is not None:
        ra = resp.headers.get("Retry-After")
        if ra:
            try:
                return max(0.5, min(float(ra), 15.0))
            except ValueError:
                pass
    return min(1.5 * (2**attempt), 8.0)


def _post_with_retry(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    json_payload: Dict[str, Any],
    timeout: int = 60,
    max_attempts: int = 4,
    log_cb: Optional[Callable[[str, str], None]] = None,
    label: str = "AI",
) -> requests.Response:
    """POST with exponential backoff on transient 429/5xx spikes."""
    last_resp: Optional[requests.Response] = None
    last_exc: Optional[Exception] = None
    for attempt in range(max_attempts):
        try:
            resp = requests.post(
                url,
                params=params,
                headers=headers,
                json=json_payload,
                timeout=timeout,
            )
            last_resp = resp
            if resp.status_code not in RETRYABLE_HTTP_STATUSES:
                return resp
            if attempt < max_attempts - 1:
                delay = _retry_sleep_seconds(resp, attempt)
                if log_cb:
                    log_cb(
                        "warn",
                        f"{label}: HTTP {resp.status_code} (temporary spike) — retrying in {delay:.1f}s (attempt {attempt + 2}/{max_attempts})…",
                    )
                time.sleep(delay)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < max_attempts - 1:
                delay = min(1.5 * (2**attempt), 6.0)
                if log_cb:
                    log_cb(
                        "warn",
                        f"{label}: network error ({exc}) — retrying in {delay:.1f}s…",
                    )
                time.sleep(delay)
    if last_resp is not None:
        return last_resp
    raise AiMatchError(f"AI network request failed after {max_attempts} attempts: {last_exc}")


def _call_llm_json(
    cfg: Dict[str, Any],
    system_prompt: str,
    user_prompt: str,
    timeout: int = 60,
    log_cb: Optional[Callable[[str, str], None]] = None,
) -> Dict[str, Any]:
    """Call Gemini, OpenAI, or an OpenAI-compatible endpoint with automatic 503/429 retry."""
    provider = cfg.get("provider", "gemini")
    api_key = (cfg.get("api_key") or "").strip()
    model = (cfg.get("model") or "").strip()
    base_url = (cfg.get("base_url") or "").strip().rstrip("/")

    if provider == "gemini":
        if not api_key:
            raise AiMatchError(
                "Gemini API key is not configured. Add your API key in AI Matching Settings."
            )
        model = (model or "gemini-3.5-flash-lite").removeprefix("models/")
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent"
        )
        resp = _post_with_retry(
            url,
            params={"key": api_key},
            json_payload=payload,
            timeout=timeout,
            max_attempts=4,
            log_cb=log_cb,
            label=f"Gemini ({model})",
        )
        # If deprecated (404) or persistently overloaded (503), try suggested / sibling flash models
        if resp.status_code in (404, 503):
            fallbacks: List[str] = []
            if resp.status_code == 404:
                m_repl = re.search(r"use\s+models/([A-Za-z0-9._-]+)", resp.text or "")
                if m_repl:
                    fallbacks.append(m_repl.group(1))
            for fm in GEMINI_FALLBACK_MODELS:
                if fm != model and fm not in fallbacks:
                    fallbacks.append(fm)
            for fb_model in fallbacks:
                if log_cb:
                    log_cb("warn", f"Gemini ({model}) returned HTTP {resp.status_code} — trying fallback model {fb_model}…")
                url2 = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{fb_model}:generateContent"
                )
                resp2 = _post_with_retry(
                    url2,
                    params={"key": api_key},
                    json_payload=payload,
                    timeout=timeout,
                    max_attempts=2,
                    log_cb=log_cb,
                    label=f"Gemini ({fb_model})",
                )
                if resp2.status_code < 400:
                    if log_cb:
                        log_cb("info", f"Fallback model {fb_model} succeeded")
                    resp = resp2
                    break
                # Keep original 503 error if fallback was simply 404 (not available to this key)
                if resp.status_code == 404 and resp2.status_code != 404:
                    resp = resp2

        if resp.status_code >= 400:
            detail = resp.text[:240].replace("\n", " ")
            raise AiMatchError(f"Gemini API error (HTTP {resp.status_code}): {detail}")
        body = resp.json()
        try:
            parts = body["candidates"][0]["content"]["parts"]
            text = "".join(str(p.get("text") or "") for p in parts)
        except (KeyError, IndexError, TypeError) as exc:
            raise AiMatchError(f"Unexpected Gemini response format: {str(body)[:200]}") from exc
        return _extract_json_object(text)

    # xAI Grok, OpenAI, or OpenAI-compatible (Ollama, LM Studio, OpenRouter, vLLM)
    if provider == "xai":
        provider = "grok"

    if provider == "grok":
        if not api_key:
            raise AiMatchError(
                "xAI Grok API key is not configured. Add your API key in AI Matching Settings (or set XAI_API_KEY)."
            )
        if api_key.startswith("AIza"):
            raise AiMatchError(
                "The saved key starts with 'AIza' (Google Gemini), not 'xai-' (xAI Grok). Paste your xAI API key from console.x.ai in AI Settings."
            )
        endpoint = "https://api.x.ai/v1/chat/completions"
        model = model or "grok-3-mini"
    elif provider == "openai":
        if not api_key:
            raise AiMatchError(
                "OpenAI API key is not configured. Add your API key in AI Matching Settings."
            )
        endpoint = "https://api.openai.com/v1/chat/completions"
        model = model or "gpt-4o-mini"
    else:
        if not base_url:
            raise AiMatchError(
                "Base URL is required for OpenAI-compatible / Ollama providers (e.g. http://192.168.1.10:11434/v1)."
            )
        if base_url.endswith("/chat/completions"):
            endpoint = base_url
        elif base_url.endswith("/v1"):
            endpoint = f"{base_url}/chat/completions"
        else:
            endpoint = f"{base_url}/v1/chat/completions"
        model = model or "llama3.2"

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: Dict[str, Any] = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }
    resp = _post_with_retry(
        endpoint,
        headers=headers,
        json_payload=payload,
        timeout=timeout,
        max_attempts=4,
        log_cb=log_cb,
        label=f"{provider} ({model})",
    )
    # Some servers/models reject response_format; retry once without it
    if resp.status_code == 400 and provider in ("openai_compatible", "grok"):
        if log_cb:
            log_cb("warn", f"{model}: retrying without strict json_object response_format…")
        payload.pop("response_format", None)
        resp = _post_with_retry(
            endpoint,
            headers=headers,
            json_payload=payload,
            timeout=timeout,
            max_attempts=2,
            log_cb=log_cb,
            label=f"{provider} ({model})",
        )

    if resp.status_code >= 400:
        detail = resp.text[:240].replace("\n", " ")
        raise AiMatchError(f"AI API error (HTTP {resp.status_code}): {detail}")

    body = resp.json()
    try:
        text = str(body["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError) as exc:
        raise AiMatchError(f"Unexpected AI response format: {str(body)[:200]}") from exc
    return _extract_json_object(text)


def _merge_override_config(cfg: Dict[str, Any], override_config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not override_config:
        return cfg
    merged = dict(cfg)
    for k in ("provider", "base_url", "model"):
        if override_config.get(k) is not None:
            merged[k] = str(override_config[k]).strip()
    prov = (merged.get("provider") or "gemini").strip().lower()
    if prov == "xai":
        prov = "grok"
    merged["provider"] = prov
    if override_config.get("api_key"):
        merged["api_key"] = str(override_config["api_key"]).strip()
    else:
        # Always pull the saved key belonging specifically to `prov` (never leak another provider's key!)
        per_keys = cfg.get("provider_api_keys") or {}
        merged["api_key"] = str(per_keys.get(prov) or "")
    return merged


def test_ai_connection(override_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Verify configured AI provider credentials & model reachability."""
    db = get_db()
    cfg = _merge_override_config(db.get_ai_match_config(include_secret=True), override_config)

    result = _call_llm_json(
        cfg,
        system_prompt='You are a connectivity test. Reply ONLY with valid JSON: {"ok": true}',
        user_prompt='Return {"ok": true}',
        timeout=25,
    )
    return {
        "ok": bool(result.get("ok", True)),
        "provider": cfg["provider"],
        "model": cfg["model"],
        "message": f"Connected to {cfg['provider']} ({cfg['model']})",
    }


def list_available_ai_models(override_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Query the configured Gemini, xAI Grok, OpenAI, or Ollama/OpenAI-compatible endpoint for available chat models."""
    db = get_db()
    cfg = _merge_override_config(db.get_ai_match_config(include_secret=True), override_config)

    provider = cfg.get("provider", "gemini")
    api_key = (cfg.get("api_key") or "").strip()
    base_url = (cfg.get("base_url") or "").strip().rstrip("/")
    models: List[Dict[str, str]] = []

    if provider == "gemini":
        if not api_key:
            raise AiMatchError("Enter your Gemini API key first to load available models.")
        resp = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            params={"key": api_key, "pageSize": 100},
            timeout=20,
        )
        if resp.status_code >= 400:
            detail = resp.text[:240].replace("\n", " ")
            raise AiMatchError(f"Gemini models list error (HTTP {resp.status_code}): {detail}")
        raw_models = (resp.json() or {}).get("models") or []
        skip_terms = ("embedding", "imagen", "veo", "aqa", "tts", "audio", "robotics", "computer-use")
        for m in raw_models:
            if not isinstance(m, dict):
                continue
            methods = m.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            mid = str(m.get("name") or "").removeprefix("models/").strip()
            if not mid or any(t in mid.lower() for t in skip_terms):
                continue
            disp = str(m.get("displayName") or mid).strip()
            models.append({"id": mid, "display_name": disp})

        def _gemini_sort(item: Dict[str, str]):
            low = item["id"].lower()
            is_flash = 0 if "flash" in low else (1 if "pro" in low else 2)
            return (is_flash, low)

        models.sort(key=_gemini_sort)
        return {"provider": provider, "models": models}

    if provider == "grok":
        if not api_key:
            raise AiMatchError("Enter your xAI Grok API key first to load available models.")
        if api_key.startswith("AIza"):
            raise AiMatchError(
                "The saved key starts with 'AIza' (Google Gemini), not 'xai-' (xAI Grok). Paste your xAI API key from console.x.ai."
            )
        resp = requests.get(
            "https://api.x.ai/v1/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20,
        )
        if resp.status_code >= 400:
            detail = resp.text[:240].replace("\n", " ")
            raise AiMatchError(f"xAI Grok models list error (HTTP {resp.status_code}): {detail}")
        raw_models = (resp.json() or {}).get("data") or []
        skip_terms = ("image", "imagine", "video", "embedding", "tts", "audio", "whisper")
        for m in raw_models:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            low = mid.lower()
            if not mid or any(t in low for t in skip_terms):
                continue
            models.append({"id": mid, "display_name": mid})

        def _grok_sort(item: Dict[str, str]):
            low = item["id"].lower()
            prio = 0 if ("fast" in low or "mini" in low) else 1
            return (prio, low)

        models.sort(key=_grok_sort)
        return {"provider": provider, "models": models}

    if provider == "openai":
        if not api_key:
            raise AiMatchError("Enter your OpenAI API key first to load available models.")
        resp = requests.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20,
        )
        if resp.status_code >= 400:
            detail = resp.text[:240].replace("\n", " ")
            raise AiMatchError(f"OpenAI models list error (HTTP {resp.status_code}): {detail}")
        raw_models = (resp.json() or {}).get("data") or []
        allow_prefixes = ("gpt-", "o1", "o3", "o4", "chatgpt-")
        skip_terms = ("realtime", "audio", "transcribe", "tts", "image", "embedding", "whisper", "dall-e", "moderation", "search", "instruct")
        for m in raw_models:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            low = mid.lower()
            if not mid or not low.startswith(allow_prefixes) or any(t in low for t in skip_terms):
                continue
            models.append({"id": mid, "display_name": mid})
        models.sort(key=lambda item: item["id"].lower())
        return {"provider": provider, "models": models}

    # OpenAI-compatible / Local Ollama
    if not base_url:
        raise AiMatchError("Enter a Base URL (e.g. http://192.168.1.10:11434/v1) first to load models.")

    headers: Dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    if base_url.endswith("/chat/completions"):
        models_url = base_url[: -len("/chat/completions")] + "/models"
    elif base_url.endswith("/v1"):
        models_url = f"{base_url}/models"
    else:
        models_url = f"{base_url}/v1/models"

    err_msg = ""
    try:
        resp = requests.get(models_url, headers=headers, timeout=15)
        if resp.status_code < 400:
            data = resp.json() or {}
            for m in data.get("data") or []:
                if isinstance(m, dict) and m.get("id"):
                    mid = str(m["id"]).strip()
                    models.append({"id": mid, "display_name": mid})
        else:
            err_msg = f"HTTP {resp.status_code}"
    except Exception as exc:
        err_msg = str(exc)

    # Fallback to Ollama native /api/tags endpoint if /v1/models returned nothing
    if not models:
        from urllib.parse import urlparse

        parsed = urlparse(base_url)
        ollama_tags = f"{parsed.scheme}://{parsed.netloc}/api/tags"
        try:
            resp2 = requests.get(ollama_tags, headers=headers, timeout=15)
            if resp2.status_code < 400:
                for m in (resp2.json() or {}).get("models") or []:
                    if isinstance(m, dict) and m.get("name"):
                        mid = str(m["name"]).strip()
                        models.append({"id": mid, "display_name": mid})
        except Exception as exc:
            if not err_msg:
                err_msg = str(exc)

    if not models:
        raise AiMatchError(
            f"No models returned from {models_url}" + (f" ({err_msg})" if err_msg else "")
        )
    models.sort(key=lambda item: item["id"].lower())
    return {"provider": provider, "models": models}


def _build_epg_entries(profile_ids: List[str]) -> List[Dict[str, Any]]:
    db = get_db()
    entries: List[Dict[str, Any]] = []
    for pid in profile_ids:
        prof_row = db.get_profile(pid) or {"name": pid}
        prof_label = prof_row.get("name") or pid
        try:
            pcfg = read_config(pid).get("settings", {})
            zcode = str(pcfg.get("zipcode") or "").strip()
            lineup = str(pcfg.get("lineupid") or "").strip()
            ctx_parts = [p for p in (zcode, lineup if lineup and lineup != "auto" else "") if p]
            profile_context = f"{prof_label} ({' · '.join(ctx_parts)})" if ctx_parts else prof_label
        except Exception:
            profile_context = prof_label

        for ch in browse_xmltv_channels(pid):
            cid = ch["channel_id"]
            sid = (ch.get("station_id") or "").strip()
            key = f"{pid}::{cid}"
            display = format_epg_channel_name(ch, style="clean")
            chno = (ch.get("channel_number") or "").strip()
            call_sign = (ch.get("call_sign") or "").strip()
            affiliate = (ch.get("affiliate") or "").strip()
            icon = (ch.get("icon") or "").strip()
            logo_asset = extract_logo_asset_id(icon)
            logo_hint = extract_logo_hint(icon)
            sample_titles = [t for t in (ch.get("sample_titles") or []) if t][:3]
            sample_categories = [c for c in (ch.get("sample_categories") or []) if c][:3]

            all_names = [
                d.strip()
                for d in (ch.get("display_names") or [])
                if d and d.strip() and not d.strip().replace(".", "", 1).isdigit()
            ]
            label = f"{chno + ' ' if chno else ''}{display}"
            if all_names:
                extra = [n for n in all_names if n.lower() not in label.lower()][:2]
                if extra:
                    label = f"{label} [{' / '.join(extra)}]"

            cs_tokens = set(_callsign_variants(call_sign))
            canonical_keys = set(canonical_keys_for_text(call_sign))
            for dn in all_names:
                cs_tokens.update(_callsign_variants(dn))
                canonical_keys.update(canonical_keys_for_text(dn))
            if affiliate:
                cs_tokens.update(_callsign_variants(affiliate))
                canonical_keys.update(canonical_keys_for_text(affiliate))
            if logo_hint and not (logo_hint.startswith("s") and logo_hint[1:].isdigit()):
                cs_tokens.update(_callsign_variants(logo_hint))
                canonical_keys.update(canonical_keys_for_text(logo_hint))

            words = set(
                _tokenize_words(
                    " ".join(
                        [
                            call_sign,
                            affiliate,
                            *all_names,
                            logo_hint,
                            *sample_categories,
                            *sample_titles,
                        ]
                    )
                )
            )
            cat_words = set(_tokenize_words(" ".join(sample_categories)))
            show_words = set(_tokenize_words(" ".join(sample_titles)))

            # Compact structured candidate object sent to the LLM with ALL available EPG fields
            llm_candidate: Dict[str, Any] = {
                "epg_key": key,
                "profile": profile_context,
                "call_sign": call_sign,
            }
            if chno:
                llm_candidate["chno"] = chno
            if affiliate:
                llm_candidate["affiliate"] = affiliate
            if all_names:
                llm_candidate["display_names"] = all_names[:4]
            if sid:
                llm_candidate["station_id"] = sid
            if logo_hint:
                llm_candidate["logo_hint"] = logo_hint
            if sample_categories:
                llm_candidate["categories"] = sample_categories
            if sample_titles:
                llm_candidate["sample_shows"] = sample_titles

            entries.append(
                {
                    "epg_key": key,
                    "profile_id": pid,
                    "profile_context": profile_context,
                    "channel_id": cid,
                    "station_id": sid.lower(),
                    "channel_number": chno,
                    "norm_chno": _norm_chno(chno),
                    "call_sign": call_sign,
                    "affiliate": affiliate,
                    "logo_asset": logo_asset,
                    "logo_hint": logo_hint,
                    "display": display,
                    "label": label,
                    "cs_tokens": cs_tokens,
                    "canonical_keys": canonical_keys,
                    "is_west": is_epg_west_feed(ch),
                    "is_hd": is_epg_hd_feed(ch),
                    "words": words,
                    "cat_words": cat_words,
                    "show_words": show_words,
                    "search_str": f"{call_sign} {affiliate} {' '.join(all_names)}".lower(),
                    "llm_candidate": llm_candidate,
                }
            )
    return entries


def _score_candidates(
    m3u_ch: Dict[str, Any],
    epg_entries: List[Dict[str, Any]],
    limit: int = 18,
) -> List[Tuple[float, Dict[str, Any]]]:
    """Score & rank EPG entries using ALL available playlist & EPG fields + 170+ DirecTV/Gracenote aliases."""
    raw_name = (m3u_ch.get("custom_name") or m3u_ch.get("name") or "").strip()
    orig_name = (m3u_ch.get("name") or "").strip()
    tvg_name = (m3u_ch.get("tvg_name") or "").strip()
    tvg_id = (m3u_ch.get("tvg_id") or "").strip()
    eff_group = (m3u_ch.get("custom_group") or m3u_ch.get("group_title") or "").strip()
    logo_url = (m3u_ch.get("custom_logo") or m3u_ch.get("tvg_logo") or "").strip()
    logo_asset = extract_logo_asset_id(logo_url)
    logo_hint = extract_logo_hint(logo_url)
    tid_tokens, tid_chno = extract_tvg_id_parts(tvg_id)
    chno = _norm_chno(m3u_ch.get("custom_chno") or m3u_ch.get("tvg_chno") or tid_chno or "")

    # Gather callsign tokens + canonical alias keys + acronyms across ALL text fields
    ch_cs_tokens: set[str] = set()
    ch_canonical: set[str] = set()
    ch_acronyms: set[str] = set()
    for field_val in (raw_name, orig_name, tvg_name, tvg_id, logo_hint):
        if not field_val:
            continue
        ch_cs_tokens.update(_callsign_variants(field_val))
        ch_canonical.update(canonical_keys_for_text(field_val))
        acr = extract_acronym(field_val)
        if acr:
            ch_acronyms.add(acr)
            ch_cs_tokens.add(acr)
        for cs in extract_embedded_callsigns(field_val):
            ch_cs_tokens.add(cs.lower())
        for paren in re.findall(r"[\(\[]([^\)\]]+)[\)\]]", field_val):
            ch_cs_tokens.update(_callsign_variants(paren))
            ch_canonical.update(canonical_keys_for_text(paren))
    for t in tid_tokens:
        ch_cs_tokens.update(_callsign_variants(t))
        ch_canonical.update(canonical_keys_for_text(t))

    ch_words = set(_tokenize_words(f"{raw_name} {orig_name} {tvg_name} {tvg_id} {logo_hint}"))
    group_words = set(_tokenize_words(eff_group))
    ch_networks = (ch_words | group_words) & NETWORK_HINTS
    clean_name_low = clean_channel_name(f"{raw_name} {tvg_name}".strip()).lower()
    tid_token_set = set(tid_tokens)

    # Extract embedded channel number inside the display name (e.g. "ABC 10 Wichita" -> "10")
    embedded_nums = set(re.findall(r"\b(\d{1,3})\b", clean_channel_name(raw_name)))

    wants_west, wants_east, wants_hd = detect_feed_preferences(f"{raw_name} {tvg_name} {eff_group}")

    scored: List[Tuple[float, Dict[str, Any]]] = []
    for e in epg_entries:
        score = 0.0

        # 0. Exact station ID / Gracenote logo asset ID match (strongest possible signal)
        if logo_asset and (logo_asset == e["logo_asset"] or logo_asset == e["station_id"]):
            score += 2.2
        if e["station_id"] and e["station_id"] in tid_token_set:
            score += 2.2

        # 0b. Canonical network alias match (e.g. "Animal Planet" <-> "APLHD", "Fox News" <-> "FNCHD")
        if ch_canonical and (ch_canonical & e["canonical_keys"]):
            score += 1.8

        # 1. Callsign / acronym token overlap across name, tvg_name, tvg_id, logo_hint
        common_cs = ch_cs_tokens & e["cs_tokens"]
        if common_cs:
            max_len = max(len(t) for t in common_cs)
            if max_len >= 3:
                score += 1.3
            elif max_len >= 2:
                score += 0.65

        # 2. Known network/affiliate match (ABC, CBS, ESPN, HBO, etc.)
        net_hit = bool(ch_networks and (ch_networks & e["words"]))
        if net_hit:
            score += 0.65
            # Extra boost when local affiliate + major channel number match (e.g. "ABC 10" <-> "10.1 KAKE ABC")
            epg_major = (e["norm_chno"].split(".")[0] if e["norm_chno"] else "")
            if epg_major and epg_major in embedded_nums:
                score += 0.75

        # 3. General word overlap (includes sample_shows & display_names!)
        if ch_words and e["words"]:
            overlap = len(ch_words & e["words"])
            if overlap:
                score += min(0.85, overlap * 0.25)

        # 4. Group <-> EPG category alignment (e.g. "USA Sports" <-> "Sports", "News" <-> "News")
        if group_words and e["cat_words"] and (group_words & e["cat_words"]):
            score += 0.25

        # 5. Channel number match (stronger for subchannels like 5.1, softer for plain integers)
        if chno and e["norm_chno"] and chno == e["norm_chno"]:
            score += 0.65 if ("." in chno or "-" in chno or tid_chno) else 0.25

        # 6. Substring / SequenceMatcher similarity
        if clean_name_low and e["search_str"]:
            ratio = difflib.SequenceMatcher(None, clean_name_low, e["search_str"]).ratio()
            score += ratio * 0.45

        # 7. East / West & HD feed alignment
        if wants_west:
            score += 0.2 if e["is_west"] else -0.1
        elif wants_east:
            score += 0.2 if not e["is_west"] else -0.1
        elif not e["is_west"]:
            score += 0.05
        if wants_hd and e["is_hd"]:
            score += 0.05

        if score > 0.12:
            scored.append((score, e))

    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[:limit]


def _shortlist_candidates(
    m3u_ch: Dict[str, Any],
    epg_entries: List[Dict[str, Any]],
    limit: int = 18,
) -> List[Dict[str, Any]]:
    """Rank EPG entries using ALL available playlist & EPG fields + 170+ DirecTV/Gracenote aliases."""
    return [item[1] for item in _score_candidates(m3u_ch, epg_entries, limit=limit)]


SYSTEM_PROMPT = """You are an expert TV / IPTV EPG channel matcher.
Your job is to match each IPTV playlist channel to the SINGLE BEST corresponding XMLTV EPG channel from its provided candidates (or omit it if there is no confident match).

Use ALL available fields on both sides — never rely on channel name alone:
- Playlist fields: `name`, `custom_name`, `tvg_name`, `tvg_id` (may contain callsigns or Zap2it/Gracenote station IDs), `chno`, `group` (country/region/genre), `source`, and `logo_hint` (filename or Gracenote `s<station_id>` asset ID).
- EPG fields: `profile` (name + zipcode/lineup), `chno`, `call_sign`, `affiliate`, `display_names`, `station_id`, `logo_hint`, `categories`, and `sample_shows` (real programmes airing on that channel).

Rules:
1. Only choose an `epg_key` that appears verbatim in the provided EPG candidates for that channel (or shared EPG catalog). NEVER invent an `epg_key`.
2. Pay close attention to:
   - Exact `station_id` or Gracenote `logo_hint` (`s12345`) matches
   - Callsigns & parenthesized tags (e.g., KAKE, WRDW, WCBS, KGTV, ESPNHD, HBOE, TBSW)
   - Gracenote / DirecTV abbreviated callsigns (e.g., FNCHD/FOXNC = Fox News, FBNHD = Fox Business, DSCHD = Discovery, APLHD = Animal Planet, TOONHD = Cartoon Network, CMDYHD = Comedy Central, NWSNTN = NewsNation, PWITHSHO = Paramount+ with Showtime, WEATHHD = Weather Channel, MTRTRD = MotorTrend, HALLMM = Hallmark Mystery, STRZHD = Starz, MAXHD = Cinemax, NGCHD = Nat Geo, FDSW/BSW = FanDuel/Bally Sports)
   - Network affiliates, cities, and EPG `profile` zipcodes / `sample_shows` (e.g., "ABC 10 Wichita" -> "KAKE (ABC)" airing "KAKE News")
   - Common channel aliases (e.g., FS1 = Fox Sports 1, TCM = Turner Classic Movies, HMM = Hallmark Mystery, ID = Investigation Discovery, FBN = Fox Business)
   - Genre/category agreement (`group` vs `categories` / `sample_shows`) and East vs West feeds
   - Do NOT match a completely different city's local affiliate just because both are ABC/CBS/NBC/FOX unless the city, callsign, station_id, or channel number matches!
3. Assign a realistic `confidence` score from 0.0 to 1.0:
   - 0.90-1.00: Exact station_id/logo/callsign/city-affiliate match
   - 0.75-0.89: Strong multi-field alias/brand/show match
   - <0.75: Uncertain — omit or assign low confidence.
4. Reply ONLY with valid JSON matching this schema:
{
  "matches": [
    {
      "channel_id": 123,
      "epg_key": "profile_id::epg_channel_id",
      "confidence": 0.95,
      "reason": "Brief 4-10 word explanation citing matched fields"
    }
  ]
}"""


def ai_match_m3u_channels(
    source_id: Optional[str] = None,
    profile_ids: Optional[List[str]] = None,
    groups: Optional[List[str]] = None,
    overwrite_existing: bool = False,
    dry_run: bool = True,
    min_confidence: Optional[float] = None,
    max_channels: int = 100,
    log_cb: Optional[Callable[[str, str], None]] = None,
) -> Dict[str, Any]:
    """Use configured AI provider to match unmatched enabled channels in enabled groups to EPG."""
    logs: List[Dict[str, str]] = []

    def _emit(level: str, message: str) -> None:
        entry = {
            "ts": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": message,
        }
        logs.append(entry)
        if log_cb:
            try:
                log_cb(level, message)
            except Exception:
                pass

    db = get_db()
    cfg = db.get_ai_match_config(include_secret=True)
    threshold = (
        max(0.5, min(0.99, float(min_confidence)))
        if min_confidence is not None
        else float(cfg["min_confidence"])
    )
    batch_size = int(cfg.get("batch_size") or 20)
    max_channels = max(1, min(int(max_channels or 250), 500))

    mode_label = "Preview" if dry_run else "Match & Apply"
    _emit(
        "info",
        f"Starting AI {mode_label} with {cfg['provider']} ({cfg['model']}) · min confidence {int(round(threshold * 100))}%",
    )

    all_profiles = [p["id"] for p in db.list_profiles()]
    target_profiles = [pid for pid in (profile_ids or all_profiles) if pid in all_profiles]
    epg_entries = _build_epg_entries(target_profiles)
    if not epg_entries:
        _emit("error", "Selected EPG profile(s) have no channels yet. Run an EPG grab first.")
        raise AiMatchError(
            "Selected EPG profile(s) have no channels yet. Run an EPG grab first."
        )
    epg_by_key = {e["epg_key"]: e for e in epg_entries}
    use_shared_catalog = len(epg_entries) <= 120
    _emit(
        "info",
        f"Loaded {len(epg_entries)} EPG channel(s) from {len(target_profiles)} profile(s) "
        f"({'full shared catalog' if use_shared_catalog else 'per-channel top-18 candidate shortlisting'})",
    )

    # Build per-source disabled groups map (strictly respect enabled groups!)
    disabled_groups_by_source: Dict[str, set[str]] = {}
    for src in db.list_m3u_sources():
        d_list = (src.get("source_config") or {}).get("disabled_groups") or []
        disabled_groups_by_source[src["id"]] = {
            str(g).strip() for g in d_list if str(g).strip()
        }
    group_filter_set = {g.strip() for g in (groups or []) if g and g.strip()}

    # Scan all channels in enabled sources & enabled groups (unmapped channels stay disabled
    # until an EPG is assigned, so filter by disabled_groups rather than channel.enabled).
    raw_channels = db.list_m3u_channels(
        source_id=source_id,
        only_enabled_sources=True,
        only_enabled_channels=False,
    )

    eligible: List[Dict[str, Any]] = []
    already_mapped = 0
    eligible_groups: set[str] = set()
    for ch in raw_channels:
        eff_group = (
            (ch.get("custom_group") or "").strip()
            or (ch.get("group_title") or "").strip()
            or "Uncategorized"
        )
        if eff_group in disabled_groups_by_source.get(ch["source_id"], set()):
            continue
        if group_filter_set and eff_group not in group_filter_set:
            continue
        if not overwrite_existing and ch.get("epg_profile_id") and ch.get("epg_channel_id"):
            already_mapped += 1
            continue
        eligible.append(ch)
        eligible_groups.add(eff_group)

    total_eligible = len(eligible)
    truncated = total_eligible > max_channels
    to_process = eligible[:max_channels]

    _emit(
        "info",
        f"Found {total_eligible} channel(s) to match across {len(eligible_groups)} enabled group(s) "
        f"(skipped {already_mapped} already mapped)"
        + (f"; processing first {len(to_process)}" if truncated else ""),
    )

    if not to_process:
        _emit("info", "Nothing to match — all enabled channels in scope are already mapped.")
        return {
            "provider": cfg["provider"],
            "model": cfg["model"],
            "dry_run": dry_run,
            "total_eligible": 0,
            "processed": 0,
            "already_mapped": already_mapped,
            "truncated": False,
            "suggestions_count": 0,
            "applied_count": 0,
            "warning": "",
            "logs": logs,
            "suggestions": [],
        }

    shared_catalog_compact = (
        [e["llm_candidate"] for e in epg_entries]
        if use_shared_catalog
        else []
    )

    ch_by_id = {ch["id"]: ch for ch in to_process}
    suggestions: List[Dict[str, Any]] = []
    seen_channel_ids: set[int] = set()
    batch_warning = ""
    processed_count = 0
    total_batches = max(1, math.ceil(len(to_process) / batch_size))

    for batch_idx, start in enumerate(range(0, len(to_process), batch_size), start=1):
        batch = to_process[start : start + batch_size]
        batch_payload: List[Dict[str, Any]] = []
        allowed_keys_for_ch: Dict[int, set[str]] = {}
        no_cand_count = 0

        for ch in batch:
            eff_group = (
                (ch.get("custom_group") or "").strip()
                or (ch.get("group_title") or "").strip()
                or "Uncategorized"
            )
            orig_name = (ch.get("name") or "").strip()
            custom_name = (ch.get("custom_name") or "").strip()
            tvg_name = (ch.get("tvg_name") or "").strip()
            tvg_id = (ch.get("tvg_id") or "").strip()
            chno = (ch.get("custom_chno") or ch.get("tvg_chno") or "").strip()
            source_name = (ch.get("source_name") or ch.get("source_id") or "").strip()
            logo_hint = extract_logo_hint(ch.get("custom_logo") or ch.get("tvg_logo") or "")

            item: Dict[str, Any] = {
                "channel_id": ch["id"],
                "name": custom_name or orig_name,
                "group": eff_group,
            }
            if custom_name and orig_name and custom_name.lower() != orig_name.lower():
                item["orig_name"] = orig_name
            if tvg_name and tvg_name.lower() != (custom_name or orig_name).lower():
                item["tvg_name"] = tvg_name
            if tvg_id:
                item["tvg_id"] = tvg_id
            if chno:
                item["chno"] = chno
            if source_name:
                item["source"] = source_name
            if logo_hint:
                item["logo_hint"] = logo_hint

            if not use_shared_catalog:
                cands = _shortlist_candidates(ch, epg_entries, limit=18)
                if not cands:
                    no_cand_count += 1
                    continue
                item["candidates"] = [c["llm_candidate"] for c in cands]
                allowed_keys_for_ch[ch["id"]] = {c["epg_key"] for c in cands}
            else:
                allowed_keys_for_ch[ch["id"]] = set(epg_by_key.keys())
            batch_payload.append(item)

        if not batch_payload:
            _emit(
                "info",
                f"Batch {batch_idx}/{total_batches}: skipped {len(batch)} channel(s) (no plausible EPG candidates found)",
            )
            processed_count += len(batch)
            continue

        skip_note = f" ({no_cand_count} had no EPG candidates)" if no_cand_count else ""
        _emit(
            "info",
            f"Batch {batch_idx}/{total_batches}: sending {len(batch_payload)} channel(s) to {cfg['model']}…{skip_note}",
        )

        prompt_obj: Dict[str, Any] = {"channels": batch_payload}
        if use_shared_catalog:
            prompt_obj["epg_catalog"] = shared_catalog_compact

        try:
            llm_resp = _call_llm_json(
                cfg,
                system_prompt=SYSTEM_PROMPT,
                user_prompt=json.dumps(prompt_obj, ensure_ascii=False),
                log_cb=_emit,
            )
        except AiMatchError as exc:
            _emit("error", f"Batch {batch_idx}/{total_batches} failed: {exc}")
            # If earlier batches already produced suggestions, preserve them and surface a warning!
            if suggestions:
                batch_warning = (
                    f"Stopped early after {processed_count}/{len(to_process)} channels: {exc}"
                )
                _emit("warn", f"Preserved {len(suggestions)} match(es) from earlier batches.")
                break
            raise
        processed_count += len(batch)

        raw_matches = llm_resp.get("matches")
        if not isinstance(raw_matches, list):
            _emit("warn", f"Batch {batch_idx}/{total_batches}: AI returned no matches list")
            continue

        batch_accepted = 0
        batch_low_conf = 0
        batch_invalid = 0

        for m in raw_matches:
            if not isinstance(m, dict):
                continue
            try:
                cid = int(m.get("channel_id"))
                conf = float(m.get("confidence", 0.0))
            except (TypeError, ValueError):
                continue
            if cid in seen_channel_ids or cid not in ch_by_id:
                continue
            epg_key = str(m.get("epg_key") or "").strip()
            if not epg_key or epg_key not in epg_by_key:
                batch_invalid += 1
                continue
            if cid in allowed_keys_for_ch and epg_key not in allowed_keys_for_ch[cid]:
                batch_invalid += 1
                continue
            if conf < threshold:
                batch_low_conf += 1
                continue

            epg_meta = epg_by_key[epg_key]
            ch_row = ch_by_id[cid]
            eff_group = (
                (ch_row.get("custom_group") or "").strip()
                or (ch_row.get("group_title") or "").strip()
                or "Uncategorized"
            )
            seen_channel_ids.add(cid)
            ch_name = (ch_row.get("custom_name") or ch_row.get("name") or "").strip()

            applied = False
            if not dry_run:
                db.update_m3u_channel(
                    cid,
                    {
                        "epg_profile_id": epg_meta["profile_id"],
                        "epg_channel_id": epg_meta["channel_id"],
                    },
                )
                applied = True

            batch_accepted += 1
            pct = int(round(conf * 100))
            _emit(
                "success",
                f"✓ {ch_name} → [{epg_meta['profile_id']}] {epg_meta['display']} ({pct}%)",
            )

            suggestions.append(
                {
                    "channel_id": cid,
                    "channel_name": ch_name,
                    "channel_group": eff_group,
                    "source_name": ch_row.get("source_name") or ch_row.get("source_id") or "",
                    "epg_profile_id": epg_meta["profile_id"],
                    "epg_channel_id": epg_meta["channel_id"],
                    "epg_display": epg_meta["label"],
                    "epg_channel_number": epg_meta["channel_number"],
                    "confidence": round(conf, 2),
                    "reason": str(m.get("reason") or "").strip()[:160],
                    "applied": applied,
                }
            )

        extra_bits = []
        if batch_low_conf:
            extra_bits.append(f"{batch_low_conf} below threshold")
        if batch_invalid:
            extra_bits.append(f"{batch_invalid} invalid key filtered")
        extra_str = f" ({', '.join(extra_bits)})" if extra_bits else ""
        _emit(
            "info",
            f"Batch {batch_idx}/{total_batches} complete: {batch_accepted} accepted{extra_str}",
        )

    suggestions.sort(key=lambda s: (-s["confidence"], s["channel_name"].lower()))
    applied_count = sum(1 for s in suggestions if s["applied"])

    _emit(
        "success" if suggestions else "info",
        (
            f"Finished: applied {applied_count} match(es) from {processed_count} channel(s)."
            if not dry_run
            else f"Finished: {len(suggestions)} match suggestion(s) ready to review from {processed_count} channel(s)."
        ),
    )

    return {
        "provider": cfg["provider"],
        "model": cfg["model"],
        "dry_run": dry_run,
        "total_eligible": total_eligible,
        "processed": processed_count,
        "already_mapped": already_mapped,
        "truncated": truncated,
        "suggestions_count": len(suggestions),
        "applied_count": applied_count,
        "warning": batch_warning,
        "logs": logs,
        "suggestions": suggestions,
    }


def apply_ai_matches(matches: List[Dict[str, Any]]) -> int:
    """Apply a user-reviewed list of {channel_id, epg_profile_id, epg_channel_id} mappings."""
    db = get_db()
    valid_profiles = {p["id"] for p in db.list_profiles()}
    applied = 0
    for item in matches:
        try:
            cid = int(item.get("channel_id"))
        except (TypeError, ValueError):
            continue
        pid = str(item.get("epg_profile_id") or "").strip()
        ecid = str(item.get("epg_channel_id") or "").strip()
        if not pid or not ecid or pid not in valid_profiles:
            continue
        if db.update_m3u_channel(cid, {"epg_profile_id": pid, "epg_channel_id": ecid}):
            applied += 1
    return applied


def _ai_is_configured(cfg: Dict[str, Any]) -> bool:
    prov = cfg.get("provider", "gemini")
    if prov == "openai_compatible":
        return bool((cfg.get("base_url") or "").strip())
    return bool((cfg.get("api_key") or "").strip())


def deep_match_single_channel(
    channel_id: int,
    profile_ids: Optional[List[str]] = None,
    use_ai: bool = True,
    apply_and_enable: bool = True,
) -> Dict[str, Any]:
    """Run a thorough 3-stage deep EPG search for one channel and optionally apply & enable it.

    Stage 1: Exact station ID, logo asset ID, embedded callsign, 170+ DirecTV/Gracenote aliases.
    Stage 2: Deep local multi-field search (acronyms, affiliate+city/number, programme titles, fuzzy).
    Stage 3: Live AI fallback (Grok / Gemini / OpenAI / Ollama) across top-25 ranked candidates.
    Stage 4: If still unconfirmed, return top-8 ranked suggestions for 1-click picker selection.
    """
    db = get_db()
    ch = db.get_m3u_channel(channel_id)
    if not ch:
        raise ValueError(f"Channel {channel_id} not found")

    all_profiles = [p["id"] for p in db.list_profiles()]
    target_profiles = [pid for pid in (profile_ids or all_profiles) if pid in all_profiles]

    def _finish_matched(
        pid: str,
        ecid: str,
        method: str,
        confidence: float,
        reason: str,
        ai_provider: str = "",
        ai_model: str = "",
    ) -> Dict[str, Any]:
        updated = ch
        if apply_and_enable:
            updated = (
                db.update_m3u_channel(
                    channel_id,
                    {"epg_profile_id": pid, "epg_channel_id": ecid, "enabled": True},
                )
                or ch
            )
        return {
            "matched": True,
            "match_method": method,
            "match_confidence": round(confidence, 2),
            "match_reason": reason,
            "ai_provider": ai_provider,
            "ai_model": ai_model,
            "ai_attempted": method == "ai",
            "ai_error": "",
            "channel": updated,
            "candidates": [],
        }

    # --- Stage 1: Fast exact & 170+ Gracenote/DirecTV alias match ---
    fast = auto_match_single_channel(channel_id, profile_ids=target_profiles, match_by_number=True)
    if fast:
        return _finish_matched(
            fast[0],
            fast[1],
            method="exact_alias",
            confidence=0.98,
            reason="Exact callsign / Gracenote DirecTV alias match",
        )

    # --- Stage 2: Deep local multi-field search across ALL EPG profiles ---
    epg_entries = _build_epg_entries(target_profiles)
    if not epg_entries:
        return {
            "matched": False,
            "match_method": "none",
            "match_confidence": 0.0,
            "match_reason": "No EPG channels available yet. Run a Gracenote grab first.",
            "ai_provider": "",
            "ai_model": "",
            "ai_attempted": False,
            "ai_error": "",
            "channel": ch,
            "candidates": [],
        }

    scored = _score_candidates(ch, epg_entries, limit=25)
    top_candidates_ui = [
        {
            "epg_profile_id": e["profile_id"],
            "epg_channel_id": e["channel_id"],
            "channel_number": e["channel_number"],
            "call_sign": e["call_sign"],
            "display": e["display"],
            "label": e["label"],
            "affiliate": e["affiliate"],
            "sample_titles": e["llm_candidate"].get("sample_shows") or [],
            "score": round(sc, 2),
        }
        for sc, e in scored[:8]
    ]

    if scored:
        top_score, top_entry = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        raw_name = (ch.get("custom_name") or ch.get("name") or "").strip()
        ch_nums = {w for w in significant_words(raw_name) if any(c.isdigit() for c in w)}
        epg_nums = {
            w
            for w in significant_words(f"{top_entry['call_sign']} {top_entry['display']}")
            if any(c.isdigit() for c in w)
        }
        nums_compatible = (not ch_nums and not epg_nums) or (ch_nums == epg_nums)

        # High-confidence acronym exact callsign match (e.g. "Fox News Channel" -> "fnc" in FNCHD)
        acr = extract_acronym(raw_name)
        if (
            acr
            and len(acr) >= 3
            and acr not in GENERIC_AFFILIATE_TOKENS
            and acr in top_entry["cs_tokens"]
            and nums_compatible
        ):
            return _finish_matched(
                top_entry["profile_id"],
                top_entry["channel_id"],
                method="deep_local",
                confidence=0.92,
                reason=f"Acronym '{acr.upper()}' matched {top_entry['call_sign'] or top_entry['display']}",
            )

        # Unambiguous deep multi-field local score (strong score + clear margin + digit parity)
        if top_score >= 1.75 and (top_score - second_score) >= 0.35 and nums_compatible:
            return _finish_matched(
                top_entry["profile_id"],
                top_entry["channel_id"],
                method="deep_local",
                confidence=min(0.95, round(0.75 + (top_score - 1.5) * 0.15, 2)),
                reason=f"Deep multi-field local match ({top_entry['call_sign'] or top_entry['display']})",
            )

    # --- Stage 3: Live AI Deep Fallback (Grok / Gemini / OpenAI / Ollama) ---
    cfg = db.get_ai_match_config(include_secret=True)
    ai_attempted = False
    ai_error = ""
    if use_ai and _ai_is_configured(cfg):
        ai_attempted = True
        use_shared_catalog = len(epg_entries) <= 120
        candidates_for_ai = (
            [e["llm_candidate"] for e in epg_entries]
            if use_shared_catalog
            else [e["llm_candidate"] for _, e in scored[:25]]
        )
        # If local scoring found 0 candidates on a huge catalog, still send top 25 EPG entries
        if not candidates_for_ai:
            candidates_for_ai = [e["llm_candidate"] for e in epg_entries[:25]]

        eff_group = (
            (ch.get("custom_group") or "").strip()
            or (ch.get("group_title") or "").strip()
            or "Uncategorized"
        )
        orig_name = (ch.get("name") or "").strip()
        custom_name = (ch.get("custom_name") or "").strip()
        tvg_name = (ch.get("tvg_name") or "").strip()
        tvg_id = (ch.get("tvg_id") or "").strip()
        chno = (ch.get("custom_chno") or ch.get("tvg_chno") or "").strip()
        logo_hint = extract_logo_hint(ch.get("custom_logo") or ch.get("tvg_logo") or "")

        item: Dict[str, Any] = {
            "channel_id": ch["id"],
            "name": custom_name or orig_name,
            "group": eff_group,
        }
        if custom_name and orig_name and custom_name.lower() != orig_name.lower():
            item["orig_name"] = orig_name
        if tvg_name and tvg_name.lower() != (custom_name or orig_name).lower():
            item["tvg_name"] = tvg_name
        if tvg_id:
            item["tvg_id"] = tvg_id
        if chno:
            item["chno"] = chno
        if logo_hint:
            item["logo_hint"] = logo_hint

        prompt_obj: Dict[str, Any] = {"channels": [item]}
        if use_shared_catalog:
            prompt_obj["epg_catalog"] = candidates_for_ai
        else:
            item["candidates"] = candidates_for_ai

        allowed_keys = {c["epg_key"] for c in candidates_for_ai}
        epg_by_key = {e["epg_key"]: e for e in epg_entries}
        threshold = float(cfg.get("min_confidence", 0.75))

        try:
            llm_resp = _call_llm_json(
                cfg,
                system_prompt=SYSTEM_PROMPT,
                user_prompt=json.dumps(prompt_obj, ensure_ascii=False),
                timeout=35,
            )
            raw_matches = llm_resp.get("matches")
            if isinstance(raw_matches, list):
                for m in raw_matches:
                    if not isinstance(m, dict):
                        continue
                    epg_key = str(m.get("epg_key") or "").strip()
                    try:
                        conf = float(m.get("confidence", 0.0))
                    except (TypeError, ValueError):
                        conf = 0.0
                    if epg_key in allowed_keys and epg_key in epg_by_key and conf >= threshold:
                        epg_meta = epg_by_key[epg_key]
                        reason = str(m.get("reason") or "").strip()[:160] or "AI deep match"
                        return _finish_matched(
                            epg_meta["profile_id"],
                            epg_meta["channel_id"],
                            method="ai",
                            confidence=conf,
                            reason=reason,
                            ai_provider=cfg["provider"],
                            ai_model=cfg["model"],
                        )
        except Exception as exc:
            ai_error = str(exc)[:220]

    # --- Stage 4: Not certain enough -> return ranked suggestions for 1-click picker ---
    return {
        "matched": False,
        "match_method": "none",
        "match_confidence": 0.0,
        "match_reason": (
            f"No automatic match found (AI note: {ai_error})"
            if ai_error
            else "No confident automatic EPG match found — pick from top suggestions below."
        ),
        "ai_provider": cfg.get("provider", "") if ai_attempted else "",
        "ai_model": cfg.get("model", "") if ai_attempted else "",
        "ai_attempted": ai_attempted,
        "ai_error": ai_error,
        "channel": ch,
        "candidates": top_candidates_ui,
    }
