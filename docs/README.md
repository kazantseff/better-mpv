# better-mpv

A Windows desktop library and control panel for [mpv](https://mpv.io/). Browse movies, series and anime, resume an episode, change tracks and subtitles, and see your viewing history. The interface is in Russian.

![better-mpv home screen with an empty library](preview.png)

## Get started on Windows

1. Install [Python 3.12 for Windows](https://www.python.org/downloads/windows/) with the Python launcher and [mpv](https://mpv.io/installation/).
2. [Download the source ZIP](https://github.com/kazantseff/better-mpv/archive/refs/heads/main.zip) and extract it, or clone the repository if you plan to contribute.
3. If mpv is outside PATH, create `mpv.local` beside `start.bat` with the full path to `mpv.exe` on one line, without quotes. Git ignores this file. The launchers also respect `BETTER_MPV_MPV_EXE` and `MPV_EXE` if already set.
4. Double-click **setup.bat**. It creates a local `.venv` and installs the pinned Python dependencies. Run it again after dependency changes.
5. Open **start.bat**. Select **Папки библиотеки** and add your video folders. Choose **Фильмы** for movies, **Сериалы** for shows or **Аниме** for anime. Give each series its own subfolder.

Start playback from the library so the control panel can manage that mpv session. Close an older copy of the control panel before trying a new build.

[Руководство по просмотру и настройкам](VIEWING.md) · [Contributing and bringing over existing changes](../CONTRIBUTING.md)

## Optional integrations

**Posters and descriptions.** Get your own API Read Access Token in [TMDB settings](https://www.themoviedb.org/settings/api). Set the `TMDB_BEARER_TOKEN` environment variable or add a line to the local file `%APPDATA%\mpv\intro_skip\.env`. Create the folder if needed.

```dotenv
TMDB_BEARER_TOKEN=replace_with_your_own_token
```

In **Настройки → Данные**, enable **Загружать данные TMDB**, then refresh the library. **Статус и кэш → Проверить API** checks connectivity. Online matching sends title queries to TMDB. Leave the token unset to use a local library without automatic posters.

**Video tools.** Install ffprobe for resolution detection when filenames lack quality tags. The included `night_next.lua` handles the next-episode countdown. Blur, night mode, sleep timer and Intro Skip rely on compatible mpv scripts installed separately. The repository does not include a personal mpv configuration.

## Local data

On Windows, the default configuration folder is `%APPDATA%\mpv`. The app stores its database and artwork cache under `%LOCALAPPDATA%\mpv\control_center`. Folder choices are saved in `script-opts\resume_last.conf` under the configuration folder. Different checkouts on the same PC normally share these settings. Run `python app/main.py --help` for custom paths.

## Credits

- [Manrope](../app/qml/media/manrope-OFL.txt) and [Oswald](../app/qml/media/oswald-OFL.txt) ship with their SIL Open Font Licenses. [Material Icons Round](../app/qml/media/LICENSE) ships with its Apache license.
- The default cinema illustration was generated for this interface. The preview uses an empty test library.
- This product uses the TMDB API but is not endorsed or certified by TMDB.
