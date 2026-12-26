# Working on better-mpv

These instructions apply to the whole repository. Read [CONTRIBUTING.md](CONTRIBUTING.md) for the code map and [README.md](docs/README.md) for Windows setup.

## Start each task

- Check `git status -sb`, `git remote -v` and recent commits. Fetch the latest `origin/main` before starting new work. If offline, report the base you used and fetch again before publishing.
- Use one short-lived branch per task. With a clean checkout, run `git switch -c feature/short-description --no-track origin/main` with a descriptive branch name. Resume an existing task on its own branch.
- Commit each independent feature or fix separately as soon as it is implemented and verified. Include its related tests and documentation in that commit. Even when several features share a branch and PR, keep them in separate commits so each can be reviewed, cherry-picked or reverted independently.
- Preserve other people's changes, including uncommitted edits. Never discard work, force-push or push directly to `main`. If edits overlap, inspect both versions and ask the contributor only when the intended behavior is unclear.

## Preserve the shared app

- Keep changes focused. Preserve existing behavior, Russian UI labels, keyboard controls, settings, watch progress and history unless the task explicitly changes them.
- When bringing in another copy's features, compare files side by side and port one feature at a time. Follow the Python logic through the Qt bridge and QML controls. Never replace the shared checkout or the entire `app/qml/` folder with an older copy.
- Reuse components in `app/qml/` and design tokens in `app/qml/theme.js`. Keep unrelated visual changes out of playback and library fixes.
- Read paths, titles and user preferences from configuration, library data or the appropriate runtime source. Never hardcode a contributor's values in application logic or fallbacks.

## Verify changes

- Use `setup.bat` for a new checkout or changed dependencies. Use synthetic media and temporary configuration and state directories for tests. Keep real libraries, credentials and viewing databases untouched.
- Add regression coverage for behavior changes. Run only the tests necessary to verify the affected behavior and directly related integrations, including before submission. Run the full suite (`tools/check.bat` with or without `--ci`, or equivalent commands) only when the user explicitly requests it. Report what ran, failures and relevant checks left unverified.
- For UI changes, check empty and populated screens at 1020×700 and 1400×900, including long Russian titles. For playback changes, report separately whether you exercised real mpv. If live verification remains, give a short test plan and explain what the offline checks cannot establish.

## Publish safely

- Every branch is public. Stage specific files and inspect `git diff --cached`, `git diff --cached --check` and the complete branch diff against `origin/main`. Check images and other binary files separately.
- Exclude tokens, `.env`, `mpv.local`, personal paths, local mpv configuration, databases, logs, downloaded artwork, videos and real-library screenshots. Keep them out of issues, PR text and test output too.
- When authorized to publish, open a pull request into `main` using the [PR template](.github/pull_request_template.md). Describe how to verify the change, mention any overlap with another contributor's work and link the checks.
- Check the Windows result and resolve conflicts before merging. Merge only when authorized. Prefer a squash merge for one feature, then update the clean local `main` with `git pull --ff-only`.
