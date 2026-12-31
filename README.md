<p align="center">
  <img src="src/flowcodr/resources/app.png" width="104" alt="FlowCodr icon">
</p>

<h1 align="center">FlowCodr</h1>

<p align="center">
  Review a patch, compile it, ship it.
</p>

<p align="center">
  <a href="https://github.com/flowden-dev/FlowCodr/actions/workflows/ci.yml"><img src="https://github.com/flowden-dev/FlowCodr/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-161618" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Visual%20Studio-2017%20to%202026-161618" alt="Visual Studio 2017 to 2026">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-161618" alt="MIT license"></a>
</p>

![A patch open in FlowCodr, with the current file on the left and the result on the right](docs/images/review.png)

FlowCodr is a Windows app for code changes that arrive as patches, for example from Claude or another AI agent. Open one and it finds the repository, shows every change, compiles the result with Visual Studio, and then applies, commits and pushes it.

- **Review** side by side with colors, search, and a card that explains any name you hover
- **All repositories** at a glance, with the latest commits, favorites, projects, and one click to pull every update
- **Pictures and PDFs** before and after with a slider, also DDS, TGA and PSD
- **Secret check** that asks before a key or password is committed or pushed
- **Test build** in a copy of your repository, before anything in it changes
- **One click** for apply, commit and push, or for every open patch at once
- **Visual Studio builds** with your own configurations for every step, the full log and all project settings
- **Python projects** are tested the same way, with the `.venv` of the repository
- **Build guard** that stops a compiler before it fills the memory of your computer
- **Copy for Claude**, a ready message with the errors and the code around them

![A test build with two errors, and the code of the first one](docs/images/test-build.png)

## Get started

You need Windows 10 or 11, Git and [Python 3.11 to 3.13 (x64)](https://www.python.org/downloads/windows/). For builds, also Visual Studio 2017 or newer, or its Build Tools.

1. Download this repository and run `Setup-Windows.cmd`.
2. Start FlowCodr and add your repositories.
3. Right-click a patch, ZIP or folder in Explorer and choose **Open with FlowCodr**. On Windows 11 the entry is under **Show more options**.

For patches from an AI agent, install the [code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md) skill. The agent then delivers a ZIP with patches, commit messages and a to-do list.

## More

[Getting started](docs/getting-started.md) · [User guide](docs/user-guide.md) · [Safety](docs/safety.md) · [Architecture](docs/architecture.md) · [Development](docs/development.md) · [Changelog](CHANGELOG.md)

Made by [flowden-dev](https://github.com/flowden-dev). [MIT license](LICENSE), [third-party notices](THIRD_PARTY_NOTICES.md).
