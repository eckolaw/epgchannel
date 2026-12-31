import json
import os
import random
import re
from datetime import datetime, timedelta, timezone
import xml.etree.ElementTree as ET
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs
import urllib.parse

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
PROFILE_DIR = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
DIALOG = xbmcgui.Dialog()

if not xbmcvfs.exists(PROFILE_DIR):
    xbmcvfs.mkdirs(PROFILE_DIR)

CONFIG_PATH = os.path.join(PROFILE_DIR, "custom_channels.json")


def get_output_dir():
    """Use the addon's existing m3u_dir setting if set, otherwise addon_data."""
    custom_dir = ADDON.getSetting("m3u_dir").strip()
    if custom_dir:
        return custom_dir
    return PROFILE_DIR


def join_path(folder, filename):
    if "://" in folder:
        return folder.rstrip("/") + "/" + filename
    return os.path.join(folder, filename)


def write_vfs_file(filepath, content):
    with xbmcvfs.File(filepath, "w") as f:
        f.write(content)


def rpc(method, params=None):
    payload = {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1}
    response = xbmc.executeJSONRPC(json.dumps(payload))
    return json.loads(response).get("result", {})


def load_channels():
    if not os.path.exists(CONFIG_PATH):
        return []
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_channels(channels):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(channels, f, indent=4)


def get_available_metadata():
    """Scan local Kodi library for available genres and studios."""
    genres = set()
    studios = set()

    for m in rpc("VideoLibrary.GetMovies", {"properties": ["genre", "studio"]}).get("movies", []):
        genres.update(m.get("genre", []))
        studios.update(m.get("studio", []))

    for s in rpc("VideoLibrary.GetTVShows", {"properties": ["genre", "studio"]}).get("tvshows", []):
        genres.update(s.get("genre", []))
        studios.update(s.get("studio", []))

    return sorted(genres), sorted(studios)


def matches_filters(item_genres, item_year, item_studios, rule):
    rule_genres = [g.lower() for g in rule.get("genres", [])]
    if rule_genres and not any(g.lower() in rule_genres for g in item_genres):
        return False

    year_min = rule.get("year_min")
    year_max = rule.get("year_max")
    if year_min and (not item_year or item_year < year_min):
        return False
    if year_max and (not item_year or item_year > year_max):
        return False

    rule_studios = [s.lower() for s in rule.get("studios", [])]
    if rule_studios and not any(rs in s.lower() for rs in rule_studios for s in item_studios):
        return False

    return True


def build_channel_pool(rule):
    """Gather matching movies and/or TV episodes from Kodi's JSON-RPC library."""
    media_type = rule.get("media_type", "both")
    pool = []

    if media_type in ("movies", "both"):
        movies = rpc("VideoLibrary.GetMovies", {
            "properties": ["title", "plot", "runtime", "year", "genre", "studio"]
        }).get("movies", [])

        for m in movies:
            if m.get("runtime", 0) <= 0:
                continue
            if matches_filters(m.get("genre", []), m.get("year", 0), m.get("studio", []), rule):
                pool.append({
                    "title": m["title"],
                    "year": str(m.get("year", "")),
                    "sub_title": "",
                    "plot": m.get("plot", ""),
                    "runtime": m["runtime"],
                    "genres": m.get("genre", []),
                    "is_tv": False
                })

    if media_type in ("tvshows", "both"):
        shows = rpc("VideoLibrary.GetTVShows", {
            "properties": ["title", "year", "genre", "studio"]
        }).get("tvshows", [])

        matching_shows = {
            s["tvshowid"]: s
            for s in shows
            if matches_filters(s.get("genre", []), s.get("year", 0), s.get("studio", []), rule)
        }

        if matching_shows:
            episodes = rpc("VideoLibrary.GetEpisodes", {
                "properties": ["title", "plot", "runtime", "season", "episode", "tvshowid", "showtitle"]
            }).get("episodes", [])

            for ep in episodes:
                show_id = ep.get("tvshowid")
                if show_id in matching_shows and ep.get("runtime", 0) > 0:
                    show_meta = matching_shows[show_id]
                    ep_num = f"S{ep.get('season', 0):02d}E{ep.get('episode', 0):02d}"
                    pool.append({
                        "title": ep.get("showtitle", show_meta["title"]),
                        "year": str(show_meta.get("year", "")),
                        "sub_title": f"{ep_num} - {ep.get('title', '')}",
                        "plot": ep.get("plot", ""),
                        "runtime": ep["runtime"],
                        "genres": show_meta.get("genre", []),
                        "is_tv": True
                    })

    return pool


def format_xmltv_time(dt):
    return dt.strftime("%Y%m%d%H%M%S +0000")


def generate_custom_epg_and_m3u(auto_bind_epg=True):
    """Build custom_epg.xml and channels.m3u formatted for plugin.video.epgchannel."""
    channels = load_channels()
    if not channels:
        DIALOG.notification("EPG Channel", "No custom channels created yet.", xbmcgui.NOTIFICATION_WARNING, 3000)
        return False

    out_dir = get_output_dir()
    if not xbmcvfs.exists(out_dir):
        xbmcvfs.mkdirs(out_dir)

    epg_path = join_path(out_dir, "custom_epg.xml")
    m3u_path = join_path(out_dir, "channels.m3u")

    tv = ET.Element("tv", {"generator-info-name": ADDON_ID})
    m3u_lines = ["#EXTM3U"]

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    end_horizon = now + timedelta(hours=24)
    built_count = 0

    for ch in channels:
        ch_id = ch["id"]
        ch_name = ch["name"]

        pool = build_channel_pool(ch)
        if not pool:
            continue

        built_count += 1
        random.shuffle(pool)

        channel_el = ET.SubElement(tv, "channel", {"id": ch_id})
        ET.SubElement(channel_el, "display-name").text = ch_name

        # Uses ADDON_ID dynamically so plugin.video.epgchannel handles playback
        #m3u_lines.append(f'#EXTINF:-1 tvg-id="{ch_id}" tvg-name="{ch_name}",{ch_name}')
        #m3u_lines.append(f"plugin://{ADDON_ID}/?action=play&channel={ch_id}")

                # Add urllib.parse to imports at the top of generator.py
        stream_url = (
            f"plugin://{ADDON_ID}/?action=play"
            f"&channel_id={urllib.parse.quote(ch_id)}"
            f"&channel_name={urllib.parse.quote(ch_name)}"
        )
        m3u_lines.append(
            f'#EXTINF:-1 tvg-id="{ch_id}" tvg-chno="{built_count}" tvg-logo="",{ch_name}'
        )
        m3u_lines.append(stream_url)


        current_time = now
        idx = 0
        while current_time < end_horizon:
            item = pool[idx % len(pool)]
            idx += 1
            if idx % len(pool) == 0:
                random.shuffle(pool)

            stop_time = current_time + timedelta(seconds=item["runtime"])

            prog = ET.SubElement(tv, "programme", {
                "start": format_xmltv_time(current_time),
                "stop": format_xmltv_time(stop_time),
                "channel": ch_id
            })

            # Keep clean title (without year suffix) so epgchannel's title lookup matches Kodi DB
            ET.SubElement(prog, "title", {"lang": "en"}).text = item["title"]
            if item["sub_title"]:
                ET.SubElement(prog, "sub-title", {"lang": "en"}).text = item["sub_title"]
            if item["year"]:
                ET.SubElement(prog, "date").text = item["year"]
            ET.SubElement(prog, "desc", {"lang": "en"}).text = item["plot"]

            for g in item["genres"]:
                ET.SubElement(prog, "category", {"lang": "en"}).text = g

            current_time = stop_time

    ET.indent(tv, space="  ")
    xml_str = ET.tostring(tv, encoding="unicode", xml_declaration=True)

    write_vfs_file(epg_path, xml_str)
    write_vfs_file(m3u_path, "\n".join(m3u_lines) + "\n")

    # Point the addon's epg_url setting directly to the generated custom_epg.xml
    if auto_bind_epg:
        ADDON.setSetting("epg_url", epg_path)

    DIALOG.notification(
        "EPG Channel",
        f"Exported {built_count} channels & bound EPG",
        xbmcgui.NOTIFICATION_INFO,
        3500
    )
    return True


def slugify(name):
    clean = re.sub(r"[^a-zA-Z0-9]+", ".", name.lower()).strip(".")
    return f"custom.{clean}" if clean else "custom.channel"


def create_channel_wizard():
    name = DIALOG.input("Step 1: Channel Name (e.g. 90s Sci-Fi)", type=xbmcgui.INPUT_ALPHANUM)
    if not name:
        return

    media_options = ["Movies Only", "TV Shows Only", "Both Movies & TV Shows"]
    media_map = ["movies", "tvshows", "both"]
    m_idx = DIALOG.select("Step 2: Content Type", media_options)
    if m_idx < 0:
        return

    all_genres, all_studios = get_available_metadata()

    selected_genres = []
    if all_genres:
        g_indices = DIALOG.multiselect("Step 3: Genres (Leave empty for All)", all_genres)
        if g_indices is None:
            return
        selected_genres = [all_genres[i] for i in g_indices]

    year_min_str = DIALOG.input("Step 4a: Minimum Year (Blank for any)", type=xbmcgui.INPUT_NUMERIC)
    year_max_str = DIALOG.input("Step 4b: Maximum Year (Blank for any)", type=xbmcgui.INPUT_NUMERIC)
    year_min = int(year_min_str) if year_min_str.isdigit() else None
    year_max = int(year_max_str) if year_max_str.isdigit() else None

    selected_studios = []
    if all_studios:
        s_indices = DIALOG.multiselect("Step 5: Studios / Networks (Leave empty for All)", all_studios)
        if s_indices is None:
            return
        selected_studios = [all_studios[i] for i in s_indices]

    new_rule = {
        "id": slugify(name),
        "name": name,
        "media_type": media_map[m_idx],
        "genres": selected_genres,
        "year_min": year_min,
        "year_max": year_max,
        "studios": selected_studios
    }

    matches = build_channel_pool(new_rule)
    summary = (
        f"Channel: {name}\n"
        f"Type: {media_options[m_idx]}\n"
        f"Genres: {', '.join(selected_genres) or 'Any'}\n"
        f"Years: {year_min or 'Any'} - {year_max or 'Any'}\n"
        f"Studios: {', '.join(selected_studios) or 'Any'}\n\n"
        f"Matched {len(matches)} library items. Save channel?"
    )

    if DIALOG.yesno("Confirm Custom Channel", summary):
        channels = [c for c in load_channels() if c["id"] != new_rule["id"]]
        channels.append(new_rule)
        save_channels(channels)
        DIALOG.notification("EPG Channel", f"Saved '{name}'", xbmcgui.NOTIFICATION_INFO, 2500)


def manage_channels_menu():
    channels = load_channels()
    if not channels:
        DIALOG.ok("Manage Custom Channels", "No custom channels configured yet.")
        return

    labels = [f"{c['name']} [{c.get('media_type', 'both').upper()}]" for c in channels]
    idx = DIALOG.select("Select Channel to Inspect or Delete", labels)
    if idx < 0:
        return

    ch = channels[idx]
    details = (
        f"ID: {ch['id']}\n"
        f"Type: {ch.get('media_type', 'both')}\n"
        f"Genres: {', '.join(ch.get('genres', [])) or 'Any'}\n"
        f"Years: {ch.get('year_min') or 'Any'} - {ch.get('year_max') or 'Any'}\n"
        f"Studios: {', '.join(ch.get('studios', [])) or 'Any'}\n\n"
        f"Delete this channel?"
    )
    if DIALOG.yesno(ch["name"], details):
        channels.pop(idx)
        save_channels(channels)
        DIALOG.notification("EPG Channel", f"Deleted '{ch['name']}'", xbmcgui.NOTIFICATION_INFO, 2500)


def open_builder_menu():
    """Interactive sub-menu launched from EPG Channel's main directory."""
    while True:
        channels = load_channels()
        out_dir = get_output_dir()
        options = [
            "1. Create Custom Channel (Genre / Year / Studio)",
            f"2. Manage / Delete Custom Channels ({len(channels)})",
            f"3. Generate & Export Custom EPG + M3U ({out_dir})",
            "4. Back"
        ]
        choice = DIALOG.select("Custom Library EPG Builder", options)

        if choice == 0:
            create_channel_wizard()
        elif choice == 1:
            manage_channels_menu()
        elif choice == 2:
            generate_custom_epg_and_m3u(auto_bind_epg=True)
        else:
            break
