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
| Startup, Qt interface and diagnostics | `main.py`, `bridge.py`, `desktop/lifecycle.py` |
| Desktop composition, state and preferences | `desktop/application.py`, `desktop/__init__.py`, `desktop/navigation.py`, `personal.py` |
| File discovery, resume matching, progress and retention | `library/scanner.py`, `library/progress.py`, `media.py`, `relink.py` |
| Published playback links, grid rows and deletion | `media.py`, `library/presentation.py`, `library/storage.py` |
| Metadata, episode ratings and provider requests | `tmdb.py`, `metadata/`, `network_io.py` |
| QML projections and reports | `views/`, `viewmodel.py`, `desktop/status.py` |
| Player lifecycle, Qt controls, commands and IPC | `player.py`, `playback/`, `night_next.lua` |
| Settings, sampling, SQLite, ledger and reports | `config.py`, `journal.py`, `history/` |
| Recommendations, preview data and Backlog | `recommendations/`, `chatgpt.py` |
| Focused checks | `tests/test_*.py`, `tests/startup_check.py`, `tests/pipe_lifecycle.py` |

Run `.venv\Scripts\python.exe -B app\tests\startup_check.py` to test overlapping launches in isolation. The first window waits for a real connection from the second process. The check allows up to 30 seconds per startup step on cold Windows runners and fails if a second control center starts.

## Desktop responsibilities

Keep QML properties, notifications and forwarding slots in `bridge.py`. Use `view` for notifying properties, `action` for direct slot forwarding and explicit methods for overloads. Assemble services in `desktop/application.py`. Construct controllers in dependency order with their typed dependencies. Keep local names for shared services and expose only the components needed after startup. Use `WindowContext` for bound signals, logging and worker lifetime. Use `ViewState` when a controller coordinates the catalog, selection, playback and scans. `CatalogPresenter` owns the cards, grid, navigation helpers and metadata requests for that state. Pass individual records to narrower components. Keep the Qt window and the composition root out of controllers. Keep timers and Qt connections on the GUI thread. Background work publishes results through signals for installation on that thread.

The `metadata` package defines shared records and title matching. `metadata/episodes.py` owns the season queue and provider merge. `recommendations/cards.py` covers the card format and jobs that build and enrich it.

Metadata workers publish each title revision in memory. They save the shared JSON cache atomically when a queue drains, at checkpoints during long batches and on shutdown. Hold `disk_lock` before `lock` when mutating either metadata collection so that readers can keep using the cache during disk writes.

The SQLite schema lives in `history/schema.sql`. Keep existing database upgrades in `history/repository.py` and progress conflict rules in `history/__init__.py`.

The `library` and `views` packages expose their shared record types directly. Resume file parsing and watch rules live together in `library/progress.py`. File checks and deletion plans live beside their caller in `library/storage.py`.

Movie and series scans share a one-level directory reader and the same show builder as retained titles. Both synchronous and queued scans share index installation and completion notifications in `library/scans.py`. The scanner publishes a catalog, its index and projected cards together. `library/presentation.py` reuses unchanged cards and applies filters. `playback/presentation.py` publishes player snapshots, `playback/controls.py` serializes commands and `desktop/lifecycle.py` coordinates polling. Launch and reconnect start the same generation-checked monitor in `player.py`. Track restoration lives with the controls. The `playback` package defines the player snapshot, `playback/ipc.py` owns the connection and saved address, and `journal.py` handles history sampling and reports. Test controllers directly with synthetic records. Use window tests for signal wiring, controls and layout.

## Python and QML conventions

Write developer documentation and comments in English. Use Russian source strings with `tr` or `T.t` and add their English translations to `app/en.json`. Use snake_case inside Python and preserve Qt names, signal signatures and QML map keys at the boundary. Prefer descriptive names for domain objects. Use `watch_count` for completed plays, `completed_episode_count` for distinct episodes marked complete and `is_watched` for flags. The older SQLite column `library_entries.watched` stores a count. Translate it in the repository. The QML fields `playCount`, `watchedCount` and `watched` retain their existing meanings.

Use typed dictionaries for records shared with existing dictionary consumers and immutable records for requests or snapshots with fixed fields. Bind public journal and metadata operations to their owners once at construction. Read changing state from the owner. Use `views/shows.py` for episode fields shared by the player and library. Keep provider responses and stored data validation at the point of entry. Use `library/progress.py` for resume and completion decisions. `resume_finished` honors a manual mark or the configured cutoff. `completed_watch` caps the automatic credit window at five seconds and five percent of known duration. Explicit end-of-file events can also confirm completion. Keep changes to the playable and retained episode indexes in the same catalog revision. Build recommendation previews and submissions with the same allowlist in `recommendations/profile.py`.

Limit provider reads before decoding. Project all availability checks through `_probe_result` in `metadata/providers.py`. Log operation names, exception types and numeric status codes. Keep raw errors, URLs, credentials, titles, filenames and personal paths out of diagnostics. Catch expected failures locally. At worker boundaries, make sure failure still clears busy state and reports the outcome to the GUI.

Keep script defaults in `config.py`. Use mpv’s `~~/` and `~~state/` aliases for paths relative to the configuration and state directories.

## Optional development checks

After setup, install the development tools into the project environment from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pip install -r tools\requirements-dev.txt
.\tools\quality.bat
```

The quality command runs Ruff lint, YAPF formatting checks and mypy on all production Python under `app/`, including new modules. The Windows extensions `pywintypes` and `win32crypt` lack bundled type information. The command leaves source files unchanged and runs no application tests. Use targeted tests for behavior. The player and installer do not depend on these tools.

To format production files, run `.\.venv\Scripts\python.exe -m yapf -ir --exclude "app/tests/*" app`. Use a trailing comma to keep long mappings and complex calls one entry per line. The formatter uses 120 columns and one blank line between definitions. Keep imports sorted with Ruff.
