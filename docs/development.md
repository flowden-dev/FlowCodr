# Development

```sh
python -m venv .venv
.venv\Scripts\activate
python -m pip install -e ".[dev]"
python -m flowcodr
```

Set `FLOWCODR_DATA` to a temporary folder to keep your own settings out of it.

## Checks

On Windows, double-click `Test-Windows.cmd`. It runs everything below in its own environment, with the tests in parallel. Failed tests run a second time alone, and what still fails is saved to `build/test-failures.txt`.

```sh
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
python -m flowcodr --smoke-test
```

CI runs the same script on Windows and Linux with Python 3.11 to 3.13, for `main` and pull requests. On Linux, set `QT_QPA_PLATFORM=offscreen`.

The tests use real Git and temporary repositories. Builds use `tests/fake_msbuild.py`, a stand-in that reads real solutions and prints what the Microsoft tools would print. `tests/test_real_build.py` uses the real MSBuild and runs only where Visual Studio is installed.

## Pictures and icons

`python scripts/demo.py` renders `docs/images` from sample repositories. `python scripts/render_icons.py` makes `app.ico` and `app.png` from the SVG files.

## Package

`Build-Windows.cmd` creates `dist/FlowCodr` with PyInstaller, tests it and packs a ZIP with its checksum. Before you publish a binary, read the Qt part of the [third-party notices](../THIRD_PARTY_NOTICES.md).

## Before a release

Automatic tests do not cover these. Check them on Windows:

1. Run `Setup-Windows.cmd` over an older version. Settings, history and the Explorer menu must move, with one menu entry left.
2. Search for FlowCodr in the Start menu. The entry must have its icon.
3. Open a patch, a ZIP and a folder from Explorer, also while the app is running.
4. Drag the side panels of the repositories, the patches and the builds to the right edge, out of the window, onto a second screen and back. Restart in between: they must be where they were.
5. Switch the keyboard of Windows between German and English while the app is open. The tooltip of **Annotate** must change, and so must the key that works.
6. Look at both themes at 100, 150 and 200 % scaling, and switch the theme of Windows while the app is open.
7. Open a repository that is on GitHub. Its people must have their pictures, and their initials with **Profile pictures** off.
8. Build a solution, start it with **Run**, open it with **Solution**, and open a terminal.
9. Press <kbd>Ctrl</kbd>+<kbd>E</kbd> with the solution open in Visual Studio. The file must open at its line.
10. Run `python -m pytest tests/test_real_build.py`, then build a solution with every Visual Studio version you have. Stop a build and look in Task Manager for `cl.exe` and `MSBuild.exe`: none may be left.
11. Set the memory limit to 30 % and build a file with a table of a million objects with default values. The build must stop and name the file.
12. Open **Repositories** with some that are behind, pull one and then all. Drop a folder with several repositories onto the window.
13. Commit and push through Git Credential Manager, signed in and signed out.
