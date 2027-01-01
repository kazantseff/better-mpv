# better-mpv

A Windows desktop library and control panel for [mpv](https://mpv.io/). Browse movies, series and anime, resume an episode, change tracks and subtitles, and see your viewing history. The interface is available in English and Russian.

![better-mpv home screen with an empty library](preview.png)

## Finding your way around

Use the rear mouse side button to go back and the front one to go forward through tabs, title pages and search results. Opening a new page after going back starts a new path.

Home (**Главная**) puts the last playable title and its progress first. Use the play button to continue, the skip icon for the next episode, or **Details** for the title page. In **Also watching**, click a picture to resume or its title to open details. **From your library** lets you browse posters and open a title even before you start watching. This row follows the library order and active filters, showing only titles with at least one video on disk at the last scan. Manual entries and missing titles remain in **All media**. It disappears when the only match is already featured above. Use each row’s arrows to browse independently.

Movies, TV shows, Anime, Backlog and All media are in the top navigation. Hover a tab for counts. Search the library at the top right. While you type, the results replace the heading and filter bar. Clearing the search restores your filters. The adjacent buttons add a title without files, open recommendations and manage folders. On the left, hover the icons for the release calendar, history, statistics, player, storage, cache and settings. Refresh and the theme switch are near the bottom. Dark is the default when no theme is saved. Saved theme choices still apply.

## Language

Open **Настройки** (Settings) and select **English** or **Русский** at the top. The interface switches immediately. Each profile saves its own choice in `control_center/language.txt` under the mpv state directory. New profiles start in Russian. Updating the app does not change your choice.

The language also controls BetterMPV playback messages and TMDB metadata requests. Already cached titles can appear while translations load or when offline. Filenames, custom names and your audio and subtitle selections stay unchanged. Update the bundled mpv scripts with `setup.bat --install` if your installation predates language support.

## Get started on Windows

1. Install [Python 3.12 for Windows](https://www.python.org/downloads/windows/) with the Python launcher and [mpv](https://mpv.io/installation/).
2. [Download the source ZIP](https://github.com/kazantseff/better-mpv/archive/refs/heads/main.zip) and extract it, or clone the repository if you plan to contribute.
3. If mpv is outside PATH, create `mpv.local` beside `start.bat` with the full path to `mpv.exe` on one line, without quotes. Git ignores this file. The launchers also respect `BETTER_MPV_MPV_EXE` and `MPV_EXE` if already set.
4. Double-click **setup.bat**. It creates a local `.venv`, installs the pinned Python dependencies and downloads the optional Anime4K and ArtCNN shaders from GitHub. Choose **Y** for mpv integration or **N** for the standalone library. Both choices include shader setup. Run setup again after moving the checkout or updating the scripts.
5. Open **start.bat**. Select the folder icon (**Папки библиотеки**) and add your video folders. Choose **Фильмы** for movies, **Сериалы** for shows or **Аниме** for anime. Give each series its own subfolder.

Start playback from the library to watch inside BetterMPV on Windows. Double-click the video or press **F** or **F11** to toggle fullscreen. The captions button next to fullscreen opens audio and subtitle choices. **Esc** dismisses the choices first, then exits fullscreen. Closing BetterMPV stops its embedded player.

In fullscreen, leave the mouse still over the picture for about 2.4 seconds to hide the pointer and playback controls. Move the mouse to bring both back. You can close the window immediately after leaving fullscreen, even while the player page is still redrawing.

On **Now Playing**, scroll over the picture or the rest of the page to bring tracks and settings into view. The video and controls move together. A quick spin of the wheel combines multiple steps, and reversing direction immediately cancels the previous glide.

On Windows, BetterMPV uses Direct3D blit presentation for the interface and embedded mpv to prevent flashes at the edges during fast scrolling. GPU acceleration stays enabled. Restart BetterMPV after updating to apply the change to both windows. Standalone mpv keeps its own settings.

When the installed Intro Skip script has timestamps for an episode, **Skip intro** appears in the lower-right corner of the video during the opening. Click to jump to the end or keep watching. Recaps and credits have their own buttons when timestamps are available. The embedded player never starts a skip countdown.

After you watch or skip the detected outro, **Next episode** appears in the same spot if another episode is available. Click it to move on immediately or keep watching for a post-credits scene. Autoplay still waits for the file to end. Run `setup.bat --install` after updating the scripts and restart BetterMPV to enable the new button.

The player shows elapsed time to the left of the seek bar and time remaining to the right. Hover over the bar to see the timestamp at the pointer without seeking. Press **←** or **→** to seek using mpv’s key bindings, even while paused or immediately after closing playback controls. Press **↑** or **↓** to adjust the player volume in steps of five percentage points. The shortcuts work in the player, fullscreen and picture-in-picture. Open menus and text fields keep their own arrow keys.

Use the speed button on the playback bar for 0.5× to 3× playback. Enter a custom value with a decimal point or comma. During embedded playback, hold Space or the left mouse button over the video for 2× speed, then release to restore your previous speed. At 2× or faster the hold uses 3×. A small badge at the top of the picture shows the temporary speed until you release. A short press still pauses or resumes.

**Choose episode** opens a list across seasons, including in fullscreen. Missing files are disabled. **Picture in picture** turns the player window into a resizable always-on-top mini player. Press Esc, double-click the video or use the return button to restore the full window.

Leaving **Now Playing** during embedded playback opens picture-in-picture automatically so you can keep browsing. You can keep typing in library search as the window opens. Pause, seek or mute in the floating window. Close it to stop playback, or return to **Now Playing** to bring the picture and keyboard controls back. Closing the main window exits BetterMPV even after using picture-in-picture.

BetterMPV remembers one player volume for all movies, series and anime. Volume changes as you drag the slider. You can also use **↑** and **↓**. The next launch uses that level before loading a file, including from **Continue watching**. Zero volume is saved too. Until you adjust the volume, mpv uses its own settings. An explicit `--volume` launch argument takes precedence.

### Picture

Open the sliders icon beside playback speed in the player or fullscreen. With mpv's **gpu-next** or **gpu** video output, choose one shader for the current video. The menu stays open for comparisons. **Original** removes BetterMPV's shader and keeps any shaders you configured yourself. No edits to mpv.conf are required.

**Upgrading from bundled shaders?** Run `setup.bat --ci` once after updating. It installs missing shaders without changing mpv integration and skips files that already match. If a download fails, playback, debanding and other installed shaders still work. Saved choices stay intact. Run setup again when online to retry. Playback never downloads shaders.

For each title in **Anime**, BetterMPV remembers your shader and debanding choices separately across episodes, seasons and restarts. Select **Original** to stop using a shader for that anime, or switch off **Debanding** to keep it off. A setting you haven't changed follows mpv's defaults. For movies, TV and files outside the library, changes apply only to the current file.

- **Soft** and **Sharp** use Anime4K Restore CNN Soft L and Restore CNN L. Both work at native resolution. Try Soft first for jagged edges and Sharp for blurry lines.
- **Upscale** uses ArtCNN C4F32 when the displayed picture is larger than 1.3× the source in both dimensions. For example, 720p fills a 1080p screen at 1.5×. At native 1080p it waits. The menu shows whether the picture is large enough, and resizing can activate it without reselecting it. First use may pause playback for a few seconds while the graphics driver compiles the shader.

**Debanding** smooths stripes in skies and shadows. Toggle it independently with any preset, including Original. It uses mpv's configured strength.

See [shader sources and licenses](../app/shaders/README.md). After setup, check rendering with temporary test clips on Windows by running `.venv\Scripts\python.exe app\tests\real_picture.py path\to\mpv.exe` with ffmpeg on PATH.

### Shows and releases

- In a folder named `Title` or `Title [1080p]`, the scanner reads `Title 2 - 01.mkv` as Season 2, Episode 1. If the folder itself is named `Title 2`, the number stays part of the title. Explicit season folders and episode codes such as `S02E01` take priority over this shorthand.
- Title pages fit the entire backdrop beside the description and adapt its size to the window. Soft fades at the edges keep the text readable. If a backdrop is unavailable, the page still uses the poster or the app icon.
- **Movies**, **TV shows**, **Anime** and **All media** list titles with playable files first. A single available episode is enough. Manual entries and titles with all files missing follow. Each group is alphabetical, including in search results.
- **Year** and **Genre** offer only values present in the open category. **All media** combines every category. Switching categories clears a selected year or genre if the new category has no titles with that value.
- Click a star to set your personal score from 1 to 10. **Watch status** lets you mark the selected season or the entire show watched or unwatched. Both choices reset saved positions and keep viewing history.
- Turn on **Settings → Playback → Spoiler protection** to hide episode stills, titles and ratings until an episode is finished. Use the eye beside an episode to reveal its details until you hide them again or restart.
- For a scanned title, choose **… → Fix match**, search TMDB, select the matching release and save. This changes metadata without renaming files or replacing progress. Choose **Restore automatic matching** in the same dialog to undo it.
- Right-click a TV show or episodic anime and choose **Follow releases** or **Unfollow**. You can also follow from the title page. For manually added entries, select a TMDB TV match in **Edit entry** if dates are missing. **Release calendar** remembers your choices locally and groups upcoming episodes by show, soonest first. Click an episode count to expand the schedule. Select **Following** to stop tracking a show.
- For Japanese animation listed as one continuous season, the calendar estimates a new season after a broadcast break of at least 183 days. Shorter breaks stay in the same season, even if TMDB splits it into several groups. If dates are missing, the app checks a matching TV or broadcast order to locate the split. It keeps provider labels when the split is unclear. Long production delays can affect this estimate. Only calendar labels change.
- The calendar requests show and season details from TMDB when opened with downloads enabled and a token configured. Dates are cached locally for offline viewing. Use **Refresh** for an immediate update. Episodes with no published air date have no estimated date.

In **History**, each movie or episode appears once per day. The row shows the first start time and total time watched. Select the session count to see each start time and duration. The arrow at the right opens the title in your library.

Use the trash icon on any History row, including **Outside library** entries. Choose the selected movie or episode’s sessions for that day, or all days for the entire title (including all episodes). Confirm with **Delete**. This permanently removes those sessions from BetterMPV and updates watch counts and statistics. Files, resume progress, manual watch marks and the external mpv log stay unchanged.

**Full watches** on a title page counts completed playback sessions in your recorded history, including the first watch, plus any watch count imported from a fileless entry. Two finishes on the same day count twice. A session crossing midnight counts once. Partial plays and manual watch status changes do not add watches. Turning off history recording stops new counts. Resetting progress keeps them. For playback without a reported end-of-file, the completion tolerance is the smaller of the configured resume cutoff, five seconds and 5% of the duration. Update the installed watch-time script with `setup.bat --install` to distinguish actual end-of-file from older script estimates.

For series and anime, each episode shows its own count. The title count is the number of times you finished every listed episode, including retained episodes. Adding new episodes can lower it until you catch up. Zero counts are hidden. For a title without files, check **Watched** in its editor and enter the count yourself.

After you finish the available episodes of a TV show or anime, the card and title page use TMDB release information to explain why it remains **In progress**.

- **New episodes available** means TMDB confirms a later episode has aired. This takes priority over a future date. The app checks numbered episodes in the same season or the premiere of the next one. A missing file already in the library still counts as known.
- **Episode · DD.MM.YYYY** shows the next scheduled air date, including today. A past date alone does not confirm a release.
- **Awaiting new episodes** means the series is ongoing without a current air date.
- **2 of 8 episodes available**, for example, means the series has a larger known total and only two episodes are on disk. Ended shows use this count even when TMDB lists the finale as the latest aired episode.

The title page keeps the watched count against a larger known total. Otherwise it omits the percentage. Full-series watches stay hidden, and the season tabs still count library episodes. **Continue watching** needs a playable episode. Your episode marks and history stay intact.

Online library refreshes recheck ongoing titles after 24 hours. Offline, the app uses cached TMDB information and falls back to local episode counts when release information is missing.

In **Хранилище**, the trash icon lists the video's paths and total size. **Удалить навсегда** permanently deletes only the listed video files, bypassing the Recycle Bin. For a series this includes every listed episode across all seasons. Close the current title before deleting it. Other files and folders are kept.

After updating, scan your library once while your files are still on disk. BetterMPV remembers movies, TV shows and anime even if you later delete them in Windows File Explorer while the app is closed. The next scan marks the movie or a show with no remaining episodes as **Not on disk**, just like deleting through Storage. A scan cannot recover a title that disappeared before BetterMPV saved its card.

Missing titles keep their category, cached artwork, progress and watch history. You can still browse seasons and episodes. Playback is unavailable and missing titles no longer appear in Storage or Continue Watching. Removing a library folder from settings hides its cards.

To move a finished download, open **Movies**, **TV shows** or **Anime** and click **Move folder to library** (the folder with an arrow beside **+**). If the category has several folders, choose a destination. From **Home** or **All media**, choose from all configured destinations. If the category has none, add a library folder first.

Select one title folder in the picker and click **Move**. For a movie, choose the folder containing the video. For a show, choose the folder containing episodes or season subfolders. BetterMPV moves the entire folder, including subtitles and extras, then rescans. It never merges or replaces an existing folder. Across volumes it verifies the copy before removing originals. Moving files changes their paths in other apps, including download clients.

Use **+** in the top bar to add a movie, TV show or anime by title without a video file. You can also choose **Add to library** on a recommendation. Check **Watched** to add your score. Open the title and choose **… → Edit entry** to change its details or remove it. These entries stay in the library across scans, even without any configured folders. They never add playback time and are excluded from Storage, Continue Watching and missing-file cleanup.

In the library grid, a crossed-out folder in the lower-left corner of a poster marks a manually added title without a video. Hover over the icon for **No file**. The caption shows the release year and watch status. When metadata is unavailable, the library uses a year saved in parentheses at the end of the title. Unknown years are omitted.

Manually added TV shows and episodic anime also show the next air date or **Awaiting new episodes** while TMDB lists them as ongoing. This appears on the poster card and title page, whether you marked the title watched or unwatched. Your watch count, status and rating stay intact. The app needs individual episode records to tell which releases are new to you or count episodes on disk.

When files arrive, a scan combines a manual entry with its playable match in the same category. This also resolves existing duplicates. The library uses the TMDB release ID first, then an exact normalized title or translation when an ID is missing and known years agree. Ambiguous matches stay separate. Use **Fix match** on the playable title and **Edit entry** on the manual one to select the same release.

For movies, TV shows and anime, matching ignores common release tags such as **WEB-DL** and **1080p**. It also recognizes season suffixes on shows. When a search returns up to three candidates and their displayed names do not match, BetterMPV checks TMDB for a unique exact alternative title, including romanized names. Files and folders keep their original names.

The playable card keeps the latest personal rating, collections and release follows. The saved watch count applies once to the files present at the match. A watched entry marks those episodes complete while preserving existing resume positions and explicit resets. Later episodes start unwatched. No playback time or history sessions are added.

Right-click any library card for **Details**. For a manually added title, choose
**Edit entry** or **Remove from library**. Confirming removal deletes that entry
and its score. Multi-selection and missing-file cleanup still apply only to missing files.

With TMDB enabled and a token configured, the add and edit dialog searches TMDB after you pause for 350 ms with at least two characters. Partial titles and spelling variants may be sent to TMDB. Click a match, press Tab for the first match, or use ↑ and ↓ followed by Enter. Check the year and format, especially for remakes and anime films. Save to remember the exact TMDB release. Editing the text or changing category clears that selection. You can also save manually without selecting a match. When localized metadata is available, the title and artwork follow the interface language. The saved text remains searchable and available in the editor.

Right-click a library card and pick a star to rate it from 1 to 10. Even for a manually added title, rating it leaves the watch count unchanged. Editing an existing entry keeps the score independent of its watched status. Use the × beside the stars to clear a rating. Personal scores are saved in the local viewing database, independently of TMDB scores, playback progress and recommendation feedback.

If you delete individual episodes, they stay in their seasons with a **Not on disk** badge. You can play the remaining episodes. Storage lists only files still on disk. Restore a movie or episode at its original path and rescan to make it playable again.

Erasing history during missing-title cleanup also blocks replay of those recorded sessions from the mpv log, even if a renamed file returns under a new library ID.

Right-click a missing title and choose **Remove from library**, or choose **Select** and click more missing titles. Choose **Remove selected** to review them together. Use Library to select across categories. Changing the page, search or filters clears the selection.

For bulk removal, use **Clear all missing titles** in Library or a category (**Clear all missing movies** in Movies). Library covers every category. A category limits cleanup to that category. The confirmation lists affected titles, including those hidden by filters. History and progress for all episodes are kept unless you check **Also erase watch history and progress**. These controls only change BetterMPV’s local records and leave files on disk untouched.

After installing the integration, **F9** can still connect to a separately launched mpv window. Selecting a video from the library closes that connected session and starts embedded playback. Close an older copy of BetterMPV before trying a new build.

[Руководство по просмотру и настройкам](VIEWING.md) · [Contributing and bringing over existing changes](../CONTRIBUTING.md)

## Windows integration

Run `setup.bat --install` for dependencies, a Desktop shortcut and the bundled scripts. Keep the checkout in place. The shortcut and F9 use its Python environment and icon. The installer targets `MPV_HOME` or `%APPDATA%\mpv`. It keeps mpv.conf, library folders and credentials intact. Existing files it replaces are backed up in `better-mpv-backups` under that profile. Restart mpv after setup.

- **F9** opens or focuses BetterMPV and connects to an external local player. Only one player can be controlled at a time. A player already using another IPC address keeps that address.
- **Watch time** records local playback in `%LOCALAPPDATA%\mpv\watch_time.jsonl` even with the window closed. It excludes pauses, buffering and seeks. The library imports matching items. To stop the script itself, set `enabled=no` in `script-opts\watch_time.conf` and restart mpv. The app’s history and progress settings separately control importing. When recording is off, BetterMPV keeps a counter per playback day so that later cumulative updates cannot reimport the skipped seconds. The counter contains no title or file path. The updated script keeps one cumulative sample per second of playback and writes to the local ledger after at most 60 samples, even if a longer flush interval is configured. On re-enabling recording, the app discards samples through the second of the switch, which may omit up to one second of new viewing. Older scripts only provide whole batches. Run `setup.bat --install` and restart mpv to update the script.
- The bundle also includes resume, night audio, sleep timer, blur and Intro Skip. Intro Skip can query online providers for episode timestamps. Disable it for standalone mpv with `enabled=no` in `script-opts\intro_skip.conf`.

## Optional integrations

### What should I watch?

Opening **What should I watch?** from Movies, TV shows or Anime limits new picks and
follow-ups to that category. Anime includes films and series. Library and Backlog
allow all three. Switching categories clears the active conversation and draft.
Taste preferences and saved conversations stay available across categories. To resume
a mixed list, open it from Library. The app filters the category and format returned
by ChatGPT, so a misclassified title can still slip through.

New picks, including replacements, exclude releases already in your library or Backlog,
including unwatched, in-progress, fileless and missing entries. Matching runs locally
after metadata lookup, even with history sharing off. Matching IDs take priority.
Otherwise the app compares normalized titles and original names, format and year when
known. Without a year, a matching name can also hide a remake. Different titles without
a shared name or ID can still slip through. You may get fewer than five suggestions.
If none remain, the app keeps your draft and previous results without another generation.
Saving a pick leaves the current list and past conversations intact.

For Japanese works the app requests English titles or romanizations. If a pick
still uses Japanese script, the card can use an alternate name or a verified TMDB
translation. This also works when reopening saved picks. Without a readable
alternative the original name stays visible.

Visible recommendations, including saved picks with a known TMDB ID, retry a temporary
TMDB lookup or poster download failure once
after two seconds. This does not send another ChatGPT request. When TMDB is unavailable
or the release is ambiguous, the title stays visible in place of the poster.

Choose **Backlog** on a recommendation to save it for later. Open **Backlog** (**На потом**) in the top navigation for the saved picks, newest first. Their original descriptions and reasons stay available across restarts without a new ChatGPT request. **Move to library** opens the entry editor so you can mark a title watched and rate it. Cancel to leave it in the backlog. Removing a pick only removes its bookmark. Saved picks are protected locally in `backlog.dpapi` in the same profile as your taste preferences. Signing out or clearing those preferences leaves your backlog intact.

Run `setup.bat --ci` once after updating to install the new Windows dependencies without changing mpv integration. Open the sparkle button in the top bar (**Что посмотреть?**). Choose **Continue with ChatGPT**, approve plan access in your browser and return to BetterMPV. Describe what you want and select **Get picks**. This uses [Sign in with ChatGPT for local apps](https://developers.openai.com/siwc/token-sharing-open-source), currently in preview. Your account must grant plan access. The compact prompt expands when picks arrive. Click the gear for **ChatGPT settings** to choose a model, manage usage or sign out. The list refreshes when you open it or click the refresh button. The only choices are **6.2 Sol Instant** and **6.3 Astra · Medium**. BetterMPV checks availability against your account and remembers your choice per ChatGPT registration. Regular Sol is never substituted for Instant. If your chosen model disappears, select another to continue. Requests can consume your ChatGPT allowance or credits. [Manage usage](https://chatgpt.com/settings/usage) to check limits. There is no API-key fallback or access to other chats.

Each request sends your description, interface language and taste profile to OpenAI. **Include viewing history** also sends up to 80 recent titles, available genres, viewing time or progress and aggregate genre counts, plus the 100 newest fileless entries and up to 150 most recently rated library titles. Personal scores carry the most weight among taste signals. Unwatched saves indicate interest. Turn off this checkbox to exclude library data, including scores and fileless entries. BetterMPV remembers that choice. Review your titles before sharing, since local names can appear when metadata is missing. Library paths and episode files are excluded. With TMDB downloads enabled and a token configured, BetterMPV searches TMDB for suggested titles to add posters, genres, ratings and links. Cards show up to three genres alongside the release year. When provider genres are unavailable, new picks can use genre names returned by ChatGPT. Posters load through the local image cache. Opening a previous request or Backlog card retries missing artwork. An exact title with a one-year release difference can supply artwork without overriding the library match. Suggestions and explanations are AI-generated and can be inaccurate.

Use **Follow up** to ask about the current picks or request new ones. ChatGPT decides how to respond in the same request. Try “Is the second one scary?” followed by “How long is it?” Answers appear below the cards, newest first. The list and your scroll position stay in place. If your intent is unclear, ChatGPT is asked to clarify.

Try “more like the second one” or “something darker” for five new picks. Numbers refer to the displayed order. Filtering can leave fewer than five picks. If none are new, your list, discussion and draft stay in place.

Each follow-up shares up to five recent recommendation lists with their prompts, numbered titles, years, categories, formats and genres, plus the last five questions and answers about the current list. **Preview data for ChatGPT** shows this context even when **Include viewing history** is off. BetterMPV keeps the discussion in memory only. Replacing the list, starting a new conversation or quitting the app clears it. **Requests** saves only prompts that produced picks.

Choose **New conversation** to drop the active context and start fresh. **Find similar** also starts fresh. Both keep your taste profile and saved requests. To pick up from a saved list, open it under **Taste profile → Requests** and choose **Continue conversation**. That list and its prompt become the starting point.

Open **Taste profile** to save preferences. **Requests** and **Ratings** list the latest five successful requests and up to 60 recommendation votes, newest first. Delete an individual request or change or remove a vote here. These edits take effect immediately. Use **Save** for changes to your notes.

Select a request with an arrow to reopen its original picks and explanations without another ChatGPT request. You can save a pick to **Backlog** or vote just as you would on the latest results. Repeated prompts keep separate results. Votes for the same title are shared across requests. Removing a request also removes its saved results, while bookmarks and votes remain. Older requests saved before this feature have no results to reopen.

**Preview data for ChatGPT** shows the current prompt, saved notes, previous requests and votes without sending anything. When viewing history is enabled, it also shows the viewing data, fileless titles and personal scores included in the next request. Edit 1–10 scores in the library. Removing a request changes future recommendations and leaves previously sent data untouched.

**More like this** and **Not for me** shape future picks. Click an active rating again to undo it. The profile belongs to the local BetterMPV state directory and is shared across ChatGPT sign-ins there. **Clear profile** clears notes, requests and ratings without deleting playback history. **Sign out** removes local session tokens and attempts remote revocation. Saved account labels remain for future sign-ins. Windows protects `taste.dpapi` and `chatgpt.dpapi` in the control directory for your user account.

### Metadata and playback

**Posters and descriptions.** Get your own API Read Access Token in [TMDB settings](https://www.themoviedb.org/settings/api). Set the `TMDB_BEARER_TOKEN` environment variable or add a line to the local file `%APPDATA%\mpv\intro_skip\.env`. Create the folder if needed.

```dotenv
TMDB_BEARER_TOKEN=replace_with_your_own_token
```

In **Настройки → Данные**, enable **Загружать данные TMDB**, then refresh the library. **Статус и кэш → Проверить API** checks connectivity. Online matching sends title queries to TMDB. Leave the token unset to use a local library without automatic posters.

If a title lookup or artwork download fails, automatic folder scans retry it after five minutes. Click **Refresh data** to retry immediately. Refresh keeps up-to-date matches and posters.

BetterMPV requests original-size title posters and backdrops. With TMDB downloads enabled, the next scan upgrades older cached artwork in the background. Use **Refresh data** to start a pass immediately. There is no need to clear the cache. Different names for the same release can reuse its cached original even offline. Saved picks upgrade when opened. Original artwork can take more bandwidth and disk space. If the original is unavailable or exceeds the 12 MiB download limit, BetterMPV keeps a cached copy or requests a smaller version. Large banners keep the source pixels up to a display-dependent limit of 3840 pixels wide. Lower-resolution originals may still look soft.

Turning off TMDB downloads cancels queued metadata work. Requests already sent may finish, but their results are discarded. Previously cached data stays available.

**Episodes.** Open a show to load episode titles, stills and ratings. TMDB supplies the pictures and localized titles. An optional `OMDB_API_KEY` in the same file or environment enables IMDb ratings through OMDb. Missing ratings fall back to TMDB when available. Offline viewing uses cached data. Movies and anime matched to a film skip TV season lookups.

After adding episodes, reopen the show to fetch stills and ratings for newly available episodes without waiting for the season cache to expire.

**The Pirate Bay and RuTracker.** Open the external-link menu inside the search box and select a site to search in your browser. The toolbar uses your search text first, then the open title or current playback on the player page. Both sites also appear in a title’s **…** menu, in an empty library and when a search has no results. Only the site you click receives the query. The app does not download torrents.

**Video tools.** The included `night_next.lua` handles the next-episode countdown. The repository does not include a personal mpv configuration.

## Local data

On Windows, the default configuration folder is `%APPDATA%\mpv`. The app stores its database and artwork cache under `%LOCALAPPDATA%\mpv\control_center`. Folder choices are saved in `script-opts\resume_last.conf` under the configuration folder. Different checkouts on the same PC normally share these settings. Run `python app/main.py --help` for custom paths.

## Credits

- Episode metadata, mpv integration and the Windows shortcut build on [vusketta’s fork](https://github.com/vusketta/better-mpv/tree/5a564cb4ce1e2ce4307cbc781faed2af7e79ccbc).

- [Manrope](../app/qml/media/manrope-OFL.txt) and [Oswald](../app/qml/media/oswald-OFL.txt) ship with their SIL Open Font Licenses. [Material Icons Round](../app/qml/media/LICENSE) ships with its Apache license.
- The idle player shows the resume title’s backdrop or poster. When neither is available, a scalable version of the BetterMPV mark fills the space. The preview uses an empty test library. The cinema illustrations in the annual report were generated for this interface.
- This product uses the TMDB API but is not endorsed or certified by TMDB.

### Automatic file relinking

Scan once before moving videos. On the next scan, BetterMPV checks file size and a local
fingerprint of up to three 64 KiB samples. A unique match in the same library category
keeps the original card, metadata, history and preferences. Copies, ambiguous matches
and empty files are skipped. A re-encode may need a new match. No video is modified.

When a different series reuses a missing episode's old path, new progress belongs to the playable episode.

### Find similar

Open any title and choose **Find similar**. Save what you liked as a private note or
combine any of the seven optional criteria and review the editable prompt. The note
is stored with your taste profile. Only the selected title's note is inserted into
the prompt. Sending a request also saves that prompt to the usual request history.

### Backlog

Use **Add to Backlog** for a movie, TV show or anime. Pick a TMDB suggestion for
a specific release and its rating, or enter a title offline with an optional year
in parentheses. Saving an existing pick again keeps its original explanation.

Use the flag on a Backlog card to set low, normal or high priority. **My priority**
and **TMDB rating** sort highest first. Unrated titles come last when sorting by rating.

When a pick moves to the library, the original ChatGPT explanation appears on
its title page, even after the request drops out of your recent prompts.

Scanning your media folders automatically removes a Backlog pick once a unique
playable release matches. The matcher uses TMDB IDs first, then a matching title
and category, requiring the same year if the pick specifies one. Missing files,
manual library records and ambiguous matches stay out of automatic matching.

### Year in review

In **Statistics**, open **Year in review** and switch between years with recorded
playback. Scroll for monthly totals, your longest streak, busiest day, most watched
titles and leading genres. Each finished file counts once per year. Time is summed
across sessions and grouped by the local viewing day. Genres use available library
metadata, so a title may contribute to several genres.
