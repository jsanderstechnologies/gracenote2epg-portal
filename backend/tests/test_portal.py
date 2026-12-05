"""Comprehensive integration tests for Gracenote2EPG Web Portal API."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from app.profiles import profile_paths
from app.runner import parse_run_stats

SAMPLE_XMLTV = """<?xml version="1.0" encoding="UTF-8"?>
<tv generator-info-name="gracenote2epg">
  <channel id="10101.gracenote2epg">
    <display-name>5.1 KGTV</display-name>
    <display-name>5.1</display-name>
    <display-name>KGTV</display-name>
    <icon src="https://tmsimg.fancybits.co/assets/s10101.png"/>
  </channel>
  <channel id="20202.gracenote2epg">
    <display-name>10.1 CBS</display-name>
    <display-name>10.1</display-name>
    <display-name>KFMB</display-name>
  </channel>
  <programme start="20261202200000 +0000" stop="20261202210000 +0000" channel="10101.gracenote2epg">
    <title>Evening News</title>
    <sub-title>Local Headlines</sub-title>
    <desc>Top stories from San Diego.</desc>
    <category>News</category>
    <episode-num system="onscreen">S01E05</episode-num>
    <rating><value>TV-PG</value></rating>
    <new/>
  </programme>
  <programme start="20261202210000 +0000" stop="20261202220000 +0000" channel="20202.gracenote2epg">
    <title>Space Documentary</title>
    <desc>Exploring distant galaxies.</desc>
    <category>Documentary</category>
  </programme>
</tv>
"""

SAMPLE_GUIDE_BLOCK = {
    "channels": [
        {
            "channelId": "10101",
            "channelNo": "5.1",
            "callSign": "KGTV",
            "affiliateName": "ABC",
            "thumbnail": "//tmsimg.fancybits.co/assets/s10101.png?w=55",
            "events": [{"startTime": "2026-12-02T20:00Z"}],
        },
        {
            "channelId": "20202",
            "channelNo": "10.1",
            "callSign": "KFMB",
            "affiliateName": "CBS",
            "thumbnail": "",
            "events": [],
        },
    ]
}


def test_health_and_default_profile(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    r = client.get("/api/profiles")
    assert r.status_code == 200
    profiles = r.json()["profiles"]
    assert len(profiles) == 1
    assert profiles[0]["id"] == "default"
    assert profiles[0]["xmltv_url"] == "/xmltv.xml"


def test_profile_lifecycle_and_cloning(client):
    # Update default zipcode first
    cfg = client.get("/api/profiles/default/config").json()
    cfg["settings"]["zipcode"] = "90210"
    r = client.put(
        "/api/profiles/default/config",
        json={"settings": cfg["settings"], "image_sources": cfg["image_sources"]},
    )
    assert r.status_code == 200
    assert r.json()["settings"]["zipcode"] == "90210"

    # Clone into new profile
    r = client.post(
        "/api/profiles",
        json={"id": "cable-hd", "name": "Cable HD", "description": "Secondary", "clone_from": "default"},
    )
    assert r.status_code == 201
    assert r.json()["xmltv_url"] == "/xmltv/cable-hd.xml"

    cloned_cfg = client.get("/api/profiles/cable-hd/config").json()
    assert cloned_cfg["settings"]["zipcode"] == "90210"

    # Cannot delete default
    assert client.delete("/api/profiles/default").status_code == 400
    # Can delete cloned profile
    assert client.delete("/api/profiles/cable-hd").status_code == 200


def test_config_validation_raw_xml_and_backups(client):
    cfg = client.get("/api/profiles/default/config").json()
    # Invalid days -> 400
    bad = dict(cfg["settings"], days=99)
    r = client.put(
        "/api/profiles/default/config",
        json={"settings": bad, "image_sources": cfg["image_sources"]},
    )
    assert r.status_code == 400

    # Valid save creates backup
    good = dict(cfg["settings"], zipcode="J3B1M4", days=10, redays=5)  # redays auto-bumped >= days
    r = client.put(
        "/api/profiles/default/config",
        json={"settings": good, "image_sources": cfg["image_sources"]},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["settings"]["zipcode"] == "J3B1M4"
    assert body["settings"]["redays"] == 10
    assert len(body["backups"]) >= 1

    # Restore backup reverts zipcode back to 92101
    backup_name = body["backups"][0]["filename"]
    restored = client.post(f"/api/profiles/default/config/backups/{backup_name}/restore")
    assert restored.status_code == 200
    assert restored.json()["settings"]["zipcode"] == "92101"

    # Invalid raw XML rejected
    bad_xml = client.put("/api/profiles/default/config/raw", json={"raw_xml": "<settings><broken"})
    assert bad_xml.status_code == 400


def test_lineup_detection_us_and_canada(client):
    r_us = client.post("/api/tools/detect-lineup", json={"postal_code": "92101", "lineupid": "auto"})
    assert r_us.status_code == 200
    data_us = r_us.json()
    assert data_us["country"] == "USA"
    assert data_us["api_lineup_id"] == "USA-OTA92101-DEFAULT"

    r_ca = client.post("/api/tools/detect-lineup", json={"postal_code": "J3B 1M4", "lineupid": "auto"})
    assert r_ca.status_code == 200
    data_ca = r_ca.json()
    assert data_ca["country"] == "CAN"
    assert data_ca["api_lineup_id"] == "CAN-OTAJ3B1M4-DEFAULT"

    r_bad = client.post("/api/tools/detect-lineup", json={"postal_code": "INVALID"})
    assert r_bad.status_code == 400


def test_search_lineups_endpoint(client, monkeypatch):
    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "Providers": [
                    {
                        "type": "OTA",
                        "device": "",
                        "lineupId": "USA-lineupId-DEFAULT",
                        "name": "Local Over the Air Broadcast",
                        "location": "",
                        "headendId": "lineupId",
                    },
                    {
                        "type": "CABLE",
                        "device": "X",
                        "lineupId": "USA-CA04486-DEFAULT",
                        "name": "Cox Comm South County - Digital",
                        "location": "San Diego",
                        "headendId": "CA04486",
                    },
                    {
                        "type": "SATELLITE",
                        "device": "X",
                        "lineupId": "USA-DISH825-DEFAULT",
                        "name": "DISH San Diego - Satellite",
                        "location": "San Diego",
                        "headendId": "DISH825",
                    },
                ]
            }

    monkeypatch.setattr("app.integrations.requests.get", lambda *a, **kw: _FakeResp())
    r = client.post("/api/tools/search-lineups", json={"postal_code": "92101"})
    assert r.status_code == 200
    body = r.json()
    assert body["country"] == "USA"
    assert len(body["lineups"]) == 3
    assert body["lineups"][0]["lineupid"] == "auto"
    assert body["lineups"][1]["lineupid"] == "USA-CA04486-X"
    assert body["lineups"][1]["headend_id"] == "CA04486"
    assert body["lineups"][1]["tvtv_url"].endswith("/luUSA-CA04486-X")
    assert body["lineups"][2]["lineupid"] == "USA-DISH825-X"


def test_schedule_crud_and_cron_preview(client):
    prev = client.get("/api/tools/cron-preview", params={"expr": "0 */6 * * *", "count": 4})
    assert prev.status_code == 200
    assert prev.json()["valid"] is True
    assert len(prev.json()["next_runs"]) == 4

    bad = client.put(
        "/api/profiles/default/schedule",
        json={"enabled": True, "cron_expr": "not a cron", "run_on_startup": False},
    )
    assert bad.status_code == 400

    ok = client.put(
        "/api/profiles/default/schedule",
        json={
            "enabled": True,
            "cron_expr": "30 4 * * *",
            "run_on_startup": True,
            "log_level": "debug",
            "refresh_override": "24",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["enabled"] is True
    assert len(ok.json()["next_runs"]) == 5


def test_stations_epg_xmltv_cache_and_logs(client):
    paths = profile_paths("default")
    paths["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    (paths["cache_dir"] / "xmltv.xml.20261201_030000").write_text(SAMPLE_XMLTV, encoding="utf-8")
    with gzip.open(paths["guide_dir"] / "2026120218.json.gz", "wb") as f:
        f.write(json.dumps(SAMPLE_GUIDE_BLOCK).encode("utf-8"))
    (paths["series_dir"] / "SH001.json").write_text('{"title":"Test"}', encoding="utf-8")
    paths["log_file"].write_text(
        "2026/12/02 03:00:01 INFO     Session started\n2026/12/02 03:00:05 WARNING  Rate limit hit\n",
        encoding="utf-8",
    )

    # Public XMLTV endpoints (.xml and .xml.gz)
    xml_resp = client.get("/xmltv.xml")
    assert xml_resp.status_code == 200
    assert "Evening News" in xml_resp.text

    gz_resp = client.get("/xmltv.xml.gz")
    assert gz_resp.status_code == 200
    assert "Evening News" in gzip.decompress(gz_resp.content).decode("utf-8")

    # EPG Inspector
    summary = client.get("/api/profiles/default/epg/summary").json()
    assert summary["channels_count"] == 2
    assert summary["programmes_count"] == 2

    progs = client.get("/api/profiles/default/epg/programmes", params={"q": "galaxies"}).json()
    assert progs["total"] == 1
    assert progs["items"][0]["title"] == "Space Documentary"

    # Station Picker discovery + slist save
    st = client.get("/api/profiles/default/stations").json()
    assert st["source"] == "guide_cache"
    assert len(st["stations"]) == 2

    filt = client.put("/api/profiles/default/stations/filter", json={"station_ids": ["10101"]}).json()
    assert filt["slist"] == "10101"
    assert filt["count"] == 1

    # Cache overview + restore + clear
    cache = client.get("/api/profiles/default/cache").json()
    assert cache["guide"]["files"] == 1
    assert cache["series"]["files"] == 1
    assert cache["xmltv_backups"]["files"] == 1

    rest = client.post("/api/profiles/default/cache/backups/xmltv.xml.20261201_030000/restore")
    assert rest.status_code == 200

    cleared = client.post("/api/profiles/default/cache/clear", json={"scope": "guide"}).json()
    assert cleared["removed_files"] == 1
    assert cleared["overview"]["guide"]["files"] == 0

    # Logs listing & filtering
    logs = client.get("/api/profiles/default/logs").json()
    assert any(f["filename"] == "gracenote2epg.log" for f in logs["files"])

    tail = client.get("/api/profiles/default/logs/tail", params={"level": "WARNING"}).json()
    assert tail["returned_lines"] == 1
    assert "Rate limit" in tail["lines"][0]


def test_optional_auth_and_xmltv_api_key(auth_client):
    # Unauthenticated API blocked
    assert auth_client.get("/api/profiles").status_code == 401

    # Write sample XMLTV
    paths = profile_paths("default")
    paths["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")

    # XMLTV blocked without key
    assert auth_client.get("/xmltv.xml").status_code == 401
    # Allowed with ?key=
    assert auth_client.get("/xmltv.xml?key=feedkey123").status_code == 200
    # Allowed with X-API-Key header
    assert auth_client.get("/xmltv.xml", headers={"X-API-Key": "feedkey123"}).status_code == 200

    # Bad login rejected
    assert auth_client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    # Good login sets cookie and unlocks API
    login = auth_client.post("/api/auth/login", json={"username": "admin", "password": "supersecret"})
    assert login.status_code == 200
    assert auth_client.get("/api/profiles").status_code == 200


def test_parse_run_stats():
    sample_log = """
    INFO: gracenote2epg completed in 12.45 seconds
    INFO: 42 Stations and 1850 Episodes written to xmltv.xml file
    INFO: Final download statistics:
    INFO:   Guide blocks: 16 downloaded, 40 cached, 0 failed
    INFO:   Series details: 5 downloaded, 310 cached, 1 failed
    INFO:   Network requests: 21 total, 2 rate-limited/blocked
    """
    st = parse_run_stats(sample_log)
    assert st["stations_count"] == 42
    assert st["episodes_count"] == 1850
    assert st["guide_downloaded"] == 16
    assert st["guide_cached"] == 40
    assert st["series_cached"] == 310
    assert st["network_requests"] == 21
    assert st["rate_limited"] == 2


def test_full_portal_backup_preview_and_restore(client):
    # Customize default profile + schedule + create a second profile
    cfg = client.get("/api/profiles/default/config").json()
    cfg["settings"]["zipcode"] = "90210"
    cfg["settings"]["slist"] = "10101,20202"
    assert client.put(
        "/api/profiles/default/config",
        json={"settings": cfg["settings"], "image_sources": cfg["image_sources"]},
    ).status_code == 200
    assert client.put(
        "/api/profiles/default/schedule",
        json={
            "enabled": True,
            "cron_expr": "15 4 * * *",
            "run_on_startup": True,
            "log_level": "debug",
            "refresh_override": "24",
        },
    ).status_code == 200
    assert client.post(
        "/api/profiles",
        json={"id": "cable-hd", "name": "Cable HD", "description": "Cable lineup", "clone_from": "default"},
    ).status_code == 201

    # Export full backup JSON
    exp = client.get("/api/backup/export")
    assert exp.status_code == 200
    backup_bytes = exp.content
    bundle = exp.json()
    assert bundle["format"] == "gracenote2epg-portal-backup"
    assert len(bundle["profiles"]) == 2

    # Mutate live state: change default zipcode, delete cable-hd, add extra profile
    cfg["settings"]["zipcode"] = "92101"
    cfg["settings"]["slist"] = ""
    client.put(
        "/api/profiles/default/config",
        json={"settings": cfg["settings"], "image_sources": cfg["image_sources"]},
    )
    client.delete("/api/profiles/cable-hd")
    client.post("/api/profiles", json={"id": "temp-extra", "name": "Temp Extra"})

    # Dry-run preview
    prev = client.post(
        "/api/backup/preview",
        files={"file": ("backup.json", backup_bytes, "application/json")},
    )
    assert prev.status_code == 200
    prev_data = prev.json()
    assert prev_data["profile_count"] == 2
    actions = {p["id"]: p["action"] for p in prev_data["profiles"]}
    assert actions == {"default": "update", "cable-hd": "create"}
    assert prev_data["would_delete_on_replace"] == ["temp-extra"]

    # Merge restore keeps temp-extra, restores default + recreates cable-hd
    rest_merge = client.post(
        "/api/backup/restore",
        files={"file": ("backup.json", backup_bytes, "application/json")},
        data={"mode": "merge"},
    )
    assert rest_merge.status_code == 200
    assert rest_merge.json()["created"] == ["cable-hd"]
    assert rest_merge.json()["updated"] == ["default"]
    assert rest_merge.json()["deleted"] == []
    assert client.get("/api/profiles/default/config").json()["settings"]["zipcode"] == "90210"
    assert client.get("/api/profiles/default/config").json()["settings"]["slist"] == "10101,20202"
    assert client.get("/api/profiles/default/schedule").json()["cron_expr"] == "15 4 * * *"
    assert any(p["id"] == "temp-extra" for p in client.get("/api/profiles").json()["profiles"])

    # Replace restore removes temp-extra
    rest_replace = client.post(
        "/api/backup/restore",
        files={"file": ("backup.json", backup_bytes, "application/json")},
        data={"mode": "replace"},
    )
    assert rest_replace.status_code == 200
    assert rest_replace.json()["deleted"] == ["temp-extra"]
    assert not any(p["id"] == "temp-extra" for p in client.get("/api/profiles").json()["profiles"])

    # Invalid backup rejected
    bad = client.post(
        "/api/backup/preview",
        files={"file": ("bad.json", b'{"format":"wrong"}', "application/json")},
    )
    assert bad.status_code == 400


def test_single_profile_xml_import_export_and_snapshots(client):
    # Download active XML
    dl = client.get("/api/profiles/default/config/download")
    assert dl.status_code == 200
    xml_bytes = dl.content
    assert b"<settings" in xml_bytes

    # Create manual snapshot, download it, delete it
    snap = client.post("/api/profiles/default/config/backups")
    assert snap.status_code == 201
    fname = snap.json()["created"]["filename"]
    assert client.get(f"/api/profiles/default/config/backups/{fname}/download").status_code == 200
    assert client.delete(f"/api/profiles/default/config/backups/{fname}").status_code == 200

    # Import modified XML file
    modified = xml_bytes.replace(b">92101<", b">60601<")
    imp = client.post(
        "/api/profiles/default/config/import",
        files={"file": ("gracenote2epg.xml", modified, "application/xml")},
    )
    assert imp.status_code == 200
    assert imp.json()["settings"]["zipcode"] == "60601"


SAMPLE_XMLTV_SECOND = """<?xml version="1.0" encoding="UTF-8"?>
<tv generator-info-name="gracenote2epg">
  <channel id="30303.gracenote2epg">
    <display-name>206 ESPN</display-name>
    <display-name>ESPN</display-name>
    <display-name>206</display-name>
    <icon src="https://tmsimg.fancybits.co/assets/s30303.png"/>
  </channel>
  <programme start="20261202200000 +0000" stop="20261202220000 +0000" channel="30303.gracenote2epg">
    <title>SportsCenter Live</title>
    <desc>Sports highlights and analysis.</desc>
  </programme>
</tv>
"""

SAMPLE_M3U_ONE = """#EXTM3U
#EXTINF:-1 tvg-id="KGTV.us" tvg-chno="5.1" group-title="Locals",KGTV HD
#EXTVLCOPT:http-user-agent=CustomPlayer/1.0
http://192.168.1.50:5004/auto/v5.1
#EXTINF:-1 tvg-chno="99" group-title="Skip",Hidden Channel
http://192.168.1.50:5004/auto/v99
"""

SAMPLE_M3U_TWO = """#EXTM3U
#EXTINF:-1 tvg-chno="206" group-title="Sports",ESPN HD
http://iptv.example.local/live/espn.ts
"""


def test_m3u_multi_profile_mapping_and_combined_outputs(client):
    # Create a second EPG profile and populate XMLTV for both profiles
    assert client.post(
        "/api/profiles",
        json={"id": "directv", "name": "DirecTV", "description": "Sat"},
    ).status_code == 201
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    profile_paths("directv")["xmltv_file"].write_text(SAMPLE_XMLTV_SECOND, encoding="utf-8")

    # Load two M3U sources (paste + file upload) — auto-match runs automatically on import
    r1 = client.post(
        "/api/m3u/sources/paste",
        json={"id": "ota-tuner", "name": "OTA Tuner", "content": SAMPLE_M3U_ONE},
    )
    assert r1.status_code == 201
    assert r1.json()["sync"]["total"] == 2
    assert r1.json()["auto_match"]["matched"] == 1  # KGTV -> default

    r2 = client.post(
        "/api/m3u/sources/upload",
        data={"id": "sports-iptv", "name": "Sports IPTV"},
        files={"file": ("sports.m3u", SAMPLE_M3U_TWO.encode("utf-8"), "audio/x-mpegurl")},
    )
    assert r2.status_code == 201
    assert r2.json()["sync"]["total"] == 1
    assert r2.json()["auto_match"]["matched"] == 1  # ESPN -> directv

    # Re-run explicit auto-match with overwrite_existing=True across BOTH EPG profiles
    match = client.post(
        "/api/m3u/auto-match",
        json={"profile_ids": ["default", "directv"], "match_by_number": True, "overwrite_existing": True},
    )
    assert match.status_code == 200
    assert match.json()["matched"] == 2  # KGTV -> default, ESPN -> directv

    # Even while enabled, unmapped "Hidden Channel" is excluded by default (only_mapped_channels=True)
    assert "Hidden Channel" not in client.get("/playlist.m3u").text

    # Disable "Hidden Channel" and customize ESPN channel number/name (overrides EPG defaults)
    chs = client.get("/api/m3u/channels").json()["channels"]
    hidden = next(c for c in chs if c["name"] == "Hidden Channel")
    espn = next(c for c in chs if c["name"] == "ESPN HD")
    assert client.put(f"/api/m3u/channels/{hidden['id']}", json={"enabled": False}).status_code == 200
    assert client.put(
        f"/api/m3u/channels/{espn['id']}",
        json={"custom_chno": "500", "custom_name": "ESPN Sports"},
    ).status_code == 200

    # Verify custom combined M3U (/playlist.m3u)
    m3u_resp = client.get("/playlist.m3u")
    assert m3u_resp.status_code == 200
    m3u_text = m3u_resp.text
    assert 'url-tvg="http://testserver/xmltv/combined.xml"' in m3u_text
    assert 'tvg-id="default.10101.gracenote2epg"' in m3u_text
    assert 'tvg-id="directv.30303.gracenote2epg"' in m3u_text
    assert 'tvg-chno="500"' in m3u_text
    assert ",ESPN Sports" in m3u_text
    assert "#EXTVLCOPT:http-user-agent=CustomPlayer/1.0" in m3u_text
    assert "Hidden Channel" not in m3u_text
    # EPG icon inherited when M3U had no tvg-logo
    assert 'tvg-logo="https://tmsimg.fancybits.co/assets/s30303.png"' in m3u_text

    # Verify custom combined XMLTV (/xmltv/combined.xml and .xml.gz)
    epg_resp = client.get("/xmltv/combined.xml")
    assert epg_resp.status_code == 200
    epg_xml = epg_resp.text
    assert 'id="default.10101.gracenote2epg"' in epg_xml
    assert 'channel="default.10101.gracenote2epg"' in epg_xml
    assert "Evening News" in epg_xml
    assert 'id="directv.30303.gracenote2epg"' in epg_xml
    assert "SportsCenter Live" in epg_xml
    # Unmapped channel 20202 from default should NOT bloat mapped combined XMLTV
    assert "Space Documentary" not in epg_xml

    # scope=all includes unmapped channels too
    epg_all = client.get("/xmltv/combined.xml?scope=all")
    assert epg_all.status_code == 200
    assert "Space Documentary" in epg_all.text

    # Gzip endpoint works
    gz_resp = client.get("/xmltv/combined.xml.gz")
    assert gz_resp.status_code == 200
    assert "SportsCenter Live" in gzip.decompress(gz_resp.content).decode("utf-8")

    # Full portal backup includes M3U sources & restores mappings cleanly
    backup_bytes = client.get("/api/backup/export").content
    assert client.delete("/api/m3u/sources/sports-iptv").status_code == 200
    rest = client.post(
        "/api/backup/restore",
        files={"file": ("full.json", backup_bytes, "application/json")},
        data={"mode": "merge"},
    )
    assert rest.status_code == 200
    assert rest.json()["m3u_sources_restored"] == 2
    assert 'tvg-id="directv.30303.gracenote2epg"' in client.get("/playlist.m3u").text


def test_xtream_codes_api_end_to_end(client):
    import base64

    # Prepare two EPG profiles + M3U channels mapped across both
    assert client.post("/api/profiles", json={"id": "directv", "name": "DirecTV"}).status_code == 201
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    profile_paths("directv")["xmltv_file"].write_text(SAMPLE_XMLTV_SECOND, encoding="utf-8")
    assert client.post(
        "/api/m3u/sources/paste",
        json={"id": "ota", "name": "OTA", "content": SAMPLE_M3U_ONE},
    ).status_code == 201
    assert client.post(
        "/api/m3u/sources/paste",
        json={"id": "sports", "name": "Sports", "content": SAMPLE_M3U_TWO},
    ).status_code == 201
    assert client.post(
        "/api/m3u/auto-match",
        json={"profile_ids": ["default", "directv"], "match_by_number": True},
    ).status_code == 200

    # Configure known Xtream credentials
    cfg = client.put(
        "/api/xtream/config",
        json={"enabled": True, "username": "tivimate", "password": "secret99", "stream_mode": "redirect"},
    )
    assert cfg.status_code == 200
    assert cfg.json()["username"] == "tivimate"

    # Bad login returns auth: 0
    bad = client.get("/player_api.php", params={"username": "tivimate", "password": "wrong"})
    assert bad.status_code == 200
    assert bad.json()["user_info"]["auth"] == 0

    # Valid login (GET & POST)
    auth = client.post("/player_api.php", data={"username": "tivimate", "password": "secret99"})
    assert auth.status_code == 200
    assert auth.json()["user_info"]["auth"] == 1
    assert auth.json()["user_info"]["status"] == "Active"

    # Categories & live streams (only EPG-matched channels appear; EPG name/number used)
    cats = client.get(
        "/player_api.php",
        params={"username": "tivimate", "password": "secret99", "action": "get_live_categories"},
    ).json()
    cat_names = [c["category_name"] for c in cats]
    assert "Locals" in cat_names
    assert "Sports" in cat_names
    assert "Skip" not in cat_names  # Unmapped "Hidden Channel" excluded

    streams = client.get(
        "/player_api.php",
        params={"username": "tivimate", "password": "secret99", "action": "get_live_streams"},
    ).json()
    assert len(streams) == 2
    espn = next(s for s in streams if s["name"] == "ESPN")
    assert espn["epg_channel_id"] == "directv.30303.gracenote2epg"
    assert espn["stream_icon"] == "https://tmsimg.fancybits.co/assets/s30303.png"

    # VOD/Series return empty list gracefully
    assert client.get(
        "/player_api.php",
        params={"username": "tivimate", "password": "secret99", "action": "get_vod_streams"},
    ).json() == []

    # Simple EPG data table returns base64-encoded show title
    epg_tbl = client.get(
        "/player_api.php",
        params={
            "username": "tivimate",
            "password": "secret99",
            "action": "get_simple_data_table",
            "stream_id": espn["stream_id"],
        },
    ).json()
    assert len(epg_tbl["epg_listings"]) == 1
    decoded_title = base64.b64decode(epg_tbl["epg_listings"][0]["title"]).decode("utf-8")
    assert decoded_title == "SportsCenter Live"

    # xmltv.php & get.php
    assert client.get("/xmltv.php", params={"username": "tivimate", "password": "wrong"}).status_code == 401
    xmltv_php = client.get("/xmltv.php", params={"username": "tivimate", "password": "secret99"})
    assert xmltv_php.status_code == 200
    assert 'id="directv.30303.gracenote2epg"' in xmltv_php.text
    assert "SportsCenter Live" in xmltv_php.text

    get_php = client.get("/get.php", params={"username": "tivimate", "password": "secret99"})
    assert get_php.status_code == 200
    assert "/xmltv.php?username=tivimate&password=secret99" in get_php.text

    # Live stream playback redirect (both /live/... and compact /user/pass/id.ts)
    r_live = client.get(
        f"/live/tivimate/secret99/{espn['stream_id']}.ts",
        follow_redirects=False,
    )
    assert r_live.status_code == 302
    assert r_live.headers["location"] == "http://iptv.example.local/live/espn.ts"

    r_compact = client.get(
        f"/tivimate/secret99/{espn['stream_id']}.m3u8",
        follow_redirects=False,
    )
    assert r_compact.status_code == 302
    assert r_compact.headers["location"] == "http://iptv.example.local/live/espn.ts"

    # Disabling Xtream blocks access
    client.put(
        "/api/xtream/config",
        json={"enabled": False, "username": "tivimate", "password": "secret99", "stream_mode": "redirect"},
    )
    assert client.get("/player_api.php", params={"username": "tivimate", "password": "secret99"}).json()["user_info"]["auth"] == 0
    assert client.get("/xmltv.php", params={"username": "tivimate", "password": "secret99"}).status_code == 401


def test_xmltv_index_cache_and_invalidation(client):
    import time

    paths = profile_paths("default")
    # Build a 2,500-programme XMLTV file
    lines = ['<?xml version="1.0" encoding="UTF-8"?><tv>']
    for ch in range(1, 51):
        lines.append(
            f'<channel id="{ch}.gracenote2epg"><display-name>{ch} CH{ch}</display-name><display-name>{ch}</display-name></channel>'
        )
    for ch in range(1, 51):
        for p in range(50):
            lines.append(
                f'<programme start="20261204000000 +0000" stop="20261204010000 +0000" channel="{ch}.gracenote2epg">'
                f"<title>Show {ch}-{p}</title></programme>"
            )
    lines.append("</tv>")
    paths["xmltv_file"].write_text("\n".join(lines), encoding="utf-8")

    # First call builds index & writes sidecar
    s1 = client.get("/api/profiles/default/epg/summary").json()
    assert s1["channels_count"] == 50
    assert s1["programmes_count"] == 2500
    assert (paths["cache_dir"] / ".xmltv_index.json").exists()

    # Cached calls (summary, channels, and paginated programmes) should be blazing fast
    t0 = time.perf_counter()
    for _ in range(10):
        assert client.get("/api/profiles/default/epg/summary").status_code == 200
        assert len(client.get("/api/profiles/default/epg/channels").json()["channels"]) == 50
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0  # 20 API calls well under 1s total

    # Browsing programmes with early exit returns accurate total and 25 items
    progs = client.get("/api/profiles/default/epg/programmes", params={"limit": 25}).json()
    assert progs["total"] == 2500
    assert len(progs["items"]) == 25

    # Updating xmltv.xml invalidates cache automatically
    paths["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    s2 = client.get("/api/profiles/default/epg/summary").json()
    assert s2["channels_count"] == 2
    assert s2["programmes_count"] == 2


def test_m3u_output_only_mapped_and_epg_metadata(client):
    """Verify automatic matching with HD/DT suffixes, EPG-only filtering, and EPG ch#/name output."""
    epg_xml = """<?xml version="1.0" encoding="UTF-8"?>
<tv generator-info-name="gracenote2epg">
  <channel id="10101.gracenote2epg">
    <display-name>5.1 KGTVDT</display-name>
    <display-name>ABC</display-name>
    <display-name>KGTVDT</display-name>
    <display-name>5.1</display-name>
    <icon src="https://tmsimg.fancybits.co/assets/s10101.png"/>
  </channel>
  <channel id="30303.gracenote2epg">
    <display-name>206 ESPNHD</display-name>
    <display-name>ESPNHD</display-name>
    <display-name>206</display-name>
    <icon src="https://tmsimg.fancybits.co/assets/s30303.png"/>
  </channel>
  <programme start="20261202200000 +0000" stop="20261202210000 +0000" channel="30303.gracenote2epg">
    <title>SportsCenter</title>
  </programme>
</tv>
"""
    profile_paths("default")["xmltv_file"].write_text(epg_xml, encoding="utf-8")

    iptv_m3u = """#EXTM3U
#EXTINF:-1 tvg-chno="999" group-title="USA Sports",US: ESPN FHD
http://iptv.example.local/live/espn_fhd.ts
#EXTINF:-1 tvg-chno="888" group-title="USA Locals",[US] KGTV HD
http://iptv.example.local/live/kgtv.ts
#EXTINF:-1 tvg-chno="777" group-title="Misc",Random Unmatched Channel
http://iptv.example.local/live/random.ts
"""
    r = client.post(
        "/api/m3u/sources/paste",
        json={"id": "iptv", "name": "IPTV", "content": iptv_m3u},
    )
    assert r.status_code == 201
    assert r.json()["auto_match"]["matched"] == 2
    assert r.json()["auto_match"]["unmatched"] == 1

    # Default output rules: only matched channels are enabled, using EPG channel numbers & EPG names
    summary = client.get("/api/m3u/summary").json()["summary"]
    assert summary["enabled_channels_count"] == 2
    assert summary["mapped_channels_count"] == 2
    assert summary["unmapped_channels_count"] == 1
    assert summary["output_channels_count"] == 2
    assert summary["output_config"]["only_mapped_channels"] is True

    m3u_text = client.get("/playlist.m3u").text
    assert "Random Unmatched Channel" not in m3u_text
    assert 'tvg-chno="999"' not in m3u_text
    assert 'tvg-chno="888"' not in m3u_text
    assert 'tvg-chno="5.1"' in m3u_text
    assert 'tvg-chno="206"' in m3u_text
    assert ",KGTVDT (ABC)" in m3u_text
    assert ",ESPNHD" in m3u_text

    # Switch EPG name style to "primary" -> uses "<num> <callsign>"
    upd = client.put(
        "/api/m3u/output-config",
        json={
            "only_mapped_channels": True,
            "use_epg_channel_number": True,
            "use_epg_channel_name": True,
            "use_epg_logo": True,
            "epg_name_style": "primary",
            "auto_match_on_import": True,
        },
    )
    assert upd.status_code == 200
    m3u_primary = client.get("/playlist.m3u").text
    assert ",5.1 KGTVDT" in m3u_primary
    assert ",206 ESPNHD" in m3u_primary

    # Even with only_mapped_channels=False, unmapped channels remain disabled (not in output)
    upd2 = client.put(
        "/api/m3u/output-config",
        json={
            "only_mapped_channels": False,
            "use_epg_channel_number": True,
            "use_epg_channel_name": True,
            "use_epg_logo": True,
            "epg_name_style": "callsign",
            "auto_match_on_import": True,
        },
    )
    assert upd2.status_code == 200
    assert upd2.json()["summary"]["output_channels_count"] == 2
    m3u_all = client.get("/playlist.m3u").text
    assert "Random Unmatched Channel" not in m3u_all
    assert ",KGTVDT" in m3u_all
    assert ",KGTVDT (ABC)" not in m3u_all

    # Backup & restore preserves output_config
    backup_bytes = client.get("/api/backup/export").content
    client.put(
        "/api/m3u/output-config",
        json={
            "only_mapped_channels": True,
            "use_epg_channel_number": False,
            "use_epg_channel_name": False,
            "use_epg_logo": False,
            "epg_name_style": "clean",
            "auto_match_on_import": False,
        },
    )
    rest = client.post(
        "/api/backup/restore",
        files={"file": ("full.json", backup_bytes, "application/json")},
        data={"mode": "replace"},
    )
    assert rest.status_code == 200
    restored_cfg = client.get("/api/m3u/output-config").json()
    assert restored_cfg["only_mapped_channels"] is False
    assert restored_cfg["epg_name_style"] == "callsign"


def test_stalker_portal_emulator_end_to_end(client, monkeypatch):
    """End-to-end test of Stalker/Ministra STB handshake, auth, channel import, EPG match, playback, and backup."""
    from app.stalker_service import (
        StalkerClient,
        candidate_portal_endpoints,
        normalize_mac,
        strip_cmd_prefix,
    )

    assert normalize_mac("00-1a-79-ab-cd-ef") == "00:1A:79:AB:CD:EF"
    assert strip_cmd_prefix("ffrt http://cdn.example.local/live/101.ts") == "http://cdn.example.local/live/101.ts"
    eps = candidate_portal_endpoints("http://stalker.example.local:8080/c/")
    assert eps[0] == "http://stalker.example.local:8080/portal.php"

    # Seed EPG profiles
    assert client.post("/api/profiles", json={"id": "directv", "name": "DirecTV"}).status_code == 201
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    profile_paths("directv")["xmltv_file"].write_text(SAMPLE_XMLTV_SECOND, encoding="utf-8")

    # Mock Stalker portal HTTP responses
    call_log = []

    class FakeResp:
        def __init__(self, payload: dict, status_code: int = 200):
            self._payload = payload
            self.status_code = status_code
            self.text = json.dumps(payload)

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    def fake_session_get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        params = params or {}
        headers = headers or {}
        call_log.append((url, params.get("type"), params.get("action"), headers.get("Cookie", "")))
        assert "00%3A1A%3A79%3A11%3A22%3A33" in headers.get("Cookie", "")
        assert "MAG200" in headers.get("User-Agent", "")

        action = params.get("action")
        if action == "handshake":
            return FakeResp({"js": {"token": "TOK_STALKER_123", "random": "rnd99"}})
        if action == "do_auth":
            if params.get("login") == "stbuser" and params.get("password") == "stbpass":
                return FakeResp({"js": True})
            return FakeResp({"js": False})
        if action == "get_profile":
            assert headers.get("Authorization") == "Bearer TOK_STALKER_123"
            return FakeResp(
                {
                    "js": {
                        "id": "42",
                        "mac": "00:1A:79:11:22:33",
                        "login": "stbuser",
                        "status": 1,
                        "expire_billing_date": "2027-12-31",
                    }
                }
            )
        if action == "get_genres":
            return FakeResp(
                {
                    "js": [
                        {"id": "*", "title": "All"},
                        {"id": "10", "title": "USA Locals"},
                        {"id": "20", "title": "USA Sports"},
                    ]
                }
            )
        if action == "get_all_channels":
            return FakeResp(
                {
                    "js": {
                        "data": [
                            {
                                "id": "501",
                                "name": "US: KGTV HD",
                                "number": "901",
                                "tv_genre_id": "10",
                                "logo": "/logos/kgtv.png",
                                "cmd": "ffrt http://origin.stalker.local/play/501",
                                "use_http_tmp_link": "1",
                            },
                            {
                                "id": "502",
                                "name": "US: ESPN FHD",
                                "number": "902",
                                "tv_genre_id": "20",
                                "logo": "",
                                "cmd": "ffmpeg http://origin.stalker.local/play/502",
                                "use_http_tmp_link": "1",
                            },
                            {
                                "id": "503",
                                "name": "Unmapped Promo TV",
                                "number": "903",
                                "tv_genre_id": "20",
                                "logo": "",
                                "cmd": "ffrt http://origin.stalker.local/play/503",
                                "use_http_tmp_link": "1",
                            },
                        ]
                    }
                }
            )
        if action == "create_link":
            assert headers.get("Authorization") == "Bearer TOK_STALKER_123"
            cmd = params.get("cmd", "")
            if "502" in cmd:
                return FakeResp(
                    {"js": {"cmd": "ffmpeg http://stream.stalker.local/live/502.ts?play_token=fresh502"}}
                )
            return FakeResp(
                {"js": {"cmd": "ffrt http://stream.stalker.local/live/501.ts?play_token=fresh501"}}
            )
        return FakeResp({"js": {}})

    monkeypatch.setattr("requests.Session.get", fake_session_get)

    # 1. Invalid MAC rejected with 400
    bad_mac = client.post(
        "/api/m3u/sources/stalker/test",
        json={"portal_url": "http://stalker.example.local:8080/c/", "mac": "not-a-mac"},
    )
    assert bad_mac.status_code == 400

    # 2. Wrong password rejected with 502
    bad_pass = client.post(
        "/api/m3u/sources/stalker/test",
        json={
            "portal_url": "http://stalker.example.local:8080/c/",
            "mac": "00:1a:79:11:22:33",
            "username": "stbuser",
            "password": "wrong",
        },
    )
    assert bad_pass.status_code == 502

    # 3. Valid test connection succeeds
    ok_test = client.post(
        "/api/m3u/sources/stalker/test",
        json={
            "portal_url": "http://stalker.example.local:8080/c/",
            "mac": "00:1a:79:11:22:33",
            "username": "stbuser",
            "password": "stbpass",
            "stb_type": "MAG254",
        },
    )
    assert ok_test.status_code == 200
    assert ok_test.json()["ok"] is True
    assert ok_test.json()["mac"] == "00:1A:79:11:22:33"
    assert ok_test.json()["genre_count"] == 2
    assert ok_test.json()["account"]["expire_date"] == "2027-12-31"

    # 4. Add Stalker portal source -> fetches 3 channels & auto-matches 2 to EPG
    added = client.post(
        "/api/m3u/sources/stalker",
        json={
            "id": "my-stalker",
            "name": "My Stalker",
            "portal_url": "http://stalker.example.local:8080/c/",
            "mac": "00:1a:79:11:22:33",
            "username": "stbuser",
            "password": "stbpass",
            "stb_type": "MAG254",
            "stream_mode": "redirect",
        },
    )
    assert added.status_code == 201
    body = added.json()
    assert body["source"]["source_type"] == "stalker"
    assert body["source"]["source_config"]["mac"] == "00:1A:79:11:22:33"
    assert body["sync"]["total"] == 3
    assert body["auto_match"]["matched"] == 2  # KGTV + ESPN matched, Promo unmatched

    # 5. Combined M3U includes ONLY the 2 matched channels, using EPG ch#/name & /stalker/play URLs
    m3u_text = client.get("/playlist.m3u").text
    assert "Unmapped Promo TV" not in m3u_text
    assert 'tvg-chno="5.1"' in m3u_text
    assert 'tvg-chno="206"' in m3u_text
    assert ",KGTV" in m3u_text
    assert ",ESPN" in m3u_text
    assert "http://testserver/stalker/play/" in m3u_text

    # 6. Playing a Stalker channel via /stalker/play/{id}.ts calls create_link and 302-redirects
    chs = client.get("/api/m3u/channels?source_id=my-stalker").json()["channels"]
    espn_ch = next(c for c in chs if "ESPN" in c["name"])
    play_resp = client.get(f"/stalker/play/{espn_ch['id']}.ts", follow_redirects=False)
    assert play_resp.status_code == 302
    assert play_resp.headers["location"] == "http://stream.stalker.local/live/502.ts?play_token=fresh502"

    # 7. Xtream Codes /get.php & /live/... also seamlessly play Stalker streams
    client.put(
        "/api/xtream/config",
        json={"enabled": True, "username": "tivimate", "password": "secret99", "stream_mode": "redirect"},
    )
    get_php = client.get("/get.php", params={"username": "tivimate", "password": "secret99"}).text
    assert f"http://testserver/live/tivimate/secret99/{espn_ch['id']}.ts" in get_php
    xt_play = client.get(f"/live/tivimate/secret99/{espn_ch['id']}.ts", follow_redirects=False)
    assert xt_play.status_code == 302
    assert xt_play.headers["location"] == "http://stream.stalker.local/live/502.ts?play_token=fresh502"

    # 8. Refresh Stalker source preserves EPG mappings
    ref = client.post("/api/m3u/sources/my-stalker/refresh")
    assert ref.status_code == 200
    assert ref.json()["source"]["mapped_count"] == 2

    # 9. Full portal backup & restore preserves Stalker source_config
    backup_bytes = client.get("/api/backup/export").content
    assert client.delete("/api/m3u/sources/my-stalker").status_code == 200
    rest = client.post(
        "/api/backup/restore",
        files={"file": ("full.json", backup_bytes, "application/json")},
        data={"mode": "merge"},
    )
    assert rest.status_code == 200
    sources = client.get("/api/m3u/sources").json()["sources"]
    restored_stalker = next(s for s in sources if s["id"] == "my-stalker")
    assert restored_stalker["source_type"] == "stalker"
    assert restored_stalker["source_config"]["mac"] == "00:1A:79:11:22:33"
    assert restored_stalker["source_config"]["username"] == "stbuser"
    assert restored_stalker["source_config"]["password"] == "stbpass"


def test_stalker_empty_profile_phpsessid_and_query_token_fallback(client, monkeypatch):
    """Verify Stalker client preserves PHPSESSID, tolerates empty get_profile/do_auth, and retries with ?token=."""
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")

    class FakeResp:
        def __init__(self, text: str, status_code: int = 200):
            self.text = text
            self.status_code = status_code

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    def fake_get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        params = params or {}
        headers = headers or {}
        action = params.get("action")
        cookie = headers.get("Cookie", "")

        if action == "handshake":
            # Portal sets PHPSESSID in session cookies during handshake
            self.cookies.set("PHPSESSID", "sess_abc_999")
            return FakeResp(json.dumps({"js": {"token": "QTOK_555"}}))

        # Portal strictly requires PHPSESSID to be preserved in Cookie
        if "PHPSESSID=sess_abc_999" not in cookie:
            return FakeResp("")

        # Portal returns empty body on get_profile & do_auth (common on XUI/Xtream-UI Stalker portals)
        if action in ("get_profile", "do_auth"):
            return FakeResp("")

        # Simulate Apache stripping Authorization header: require token in query params!
        if params.get("token") != "QTOK_555":
            return FakeResp("")

        if action == "get_genres":
            return FakeResp(json.dumps({"js": [{"id": "1", "title": "Locals"}]}))
        if action == "get_all_channels":
            return FakeResp(
                json.dumps(
                    {
                        "js": {
                            "data": [
                                {
                                    "id": "10",
                                    "name": "KGTV HD",
                                    "number": "5.1",
                                    "tv_genre_id": "1",
                                    "cmd": "ffrt http://cdn.local/10",
                                }
                            ]
                        }
                    }
                )
            )
        if action == "create_link":
            return FakeResp(json.dumps({"js": {"cmd": "http://cdn.local/live/10.ts?tk=live10"}}))
        return FakeResp("")

    monkeypatch.setattr("requests.Session.get", fake_get)
    monkeypatch.setattr("requests.Session.post", fake_get)

    res = client.post(
        "/api/m3u/sources/stalker",
        json={
            "id": "strict-stalker",
            "name": "Strict Stalker",
            "portal_url": "http://strict.stalker.local/c/",
            "mac": "00:1A:79:99:88:77",
            "username": "u",
            "password": "p",
            "stream_mode": "redirect",
        },
    )
    assert res.status_code == 201
    assert res.json()["sync"]["total"] == 1
    assert res.json()["auto_match"]["matched"] == 1

    ch_id = client.get("/api/m3u/channels?source_id=strict-stalker").json()["channels"][0]["id"]
    play = client.get(f"/stalker/play/{ch_id}.ts", follow_redirects=False)
    assert play.status_code == 302
    assert play.headers["location"] == "http://cdn.local/live/10.ts?tk=live10"


def test_m3u_and_stalker_group_enable_disable_and_refresh_persistence(client, monkeypatch):
    """Verify group enable/disable API filters outputs and stays disabled across playlist refreshes."""
    assert client.post("/api/profiles", json={"id": "directv", "name": "DirecTV"}).status_code == 201
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    profile_paths("directv")["xmltv_file"].write_text(SAMPLE_XMLTV_SECOND, encoding="utf-8")

    playlist_v1 = """#EXTM3U
#EXTINF:-1 tvg-chno="5.1" group-title="Locals",KGTV HD
http://iptv.local/kgtv.ts
#EXTINF:-1 tvg-chno="206" group-title="Sports",ESPN HD
http://iptv.local/espn.ts
"""
    playlist_v2 = playlist_v1 + '#EXTINF:-1 tvg-chno="207" group-title="Sports",ESPN2 HD\nhttp://iptv.local/espn2.ts\n'

    current_m3u = {"body": playlist_v1}
    monkeypatch.setattr("app.m3u_service.fetch_m3u_from_url", lambda _url: current_m3u["body"])

    r = client.post(
        "/api/m3u/sources/url",
        json={"id": "iptv-main", "name": "IPTV Main", "url": "http://iptv.local/list.m3u"},
    )
    assert r.status_code == 201
    assert r.json()["auto_match"]["matched"] == 2

    # Both Locals and Sports are initially enabled and present in /playlist.m3u
    grps = client.get("/api/m3u/groups", params={"source_id": "iptv-main"}).json()["groups"]
    assert {g["group"]: g["enabled"] for g in grps} == {"Locals": True, "Sports": True}
    assert ",ESPN" in client.get("/playlist.m3u").text

    # Disable the "Sports" group
    tog = client.post(
        "/api/m3u/groups/toggle",
        json={"groups": ["Sports"], "enabled": False, "source_id": "iptv-main"},
    )
    assert tog.status_code == 200
    assert tog.json()["updated"] == 1
    assert tog.json()["summary"]["output_channels_count"] == 1
    assert ",ESPN" not in client.get("/playlist.m3u").text
    assert ",KGTV" in client.get("/playlist.m3u").text

    # Refresh source with a NEW channel inside the disabled "Sports" group -> stays disabled!
    current_m3u["body"] = playlist_v2
    ref = client.post("/api/m3u/sources/iptv-main/refresh")
    assert ref.status_code == 200
    assert ref.json()["sync"]["added"] == 1
    grps_after = client.get("/api/m3u/groups", params={"source_id": "iptv-main"}).json()["groups"]
    sports_grp = next(g for g in grps_after if g["group"] == "Sports")
    assert sports_grp["total_count"] == 2
    assert sports_grp["enabled_count"] == 0
    assert sports_grp["enabled"] is False

    # Re-enable "Sports" -> mapped ESPN returns to output; unmapped ESPN2 stays disabled
    tog_on = client.post(
        "/api/m3u/groups/toggle",
        json={"groups": ["Sports"], "enabled": True, "source_id": "iptv-main"},
    )
    assert tog_on.status_code == 200
    assert tog_on.json()["updated"] == 1
    assert ",ESPN" in client.get("/playlist.m3u").text


def test_manual_auto_match_only_matches_enabled_groups(client):
    """Import without auto-match, disable a group, and verify manual Auto-Match skips disabled groups."""
    assert client.post("/api/profiles", json={"id": "directv", "name": "DirecTV"}).status_code == 201
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    profile_paths("directv")["xmltv_file"].write_text(SAMPLE_XMLTV_SECOND, encoding="utf-8")

    playlist = """#EXTM3U
#EXTINF:-1 tvg-chno="5.1" group-title="Locals",KGTV HD
http://iptv.local/kgtv.ts
#EXTINF:-1 tvg-chno="206" group-title="Sports",ESPN HD
http://iptv.local/espn.ts
"""
    # Import with auto_match=False so user can choose enabled groups first
    r = client.post(
        "/api/m3u/sources/paste",
        json={"id": "manual-iptv", "name": "Manual IPTV", "content": playlist, "auto_match": False},
    )
    assert r.status_code == 201
    assert r.json()["auto_match"] is None
    assert client.get("/api/m3u/summary").json()["summary"]["mapped_channels_count"] == 0

    # Disable "Sports" group before running manual auto-match
    assert (
        client.post(
            "/api/m3u/groups/toggle",
            json={"groups": ["Sports"], "enabled": False, "source_id": "manual-iptv"},
        ).status_code
        == 200
    )

    # Manual Auto-Match MUST only scan & match the enabled "Locals" group (skipping "Sports")
    am = client.post(
        "/api/m3u/auto-match",
        json={"source_id": "manual-iptv", "profile_ids": ["default", "directv"], "match_by_number": True},
    )
    assert am.status_code == 200
    data = am.json()
    assert data["total_scanned"] == 1
    assert data["enabled_groups_scanned"] == 1
    assert data["matched"] == 1

    # Verify default channel list hides disabled "Sports" group; include_disabled_groups=true reveals it
    vis_chs = client.get("/api/m3u/channels?source_id=manual-iptv").json()
    assert [c["name"] for c in vis_chs["channels"]] == ["KGTV HD"]
    assert vis_chs["groups"] == ["Locals"]

    # Verify KGTV is mapped and ESPN (in disabled Sports group) remained unmapped
    chs = client.get(
        "/api/m3u/channels?source_id=manual-iptv&include_disabled_groups=true"
    ).json()["channels"]
    kgtv = next(c for c in chs if "KGTV" in c["name"])
    espn = next(c for c in chs if "ESPN" in c["name"])
    assert kgtv["epg_profile_id"] == "default"
    assert espn["epg_profile_id"] is None

    # Now enable Sports and run manual Auto-Match targeting only ["Sports"]
    assert (
        client.post(
            "/api/m3u/groups/toggle",
            json={"groups": ["Sports"], "enabled": True, "source_id": "manual-iptv"},
        ).status_code
        == 200
    )
    am2 = client.post(
        "/api/m3u/auto-match",
        json={
            "source_id": "manual-iptv",
            "profile_ids": ["default", "directv"],
            "groups": ["Sports"],
        },
    )
    assert am2.status_code == 200
    assert am2.json()["total_scanned"] == 1
    assert am2.json()["matched"] == 1
    assert ",ESPN" in client.get("/playlist.m3u").text


def test_stalker_head_proxy_lavf_fallback_hls_rewrite_and_probe(client, monkeypatch):
    """Verify HEAD probing, localhost placeholder rejection, HLS URI rewriting, and MAG->Lavf stream probe."""
    from app.stalker_service import _is_playable_stream_url, rewrite_hls_playlist

    assert not _is_playable_stream_url("http://localhost/ch/501", "http://portal.example.com/c/")
    assert _is_playable_stream_url("http://cdn.example.com/live/501.ts", "http://portal.example.com/c/")

    rewritten = rewrite_hls_playlist(
        '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="keys/k1.key"\nseg_001.ts\n/abs/seg_002.ts\n',
        "http://cdn.example.com/hls/ch1/index.m3u8",
    )
    assert 'URI="http://cdn.example.com/hls/ch1/keys/k1.key"' in rewritten
    assert "http://cdn.example.com/hls/ch1/seg_001.ts" in rewritten
    assert "http://cdn.example.com/abs/seg_002.ts" in rewritten

    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")

    class FakeResp:
        def __init__(self, payload: dict):
            self.text = json.dumps(payload)
            self.status_code = 200

        def raise_for_status(self):
            pass

    def fake_stalker_get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        action = (params or {}).get("action")
        if action == "handshake":
            return FakeResp({"js": {"token": "TOK_PLAY"}})
        if action == "get_profile":
            return FakeResp({"js": {"id": "1"}})
        if action == "get_genres":
            return FakeResp({"js": [{"id": "1", "title": "Locals"}]})
        if action == "get_all_channels":
            return FakeResp(
                {
                    "js": {
                        "data": [
                            {
                                "id": "10",
                                "name": "KGTV",
                                "number": "5.1",
                                "tv_genre_id": "1",
                                "cmd": "ffrt http://localhost/ch/10",
                            }
                        ]
                    }
                }
            )
        if action == "create_link":
            # Simulate portal rejecting forced_storage='undefined' and working on forced_storage=''
            if (params or {}).get("forced_storage") == "undefined":
                return FakeResp({"js": {"cmd": "ffrt http://localhost/ch/10"}})
            return FakeResp({"js": {"cmd": "ffmpeg http://cdn.provider.local/live/10.ts?tk=abc"}})
        return FakeResp({"js": {}})

    monkeypatch.setattr("requests.Session.get", fake_stalker_get)

    add = client.post(
        "/api/m3u/sources/stalker",
        json={
            "id": "vlc-stalker",
            "name": "VLC Stalker",
            "portal_url": "http://portal.provider.local/c/",
            "mac": "00:1A:79:44:55:66",
        },
    )
    assert add.status_code == 201
    # Default stream_mode for Stalker is now 'proxy' for best VLC compatibility
    assert add.json()["source"]["source_config"]["stream_mode"] == "proxy"

    ch_id = client.get("/api/m3u/channels?source_id=vlc-stalker").json()["channels"][0]["id"]

    # HEAD request succeeds (200) for VLC probing without 405
    head_resp = client.head(f"/stalker/play/{ch_id}.ts")
    assert head_resp.status_code == 200
    assert "video/mp2t" in head_resp.headers["content-type"]

    # Probe endpoint falls back from MAG200 (403) -> Lavf (200) and reports bytes read
    class FakeProbeResp:
        def __init__(self, status_code: int, body: bytes = b""):
            self.status_code = status_code
            self.headers = {"content-type": "video/mp2t" if status_code == 200 else "text/html"}
            self._body = body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def iter_content(self, chunk_size=4096):
            yield self._body

    def fake_probe_get(url, headers=None, stream=True, timeout=12, allow_redirects=True):
        ua = (headers or {}).get("User-Agent", "")
        if "MAG200" in ua:
            return FakeProbeResp(403)
        assert "Lavf" in ua
        return FakeProbeResp(200, b"\x47" * 188)

    monkeypatch.setattr("app.stalker_service.requests.get", fake_probe_get)

    probe = client.post(f"/api/m3u/channels/{ch_id}/test-stream")
    assert probe.status_code == 200
    pdata = probe.json()
    assert pdata["ok"] is True
    assert pdata["resolved_url"] == "http://cdn.provider.local/live/10.ts?tk=abc"
    assert pdata["used_user_agent"] == "Lavf"
    assert pdata["bytes_read"] == 188


def test_stalker_empty_stream_param_recovery(client, monkeypatch):
    """Verify recovery when Xtream-UI/XUI create_link returns '&stream=&extension=ts&play_token=...'."""
    from app.stalker_service import (
        _extract_stream_id,
        _has_empty_stream_param,
        _inject_stream_id,
        _is_playable_stream_url,
    )

    broken = "http://tv24.site:80/play/live.php?mac=00:1A:79:B6:F3:2E&stream=&extension=ts&play_token=Tp123"
    assert _has_empty_stream_param(broken) is True
    assert _is_playable_stream_url(broken, "http://tv24.site/c/") is False
    repaired = _inject_stream_id(broken, "77889")
    assert repaired == "http://tv24.site:80/play/live.php?mac=00:1A:79:B6:F3:2E&stream=77889&extension=ts&play_token=Tp123"
    assert _is_playable_stream_url(repaired, "http://tv24.site/c/") is True
    assert _extract_stream_id("ffmpeg http://tv24.site:80/play/live.php?mac=00:1A&stream=77889&extension=ts", "99") == "77889"
    assert _extract_stream_id("ffrt http://localhost/ch/54321_", "99") == "54321"
    assert _extract_stream_id("auto /media/foo", "54321") == "54321"

    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")

    class FakeResp:
        def __init__(self, payload: dict):
            self.text = json.dumps(payload)
            self.status_code = 200

        def raise_for_status(self):
            pass

    def fake_get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        action = (params or {}).get("action")
        if action == "handshake":
            return FakeResp({"js": {"token": "TOK_XUI"}})
        if action == "get_profile":
            return FakeResp({"js": {"id": "1"}})
        if action == "get_genres":
            return FakeResp({"js": [{"id": "1", "title": "USA"}]})
        if action == "get_all_channels":
            return FakeResp(
                {
                    "js": {
                        "data": [
                            {
                                "id": "77889",
                                "name": "KGTV HD",
                                "number": "5.1",
                                "tv_genre_id": "1",
                                "cmd": "ffmpeg http://tv24.site:80/play/live.php?mac=00:1A:79:B6:F3:2E&stream=77889&extension=ts",
                            }
                        ]
                    }
                }
            )
        if action == "create_link":
            cmd_val = (params or {}).get("cmd", "")
            # Simulate XUI portal returning empty stream= unless cmd matches /ch/<id>
            if "/ch/77889" in cmd_val:
                return FakeResp(
                    {
                        "js": {
                            "cmd": "ffmpeg http://tv24.site:80/play/live.php?mac=00:1A:79:B6:F3:2E&stream=77889&extension=ts&play_token=GoodToken99"
                        }
                    }
                )
            return FakeResp({"js": {"cmd": f"ffmpeg {broken}"}})
        return FakeResp({"js": {}})

    monkeypatch.setattr("requests.Session.get", fake_get)

    add = client.post(
        "/api/m3u/sources/stalker",
        json={
            "id": "xui-stalker",
            "name": "XUI Stalker",
            "portal_url": "http://tv24.site/c/",
            "mac": "00:1A:79:B6:F3:2E",
            "stream_mode": "redirect",
        },
    )
    assert add.status_code == 201
    ch_id = client.get("/api/m3u/channels?source_id=xui-stalker").json()["channels"][0]["id"]

    play = client.get(f"/stalker/play/{ch_id}.ts", follow_redirects=False)
    assert play.status_code == 302
    assert (
        play.headers["location"]
        == "http://tv24.site:80/play/live.php?mac=00:1A:79:B6:F3:2E&stream=77889&extension=ts&play_token=GoodToken99"
    )


def test_ai_epg_matching_config_preview_apply_and_backup(client, monkeypatch):
    """End-to-end test for AI provider config, connectivity test, preview, hallucination guard, apply, and backup."""
    epg_xml = """<?xml version="1.0" encoding="UTF-8"?>
<tv generator-info-name="gracenote2epg">
  <channel id="10101.gracenote2epg">
    <display-name>10.1 KAKE</display-name>
    <display-name>ABC</display-name>
    <display-name>KAKE</display-name>
    <display-name>10.1</display-name>
  </channel>
  <channel id="20202.gracenote2epg">
    <display-name>256 TCM</display-name>
    <display-name>Turner Classic Movies</display-name>
    <display-name>TCM</display-name>
    <display-name>256</display-name>
  </channel>
  <programme start="20261202200000 +0000" stop="20261202210000 +0000" channel="10101.gracenote2epg">
    <title>Wichita News</title>
  </programme>
  <programme start="20261202200000 +0000" stop="20261202210000 +0000" channel="20202.gracenote2epg">
    <title>Classic Film</title>
  </programme>
</tv>
"""
    profile_paths("default")["xmltv_file"].write_text(epg_xml, encoding="utf-8")

    # Import playlist without rule auto-match containing tricky channel names + a disabled group
    m3u = """#EXTM3U
#EXTINF:-1 group-title="USA Locals",US: ABC 10 Wichita
http://iptv.local/abc10.ts
#EXTINF:-1 group-title="USA Movies",Turner Classic Movies FHD
http://iptv.local/tcm.ts
#EXTINF:-1 group-title="Disabled Group",Skipped Channel
http://iptv.local/skip.ts
"""
    add = client.post(
        "/api/m3u/sources/paste",
        json={"id": "ai-src", "name": "AI Src", "content": m3u, "auto_match": False},
    )
    assert add.status_code == 201
    assert (
        client.post(
            "/api/m3u/groups/toggle",
            json={"groups": ["Disabled Group"], "enabled": False, "source_id": "ai-src"},
        ).status_code
        == 200
    )

    # Save Gemini AI config -> API key is masked on read and preserved when omitted
    saved = client.put(
        "/api/m3u/ai-config",
        json={
            "provider": "gemini",
            "api_key": "AIzaSecretTestKey9876",
            "model": "gemini-3.5-flash-lite",
            "min_confidence": 0.75,
            "batch_size": 20,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["has_api_key"] is True
    assert "api_key" not in saved.json()
    assert saved.json()["api_key_preview"] == "AIza…9876"

    # Mock Gemini POST responses
    chs = client.get(
        "/api/m3u/channels?source_id=ai-src&include_disabled_groups=true"
    ).json()["channels"]
    abc_ch = next(c for c in chs if "Wichita" in c["name"])
    tcm_ch = next(c for c in chs if "Turner" in c["name"])
    skip_ch = next(c for c in chs if "Skipped" in c["name"])

    class FakeAiResp:
        def __init__(self, payload: dict):
            self.status_code = 200
            self.text = json.dumps(payload)
            self._payload = payload

        def json(self):
            return self._payload

    def fake_post(url, params=None, headers=None, json=None, timeout=None):
        assert "generativelanguage.googleapis.com" in url
        assert (params or {}).get("key") == "AIzaSecretTestKey9876"
        user_txt = json["contents"][0]["parts"][0]["text"]
        if 'Return {"ok": true}' in user_txt:
            return FakeAiResp({"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})
        # Verify disabled group channel was NOT even sent to the LLM!
        assert "Skipped Channel" not in user_txt
        ai_out = {
            "matches": [
                {
                    "channel_id": abc_ch["id"],
                    "epg_key": "default::10101.gracenote2epg",
                    "confidence": 0.94,
                    "reason": "ABC 10 Wichita matches KAKE ABC 10.1",
                },
                {
                    "channel_id": tcm_ch["id"],
                    "epg_key": "default::20202.gracenote2epg",
                    "confidence": 0.98,
                    "reason": "Turner Classic Movies matches TCM",
                },
                # Low-confidence + hallucinated entries MUST be filtered out
                {
                    "channel_id": skip_ch["id"],
                    "epg_key": "default::99999.gracenote2epg",
                    "confidence": 0.99,
                    "reason": "Hallucinated key & disabled channel",
                },
            ]
        }
        return FakeAiResp(
            {"candidates": [{"content": {"parts": [{"text": __import__("json").dumps(ai_out)}]}}]}
        )

    monkeypatch.setattr("app.ai_match_service.requests.post", fake_post)

    # 1. Test AI connectivity
    t_res = client.post("/api/m3u/ai-config/test")
    assert t_res.status_code == 200
    assert t_res.json()["ok"] is True

    # 2. Preview AI matches (dry_run=True) -> does not modify DB yet
    prev = client.post(
        "/api/m3u/ai-match",
        json={"source_id": "ai-src", "profile_ids": ["default"], "dry_run": True},
    )
    assert prev.status_code == 200
    pdata = prev.json()
    assert pdata["processed"] == 2
    assert pdata["suggestions_count"] == 2
    assert pdata["applied_count"] == 0
    assert len(pdata.get("logs", [])) >= 4
    assert any("Batch 1/1" in entry["message"] for entry in pdata["logs"])
    assert client.get("/api/m3u/summary").json()["summary"]["mapped_channels_count"] == 0

    # 2b. Streaming AI match endpoint emits live SSE log events + final result event
    stream_res = client.post(
        "/api/m3u/ai-match/stream",
        json={"source_id": "ai-src", "profile_ids": ["default"], "dry_run": True},
    )
    assert stream_res.status_code == 200
    assert "text/event-stream" in stream_res.headers.get("content-type", "")
    sse_text = stream_res.text
    assert "event: log" in sse_text
    assert "event: result" in sse_text
    result_blocks = [b for b in sse_text.split("\n\n") if b.startswith("event: result")]
    assert len(result_blocks) == 1
    result_data_line = next(line for line in result_blocks[0].splitlines() if line.startswith("data:"))
    stream_payload = json.loads(result_data_line[5:].strip())
    assert stream_payload["suggestions_count"] == 2
    assert len(stream_payload["logs"]) >= 4

    # 3. Apply reviewed suggestions -> updates DB and combined /playlist.m3u
    app_res = client.post(
        "/api/m3u/ai-match/apply",
        json={
            "matches": [
                {
                    "channel_id": s["channel_id"],
                    "epg_profile_id": s["epg_profile_id"],
                    "epg_channel_id": s["epg_channel_id"],
                }
                for s in pdata["suggestions"]
            ]
        },
    )
    assert app_res.status_code == 200
    assert app_res.json()["applied"] == 2
    m3u_out = client.get("/playlist.m3u").text
    assert ",KAKE (ABC)" in m3u_out
    assert ",TCM (Turner Classic Movies)" in m3u_out
    assert "Skipped Channel" not in m3u_out

    # 4. Full portal backup & restore preserves AI config
    backup_bytes = client.get("/api/backup/export").content
    client.put("/api/m3u/ai-config", json={"provider": "openai", "clear_api_key": True})
    assert client.get("/api/m3u/ai-config").json()["has_api_key"] is False
    rest = client.post(
        "/api/backup/restore",
        files={"file": ("full.json", backup_bytes, "application/json")},
        data={"mode": "merge"},
    )
    assert rest.status_code == 200
    restored_ai = client.get("/api/m3u/ai-config").json()
    assert restored_ai["provider"] == "gemini"
    assert restored_ai["has_api_key"] is True
    assert restored_ai["api_key_preview"] == "AIza…9876"


def test_full_field_rule_and_ai_epg_matching(client, monkeypatch):
    """Verify both rule-based and AI matchers use tvg_name, tvg_id, logo assets, group, categories, and sample shows."""
    assert client.post("/api/profiles", json={"id": "directv", "name": "DirecTV"}).status_code == 201
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    profile_paths("directv")["xmltv_file"].write_text(SAMPLE_XMLTV_SECOND, encoding="utf-8")

    # Channels with unhelpful display names that MUST match via logo asset ID, Zap2it tvg-id, and logo filename!
    m3u = """#EXTM3U
#EXTINF:-1 tvg-logo="https://tmsimg.fancybits.co/assets/s10101_h3_aa.png" group-title="Locals",Generic Feed 1
http://iptv.local/feed1.ts
#EXTINF:-1 tvg-id="I206.30303.zap2it.com" group-title="Sports",Generic Feed 2
http://iptv.local/feed2.ts
#EXTINF:-1 tvg-logo="https://cdn.example/logos/kfmb_hd.png" group-title="Locals",Generic Feed 3
http://iptv.local/feed3.ts
#EXTINF:-1 tvg-name="San Diego Local News" tvg-id="news.sd.us" tvg-chno="5.1" tvg-logo="https://cdn.example/logos/sdnews.png" group-title="News",Unmatched Mystery Feed
http://iptv.local/feed4.ts
"""
    r = client.post(
        "/api/m3u/sources/paste",
        json={"id": "rich-fields", "name": "Rich Fields IPTV", "content": m3u, "auto_match": False},
    )
    assert r.status_code == 201

    # Rule-based auto-match (without number matching so Feed 4 stays unmatched for AI inspection)
    am = client.post(
        "/api/m3u/auto-match",
        json={"source_id": "rich-fields", "profile_ids": ["default", "directv"], "match_by_number": False},
    )
    assert am.status_code == 200
    assert am.json()["matched"] == 3

    chs = client.get("/api/m3u/channels?source_id=rich-fields").json()["channels"]
    f1 = next(c for c in chs if c["name"] == "Generic Feed 1")
    f2 = next(c for c in chs if c["name"] == "Generic Feed 2")
    f3 = next(c for c in chs if c["name"] == "Generic Feed 3")
    f4 = next(c for c in chs if c["name"] == "Unmatched Mystery Feed")
    assert (f1["epg_profile_id"], f1["epg_channel_id"]) == ("default", "10101.gracenote2epg")
    assert (f2["epg_profile_id"], f2["epg_channel_id"]) == ("directv", "30303.gracenote2epg")
    assert (f3["epg_profile_id"], f3["epg_channel_id"]) == ("default", "20202.gracenote2epg")
    assert f4["epg_profile_id"] is None

    # Verify AI prompt receives ALL playlist & EPG fields (tvg_name, logo_hint, source, sample_shows, categories, profile)
    client.put(
        "/api/m3u/ai-config",
        json={"provider": "gemini", "api_key": "AIzaFieldTest1234", "model": "gemini-3.5-flash-lite"},
    )
    captured_prompt = {}

    class FakeResp:
        status_code = 200
        text = "{}"

        def __init__(self, payload: dict):
            self._payload = payload

        def json(self):
            return self._payload

    def fake_post(url, params=None, headers=None, json=None, timeout=None):
        prompt_obj = __import__("json").loads(json["contents"][0]["parts"][0]["text"])
        captured_prompt.update(prompt_obj)
        return FakeResp(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": __import__("json").dumps(
                                        {
                                            "matches": [
                                                {
                                                    "channel_id": f4["id"],
                                                    "epg_key": "default::10101.gracenote2epg",
                                                    "confidence": 0.91,
                                                    "reason": "tvg_name, chno 5.1, News category, Evening News",
                                                }
                                            ]
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("app.ai_match_service.requests.post", fake_post)
    ai_res = client.post(
        "/api/m3u/ai-match",
        json={"source_id": "rich-fields", "profile_ids": ["default", "directv"], "dry_run": True},
    )
    assert ai_res.status_code == 200
    assert ai_res.json()["suggestions_count"] == 1

    ch_sent = captured_prompt["channels"][0]
    assert ch_sent["tvg_name"] == "San Diego Local News"
    assert ch_sent["tvg_id"] == "news.sd.us"
    assert ch_sent["chno"] == "5.1"
    assert ch_sent["group"] == "News"
    assert ch_sent["source"] == "Rich Fields IPTV"
    assert ch_sent["logo_hint"] == "sdnews"

    epg_kgtv = next(e for e in captured_prompt["epg_catalog"] if e["epg_key"] == "default::10101.gracenote2epg")
    assert epg_kgtv["call_sign"] == "KGTV"
    assert epg_kgtv["chno"] == "5.1"
    assert epg_kgtv["station_id"] == "10101"
    assert epg_kgtv["logo_hint"] == "s10101"
    assert "News" in epg_kgtv["categories"]
    assert "Evening News" in epg_kgtv["sample_shows"]
    assert "profile" in epg_kgtv


def test_ai_list_available_models(client, monkeypatch):
    """Verify POST /api/m3u/ai-config/models across Gemini, OpenAI, and Ollama /api/tags fallback."""

    class FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self.text = json.dumps(payload)
            self._payload = payload

        def json(self):
            return self._payload

    def fake_get(url, params=None, headers=None, timeout=None):
        if "generativelanguage.googleapis.com" in url:
            assert (params or {}).get("key") == "AIzaModelKey"
            return FakeResp(
                200,
                {
                    "models": [
                        {
                            "name": "models/gemini-3.5-flash-lite",
                            "displayName": "Gemini 3.5 Flash-Lite",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/gemini-2.5-pro",
                            "displayName": "Gemini 2.5 Pro",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/text-embedding-004",
                            "displayName": "Text Embedding",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        if "api.openai.com" in url:
            return FakeResp(
                200,
                {
                    "data": [
                        {"id": "gpt-4o-mini"},
                        {"id": "gpt-4.1"},
                        {"id": "text-embedding-3-small"},
                        {"id": "whisper-1"},
                    ]
                },
            )
        if url.endswith("/v1/models"):
            return FakeResp(404, {})
        if url.endswith("/api/tags"):
            return FakeResp(200, {"models": [{"name": "llama3.2:latest"}, {"name": "qwen2.5:7b"}]})
        return FakeResp(404, {})

    monkeypatch.setattr("app.ai_match_service.requests.get", fake_get)

    # 1. Gemini filters to generateContent models and strips models/
    g_res = client.post(
        "/api/m3u/ai-config/models",
        json={"provider": "gemini", "api_key": "AIzaModelKey"},
    )
    assert g_res.status_code == 200
    g_ids = [m["id"] for m in g_res.json()["models"]]
    assert g_ids == ["gemini-3.5-flash-lite", "gemini-2.5-pro"]

    # 2. OpenAI filters to chat models
    o_res = client.post(
        "/api/m3u/ai-config/models",
        json={"provider": "openai", "api_key": "sk-test"},
    )
    assert o_res.status_code == 200
    o_ids = [m["id"] for m in o_res.json()["models"]]
    assert "gpt-4o-mini" in o_ids
    assert "gpt-4.1" in o_ids
    assert "whisper-1" not in o_ids

    # 3. Ollama falls back to /api/tags
    l_res = client.post(
        "/api/m3u/ai-config/models",
        json={"provider": "openai_compatible", "base_url": "http://192.168.1.10:11434/v1"},
    )
    assert l_res.status_code == 200
    l_ids = [m["id"] for m in l_res.json()["models"]]
    assert l_ids == ["llama3.2:latest", "qwen2.5:7b"]


def test_channels_ordered_naturally_by_channel_number(client):
    """Verify natural channel number ordering (2 < 5.1 < 5.2 < 5.10 < 10 < 206 < unnumbered)
    across /api/m3u/channels, /playlist.m3u, /xmltv/combined.xml, Xtream get_live_streams, and EPG channels.
    """
    epg_xml = """<?xml version="1.0" encoding="UTF-8"?>
<tv generator-info-name="gracenote2epg">
  <channel id="20600.gracenote2epg">
    <display-name>206 ESPN</display-name>
    <display-name>ESPN</display-name>
    <display-name>206</display-name>
  </channel>
  <channel id="51000.gracenote2epg">
    <display-name>5.10 KSUB10</display-name>
    <display-name>KSUB10</display-name>
    <display-name>5.10</display-name>
  </channel>
  <channel id="50200.gracenote2epg">
    <display-name>5.2 KSUB2</display-name>
    <display-name>KSUB2</display-name>
    <display-name>5.2</display-name>
  </channel>
  <channel id="10000.gracenote2epg">
    <display-name>10 KTEN</display-name>
    <display-name>KTEN</display-name>
    <display-name>10</display-name>
  </channel>
  <channel id="50100.gracenote2epg">
    <display-name>5.1 KGTV</display-name>
    <display-name>KGTV</display-name>
    <display-name>5.1</display-name>
  </channel>
  <channel id="20000.gracenote2epg">
    <display-name>2 KCBS</display-name>
    <display-name>KCBS</display-name>
    <display-name>2</display-name>
  </channel>
</tv>
"""
    profile_paths("default")["xmltv_file"].write_text(epg_xml, encoding="utf-8")

    # 1. EPG Inspector channel list ordered naturally
    epg_chs = client.get("/api/profiles/default/epg/channels").json()["channels"]
    assert [c["channel_number"] for c in epg_chs] == ["2", "5.1", "5.2", "5.10", "10", "206"]

    # Import M3U channels deliberately scrambled + an unnumbered unmapped channel
    m3u = """#EXTM3U
#EXTINF:-1 group-title="Mix",ESPN
http://iptv.local/espn.ts
#EXTINF:-1 group-title="Mix",Unnumbered Bonus
http://iptv.local/bonus.ts
#EXTINF:-1 group-title="Mix",KSUB10
http://iptv.local/ksub10.ts
#EXTINF:-1 group-title="Mix",KTEN
http://iptv.local/kten.ts
#EXTINF:-1 group-title="Mix",KSUB2
http://iptv.local/ksub2.ts
#EXTINF:-1 group-title="Mix",KGTV
http://iptv.local/kgtv.ts
#EXTINF:-1 group-title="Mix",KCBS
http://iptv.local/kcbs.ts
"""
    res = client.post(
        "/api/m3u/sources/paste",
        json={"id": "order-src", "name": "Order Src", "content": m3u, "auto_match": True},
    )
    assert res.status_code == 201
    assert res.json()["auto_match"]["matched"] == 6

    # 2. /api/m3u/channels ordered by effective channel number (unnumbered last)
    api_chs = client.get("/api/m3u/channels?source_id=order-src").json()["channels"]
    assert [c["name"] for c in api_chs] == [
        "KCBS",
        "KGTV",
        "KSUB2",
        "KSUB10",
        "KTEN",
        "ESPN",
        "Unnumbered Bonus",
    ]

    # 3. /playlist.m3u ordered by channel number
    m3u_out = client.get("/playlist.m3u").text
    extinfs = [line for line in m3u_out.splitlines() if line.startswith("#EXTINF:")]
    assert [line.rsplit(",", 1)[-1] for line in extinfs] == [
        "KCBS",
        "KGTV",
        "KSUB2",
        "KSUB10",
        "KTEN",
        "ESPN",
    ]

    # 4. /xmltv/combined.xml <channel> elements ordered by channel number
    import xml.etree.ElementTree as ET

    xml_root = ET.fromstring(client.get("/xmltv/combined.xml").content)
    xml_ids = [el.attrib["id"] for el in xml_root.findall("channel")]
    assert xml_ids == [
        "default.20000.gracenote2epg",
        "default.50100.gracenote2epg",
        "default.50200.gracenote2epg",
        "default.51000.gracenote2epg",
        "default.10000.gracenote2epg",
        "default.20600.gracenote2epg",
    ]

    # 5. Xtream get_live_streams ordered by channel number with strictly increasing num
    client.put(
        "/api/xtream/config",
        json={"enabled": True, "username": "u", "password": "p", "stream_mode": "redirect"},
    )
    streams = client.get(
        "/player_api.php",
        params={"username": "u", "password": "p", "action": "get_live_streams"},
    ).json()
    assert [s["name"] for s in streams] == ["KCBS", "KGTV", "KSUB2", "KSUB10", "KTEN", "ESPN"]
    assert [s["num"] for s in streams] == [1, 2, 3, 4, 5, 6]
    assert [s["custom_sid"] for s in streams] == ["2", "5.1", "5.2", "5.10", "10", "206"]


def test_channels_only_enabled_when_assigned_to_epg(client):
    """Verify channels are strictly disabled unless assigned to an EPG, auto-enable on EPG assignment,
    auto-disable on clear/profile deletion, and reject manual enable while unmapped.
    """
    assert client.post("/api/profiles", json={"id": "extra", "name": "Extra"}).status_code == 201
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    profile_paths("extra")["xmltv_file"].write_text(SAMPLE_XMLTV_SECOND, encoding="utf-8")

    m3u = """#EXTM3U
#EXTINF:-1 tvg-chno="5.1" group-title="Locals",KGTV HD
http://iptv.local/kgtv.ts
#EXTINF:-1 tvg-chno="206" group-title="Sports",ESPN HD
http://iptv.local/espn.ts
#EXTINF:-1 tvg-chno="999" group-title="Misc",Mystery Feed
http://iptv.local/mystery.ts
"""
    # 1. Import without auto-match -> all unmapped channels start disabled, while groups stay active
    r = client.post(
        "/api/m3u/sources/paste",
        json={"id": "epg-rule", "name": "EPG Rule", "content": m3u, "auto_match": False},
    )
    assert r.status_code == 201
    chs = client.get("/api/m3u/channels?source_id=epg-rule").json()["channels"]
    assert all(c["enabled"] is False for c in chs)
    grps = client.get("/api/m3u/groups", params={"source_id": "epg-rule"}).json()["groups"]
    assert all(g["enabled"] is True for g in grps)

    kgtv = next(c for c in chs if "KGTV" in c["name"])
    espn = next(c for c in chs if "ESPN" in c["name"])
    mystery = next(c for c in chs if "Mystery" in c["name"])

    # 2. Enabling an unmapped channel with NO EPG match returns 400 and stays disabled
    bad_en = client.put(f"/api/m3u/channels/{mystery['id']}", json={"enabled": True})
    assert bad_en.status_code == 400
    assert "EPG" in bad_en.json()["detail"]

    # 2b. Enabling an unmapped channel that CAN auto-match automatically maps & enables it!
    auto_en = client.put(f"/api/m3u/channels/{kgtv['id']}", json={"enabled": True})
    assert auto_en.status_code == 200
    assert auto_en.json()["auto_matched"] is True
    assert auto_en.json()["channel"]["enabled"] is True
    assert auto_en.json()["channel"]["epg_channel_id"] == "10101.gracenote2epg"

    # Clear KGTV mapping again so bulk & full auto-match checks below start clean
    assert (
        client.put(
            f"/api/m3u/channels/{kgtv['id']}",
            json={"epg_profile_id": None, "epg_channel_id": ""},
        ).status_code
        == 200
    )

    # 3. Bulk enable while all are unmapped enables 0 channels
    bulk_none = client.post(
        "/api/m3u/channels/bulk",
        json={"channel_ids": [kgtv["id"], espn["id"], mystery["id"]], "enabled": True},
    )
    assert bulk_none.status_code == 200
    assert bulk_none.json()["updated"] == 0

    # 4. Auto-Match maps KGTV & ESPN and automatically enables them; Mystery stays disabled
    am = client.post(
        "/api/m3u/auto-match",
        json={"source_id": "epg-rule", "profile_ids": ["default", "extra"], "match_by_number": True},
    )
    assert am.status_code == 200
    assert am.json()["matched"] == 2
    chs2 = {c["id"]: c for c in client.get("/api/m3u/channels?source_id=epg-rule").json()["channels"]}
    assert chs2[kgtv["id"]]["enabled"] is True
    assert chs2[espn["id"]]["enabled"] is True
    assert chs2[mystery["id"]]["enabled"] is False

    # 5. Mapped channel can still be manually toggled OFF and back ON
    off = client.put(f"/api/m3u/channels/{kgtv['id']}", json={"enabled": False})
    assert off.status_code == 200 and off.json()["channel"]["enabled"] is False
    on = client.put(f"/api/m3u/channels/{kgtv['id']}", json={"enabled": True})
    assert on.status_code == 200 and on.json()["channel"]["enabled"] is True

    # 6. Clearing mapping automatically disables the channel; re-assigning EPG automatically re-enables it
    clr = client.put(
        f"/api/m3u/channels/{kgtv['id']}",
        json={"epg_profile_id": None, "epg_channel_id": ""},
    )
    assert clr.status_code == 200
    assert clr.json()["channel"]["enabled"] is False

    assign = client.put(
        f"/api/m3u/channels/{kgtv['id']}",
        json={"epg_profile_id": "default", "epg_channel_id": "10101.gracenote2epg"},
    )
    assert assign.status_code == 200
    assert assign.json()["channel"]["enabled"] is True

    # 7. Deleting an EPG profile clears & disables channels linked to it
    assert client.delete("/api/profiles/extra").status_code == 200
    chs3 = {c["id"]: c for c in client.get("/api/m3u/channels?source_id=epg-rule").json()["channels"]}
    assert chs3[espn["id"]]["epg_profile_id"] is None
    assert chs3[espn["id"]]["enabled"] is False
    assert chs3[kgtv["id"]]["enabled"] is True


def test_ai_grok_provider_models_test_and_matching(client, monkeypatch):
    """Verify xAI Grok provider config, live /v1/models discovery, connectivity test, and EPG matching."""
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    m3u = """#EXTM3U
#EXTINF:-1 group-title="Locals",San Diego ABC 10 Feed
http://iptv.local/sd_abc.ts
"""
    add = client.post(
        "/api/m3u/sources/paste",
        json={"id": "grok-src", "name": "Grok Src", "content": m3u, "auto_match": False},
    )
    assert add.status_code == 201
    ch = client.get("/api/m3u/channels?source_id=grok-src").json()["channels"][0]

    # Save a Gemini key first, then switch to Grok without an API key -> MUST NOT inherit Gemini's key!
    g_saved = client.put(
        "/api/m3u/ai-config",
        json={"provider": "gemini", "api_key": "AIzaGeminiOnlyKey1111", "model": "gemini-3.5-flash-lite"},
    )
    assert g_saved.status_code == 200
    assert g_saved.json()["api_key_preview"] == "AIza…1111"

    grok_empty = client.put("/api/m3u/ai-config", json={"provider": "grok"})
    assert grok_empty.status_code == 200
    assert grok_empty.json()["provider"] == "grok"
    assert grok_empty.json()["has_api_key"] is False
    assert grok_empty.json()["provider_key_previews"]["gemini"] == "AIza…1111"
    assert grok_empty.json()["provider_key_previews"]["grok"] == ""

    # Save xAI Grok config -> preserves Gemini key separately
    saved = client.put(
        "/api/m3u/ai-config",
        json={"provider": "grok", "api_key": "xai-SecretGrokKey9988", "model": "grok-3-mini"},
    )
    assert saved.status_code == 200
    assert saved.json()["provider"] == "grok"
    assert saved.json()["model"] == "grok-3-mini"
    assert saved.json()["has_api_key"] is True
    assert saved.json()["api_key_preview"] == "xai-…9988"
    assert saved.json()["provider_key_previews"]["gemini"] == "AIza…1111"

    class FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self.text = json.dumps(payload)
            self._payload = payload

        def json(self):
            return self._payload

    def fake_get(url, params=None, headers=None, timeout=None):
        assert url == "https://api.x.ai/v1/models"
        assert (headers or {}).get("Authorization") == "Bearer xai-SecretGrokKey9988"
        return FakeResp(
            200,
            {
                "data": [
                    {"id": "grok-4"},
                    {"id": "grok-3-mini"},
                    {"id": "grok-4-fast"},
                    {"id": "grok-2-image-1212"},
                ]
            },
        )

    def fake_post(url, params=None, headers=None, json=None, timeout=None):
        assert url == "https://api.x.ai/v1/chat/completions"
        assert (headers or {}).get("Authorization") == "Bearer xai-SecretGrokKey9988"
        user_txt = json["messages"][1]["content"]
        if 'Return {"ok": true}' in user_txt:
            return FakeResp(200, {"choices": [{"message": {"content": '{"ok": true}'}}]})
        return FakeResp(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "content": __import__("json").dumps(
                                {
                                    "matches": [
                                        {
                                            "channel_id": ch["id"],
                                            "epg_key": "default::10101.gracenote2epg",
                                            "confidence": 0.96,
                                            "reason": "San Diego ABC 10 matches KGTV",
                                        }
                                    ]
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr("app.ai_match_service.requests.get", fake_get)
    monkeypatch.setattr("app.ai_match_service.requests.post", fake_post)

    # 1. Load Available Models filters image models and sorts fast/mini first
    m_res = client.post("/api/m3u/ai-config/models", json={"provider": "grok"})
    assert m_res.status_code == 200
    assert [m["id"] for m in m_res.json()["models"]] == ["grok-3-mini", "grok-4-fast", "grok-4"]

    # 2. Test connectivity
    t_res = client.post("/api/m3u/ai-config/test")
    assert t_res.status_code == 200
    assert t_res.json()["ok"] is True

    # 3. Run AI match & apply -> automatically enables matched channel
    run_res = client.post(
        "/api/m3u/ai-match",
        json={"source_id": "grok-src", "profile_ids": ["default"], "dry_run": False},
    )
    assert run_res.status_code == 200
    assert run_res.json()["applied_count"] == 1
    ch_after = client.get("/api/m3u/channels?source_id=grok-src").json()["channels"][0]
    assert ch_after["epg_channel_id"] == "10101.gracenote2epg"
    assert ch_after["enabled"] is True


def test_real_world_gracenote_alias_and_anti_false_positive_matching(client):
    """Verify real-world Gracenote callsign aliases, East/West disambiguation, embedded callsigns,
    and strict anti-false-positive guards (no blind integer chno or bare ABC/CBS hijacking).
    """
    epg_xml = """<?xml version="1.0" encoding="UTF-8"?>
<tv generator-info-name="gracenote2epg">
  <channel id="1001.gracenote2epg"><display-name>360 FNCHD</display-name><display-name>FNCHD</display-name><display-name>360</display-name></channel>
  <channel id="1002.gracenote2epg"><display-name>278 DSCHD</display-name><display-name>DSCHD</display-name><display-name>278</display-name></channel>
  <channel id="1003.gracenote2epg"><display-name>282 APLHD</display-name><display-name>APLHD</display-name><display-name>282</display-name></channel>
  <channel id="1004.gracenote2epg"><display-name>296 TOONHD</display-name><display-name>TOONHD</display-name><display-name>296</display-name></channel>
  <channel id="1005.gracenote2epg"><display-name>249 CMDYHD</display-name><display-name>CMDYHD</display-name><display-name>249</display-name></channel>
  <channel id="1006.gracenote2epg"><display-name>202 CNNH</display-name><display-name>CNNH</display-name><display-name>202</display-name></channel>
  <channel id="1007.gracenote2epg"><display-name>501 HBOE</display-name><display-name>HBOE</display-name><display-name>501</display-name></channel>
  <channel id="1008.gracenote2epg"><display-name>504 HBOW</display-name><display-name>HBOW</display-name><display-name>504</display-name></channel>
  <channel id="1009.gracenote2epg"><display-name>206 ESPNHD</display-name><display-name>ESPNHD</display-name><display-name>206</display-name></channel>
  <channel id="1010.gracenote2epg"><display-name>209 ESPN2HD</display-name><display-name>ESPN2HD</display-name><display-name>209</display-name></channel>
  <channel id="1011.gracenote2epg"><display-name>10.1 KAKEDT</display-name><display-name>ABC</display-name><display-name>KAKEDT</display-name><display-name>10.1</display-name></channel>
</tv>
"""
    profile_paths("default")["xmltv_file"].write_text(epg_xml, encoding="utf-8")

    m3u = """#EXTM3U
#EXTINF:-1 tvg-chno="1" group-title="News",|US| Fox News Channel FHD
http://iptv.local/foxnews.ts
#EXTINF:-1 tvg-chno="2" group-title="Doc",USA - Discovery Channel (60fps)
http://iptv.local/disc.ts
#EXTINF:-1 tvg-chno="3" group-title="Doc",US: Animal Planet HD
http://iptv.local/apl.ts
#EXTINF:-1 tvg-chno="4" group-title="Kids",US | KIDS | Cartoon Network
http://iptv.local/cn.ts
#EXTINF:-1 tvg-chno="5" group-title="Comedy",Comedy Central 1080p
http://iptv.local/cc.ts
#EXTINF:-1 tvg-chno="6" group-title="News",US: CNN
http://iptv.local/cnn.ts
#EXTINF:-1 tvg-chno="7" group-title="Movies",US: HBO East HD
http://iptv.local/hboe.ts
#EXTINF:-1 tvg-chno="8" group-title="Movies",US: HBO West HD
http://iptv.local/hbow.ts
#EXTINF:-1 tvg-chno="9" group-title="Sports",US: ESPN 2 FHD
http://iptv.local/espn2.ts
#EXTINF:-1 tvg-chno="10" group-title="Locals",US: ABC 10 KAKE Wichita
http://iptv.local/kake.ts
#EXTINF:-1 tvg-chno="206" group-title="UK News",UK: Sky News
http://iptv.local/skynews.ts
#EXTINF:-1 tvg-chno="55" group-title="Locals",US: Random City ABC
http://iptv.local/rand_abc.ts
"""
    res = client.post(
        "/api/m3u/sources/paste",
        json={"id": "real-iptv", "name": "Real IPTV", "content": m3u, "auto_match": True},
    )
    assert res.status_code == 201
    # 10 real matches; Sky News (fake chno 206) and Random City ABC MUST remain unmatched!
    assert res.json()["auto_match"]["matched"] == 10
    assert res.json()["auto_match"]["unmatched"] == 2

    by_name = {
        c["name"]: c["epg_channel_id"]
        for c in client.get("/api/m3u/channels?source_id=real-iptv").json()["channels"]
    }
    assert by_name["|US| Fox News Channel FHD"] == "1001.gracenote2epg"
    assert by_name["USA - Discovery Channel (60fps)"] == "1002.gracenote2epg"
    assert by_name["US: Animal Planet HD"] == "1003.gracenote2epg"
    assert by_name["US | KIDS | Cartoon Network"] == "1004.gracenote2epg"
    assert by_name["Comedy Central 1080p"] == "1005.gracenote2epg"
    assert by_name["US: CNN"] == "1006.gracenote2epg"
    assert by_name["US: HBO East HD"] == "1007.gracenote2epg"
    assert by_name["US: HBO West HD"] == "1008.gracenote2epg"
    assert by_name["US: ESPN 2 FHD"] == "1010.gracenote2epg"
    assert by_name["US: ABC 10 KAKE Wichita"] == "1011.gracenote2epg"
    # Anti-false-positive assertions
    assert by_name["UK: Sky News"] == ""
    assert by_name["US: Random City ABC"] == ""

    # Verify AI shortlister ranks APLHD #1 for Animal Planet and FNCHD #1 for Fox News
    from app.ai_match_service import _build_epg_entries, _shortlist_candidates

    entries = _build_epg_entries(["default"])
    top_apl = _shortlist_candidates({"name": "US: Animal Planet", "group_title": "Doc"}, entries, limit=5)
    assert top_apl[0]["channel_id"] == "1003.gracenote2epg"
    top_fnc = _shortlist_candidates({"name": "Fox News Channel", "group_title": "News"}, entries, limit=5)
    assert top_fnc[0]["channel_id"] == "1001.gracenote2epg"


def test_deep_match_single_channel_directv_and_ai_fallback(client, monkeypatch):
    """Verify 3-stage Deep EPG Search on channel enable: DirecTV callsigns, deep local acronym,
    live Grok AI fallback, and Stage-4 ranked suggestions when no confident match exists.
    """
    directv_xml = """<?xml version="1.0" encoding="UTF-8"?>
<tv generator-info-name="gracenote2epg">
  <channel id="54500.gracenote2epg"><display-name>545 PWITHSHO</display-name><display-name>PWITHSHO</display-name><display-name>545</display-name></channel>
  <channel id="30700.gracenote2epg"><display-name>307 NWSNTNHD</display-name><display-name>NWSNTNHD</display-name><display-name>307</display-name></channel>
  <channel id="70100.gracenote2epg"><display-name>701 QZXHD</display-name><display-name>QZXHD</display-name><display-name>701</display-name></channel>
  <channel id="10100.gracenote2epg">
    <display-name>10.1 KAKEDT</display-name>
    <display-name>ABC</display-name>
    <display-name>KAKEDT</display-name>
    <display-name>10.1</display-name>
  </channel>
  <programme start="20261202200000 +0000" stop="20261202210000 +0000" channel="10100.gracenote2epg">
    <title>Wichita Evening News</title>
  </programme>
</tv>
"""
    profile_paths("default")["xmltv_file"].write_text(directv_xml, encoding="utf-8")

    m3u = """#EXTM3U
#EXTINF:-1 group-title="Movies",US: Paramount+ with Showtime HD
http://iptv.local/sho.ts
#EXTINF:-1 group-title="News",US: NewsNation FHD
http://iptv.local/newsnation.ts
#EXTINF:-1 group-title="Specialty",US: Quantum Zebra Xtreme
http://iptv.local/qzx.ts
#EXTINF:-1 group-title="Locals",US: Wichita Local Ten Feed
http://iptv.local/wichita.ts
#EXTINF:-1 group-title="Misc",Unrelated Mystery Stream
http://iptv.local/mystery.ts
"""
    add = client.post(
        "/api/m3u/sources/paste",
        json={"id": "dtv-deep", "name": "DirecTV Deep", "content": m3u, "auto_match": False},
    )
    assert add.status_code == 201
    chs = {c["name"]: c for c in client.get("/api/m3u/channels?source_id=dtv-deep").json()["channels"]}

    # Stage 1: DirecTV callsigns (PWITHSHO, NWSNTNHD)
    r_sho = client.post(f"/api/m3u/channels/{chs['US: Paramount+ with Showtime HD']['id']}/deep-match")
    assert r_sho.status_code == 200
    assert r_sho.json()["matched"] is True
    assert r_sho.json()["match_method"] == "exact_alias"
    assert r_sho.json()["channel"]["epg_channel_id"] == "54500.gracenote2epg"
    assert r_sho.json()["channel"]["enabled"] is True

    r_nn = client.post(f"/api/m3u/channels/{chs['US: NewsNation FHD']['id']}/deep-match")
    assert r_nn.status_code == 200
    assert r_nn.json()["matched"] is True
    assert r_nn.json()["channel"]["epg_channel_id"] == "30700.gracenote2epg"

    # Stage 2: Deep local acronym match ("Quantum Zebra Xtreme" -> "QZX" in QZXHD)
    r_qzx = client.post(f"/api/m3u/channels/{chs['US: Quantum Zebra Xtreme']['id']}/deep-match")
    assert r_qzx.status_code == 200
    assert r_qzx.json()["matched"] is True
    assert r_qzx.json()["match_method"] == "deep_local"
    assert r_qzx.json()["channel"]["epg_channel_id"] == "70100.gracenote2epg"
    assert r_qzx.json()["channel"]["enabled"] is True

    # Stage 3: Live Grok AI fallback for tricky local channel + Stage 4 fallback for unmatchable channel
    client.put(
        "/api/m3u/ai-config",
        json={"provider": "grok", "api_key": "xai-DeepTestKey1234", "model": "grok-3-mini"},
    )
    wichita_ch = chs["US: Wichita Local Ten Feed"]
    mystery_ch = chs["Unrelated Mystery Stream"]

    class FakeResp:
        def __init__(self, payload: dict):
            self.status_code = 200
            self.text = json.dumps(payload)
            self._payload = payload

        def json(self):
            return self._payload

    def fake_post(url, params=None, headers=None, json=None, timeout=None):
        assert url == "https://api.x.ai/v1/chat/completions"
        user_txt = json["messages"][1]["content"]
        if "Wichita Local Ten Feed" in user_txt:
            out = {
                "matches": [
                    {
                        "channel_id": wichita_ch["id"],
                        "epg_key": "default::10100.gracenote2epg",
                        "confidence": 0.93,
                        "reason": "Wichita Evening News on KAKE 10.1",
                    }
                ]
            }
        else:
            out = {"matches": []}
        return FakeResp({"choices": [{"message": {"content": __import__("json").dumps(out)}}]})

    monkeypatch.setattr("app.ai_match_service.requests.post", fake_post)

    r_ai = client.post(f"/api/m3u/channels/{wichita_ch['id']}/deep-match")
    assert r_ai.status_code == 200
    assert r_ai.json()["matched"] is True
    assert r_ai.json()["match_method"] == "ai"
    assert r_ai.json()["ai_provider"] == "grok"
    assert r_ai.json()["channel"]["epg_channel_id"] == "10100.gracenote2epg"
    assert r_ai.json()["channel"]["enabled"] is True

    # Stage 4: Unmatchable channel stays disabled and returns structured non-error response
    r_none = client.post(f"/api/m3u/channels/{mystery_ch['id']}/deep-match")
    assert r_none.status_code == 200
    assert r_none.json()["matched"] is False
    assert r_none.json()["ai_attempted"] is True
    assert r_none.json()["channel"]["enabled"] is False
    assert isinstance(r_none.json()["candidates"], list)


def test_bulk_output_and_xtream_group_assignment_preserves_source_groups(client):
    """Verify multi-channel Output/XC group assignment creates/uses groups ONLY in /playlist.m3u,
    /get.php, and Xtream Codes without altering upstream Playlist Groups.
    """
    assert client.post("/api/profiles", json={"id": "directv", "name": "DirecTV"}).status_code == 201
    profile_paths("default")["xmltv_file"].write_text(SAMPLE_XMLTV, encoding="utf-8")
    profile_paths("directv")["xmltv_file"].write_text(SAMPLE_XMLTV_SECOND, encoding="utf-8")

    m3u = """#EXTM3U
#EXTINF:-1 tvg-chno="5.1" group-title="Src Locals",KGTV HD
http://iptv.local/kgtv.ts
#EXTINF:-1 tvg-chno="8.1" group-title="Src Locals",KFMB HD
http://iptv.local/kfmb.ts
#EXTINF:-1 tvg-chno="206" group-title="Src Sports",ESPN HD
http://iptv.local/espn.ts
"""
    add = client.post(
        "/api/m3u/sources/paste",
        json={"id": "grp-out", "name": "Group Out Src", "content": m3u, "auto_match": True},
    )
    assert add.status_code == 201
    assert add.json()["auto_match"]["matched"] == 3

    chs = {c["name"]: c for c in client.get("/api/m3u/channels?source_id=grp-out").json()["channels"]}
    kgtv_id = chs["KGTV HD"]["id"]
    espn_id = chs["ESPN HD"]["id"]
    kfmb_id = chs["KFMB HD"]["id"]

    # 1. Select KGTV + ESPN and assign to a brand-new Output/XC group "My Favorites"
    b1 = client.post(
        "/api/m3u/channels/bulk",
        json={"channel_ids": [kgtv_id, espn_id], "custom_group": "My Favorites"},
    )
    assert b1.status_code == 200
    assert b1.json()["updated"] == 2

    # Upstream Playlist Groups MUST remain untouched (source groups only!)
    src_groups = [g["group"] for g in client.get("/api/m3u/groups?source_id=grp-out").json()["groups"]]
    assert src_groups == ["Src Locals", "Src Sports"]
    assert "My Favorites" not in src_groups

    # output_groups includes "My Favorites" and remaining effective group "Src Locals"
    ch_list_resp = client.get("/api/m3u/channels?source_id=grp-out").json()
    assert "My Favorites" in ch_list_resp["output_groups"]
    assert "Src Locals" in ch_list_resp["output_groups"]

    # /playlist.m3u reflects "My Favorites" for KGTV & ESPN, and "Src Locals" for KFMB
    m3u_out = client.get("/playlist.m3u").text
    assert m3u_out.count('group-title="My Favorites"') == 2
    assert m3u_out.count('group-title="Src Locals"') == 1
    assert 'group-title="Src Sports"' not in m3u_out

    # Xtream Codes categories & live streams reflect "My Favorites"
    client.put(
        "/api/xtream/config",
        json={"enabled": True, "username": "xcu", "password": "xcp", "stream_mode": "redirect"},
    )
    xc_cats = client.get(
        "/player_api.php",
        params={"username": "xcu", "password": "xcp", "action": "get_live_categories"},
    ).json()
    cat_by_name = {c["category_name"]: c["category_id"] for c in xc_cats}
    assert set(cat_by_name.keys()) == {"My Favorites", "Src Locals"}

    fav_streams = client.get(
        "/player_api.php",
        params={
            "username": "xcu",
            "password": "xcp",
            "action": "get_live_streams",
            "category_id": cat_by_name["My Favorites"],
        },
    ).json()
    assert len(fav_streams) == 2

    # 2. Add KFMB to the existing "My Favorites" Output/XC group
    b2 = client.post(
        "/api/m3u/channels/bulk",
        json={"channel_ids": [kfmb_id], "custom_group": "My Favorites"},
    )
    assert b2.status_code == 200
    assert client.get("/playlist.m3u").text.count('group-title="My Favorites"') == 3

    # 3. Reset all 3 back to their original source playlist groups
    b3 = client.post(
        "/api/m3u/channels/bulk",
        json={"channel_ids": [kgtv_id, espn_id, kfmb_id], "custom_group": ""},
    )
    assert b3.status_code == 200
    m3u_reset = client.get("/playlist.m3u").text
    assert 'group-title="My Favorites"' not in m3u_reset
    assert m3u_reset.count('group-title="Src Locals"') == 2
    assert m3u_reset.count('group-title="Src Sports"') == 1









