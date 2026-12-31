# EPG Channel (`plugin.video.epgchannel`)

A Kodi video add-on that turns an XMLTV EPG feed and your local Kodi Video Library into continuous, live-simulated TV and movie channels—usable directly inside the add-on or integrated into Kodi's TV guide via **PVR IPTV Simple Client**.

## Features
* **Configurable XMLTV EPG Source (`epg_url`):** Set any HTTP/HTTPS URL (supports plain or gzipped XML) or local XMLTV file path in Add-on Settings, with an automatic settings prompt if left unconfigured.
* **Built-in Custom Library EPG Builder (`generator.py`):** Create custom 24-hour XMLTV schedules (`custom_epg.xml`) and M3U playlists directly from your local Kodi Video Library using an interactive Kodi GUI wizard—filtering by content type (Movies, TV Shows, or Both), genres, release year range, and studios/networks—with one-click export and automatic `epg_url` binding.
* **Cross-Platform M3U Playlist Export (`m3u_dir`):** Generates `channels.m3u` using dynamic `plugin://` stream URLs (`ADDON.getAddonInfo("id")`). Saves by default to Kodi's universal `addon_data` folder (`special://profile/addon_data/<addon_id>/channels.m3u`) or to any custom local/network folder chosen in Settings.
* **Simulated Live TV Playback:** Tunes into any channel in your XMLTV feed, calculates the elapsed runtime of the current program, and seeks directly to the live broadcast offset.
* **Continuous Channel Loop:** Automatically transitions to the next scheduled program when the current movie or episode finishes, reloading the EPG schedule on each transition.
* **Smart Genre-Matched Fallback:** If a scheduled movie or TV episode is missing from your Kodi library, the add-on automatically substitutes a random title from your library matching the channel's media type (movie vs. TV episode) and the genre of the last matched program.
* **Watch-State Preservation:** Saves your original playcount and resume point before playback and restores them afterward so live channel surfing does not alter your library progress.

---

## Prerequisites
1. **Kodi 20 (Nexus) or Kodi 21 (Omega)** (Python 3).
2. **Populated Kodi Video Library:** Movies and TV shows must be scanned into Kodi's local library with metadata/genres scraped so JSON-RPC lookups and genre matching work properly.
3. 3. **XMLTV EPG Source:** Either a reachable HTTP/HTTPS URL or local XMLTV file path, **or** use the built-in **Custom Library EPG Builder** to generate `custom_epg.xml` directly from your local library.
4. **PVR IPTV Simple Client** *(optional)*: Required only if you want your channels inside Kodi's native **TV** guide.

---
## What has been tested:
1. Tested custom built EPG from https://www.open-epg.com/ with free editor. Channels show up and replacements for show/movie not found function correctly.
2. If you use tunarr, the EPG xml file url has been tested and works very well since this is built on the current library content.
3. 3. Tested the built-in **Custom Library EPG Builder** (`custom_epg.xml`) with filtered Movie and TV Show channels; channels export to `m3u_dir`, bind automatically to `epg_url`, and play in both the add-on and **PVR IPTV Simple Client**.

## Add-on Directory Structure
Ensure your add-on folder follows Kodi's standard structure before zipping or copying:

```text
plugin.video.epgchannel/
├── addon.xml
├── default.py
├── generator.py
├── README.md
├── icon.png          (optional)
├── fanart.jpg        (optional)
└── resources/
    └── settings.xml
```

### `addon.xml`
```xml
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<addon id="plugin.video.epgchannel" name="EPG Channel" version="0.1.1" provider-name="eckolaw">
  <requires>
    <import addon="xbmc.python" version="3.0.1"/>
  </requires>
  <extension point="xbmc.python.pluginsource" library="default.py">
    <provides>video</provides>
  </extension>
  <extension point="xbmc.addon.metadata">
    <summary lang="en_GB">Play local Kodi library media synced to an XMLTV EPG schedule.</summary>
    <description lang="en_GB">Simulates live TV channels using an XMLTV EPG feed and local Kodi library titles, with automatic genre-matched random fallbacks for missing programs.</description>
    <platform>all</platform>
  </extension>
</addon>
```

### `resources/settings.xml`
```xml
<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<settings>
  <category label="General">
    <setting id="epg_url" type="text" label="XMLTV EPG URL or Path" default="" />
    <setting id="m3u_dir" type="folder" label="M3U Output Folder (Optional)" default="" />
    <setting type="sep" />
    <setting type="action" label="Custom Library EPG Builder..." action="RunPlugin(plugin://plugin.video.epgchannel/?action=builder)" />
  </category>
</settings>
```

---

## Deployment & Installation Instructions

### Method 1: Package as a `.zip` and Install via Kodi UI (Recommended)
1. **Clean up temporary Python cache files** and ensure the folder name inside the zip matches the `id` attribute in `addon.xml` (e.g., `plugin.video.epgchannel`):
   ```bash
   cd ~/.kodi/addons
   rm -rf plugin.video.epgchannel/__pycache__
   zip -r ~/plugin.video.epgchannel.zip plugin.video.epgchannel
   ```
2. **Enable Unknown Sources in Kodi:**
   * Open Kodi -> **Settings** (gear icon) -> **System** -> **Add-ons** -> enable **Unknown sources**.
3. **Install from Zip:**
   * Go to **Add-ons** -> **Install from zip file** (package icon at top-left).
   * Browse to `plugin.video.epgchannel.zip` and select it.
   * Wait for the **"EPG Channel Add-on installed"** notification.

### Method 2: Direct Manual Deployment (Linux / LibreELEC / CoreELEC)
If deploying directly over SSH or on the local machine:
1. Copy the clean add-on directory into Kodi's `addons` folder:
   ```bash
   cp -r plugin.video.epgchannel ~/.kodi/addons/plugin.video.epgchannel
   ```
2. **Restart Kodi** so Kodi scans and registers the add-on:
   ```bash
   systemctl restart kodi   # or restart via the Kodi power menu
   ```
3. In Kodi, go to **Add-ons** -> **My add-ons** -> **Video add-ons** -> **EPG Channel** -> **Enable**.

---

## Configuration & Usage

### 1. Create a Custom Library EPG (Optional — No External EPG Needed)
If you do not use an external XMLTV service like [Open-EPG](https://www.open-epg.com/ "Open-EPG") or Tunarr, you can build channels directly from your local Kodi library:
1. Open **EPG Channel** and select **Custom Library EPG Builder...** at the top of the menu (or launch it from **Add-on Settings -> General -> Custom Library EPG Builder...**).
2. Select **1. Create Custom Channel (Genre / Year / Studio)** and complete the filter wizard:
   * Enter a **Channel Name** (e.g., `90s Sci-Fi` or `Saturday Cartoons`).
   * Choose **Movies Only**, **TV Shows Only**, or **Both Movies & TV Shows**.
   * Multi-select **Genres**, set an optional **Year Range**, and multi-select **Studios / Networks** discovered from your library (leave any filter blank to include all).
   * Confirm the live library match count to save the rule (`custom_channels.json` in `addon_data`).
3. Repeat step 2 for additional channels, or select **2. Manage / Delete Custom Channels** to inspect or remove existing rules.
4. Select **3. Generate & Export Custom EPG + M3U** to write `custom_epg.xml` and `channels.m3u` to your output folder (`m3u_dir` or `special://profile/addon_data/plugin.video.epgchannel/`) and automatically bind `epg_url` to `custom_epg.xml`.

### 2. Configure Add-on Settings
Open **Add-ons** -> **Video add-ons** -> right-click (or long-press) **EPG Channel** -> **Settings**:
* **XMLTV EPG URL or Path (`epg_url`):** Enter your XMLTV URL (e.g., `http://192.168.1`) or local XML file path.
* **M3U Output Folder (Optional) (`m3u_dir`):** Leave blank to save `channels.m3u` to Kodi's universal `addon_data` directory (`special://profile/addon_data/<addon_id>/channels.m3u`), or select a custom local/SMB folder to share the playlist across multiple Kodi devices.

### 3. Play Channels Directly in the Add-on
1. Open **EPG Channel**.
2. Select any channel from the list to begin playback at the current live schedule position.

### 4. Integrate with Kodi TV via PVR IPTV Simple Client (Optional)
1. Inside **EPG Channel**, select the **Build / Export M3U** option to generate `channels.m3u`.
2. Open **Add-ons** -> **My add-ons** -> **PVR clients** -> **PVR IPTV Simple Client** -> **Configure**:
   * **General -> Location:** Set to **Local path (include Local Network)**.
   * **General -> M3U play list path:** Browse to **Profile directory** -> `addon_data` -> `plugin.video.epgchannel` -> `channels.m3u` (or the custom folder you selected in `m3u_dir`).
   * **EPG Settings -> Location:** Set to **Remote path (Internet address)** (or **Local path**) and enter the same XMLTV EPG URL/path used in `epg_url`.
3. Enable **PVR IPTV Simple Client** (or restart Kodi) to load your channels and guide data into Kodi's **TV** menu.

---

## Troubleshooting
* **PVR channel fails to play after renaming or updating the add-on folder:** Re-run **Build / Export M3U** inside the add-on so `channels.m3u` updates its `plugin://` URLs to the active add-on ID, then reload PVR IPTV Simple Client.
* **Missing items play a random video without genre matching:** Confirm that your Kodi library items have genres scraped (check *Information* on a movie or TV show in Kodi) and that at least one title in the channel's XMLTV schedule exists in your library to seed the channel's genre.
* **Check logs for errors:** Inspect `~/.kodi/temp/kodi.log` for any `[epgchannel]` messages or Python tracebacks.
* **Custom Library EPG shows off-air or needs fresh programming:** Re-open **Custom Library EPG Builder... -> 3. Generate & Export Custom EPG + M3U** to generate a fresh 24-hour schedule. To switch back to an external XMLTV URL, paste it into **Add-on Settings -> XMLTV EPG URL or Path (`epg_url`)** and run **Export Channels for Kodi Live TV / PVR**.

