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
  <img src="https://img.shields.io/badge/C%2B%2B%20%7C%20.NET%20%7C%20Python-161618" alt="C++, .NET and Python">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-161618" alt="MIT license"></a>
</p>

![A patch open in FlowCodr, with the current file on the left and the result on the right](docs/images/review.png)

FlowCodr is a Windows app for code changes that arrive as patches, for example from Claude or another AI agent. Open one and it finds the repository, shows every change, compiles the result, and then applies, commits and pushes it.

- **Review** side by side, with important files first, moved code dimmed, and a card that explains any name you hover
- **Rules** of your own that mark what breaks your style
- **All repositories** at a glance, with the latest commits, favorites, projects, and one click to pull every update
- **Notifications** on the desktop when somebody pushes, a build fails or a program crashes
- **Pictures and PDFs** before and after with a slider, also DDS, TGA and PSD
- **Secret check** that asks before a key, a password or one of your private words is committed or pushed
- **Test build** in a copy of your repository, before anything in it changes
- **Try** starts the program from that copy, so you see a new interface before you apply it
- **One click** for apply, commit and push, or for every open patch at once
- **Visual Studio builds** with your own configurations for every step, the full log and all project settings
- **C#, F# and Visual Basic** with the .NET SDK and `dotnet test`, and **Python** with the `.venv` of the repository
- **Investigator** that compiles older commits until it finds the one that broke something
- **Crash catcher** with the function, the line and the calls that led there
- **Build guard** that stops a build before it fills the memory of your computer
- **Copy for Claude**, a ready message with the errors and the code around them

![A test build with two errors, and the code of the first one](docs/images/test-build.png)

## Get started

You need Windows 10 or 11, Git and [Python 3.11 to 3.13 (x64)](https://www.python.org/downloads/windows/). To build C++, also Visual Studio 2017 or newer, or its Build Tools. For .NET, the .NET SDK is enough.

1. Download this repository and run `Setup-Windows.cmd`.
2. Start FlowCodr and add your repositories.
3. Right-click a patch, ZIP or folder in Explorer and choose **Open with FlowCodr**. On Windows 11 the entry is under **Show more options**.

For patches from an AI agent, install the [code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md) skill. The agent then delivers a ZIP with patches, commit messages and a to-do list.

## More

[Getting started](docs/getting-started.md) · [User guide](docs/user-guide.md) · [Safety](docs/safety.md) · [Architecture](docs/architecture.md) · [Development](docs/development.md) · [Changelog](CHANGELOG.md)

Made by [flowden-dev](https://github.com/flowden-dev). [MIT license](LICENSE), [third-party notices](THIRD_PARTY_NOTICES.md).
