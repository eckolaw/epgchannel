import datetime
import json
import sys
import gzip
import ssl
import random
import uuid
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import re
import generator

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import os
import xbmcvfs

ARGV = sys.argv
BASE_URL = ARGV[0]
HANDLE = int(ARGV[1])
ADDON = xbmcaddon.Addon()
EPG_SOURCE = ADDON.getSetting("epg_url").strip()


class ChannelPlayer(xbmc.Player):
    def __init__(self):
        super().__init__()
        self.reset_flags()

    def reset_flags(self):
        self.av_started = False
        self.playback_ended = False
        self.user_stopped = False

    def onAVStarted(self):
        self.av_started = True
        self.playback_ended = False
        self.user_stopped = False

    def onPlayBackEnded(self):
        self.playback_ended = True

    def onPlayBackStopped(self):
        self.user_stopped = True
        xbmc.PlayList(xbmc.PLAYLIST_VIDEO).clear()

    def onPlayBackError(self):
        self.playback_ended = True

def delayed_restore_state(media_type, dbid, original_state):
    """Wait 1s so Kodi finishes writing its own watched/resume state first, then restore."""
    xbmc.sleep(1000)
    restore_item_state(media_type, dbid, original_state)

def parse_xmltv_time(ts_str):
    if not ts_str:
        return None
    parts = ts_str.strip().split()
    d = parts[0]
    if len(d) < 14:
        return None

    dt = datetime.datetime(
        int(d[0:4]),   # Year
        int(d[4:6]),   # Month
        int(d[6:8]),   # Day
        int(d[8:10]),  # Hour
        int(d[10:12]), # Minute
        int(d[12:14])  # Second
    )

    if len(parts) > 1 and len(parts[1]) == 5 and parts[1][0] in "+-":
        sign = 1 if parts[1][0] == "+" else -1
        hours = int(parts[1][1:3])
        mins = int(parts[1][3:5])
        tz = datetime.timezone(
            datetime.timedelta(hours=sign * hours, minutes=sign * mins)
        )
        return dt.replace(tzinfo=tz)

    return dt.replace(tzinfo=datetime.timezone.utc)


def format_local_time(dt_obj):
    return dt_obj.astimezone().strftime("%I:%M %p").lstrip("0")

def get_epg_source():
    url = ADDON.getSetting("epg_url").strip()
    if not url:
        xbmcgui.Dialog().notification(
            "EPG Channel",
            "Please configure your XMLTV EPG URL in Add-on Settings.",
            xbmcgui.NOTIFICATION_WARNING,
        )
        ADDON.openSettings()
        url = ADDON.getSetting("epg_url").strip()
    return url

def load_epg(source=""):
    source = (source or get_epg_source()).strip()
    if not source:
        raise ValueError("No XMLTV EPG URL or file path configured in Settings.")

    if source.startswith(("http://", "https://")):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(
            source, headers={"User-Agent": "Kodi-EPGChannel/1.0"}
        )
        with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
            data = resp.read()
    else:
        with xbmcvfs.File(source, "rb") as f:
            data = bytes(f.readBytes())

    if not data:
        raise ValueError(f"EPG source is empty or unreadable: {source}")

    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)

    root = ET.fromstring(data)

    for elem in root.iter():
        if "}" in elem.tag:
            elem.tag = elem.tag.split("}", 1)[1]
    return root


def kodi_rpc(method, params=None):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params:
        payload["params"] = params
    raw = xbmc.executeJSONRPC(json.dumps(payload))
    return json.loads(raw).get("result", {})


def build_library_index():
    index = []
    movies = kodi_rpc(
        "VideoLibrary.GetMovies", {"properties": ["title", "file", "genre"]}
    ).get("movies", [])
    for m in movies:
        index.append(
            {
                "media_type": "movie",
                "dbid": m["movieid"],
                "title": m.get("title", "").lower(),
                "show": "",
                "file": m["file"],
                "label": m.get("title", ""),
                "genre": m.get("genre", []),
            }
        )

    show_genres = {}
    tvshows = kodi_rpc(
        "VideoLibrary.GetTVShows", {"properties": ["genre"]}
    ).get("tvshows", [])
    for s in tvshows:
        show_genres[s["tvshowid"]] = s.get("genre", [])

    episodes = kodi_rpc(
        "VideoLibrary.GetEpisodes",
        {"properties": ["title", "showtitle", "file", "tvshowid"]},
    ).get("episodes", [])
    for ep in episodes:
        show = ep.get("showtitle", "")
        ep_title = ep.get("title", "")
        index.append(
            {
                "media_type": "episode",
                "dbid": ep["episodeid"],
                "title": ep_title.lower(),
                "show": show.lower(),
                "file": ep["file"],
                "label": f"{show} - {ep_title}",
                "genre": show_genres.get(ep.get("tvshowid"), []),
            }
        )
    return index

def _normalize(text):
    if not text:
        return ""
    text = re.sub(r"\(\d{4}\)", "", text.lower())
    text = re.sub(r"[^\w\s]", "", text)
    return " ".join(text.split())

def match_media(prog_title, sub_title, library_index):
    needle = _normalize(prog_title)
    sub_needle = _normalize(sub_title)
    if not needle:
        return None

    # CASE A: EPG has a sub-title -> This is definitely a TV episode. NEVER match a movie.
    if sub_needle:
        show_episodes = [
            item for item in library_index
            if item["media_type"] == "episode" and _normalize(item["show"]) == needle
        ]
        # 1. Exact episode title match within the series
        for item in show_episodes:
            if _normalize(item["title"]) == sub_needle:
                return item
        # 2. Partial episode title match within the series
        for item in show_episodes:
            if sub_needle in _normalize(item["title"]):
                return item
        # 3. Series is in library, specific episode missing -> pick any episode from that series
        if show_episodes:
            return random.choice(show_episodes)

        # Series is NOT in library at all -> return None so resolve_next_item triggers episode genre fallback
        return None

    # CASE B: No sub-title in EPG -> Could be a Movie or a TV Show without episode metadata
    # 1. Exact match on TV Show name first
    for item in library_index:
        if item["media_type"] == "episode" and _normalize(item["show"]) == needle:
            return item

    # 2. Exact match on Movie title
    for item in library_index:
        if item["media_type"] == "movie" and _normalize(item["title"]) == needle:
            return item

    # 3. Partial match on TV Show name (only if needle is long enough to avoid false positives)
    if len(needle) >= 6:
        for item in library_index:
            if item["media_type"] == "episode" and needle in _normalize(item["show"]):
                return item

    # 4. Partial match on Movie title (only if needle is long enough)
    if len(needle) >= 6:
        for item in library_index:
            if item["media_type"] == "movie" and needle in _normalize(item["title"]):
                return item

    return None

def pick_random_genre_fallback(library_index, genre="", preferred_type=""):
    seen = set()
    all_items = []
    typed_items = []
    any_genre_items = []
    typed_genre_items = []

    g_target = genre.strip().lower()
    entries = library_index.values() if isinstance(library_index, dict) else library_index
    for entry in entries:
        key = (entry.get("media_type"), entry.get("dbid"))
        if key in seen or not entry.get("file"):
            continue
        seen.add(key)

        all_items.append(entry)
        is_preferred = not preferred_type or entry.get("media_type") == preferred_type
        if is_preferred:
            typed_items.append(entry)

        has_genre = bool(g_target) and any(
            g_target in g.strip().lower() or g.strip().lower() in g_target
            for g in entry.get("genre", [])
            if g.strip()
        )
        if has_genre:
            any_genre_items.append(entry)
            if is_preferred:
                typed_genre_items.append(entry)

    pool = typed_genre_items or typed_items or any_genre_items or all_items
    if not pool:
        return None

    chosen = dict(random.choice(pool))
    matched_genre = bool(typed_genre_items or (not typed_items and any_genre_items)) and bool(genre)
    tag = f" ({genre})" if matched_genre else ""
    chosen["label"] = f"{chosen['label']}{tag}"
    return chosen

def parse_programme_element(prog, now_utc):
    start = parse_xmltv_time(prog.attrib["start"])
    stop = parse_xmltv_time(prog.attrib["stop"])
    title_el = prog.find("title")
    sub_el = prog.find("sub-title")
    desc_el = prog.find("desc")
    is_live = start <= now_utc < stop

    return {
        "title": (
            title_el.text.strip()
            if title_el is not None and title_el.text
            else "Unknown"
        ),
        "sub_title": (
            sub_el.text.strip() if sub_el is not None and sub_el.text else ""
        ),
        "desc": (
            desc_el.text.strip() if desc_el is not None and desc_el.text else ""
        ),
        "start": start,
        "stop": stop,
        "is_live": is_live,
        "elapsed": max(0, int((now_utc - start).total_seconds())) if is_live else 0,
    }


def get_channel_schedule(root, channel_id, now_utc, limit=25):
    items = []
    for prog in root.findall("programme"):
        if prog.attrib.get("channel") != channel_id:
            continue
        parsed = parse_programme_element(prog, now_utc)
        if parsed["stop"] > now_utc:
            items.append(parsed)
    items.sort(key=lambda x: x["start"])
    return items[:limit]


def get_programme_for_channel(root, channel_id, target_utc):
    for prog in root.findall("programme"):
        if prog.attrib.get("channel") != channel_id:
            continue
        parsed = parse_programme_element(prog, target_utc)
        if parsed["is_live"]:
            return parsed
    return None


def get_item_state(media_type, dbid):
    if media_type == "movie" and dbid:
        res = kodi_rpc(
            "VideoLibrary.GetMovieDetails",
            {"movieid": dbid, "properties": ["playcount", "lastplayed", "resume"]},
        ).get("moviedetails", {})
    elif media_type == "episode" and dbid:
        res = kodi_rpc(
            "VideoLibrary.GetEpisodeDetails",
            {"episodeid": dbid, "properties": ["playcount", "lastplayed", "resume"]},
        ).get("episodedetails", {})
    else:
        return None

    return {
        "playcount": res.get("playcount", 0),
        "lastplayed": res.get("lastplayed", ""),
        "resume": res.get("resume", {"position": 0, "total": 0}),
    }


def restore_item_state(media_type, dbid, state):
    if not state or not dbid:
        return

    resume_payload = {
        "position": state["resume"].get("position", 0),
        "total": state["resume"].get("total", 0),
    }

    if media_type == "movie":
        kodi_rpc(
            "VideoLibrary.SetMovieDetails",
            {
                "movieid": dbid,
                "playcount": state["playcount"],
                "lastplayed": state["lastplayed"],
                "resume": resume_payload,
            },
        )
    elif media_type == "episode":
        kodi_rpc(
            "VideoLibrary.SetEpisodeDetails",
            {
                "episodeid": dbid,
                "playcount": state["playcount"],
                "lastplayed": state["lastplayed"],
                "resume": resume_payload,
            },
        )


def list_channels():
    epg_source = ADDON.getSetting("epg_url").strip() or EPG_SOURCE
    xbmc.log(f"[epgchannel] Starting list_channels, EPG_SOURCE={epg_source!r}", xbmc.LOGWARNING)

    # 1. Always show Custom Library EPG Builder at the top (even if no EPG is loaded yet)
    builder_url = f"{BASE_URL}?{urllib.parse.urlencode({'action': 'builder'})}"
    builder_li = xbmcgui.ListItem(
        label="[B][COLOR lime]Custom Library EPG Builder...[/COLOR][/B]"
    )
    xbmcplugin.addDirectoryItem(HANDLE, builder_url, builder_li, isFolder=False)

    # 2. Load the active EPG (if configured)
    if not epg_source:
        xbmcgui.Dialog().notification(
            "EPG Channel",
            "Select 'Custom Library EPG Builder' or set an EPG URL in Settings",
            xbmcgui.NOTIFICATION_INFO,
        )
        xbmcplugin.endOfDirectory(HANDLE)
        return

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    try:
        root = load_epg(epg_source)
    except Exception as exc:
        xbmc.log(f"[epgchannel] EPG load failed: {exc}", xbmc.LOGWARNING)
        xbmcgui.Dialog().notification("EPG Channel", f"Failed to load EPG: {exc}", xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.endOfDirectory(HANDLE)
        return

    channels = root.findall("channel")
    xbmc.log(f"[epgchannel] Loaded XML root={root.tag!r}, channels={len(channels)}", xbmc.LOGWARNING)
    if not channels:
        xbmcgui.Dialog().notification("EPG Channel", "No <channel> tags found in XMLTV", xbmcgui.NOTIFICATION_WARNING)
        xbmcplugin.endOfDirectory(HANDLE)
        return

    # 3. Guide & Export menu items
    guide_url = f"{BASE_URL}?{urllib.parse.urlencode({'action': 'full_guide'})}"
    guide_li = xbmcgui.ListItem(
        label="[B][COLOR cyan]TV Guide \u2014 All Channels (Now & Next)[/COLOR][/B]"
    )
    xbmcplugin.addDirectoryItem(HANDLE, guide_url, guide_li, isFolder=True)

    m3u_url = f"{BASE_URL}?{urllib.parse.urlencode({'action': 'build_m3u'})}"
    m3u_li = xbmcgui.ListItem(
        label="[B][COLOR yellow]Export Channels for Kodi Live TV / PVR[/COLOR][/B]"
    )
    xbmcplugin.addDirectoryItem(HANDLE, m3u_url, m3u_li, isFolder=False)

    # 4. Channel list
    library_index = build_library_index()

    for ch in channels:
        cid = ch.attrib.get("id")
        if not cid:
            continue
        name_el = ch.find("display-name")
        icon_el = ch.find("icon")
        cname = name_el.text.strip() if name_el is not None and name_el.text else cid
        cicon = icon_el.attrib.get("src", "") if icon_el is not None else ""

        schedule = get_channel_schedule(root, cid, now_utc, limit=4)
        cur = schedule[0] if schedule and schedule[0]["is_live"] else None

        if cur:
            match = match_media(cur["title"], cur["sub_title"], library_index)
            status = f"Now: {cur['title']}"
            if cur["sub_title"]:
                status += f" ({cur['sub_title']})"
            if not match:
                status += " [COLOR red][Missing][/COLOR]"
        else:
            status = "Off Air"

        plot_lines = []
        for item in schedule:
            tag = "NOW" if item["is_live"] else format_local_time(item["start"])
            line = f"[{tag}] {item['title']}"
            if item["sub_title"]:
                line += f" - {item['sub_title']}"
            plot_lines.append(line)

        li = xbmcgui.ListItem(label=f"[B]{cname}[/B] \u2014 {status}")
        li.setInfo("video", {"title": cname, "plot": "\n".join(plot_lines)})
        if cicon:
            li.setArt({"thumb": cicon, "icon": cicon})

        params = urllib.parse.urlencode(
            {
                "action": "channel_guide",
                "channel_id": cid,
                "channel_name": cname,
                "channel_icon": cicon,
            }
        )
        xbmcplugin.addDirectoryItem(HANDLE, f"{BASE_URL}?{params}", li, isFolder=True)

    xbmcplugin.endOfDirectory(HANDLE)

def show_channel_guide(qs):
        channel_id = qs.get("channel_id", [""])[0]
        channel_name = qs.get("channel_name", ["Channel"])[0]
        channel_icon = qs.get("channel_icon", [""])[0]

        now_utc = datetime.datetime.now(datetime.timezone.utc)
        try:
            root = load_epg(EPG_SOURCE)
        except Exception as exc:
            xbmcgui.notification(
                channel_name, f"Failed to load EPG: {exc}", xbmcgui.NOTIFICATION_ERROR
            )
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
            return

        schedule = get_channel_schedule(root, channel_id, now_utc, limit=30)
        library_index = build_library_index()

        if not schedule:
            li = xbmcgui.ListItem(label="No upcoming programmes scheduled")
            xbmcplugin.addDirectoryItem(HANDLE, "", li, isFolder=False)
            xbmcplugin.endOfDirectory(HANDLE)
            return

        for item in schedule:
            match = match_media(item["title"], item["sub_title"], library_index)
            time_span = (
                f"{format_local_time(item['start'])} - {format_local_time(item['stop'])}"
            )
            title_str = item["title"]
            if item["sub_title"]:
                title_str += f": {item['sub_title']}"
            missing_tag = "" if match else " [COLOR red][Missing][/COLOR]"

            if item["is_live"]:
                mins_in = item["elapsed"] // 60
                label = (
                    f"[COLOR lime][B]LIVE NOW[/B][/COLOR] ({time_span}) \u2014 "
                    f"[B]{title_str}[/B] ({mins_in}m in){missing_tag}"
                )
                li = xbmcgui.ListItem(label=label)
                li.setInfo("video", {"title": title_str, "plot": item["desc"]})
                if channel_icon:
                    li.setArt({"thumb": channel_icon, "icon": channel_icon})
                li.setProperty("IsPlayable", "true")
                play_params = urllib.parse.urlencode(
                    {
                        "action": "play",
                        "channel_id": channel_id,
                        "channel_name": channel_name,
                    }
                )
                xbmcplugin.addDirectoryItem(
                    HANDLE, f"{BASE_URL}?{play_params}", li, isFolder=False
                )
            else:
                label = f"[COLOR gray]{time_span}[/COLOR] \u2014 {title_str}{missing_tag}"
                li = xbmcgui.ListItem(label=label)
                li.setInfo("video", {"title": title_str, "plot": item["desc"]})
                if channel_icon:
                    li.setArt({"thumb": channel_icon, "icon": channel_icon})
                xbmcplugin.addDirectoryItem(HANDLE, "", li, isFolder=False)

        xbmcplugin.endOfDirectory(HANDLE)


def show_full_guide():
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        try:
            root = load_epg(EPG_SOURCE)
        except Exception as exc:
            xbmcgui.notification(
                "TV Guide", f"Failed to load EPG: {exc}", xbmcgui.NOTIFICATION_ERROR
            )
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
            return

        library_index = build_library_index()

        for ch in root.findall("channel"):
            cid = ch.attrib.get("id")
            if not cid:
                continue
            name_el = ch.find("display-name")
            icon_el = ch.find("icon")
            cname = name_el.text.strip() if name_el is not None and name_el.text else cid
            cicon = icon_el.attrib.get("src", "") if icon_el is not None else ""

            schedule = get_channel_schedule(root, cid, now_utc, limit=3)
            if not schedule:
                continue

            cur = schedule[0] if schedule[0]["is_live"] else None
            upcoming = schedule[1:] if cur else schedule

            if cur:
                match = match_media(cur["title"], cur["sub_title"], library_index)
                now_text = f"[COLOR lime]NOW:[/COLOR] {cur['title']}"
                if not match:
                    now_text += " [COLOR red][Missing][/COLOR]"
            else:
                now_text = "[COLOR gray]OFF AIR[/COLOR]"

            next_text = ""
            if upcoming:
                nxt = upcoming[0]
                next_text = (
                    f"  |  [COLOR gray]Next ({format_local_time(nxt['start'])}): "
                    f"{nxt['title']}[/COLOR]"
                )

            plot_lines = [
                f"{format_local_time(p['start'])} - {format_local_time(p['stop'])}: {p['title']}"
                + (f" ({p['sub_title']})" if p["sub_title"] else "")
                for p in schedule
            ]

            li = xbmcgui.ListItem(label=f"[B]{cname}[/B] \u2014 {now_text}{next_text}")
            li.setInfo("video", {"title": cname, "plot": "\u005cn".join(plot_lines)})
            if cicon:
                li.setArt({"thumb": cicon, "icon": cicon})

            if cur:
                li.setProperty("IsPlayable", "true")
                play_params = urllib.parse.urlencode(
                    {
                        "action": "play",
                        "channel_id": cid,
                        "channel_name": cname,
                    }
                )
                xbmcplugin.addDirectoryItem(
                    HANDLE, f"{BASE_URL}?{play_params}", li, isFolder=False
                )
            else:
                xbmcplugin.addDirectoryItem(HANDLE, "", li, isFolder=False)
            # Add Custom Library EPG Builder menu item
            builder_li = xbmcgui.ListItem(label="[B]Custom Library EPG Builder...[/B]")
            xbmcplugin.addDirectoryItem(
                handle=int(ARGV[1]),
                url=f"plugin://{ADDON.getAddonInfo('id')}/?action=builder",
                listitem=builder_li,
                isFolder=False,
            )

        xbmcplugin.endOfDirectory(HANDLE)


def resolve_next_item(root, channel_id, target_utc, library_index, last_genre, last_media_type, channel_name, silent=False):
    """Helper to resolve the EPG program and build a Kodi ListItem for a given timestamp."""
    prog = get_programme_for_channel(root, channel_id, target_utc)
    if not prog:
        return None, None, last_genre, last_media_type

    match = match_media(prog["title"], prog["sub_title"], library_index)
    if match:
        last_media_type = match.get("media_type", "")
        if match.get("genre"):
            last_genre = match["genre"][0]
    else:
        if not last_genre or not last_media_type:
            for p in root.findall("programme"):
                if p.attrib.get("channel") != channel_id:
                    continue
                t_el = p.find("title")
                s_el = p.find("sub-title")
                cand = match_media(
                    t_el.text.strip() if t_el is not None and t_el.text else "",
                    s_el.text.strip() if s_el is not None and s_el.text else "",
                    library_index,
                )
                if cand:
                    if not last_media_type:
                        last_media_type = cand.get("media_type", "")
                    if not last_genre and cand.get("genre"):
                        last_genre = cand["genre"][0]
                    if last_media_type and last_genre:
                        break

        preferred_type = last_media_type or ("episode" if prog.get("sub_title") else "")
        match = pick_random_genre_fallback(library_index, last_genre, preferred_type)
        if not match:
            return None, None, last_genre, last_media_type

        if not silent:
            xbmcgui.Dialog().notification(
                channel_name, f"Playing similar: {match['label']}", xbmcgui.NOTIFICATION_INFO, 3000
            )

    li = xbmcgui.ListItem(label=match["label"], path=match["file"])
    li.setInfo("video", {"title": match["label"], "plot": prog["desc"]})
    if prog["elapsed"] > 2:
        li.setProperty("StartOffset", str(prog["elapsed"]))

    return match, li, last_genre, last_media_type

def play_channel_loop(qs):
    channel_id = qs.get("channel_id", [""])[0]
    channel_name = qs.get("channel_name", ["Live Channel"])[0]
    if not channel_id:
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        return

    # 1. Register unique session ID so any previous loop exits immediately
    home_win = xbmcgui.Window(10000)
    session_id = str(uuid.uuid4())
    home_win.setProperty("channel_player_session", session_id)

    def is_active_session():
        return home_win.getProperty("channel_player_session") == session_id

    monitor = xbmc.Monitor()
    player = ChannelPlayer()
    playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
    library_index = build_library_index()

    last_genre = ""
    last_media_type = ""

    try:
        root = load_epg(EPG_SOURCE)
    except Exception as exc:
        xbmcgui.Dialog().notification(channel_name, f"EPG reload error: {exc}", xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        return

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    prog = get_programme_for_channel(root, channel_id, now_utc)
    match, li, last_genre, last_media_type = resolve_next_item(
        root, channel_id, now_utc, library_index, last_genre, last_media_type, channel_name
    )

    if not match:
        xbmcgui.Dialog().notification(channel_name, "Channel is currently off air.", xbmcgui.NOTIFICATION_INFO)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        return

    original_state = get_item_state(match["media_type"], match["dbid"])
    elapsed = prog["elapsed"]

    # 2. Release the PVR tuner cleanly so Kodi switches to standard Video Playlist mode
    xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
    xbmc.sleep(150)
    xbmc.executebuiltin("Dialog.Close(all,true)")

    # 3. Build and launch the standard Kodi Video Playlist
    playlist.clear()
    playlist.add(match["file"], li)

    player.reset_flags()
    player.play(playlist)

    # 4. Continuous playback & pre-queue loop
    while not monitor.abortRequested() and is_active_session():
        started = False
        for _ in range(100):
            if monitor.abortRequested() or player.user_stopped or not is_active_session():
                break
            if player.av_started:
                started = True
                total = player.getTotalTime()
                if elapsed > 2:
                    if total > 0 and elapsed >= total:
                        elapsed = elapsed % total
                    xbmc.sleep(300)
                    if player.getTime() < (elapsed - 5):
                        player.seekTime(float(elapsed))
                break
            xbmc.sleep(100)

        if not started or not is_active_session():
            break

        next_queued = False
        next_match = None
        next_state = None
        next_elapsed = 0

        # Pre-queue the next EPG item 15 seconds before the current video ends
        while player.isPlaying() and not monitor.abortRequested() and is_active_session():
            if player.user_stopped or player.playback_ended:
                break

            total_time = player.getTotalTime()
            current_time = player.getTime()
            remaining = total_time - current_time

            if not next_queued and total_time > 0 and remaining <= 15:
                try:
                    root = load_epg(EPG_SOURCE)
                    future_utc = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=remaining + 2)
                    future_prog = get_programme_for_channel(root, channel_id, future_utc)
                    next_match, next_li, last_genre, last_media_type = resolve_next_item(
                        root, channel_id, future_utc, library_index, last_genre, last_media_type, channel_name, silent=True
                    )
                    if next_match and next_li:
                        next_state = get_item_state(next_match["media_type"], next_match["dbid"])
                        next_elapsed = future_prog["elapsed"] if future_prog else 0
                        playlist.add(next_match["file"], next_li)
                        next_queued = True
                except Exception:
                    pass

            xbmc.sleep(500)

        # Wait 200ms for callbacks to settle, then restore watch state after 1s
        xbmc.sleep(200)
        threading.Thread(
            target=delayed_restore_state,
            args=(match["media_type"], match["dbid"], original_state),
            daemon=True,
        ).start()

        if not is_active_session():
            break

        if player.user_stopped or monitor.abortRequested():
            playlist.clear()
            home_win.clearProperty("channel_player_session")
            if player.isPlaying():
                player.stop()
            break

        if next_queued and next_match:
            match = next_match
            original_state = next_state
            elapsed = next_elapsed
            player.reset_flags()
            xbmcgui.Dialog().notification(
                channel_name, f"Up Next: {match['label']}", xbmcgui.NOTIFICATION_INFO, 3000
            )
        else:
            now_utc = datetime.datetime.now(datetime.timezone.utc)
            prog = get_programme_for_channel(root, channel_id, now_utc)
            match, li, last_genre, last_media_type = resolve_next_item(
                root, channel_id, now_utc, library_index, last_genre, last_media_type, channel_name
            )
            if not match:
                break
            original_state = get_item_state(match["media_type"], match["dbid"])
            elapsed = prog["elapsed"] if prog else 0
            playlist.clear()
            playlist.add(match["file"], li)
            player.reset_flags()
            player.play(playlist)


def get_m3u_path():
    custom_dir = ADDON.getSetting("m3u_dir").strip()
    if custom_dir:
        base_dir = xbmcvfs.translatePath(custom_dir)
    else:
        base_dir = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))

    if not xbmcvfs.exists(base_dir):
        xbmcvfs.mkdirs(base_dir)

    return os.path.join(base_dir, "channels.m3u")

def generate_m3u():

    try:
        root = load_epg(EPG_SOURCE)
    except Exception as exc:
        xbmcgui.Dialog().notification(
            "EPG Channel", f"M3U generation failed: {exc}", xbmcgui.NOTIFICATION_ERROR
        )
        return

    m3u_path = get_m3u_path()
    lines = ["#EXTM3U"]
    count = 0

    for idx, ch in enumerate(root.findall("channel"), start=1):
        cid = ch.attrib.get("id")
        if not cid:
            continue
        name_el = ch.find("display-name")
        icon_el = ch.find("icon")
        cname = name_el.text.strip() if name_el is not None and name_el.text else cid
        cicon = icon_el.attrib.get("src", "") if icon_el is not None else ""

        play_params = urllib.parse.urlencode(
            {
                "action": "play",
                "channel_id": cid,
                "channel_name": cname,
            }
        )
        addon_id = ADDON.getAddonInfo("id")
        stream_url = f"plugin://{addon_id}/?action=play&channel_id={urllib.parse.quote(cid)}&channel_name={urllib.parse.quote(cname)}"
        plugin_url = stream_url
        lines.append(
            f'#EXTINF:-1 tvg-id="{cid}" tvg-chno="{idx}" tvg-logo="{cicon}",{cname}'
        )
        lines.append(plugin_url)
        count += 1

    with open(m3u_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    xbmcgui.Dialog().notification(
        "EPG Channel",
        f"Exported {count} channels to {m3u_path}",
        xbmcgui.NOTIFICATION_INFO,
    )


def router():
    raw_query = ARGV[2][1:] if len(ARGV) > 2 and ARGV[2].startswith("?") else ""
    qs = urllib.parse.parse_qs(raw_query)
    action = qs.get("action", [""])[0]

    if action == "play":
        play_channel_loop(qs)
    elif action == "channel_guide":
        show_channel_guide(qs)
    elif action == "full_guide":
        show_full_guide()
    elif action == "build_m3u":
        generate_m3u()
    elif action == "builder":
        generator.open_builder_menu()
        if len(ARGV) > 1 and int(ARGV[1]) >= 0:
            xbmc.executebuiltin("Container.Refresh")
    else:
        list_channels()



router()
