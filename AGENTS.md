# Repository instructions

Read README.md and docs/architecture.md before you change behavior. CLAUDE.md points here. Python with four spaces, lowercase comments, and few of them. Everything below the window stays free of Qt widgets and is tested with real, temporary Git repositories.

## Rules that must hold

Patches
- Apply never stages or commits. It applies the exact bytes that were reviewed, all or nothing, and saves recovery data first
- Never apply after a stale review, a failed check or unresolved ambiguity. The only accepted difference is a file as an earlier patch from the same window left it
- Every apply needs a user action. The review box ticks itself only with the switch for it, or after the question of Patch all
- Undo runs only on a user action, from the recovery copy, and only while nothing changed since
- Respect submodule and symlink boundaries from the index, also when they are missing on the disk

Git
- Commit and push run only on a user action. A commit names the paths of the patch. Never reset, stash, amend, merge, rebase, force or set an upstream
- An update only fast-forwards, through `updates.py`, and never replaces local work
- Every commit and push passes the secret check first, unless it is switched off. A failed check asks, it never passes. A found value never goes into a log, a setting or a message
- Ask before committing files with edits from before the patch or after the apply

Builds
- A test build runs in the copy from `testcopy.py` and never writes to the repository
- Every build, test and own command runs inside `guard.Container`. Nothing may start one without a memory limit
- A build and a write never touch the same repository at the same time (`Builds.holds`, `may_build`)
- Changed project settings become a patch. Never write a project file directly
- Older commits are built in the folder from `pastcopy.py`, which has an index of its own. Never check out, switch or bisect in the repository
- A started program runs outside of the container and outlives the window. Only its helper process (`debugger.py`) reads debug information
- A path from Windows has backslashes. Never put one into a regular expression or its replacement, use `re.escape` or a function
- Never end programs the build did not start, such as a running Visual Studio

Everything
- No command goes through a shell. Text from patches and reports is data, never a command
- The only network access is the update check (`wire.py` or `git ls-remote`), updates, pushes, the question whether a repository is public in `wire.py`, and the profile pictures from GitHub in `avatars.py`. Packages are loaded by the build tools alone
- A sign-in from Git stays in the memory of `wire.py` and goes to no other host. A private word is never sent or logged, and only an export by the user writes it to another file
- ZIP files are read in memory with size limits and never extracted
- Messages for an agent only go to the clipboard. Paths are relative and the home folder is replaced. Copied annotations hold place, code and text, with no instructions around them
- The UI thread never waits for Git, the disk or a comparison. Use jobs, `helpers.py` and the `writer`
- Code on screen is a `lines.Lines`. Never keep one object per line, or Python stops the window while it cleans up
- Never show a widget before it has a parent. It opens as a window of its own and closes the popup it belongs to
- Do not start a program for each repository when nothing happened there. `watcher.py`, `gitfiles.py`, `looks.py` and `wire.py` know it without one. `tests/test_many_repositories.py` counts them
- Reads can be cancelled. Work that writes always finishes
- A failure to save settings or recovery data stays visible
- `sources.py` and `notes.py` read the ZIP layout and report format of the code-patcher skill (github.com/flowden-dev/skills). Keep reading its published versions

## Working on it

- Tests and samples put example keys together from parts, so that no scanner reports them
- Run `python -m ruff check .`, `python -m ruff format --check .` and `python -m pytest -q`, with `QT_QPA_PLATFORM=offscreen` on a system without a screen
- Every change of behavior comes with a test that fails without it. Coverage must not fall below the limits in `scripts/run_checks.py` and the workflow
- A list of repositories is a `RepoPanel` and shows only what `Projects.scope` lets through. New places that list repositories follow both
- Colors belong in `theme.py` for both themes, icons in `icons.py`, hotkeys in `keys.py`, where every action also gets its place in the settings. Tooltips get theirs through `hints.py`, never as text
- The actions of a view are in the `ActionBar` at its top, never at the bottom. A patch keeps its own bar, because its steps follow the review
- Whatever opens a patch decides where its closing button leads, see `MainWindow.way_back`
- Labels have one to three words. No sentences in the window, except for warnings about loss and errors
- After visible changes run `python scripts/demo.py`, look at the pictures, and update the docs and CHANGELOG.md
- Windows behavior needs a test on Windows. Never claim that a stand-in proves it
- Pin CI actions to complete commit IDs
- CI and `Test-Windows.cmd` run the same `scripts/run_checks.py`. Change the checks there
- Agents never commit to or publish this repository. Only instruction files for ChatGPT and Claude belong in it
