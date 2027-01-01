# better-mpv

A Windows library and player for [mpv](https://mpv.io/). Organize movies, TV shows and anime, resume playback, and track upcoming episodes. Available in English and Russian.

[Windows setup](#get-started-on-windows) · [Playback](#playback) · [Library](#library) · [Руководство на русском](VIEWING.md) · [Contributing](../CONTRIBUTING.md)

![BetterMPV home screen](preview.png)

## Get started on Windows

1. Install [Python 3.12](https://www.python.org/downloads/windows/) with the Python launcher and [mpv](https://mpv.io/installation/).
2. [Download and extract the ZIP](https://github.com/kazantseff/better-mpv/archive/refs/heads/main.zip) or clone the repository.
3. If mpv is outside `PATH`, create `mpv.local` beside `start.bat`. Put the full path to `mpv.exe` on one line without quotes. You can also set `BETTER_MPV_MPV_EXE` or `MPV_EXE`.
4. Run **setup.bat**. Choose **Y** for [mpv integration](#windows-integration) or **N** for the standalone library. Both install dependencies and download optional shaders.
5. Open **start.bat**. New profiles start in Russian. For English, open **Настройки** and select **English**.
6. Click the folder icon (**Папки библиотеки**) and add folders for movies (**Фильмы**), TV shows (**Сериалы**) or anime (**Аниме**). Give each series its own subfolder.

## Playback

| Action | Shortcut |
| --- | --- |
| Play or pause | Space or click the video |
| Temporarily speed up | Hold Space or the left mouse button for 2×, or 3× if already at 2× or faster |
| Seek | ← / → using your mpv bindings |
| Adjust volume | ↑ / ↓ in 5% steps |
| Toggle fullscreen | F, F11 or double-click the video |
| Leave fullscreen or picture-in-picture | Esc |
| Go back or forward | Rear or front mouse side button |

Use the captions button to change audio and subtitles. Leaving **Now Playing** opens picture-in-picture. Click **×** in the top-right corner of the video to stop playback and stay on your current tab. The expand button on the playback bar returns to **Now Playing**.

**Shaders** and **Playback speed** stay with the video as you scroll **Now Playing**. Move the pointer outside the panel to scroll the page. Inside **Choose episode**, the wheel scrolls only the list, even at the first and last episodes.

With Intro Skip installed, skip buttons appear when timestamps are available. After you watch or skip a detected outro, use **Next episode** on the video or playback bar. The previous episode counts as watched once the next file opens. Skipped credits add no viewing time. Autoplay waits until the file ends.

### Shaders

Open the sliders beside playback speed with mpv’s `gpu-next` or `gpu` output. Try **Soft** for jagged edges, **Sharp** for blurry lines or **Debanding** for stripes in gradients. **Upscale** activates above 1.3× the source size in both dimensions. **Original** removes BetterMPV’s shader and keeps your own.

BetterMPV saves shader and debanding settings per anime title. For other videos, changes apply only to the current file. For missing shaders, rerun `setup.bat --ci` while online. See [shader sources and licenses](../app/shaders/README.md). To test rendering with ffmpeg on PATH, run `.venv\Scripts\python.exe app\tests\real_picture.py path\to\mpv.exe`.

## Library

- **Move folder to library** moves a finished download, including subtitles and extras, then rescans. Moving it changes the path used by download clients.
- Use **+** to add a title without files. A scan merges it with a unique match in the same category. For duplicates, use **Fix match** on the playable title and **Edit entry** on the manual entry to select the same TMDB release.
- For reliable episode numbering, use season folders or filenames such as `S02E01.mkv`. In a folder named `Title`, the scanner also reads `Title 2 - 01.mkv` as season 2, episode 1.
- Right-click a show and choose **Follow releases** to add it to **Release calendar**. Ongoing shows can stay **In progress** after you finish all available episodes.
- Enable **Settings → Playback → Spoiler protection** to hide unfinished episode details. Use the eye icon to reveal one episode.
- Save titles to **Backlog** and use the flag to set priority. Scanning removes a bookmark when it finds a unique playable match.

### Moving and deleting files

Scan before moving or renaming videos. Rescan afterward to reconnect unique matches within the same category and keep progress. Missing titles stay in the library with a **Not on disk** badge.

| Action | What changes |
| --- | --- |
| **Storage → Delete permanently** | Deletes all listed videos across seasons, **bypassing the Recycle Bin**. |
| **Remove from library** on a missing title | Removes the card. History and progress stay unless you choose to erase them. Bulk cleanup includes titles hidden by filters. |
| **Delete** in History | Erases the selected day’s sessions or the entire title’s history. Files and resume positions stay intact. |
| **Watch status** | Resets saved positions for the selected season or show and keeps viewing history. |

## Windows integration

Run `setup.bat --install` after moving the checkout or updating the bundled scripts, then restart mpv. The installer adds a desktop shortcut and scripts under `MPV_HOME` or `%APPDATA%\mpv`. It backs up replaced files in `better-mpv-backups`.

- Press **F9** in standalone mpv to connect it to BetterMPV. Starting a library video closes the connected session and switches to embedded playback.
- **Watch time** logs playback to `%LOCALAPPDATA%\mpv\watch_time.jsonl` even when BetterMPV is closed. To stop logging, set `enabled=no` in `script-opts\watch_time.conf` and restart mpv. The app’s history settings control imports separately.
- **Intro Skip** can query online timestamp providers. To disable it in standalone mpv, set `enabled=no` in `script-opts\intro_skip.conf`.

## Optional integrations

### Posters, descriptions and ratings

For posters, descriptions and release dates, get a [TMDB API Read Access Token](https://www.themoviedb.org/settings/api). Set `TMDB_BEARER_TOKEN` in your environment or in `%APPDATA%\mpv\intro_skip\.env`. Add `OMDB_API_KEY` for IMDb episode ratings through OMDb.

Enable **Settings → Data → Download TMDB metadata** and refresh the library. Test the connection under **Status and cache → Check APIs**. TMDB receives title searches, including partial names as you type. Leave downloads off to use local files and cached metadata.

### What should I watch?

Open the sparkle button, choose **Continue with ChatGPT** and approve access in your browser. Choose a model in **ChatGPT settings**. Requests can use your [ChatGPT allowance or credits](https://chatgpt.com/settings/usage).

Use **Find similar** on a title to review and edit a suggested prompt. **Taste profile → Requests** reopens saved picks without another request.

**Preview data for ChatGPT** shows what will be shared with OpenAI. Requests include your prompt, language and taste profile. Follow-ups include recent picks and discussion even when **Include viewing history** is off. Turning it on also shares viewing activity and genres, up to 80 recent titles, 100 entries without files and 150 personal ratings. Local title names may appear. File paths and episode files are excluded.

## Local data

Checkouts on the same PC normally share the mpv configuration in `%APPDATA%\mpv` and the database and artwork in `%LOCALAPPDATA%\mpv\control_center`. Library folders are saved in `script-opts\resume_last.conf`. Run `python app/main.py --help` for custom paths.

## Credits

- Episode metadata, mpv integration and the Windows shortcut build on [vusketta’s fork](https://github.com/vusketta/better-mpv/tree/5a564cb4ce1e2ce4307cbc781faed2af7e79ccbc).
- [Manrope](../app/qml/media/manrope-OFL.txt) and [Oswald](../app/qml/media/oswald-OFL.txt) use the SIL Open Font License. [Material Icons Round](../app/qml/media/LICENSE) uses the Apache License.
- This product uses the TMDB API but is not endorsed or certified by TMDB.
