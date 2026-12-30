# User guide

[Open](#open-patches) · [Layout](#layout) · [Review](#review) · [Pictures](#pictures) · [Names](#look-up-names) · [Comments](#comments) · [Edit](#edit-a-patch) · [Apply](#apply-commit-and-push) · [Secrets](#secret-check) · [Builds](#builds) · [Projects](#project-settings) · [Build guard](#build-guard) · [History](#history) · [Settings](#settings)

## Open patches

Right-click a patch, ZIP or folder in Explorer, drop it onto the window, or press <kbd>Ctrl</kbd>+<kbd>O</kbd>. Every patch gets its own tab, up to 30. Opening one never applies it.

A ZIP is read without unpacking it. If it has a `__README.html` report from the [code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md) skill, the tabs follow its order, and **Notes** shows the summary and the to-do list. The commit messages are filled in. FlowCodr never runs scripts from a ZIP.

![The Notes page with a summary and a to-do list](images/notes.png)

All saved repositories are checked with Git, and the squares in the sidebar show the result: green fits, amber is applied already, gray does not fit. Click a square to choose its repository.

## Layout

Drag the **Files** line of the side panel to move it. Near the left or right edge it docks, anywhere else it becomes a window of its own. The arrow in the line has the same places, and a double click switches between docked and floating.

<kbd>Ctrl</kbd>+<kbd>L</kbd> or the button below the menu hides the panel and brings it back in the same size. The layout stays for the next start. **Reset layout** in the menu restores the original one.

## Review

The left side is your current file, the right side is the result with the line endings and encoding of your repository. The scrollbars show where the changes are.

**Next change** walks through the changes, then the files, then the patches. A file counts as reviewed once all its changes were on screen. You can also click its circle.

Markdown opens formatted, with the changes marked. <kbd>Alt</kbd>+<kbd>M</kbd> switches to the raw text.

![A README shown formatted, before and after the patch](images/markdown.png)

You can read every patch, also one that is applied already or fits no repository. The whole files then come from the Git history, your working files or the ZIP. If a file changed again after the patch, FlowCodr finds the commit that has the patch and shows the code as it was there.

## Pictures

Pictures and PDF files are shown side by side instead of their bytes. The button at the right end of the line above them switches to a slider that you drag over the picture, and **Settings**, **General** has the default. Two sizes of the same picture are shown equally large, so you see the same place on both sides.

![A changed texture before and after](images/pictures.png)

| What you want | How |
| --- | --- |
| Zoom | Mouse wheel, <kbd>+</kbd> and <kbd>-</kbd> |
| Real size | <kbd>1</kbd> or double click |
| Fit | <kbd>0</kbd> or double click |
| Move the slider | Drag, or <kbd>←</kbd> <kbd>→</kbd> |
| Other pages of a PDF or TIFF, sizes of an icon, frames of a GIF | Arrows above the picture |

These formats work: PNG, JPEG, GIF, BMP, ICO, CUR, ICNS, SVG, WebP, AVIF, TIFF, TGA, DDS (BC1 to BC7), BLP, PSD, PCX, QOI, SGI, JPEG 2000, PPM, XBM, XPM and PDF. The line above the picture has the size and format, its tooltip the number of mipmaps, pages or sizes. **Same pixels** means that only other data in the file changed. An SVG also has its text, <kbd>Alt</kbd>+<kbd>M</kbd> switches to it.

## Look up names

Hover a name for its declaration, value, comment and what it was before the patch. The buttons for names and comments are above the code.

![The card over an enum value](images/hover.png)

| What you want | How |
| --- | --- |
| Declaration | <kbd>F12</kbd> or <kbd>Ctrl</kbd>+click |
| Every use | <kbd>Shift</kbd>+<kbd>F12</kbd> |
| Back to the comparison | <kbd>Esc</kbd> or a click on a file |

Answers open in an inspector tab with its own history. With <kbd>Ctrl</kbd> as well, the other tab is used: the open inspector from the comparison, a new one from an inspector. In the list, a green check is a line the patch changes. An amber ring is one it leaves as it is, which is how you spot a forgotten caller.

![References of a function](images/references.png)

This works for C, C++, C#, Java, JavaScript, TypeScript, Go, Rust, Python, AutoIt, assembler, SQL, shell and CMake. The code is read without a compiler, so names built by macros are not found.

## Comments

Click beside a line number to write a comment for the author of the patch. **Copy comments** puts all of them on the clipboard, each with its place and the lines around it:

````text
`src/hub.cpp:6`, in `Hub::record`
```cpp
  4  void Hub::record(int value)
  5  {
> 6      total = 0;
  7      last = value;
  8  }
```
Comment: Why is it reset here?
````

![Writing a comment on a line](images/comments.png)

The crossed-out bubble removes code comments that the patch adds. Above the code it does that for the file on screen, in the bar at the left for all files. The code itself stays exactly the same.

## Edit a patch

The pencil above a file (<kbd>Ctrl</kbd>+<kbd>F2</kbd>) opens the result for editing. <kbd>Ctrl</kbd>+<kbd>S</kbd> writes your version into the patch file or the ZIP. The old patch is kept in `patch-edits` in the data folder.

## Apply, commit and push

The main button does what you chose in **Settings → Commit**. The arrow beside it has the same switches.

1. **Update check.** If the server has new commits, you decide whether to get them first. Only fast-forwards are possible.
2. **Test.** The patch is compiled in a copy. Repositories with a Visual Studio solution are tested without any setup.
3. **Apply.** The original files go to a recovery ZIP, then Git applies all of the patch or nothing.
4. **Commit.** It contains the files of the patch and nothing else.
5. **Push.** A plain push to the upstream branch, never forced.

**Undo apply** restores the files until one of them is changed, staged or committed. If you commit or push in another program, FlowCodr notices and continues from there.

**Only apply, no commit and push** in the menu beside the main button is for repositories you commit in Visual Studio. <kbd>F4</kbd> still takes a single patch all the way.

## Patch all

**Patch all** (<kbd>F3</kbd>) handles every open patch, up to eight repositories at a time. A problem stops the later patches for the same repository only. Afterwards each repository is built once.

![Patch all at work, with a failed commit and three builds](images/patch-all.png)

The tab in front shows every patch with its steps, and below them the builds. A click on a line opens the patch or the build behind it, and **Show** beside a problem goes to the errors. **Stop** finishes what is started and leaves the rest.

When everything worked, FlowCodr closes after five seconds. **Keep open** or <kbd>Esc</kbd> stops that. It stays open anyway if something failed, was left out, or a report has a required to-do. **Settings**, **Commit**, **Close after Patch all** switches the closing off.

## When a patch does not fit

**Copy for Claude** copies the error, the part that fails and your current code. For any other problem, copy the output and press <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>A</kbd>. Your user name and folders are left out of these messages.

## Secret check

FlowCodr looks for keys, tokens and passwords in new lines. A finding is in the status bar as soon as a patch is open, and **Show** goes to its line.

![The question before a commit with a possible password](images/secrets.png)

You are asked before anything gets out:

| Step | What is checked |
| --- | --- |
| Apply | The patch, when you commit in another program |
| Commit | The files as they are now, and the commit message |
| Push | Every commit the server does not have, also those from other programs |

**Ignore** is for values that are no secret. FlowCodr then never asks about them again. Only a fingerprint is saved, and **Settings**, **Commit** clears the list.

Known formats are recognized reliably, for example keys of GitHub, AWS, Google, OpenAI, Anthropic, Stripe, Slack and Discord, private keys and key files. A password is a guess from its name and its characters, so some are missed. If a real secret was pushed, replace it at the service that issued it. Deleting the line is not enough.

## Builds

<kbd>Ctrl</kbd>+<kbd>B</kbd> or the hammer at the left shows every repository with a Visual Studio solution, and Python projects below them. A right-click removes one from the list, **+** adds one. A solution that is only an example or a library in a repository does not count, but **+** and **Setup** still offer it.

![A build with its output and the memory it uses](images/build.png)

**Build** (<kbd>F9</kbd>) builds what is chosen under **Setup**. The arrow beside it has **Rebuild**, **Clean**, single configurations, the full log and earlier builds. **Problems** lists errors with their code, and a double click opens the line in your editor.

| Setup | Meaning |
| --- | --- |
| Visual Studio, Toolset | Found automatically. 2017 to 2026 and the Build Tools work |
| Build button | What **Build** and <kbd>F9</kbd> build. The names come from the solution, so your own configurations are there too |
| One patch | Whether a patch is tested before it is applied, whether the real folder is built afterwards, and with which configuration |
| Quick apply | The same for **Apply, commit, push** in one click and for **Patch all** |
| Program | Runs after each build. `{output}` `{folder}` `{repository}` `{configuration}` `{platform}` are filled in. **Runs for** limits it to some configurations |
| Options | More options for MSBuild |

A click on a configuration picks only this one. Its box adds it, and several are built in the order you added them. Everything starts with the release build.

**Settings**, **Build** decides for all repositories whether patches are tested and built. A repository with its own choice keeps it.

### Test builds

The copy lies in the data folder and stays there, so the next test only compiles what changed. It also has files Git ignores when a compiler needs them, such as libraries. Post-build events and your own program do not run in a test. Other steps a project has of its own do, such as signing or packing. To save that time, choose another configuration for **Test before applying**.

If a test fails, nothing is applied. **Problems** are on the **Build** page of the patch. **Test again** repeats it, **Apply anyway** skips it.

If a project uses files outside of its repository, a copy would miss them. The patch is then applied first and only committed when the real folder builds.

### Python projects

A repository with a `pyproject.toml`, `setup.py` or `requirements.txt` has steps instead of configurations:

| Step | Does |
| --- | --- |
| Tests | Runs pytest |
| Syntax | Checks that every file compiles. Needs no packages |
| Lint | Runs Ruff, if the project uses it |
| Package | Runs `scripts/build.py`, `tools/build.py`, `build.py` or a PyInstaller `.spec` file |

FlowCodr uses the `.venv` of the repository and installs nothing. A test of a patch takes the code from the copy and the packages from the `.venv`. Because tests can take minutes, patches for Python are only tested when you switch it on under **Setup** or in the settings.

## Project settings

**Project** in the build view edits the `.vcxproj` files. All pages of Visual Studio are there, from the toolset to manifest, resources and build events, for one configuration or for all. Gray values are inherited or the default, colored ones are changed. Settings the app does not know are listed under **Other**.

![Changed project settings](images/project.png)

**Review changes** turns them into a patch with a commit message. It is tested, applied and committed like any other. Only the changed lines of the file differ.

## Build guard

A single file with a huge table can make the compiler fill all memory. Every build has a limit, by default 70 % of your memory and never more than what is free.

- The number of compilers at once depends on the free memory.
- At the limit, the build goes on with one file at a time.
- If one file alone needs too much, the build stops, and the message names the file and the tables that are likely the cause.
- A patch that adds such a table gets a warning when you open it.

## History

<kbd>Ctrl</kbd>+<kbd>H</kbd> lists every applied patch with its commit. Open one again, undo it, or search for a file.

![The history of applied patches](images/history.png)

## Settings

| Page | What is there |
| --- | --- |
| General | Theme (system, dark, light), Git, code font, how pictures are compared, editor |
| Commit | What follows a review and an apply, secret check |
| Build | Which repositories test and build their patches, memory limit, compilers at once, MSBuild, variables for every build, folder of the test copies |
| Code-Patcher | How reports are used |
| Repositories | Update check and **Only apply** per repository |
| System | Explorer menu, data folder |

![FlowCodr with the light theme](images/light.png)
