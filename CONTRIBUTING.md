# Working together

Keep `main` runnable. Start a short-lived branch for each feature or fix. That lets both contributors work independently and keeps the review focused.

## First checkout

Clone into a new directory so your previous version stays available for comparison.

```powershell
git clone https://github.com/kazantseff/better-mpv.git
Set-Location better-mpv
.\setup.bat
.\start.bat
```

With GitHub Desktop, choose **File → Clone repository**, enter the repository URL, then use **Current branch → New branch**. Run the same batch files from the checkout.

## Bringing features over from another version

Create a branch from the latest `main`. Keep your old installation in a separate folder. Pick one feature, compare the affected files side by side, and transfer only the relevant changes. For example, to inspect an earlier copy of the player code from PowerShell, replace the example folder with your own.

```powershell
git switch -c feature/track-selection
git diff --no-index -- .\app\player.py ..\previous-copy\player.py
```

The comparison only shows differences. Exit code 1 means the files differ. Check the relevant Python methods, bridge calls and QML controls together. Preserve unrelated layout changes in the shared version. Include a regression test with synthetic data. Avoid copying your old installation over the checkout.

## Daily workflow

1. Start clean. Use **Fetch origin** and **Pull origin** in GitHub Desktop, or run the commands below. Pick a fresh branch name for each change.

   ```powershell
   git switch main
   git pull --ff-only
   git switch -c fix/subtitle-preview
   ```

2. Edit the code and run only the tests relevant to your change. For example, from `app/` run `..\.venv\Scripts\python.exe -m unittest discover -s tests -p test_library.py` for library changes. Reserve the full **tools/check.bat** suite for explicit requests. Test real playback separately if your change affects mpv.
3. Check **Changes** in GitHub Desktop. Select just the files that belong to the change, commit, then **Publish branch** and **Create pull request**. The command-line equivalent for a change to the subtitle preview is below.

   ```powershell
   git add -- app/qml/Subtitles.qml app/tests/test_ui.py
   git diff --cached
   git commit -m "Keep subtitle preview readable"
   git push -u origin HEAD
   ```

4. Open a pull request into `main`. Describe how to reproduce the change. Ask the other contributor to review overlapping work and check the Windows results. Use **Update branch** if needed, resolve conflicts together, and prefer **Squash and merge** for a single feature.
5. Switch back to `main` and pull before starting the next branch. If you have unfinished edits, commit them on the feature branch first.

## What stays local

Every pushed branch is public. Review the diff before pushing. Keep tokens, personal paths, media, downloaded posters, logs, database files and screenshots of real libraries out of commits, issues and pull requests. Use a temporary test library for screenshots.

## Where to make changes

Application paths below are relative to `app/`. The installer and icon builder are in `tools/`, the mpv scripts in `mpv/` and the [setup guide](docs/README.md) in `docs/`.

| Area | Files |
|---|---|
| Screens and design | `qml/`, `qml/theme.js` |
| Desktop entry point and UI bindings | `main.py`, `bridge.py`, `personal.py` |
| Library, metadata and view data | `media.py`, `tmdb.py`, `viewmodel.py` |
| Playback and episode countdown | `player.py`, `night_next.lua` |
| Configuration and local history | `config.py`, `journal.py` |
| Offline checks | `tests/test_*.py`, `tests/startup_check.py`, `tests/pipe_lifecycle.py` |
