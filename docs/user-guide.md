# User guide

[Open](#open-patches) · [Repositories](#repositories) · [Notifications](#notifications) · [Find](#find-the-repository) · [Layout](#layout) · [Review](#review) · [Rules](#rules) · [Pictures](#pictures) · [Names](#look-up-names) · [Annotations](#annotations) · [Edit](#edit-a-patch) · [Apply](#apply-commit-and-push) · [Secrets](#secret-check) · [Private words](#private-words) · [Builds](#builds) · [Investigator](#investigator) · [Crashes](#crashes) · [Projects](#project-settings) · [Build guard](#build-guard) · [History](#history) · [Hotkeys](#hotkeys) · [Settings](#settings)

## Open patches

Right-click a patch, ZIP or folder in Explorer, drop it onto the window, or press <kbd>Ctrl</kbd>+<kbd>O</kbd>. Every patch gets its own tab, up to 30. Opening one never applies it.

A ZIP is read without unpacking it. If it has a `__README.html` report from the [code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md) skill, the tabs follow its order, and **Notes** shows the summary and the to-do list. The commit messages are filled in. FlowCodr never runs scripts from a ZIP.

![The Notes page with a summary and a to-do list](images/notes.png)

## Repositories

This view opens when FlowCodr is started without a patch, and with <kbd>Alt</kbd>+<kbd>A</kbd>. It shows what is new in every saved repository.

![The repositories with their updates and the latest commits](images/repositories.png)

The bar at the top has what you can do with the chosen repositories. The numbers beside it are about all of them. Click one to see only what it counts, for example the commits that are not pushed yet. Another click or <kbd>Esc</kbd> brings the whole list back. The chart has a bar for each of the last 14 days, and a click goes to the commits of that day.

Every repository in the list has a dot for its state, and the line below its name says it in words:

| Dot | Meaning |
| --- | --- |
| Blue | New commits on the server |
| Yellow | Needs you: commits that are not pushed, own and new commits, no answer from the server, or a merge that is not finished |
| Red | The folder is missing or not readable |
| Gray | Nothing to do |

The servers are asked when the view opens, when you come back to it after two minutes, and every ten minutes while it is open, or as often as [Notifications](#notifications) says. With hundreds of repositories they are asked less often. <kbd>Ctrl</kbd>+<kbd>F5</kbd> asks at once.

### Favorites and projects

Click the star behind a name to make it a favorite, or press <kbd>Alt</kbd>+<kbd>F</kbd> for the chosen repositories. Favorites are at the top of the list.

A project is a name for some repositories. Create one with **New project** below the filter icon, with a right-click on repositories under **Projects**, or in **Settings**, **Projects**. It gets a color that no other project has. Click another one, or the last circle to pick any color, as RGB, HSV or hex code, or from the screen. Its repositories have a tag with the name, and their tile has the color. A repository can be in several projects.

Two icons above the list decide what is shown:

| Icon | Shows |
| --- | --- |
| Star | Only the favorites |
| Filter | One project with a click on its name, several with their boxes. **No project** has the rest |

**Repositories**, **Builds** and **History** share this choice, and it is still there after a restart. The numbers, **Pull all** and the commits are only about what is shown. <kbd>Esc</kbd> in the list brings everything back.

The pencil in the list of projects changes the name, the color and the repositories, or deletes the project. The repositories stay when it is deleted. **Settings**, **Projects** has all projects on one page.

### The list

Type a letter in the list to search it, or press <kbd>Ctrl</kbd>+<kbd>G</kbd>. The search finds names, branches and projects.

The icon at the right end has the order, groups by status or project, narrow rows, and the place of the panel. Click the line above a group to close it. A right-click on it pulls or builds the whole group.

### Pull and push

The button with the number in a row pulls this repository. **Pull all** gets every update. To pull some of them, choose them with <kbd>Ctrl</kbd> or <kbd>Shift</kbd> and click **Pull**.

A pull only moves the branch forward. When you and the server both have new commits, or a changed file is in the way, nothing is touched, and the reason is above the commits of the repository. A pull waits for a patch or a build that uses the same repository.

**Push** sends the commits of the chosen repositories to their servers. Each one goes through the [secret check](#secret-check) first. When the server has commits you do not have, pull first.

### Commits

**All repositories** has the commits of all of them by day, the latest first. Choose a repository to see only its own, with those you have not pulled at the top. The list has the current branch.

If files are changed and not committed, they are the first line of their repository. Open it like a commit to see every change.

People have their profile picture when the repository is on GitHub and their address belongs to an account there. The others have their initials. **Settings**, **General** switches the pictures off.

| Mark | Commit |
| --- | --- |
| Arrow down | On the server, not pulled |
| Arrow up | Yours, not pushed |
| New | From somebody else and pulled already, new since you last closed FlowCodr. A click on the commit takes the word away |
| Label | The tags of the commit, such as a version |

**New** shows only the new ones, and the check beside it marks them as seen. The search finds words, people, repositories and commit IDs. The list beside it shows the commits of one person, with how many there are.

A click on a commit shows its message and its files on the right. Click the name of a file to open its changed lines below it. The icon at the right end of a name, or <kbd>Enter</kbd>, shows the whole file before and after. <kbd>F8</kbd> then goes to the next file, <kbd>F6</kbd> to the next change, and <kbd>Esc</kbd> back to the commits. Files with more than 600 changed lines are only shown there.

### Add and remove

Click **Add** below the list or drop folders onto the window. A folder that is no repository is searched for repositories, two levels deep. There is room for 1,000.

A right-click on a repository also has:

| Entry | Meaning |
| --- | --- |
| Check for updates | Ask the server here and before a patch is applied |
| Only apply | You commit and push in another program |
| Applied patches | Its entries in the history |
| Remove | Take it off the list. The folder stays, and **Undo** brings it back |

## Notifications

![A message about new commits in the corner](images/notification.png)

A message comes up in a corner of the screen when something happens. A click on it goes there. The mouse on a message keeps it open.

**Settings**, **Notifications** switches all of them off, or only their sound. Each of these has a switch and a sound of its own:

| Event | At first |
| --- | --- |
| New commits of somebody else | On |
| Your own commits from another computer | Off |
| New branches | Off |
| New tags, such as a version | On |
| Failed builds | On |
| Finished builds | Off |
| Crashed programs | On |
| Investigator, when it is done | On |
| Patch all, when it is done | On |

A build, a crash or another event of this computer is not reported while you look at its page.

Under **Quiet times** you choose what happens while something else has your attention:

| Situation | At first |
| --- | --- |
| Games and full screen | The messages come when it is over |
| Video playing | A message comes without a sound. Calls count too |
| FlowCodr in front | Messages come as usual |

Most games in a window are not recognized. Put their file names into **Quiet programs**, and they count as a game while they are in front. The arrow beside the field has the programs that run at the moment.

| Setting | Meaning |
| --- | --- |
| Own file | A WAV file that takes the place of the sounds |
| Duration | 2 to 120 seconds, or **Until closed** |
| Repositories | All, only the favorites, or one project |
| Check every | How often each server is asked |
| Keep running when closed | FlowCodr stays beside the clock and goes on reporting |

A right-click on a repository has **Mute** for a single one. Commits that arrived while FlowCodr was closed are reported at the next start.

## Find the repository

A patch is compared with every repository on your list. The squares in the side panel show the result: green fits, amber is applied already, gray does not fit. Click a square to choose its repository.

There are 20 squares, for the most relevant repositories in this order:

1. The patch fits
2. The patch is applied already
3. The folder has the name of the patch, such as `app` for `01-app.patch` or `app-2.patch`
4. It has the most files of the patch
5. It was used last

A number such as `+14` stands for the rest. It is compared too, and a click opens the whole list. The repository you choose always has a square.

## Layout

The buttons at the bottom left change between **Repositories**, **Patches**, **Builds** and **History**. The gears open the settings.

Every view except the history has a side panel. Drag its top line to move it. Near the left or right edge it docks, anywhere else it becomes a window of its own. The arrow in the line has the same places, in the lists of repositories the icon at its right end under **Position**, and a double click switches between docked and floating.

<kbd>Ctrl</kbd>+<kbd>B</kbd> or the button below the menu hides the panel and brings it back in the same size. The next start has it at the same place, and never hidden. **Reset layout** in the menu restores the original one.

## Review

The left side is your current file, the right side is the result with the line endings and encoding of your repository. The scrollbars show where the changes are.

The arrow keys are the quick way through a patch:

| Key | Goes to |
| --- | --- |
| <kbd>↑</kbd> <kbd>↓</kbd> | The file above or below |
| <kbd>→</kbd> | The next changes that are not on screen yet. A long change comes a screen at a time |
| <kbd>←</kbd> | The changes before, with as much of the code above them as fits |

At the last change, <kbd>→</kbd> starts over and a short note says so. **Next change** goes one change at a time, then to the next file and the next patch. A file counts as reviewed once all its changes were on screen. You can also click its circle.

### Sections

The files of a patch are sorted by what they are, with a line and a name above each group. **Important** is at the top. A file gets there when its changed lines have one of these signs:

- A removed check
- A changed struct or class layout
- SQL
- Removed code or tests
- Sign-in and keys
- Programs that are started, raw memory, threads and locks

The sign is behind the name of the file, and its tooltip names the line. It tells you where to look first. It does not say that something is wrong.

**Settings**, **Review** has a switch for each sign under **Check for**. **Group files by kind** takes the lines away. You can change the order of the sections and add your own by file name or folder.

### Moved code

Lines that a patch only moved to another place or file are dimmed, so the real changes stand out. The tooltip says where they came from or went. **Settings**, **Review** has the smallest number of lines, whether another indentation counts as moved, and whether **Next change** leaves such places out.

Markdown opens formatted, with the changes marked. <kbd>Ctrl</kbd>+<kbd>R</kbd> switches to the raw text.

<kbd>Ctrl</kbd>+<kbd>F</kbd> searches the file. The two sheets beside the field, or <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>F</kbd>, search every file of the patch. <kbd>Enter</kbd> goes to the next match, <kbd>Shift</kbd>+<kbd>Enter</kbd> back.

![A README shown formatted, before and after the patch](images/markdown.png)

You can read every patch, also one that is applied already or fits no repository. The whole files then come from the Git history, your working files or the ZIP. If a file changed again after the patch, FlowCodr finds the commit that has the patch and shows the code as it was there.

## Rules

A rule marks lines that are not the way you write code. Two are there from the start, for C++: a semicolon that joins two thoughts in a comment, and `const` for a local copy of a simple type.

Each marked line has a flag. <kbd>F9</kbd> goes to the next one, in all files. An [annotation](#annotations) on such a line starts with the advice of the rule, and the flag in the bar at the left makes annotations of all of them.

**Settings**, **Rules** adds more. Some are ready to be switched on, such as debug output or open tasks. For your own:

| Field | Meaning |
| --- | --- |
| Kind | A text or a regular expression |
| Pattern | What to look for. The field grows with it, and the button at its right opens a larger one |
| Except | A line that fits this expression is fine |
| Look in | Everywhere, or only code, comments, strings, or the inside of functions |
| Files | Such as `*.cpp; *.h; src/net` |
| Level | Error, warning or hint |
| Advice | What to do instead. It is in the tooltip and the annotation |
| Only new lines | Off marks the old lines of a changed file too |

![A rule with its pattern](images/rules.png)

The field **Try** shows at once what the rule finds in a line of code. The larger field has room for several lines and marks every place. **Building blocks** in it has the signs of regular expressions by name.

The two buttons at the right end above the list write all rules to a file and read them from one. A rule with the same name is replaced, and **Undo** takes it back. Projects and repositories are found by their names on the other computer. A rule for one that is not there counts for all repositories.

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

These formats work: PNG, JPEG, GIF, BMP, ICO, CUR, ICNS, SVG, WebP, AVIF, TIFF, TGA, DDS (BC1 to BC7), BLP, PSD, PCX, QOI, SGI, JPEG 2000, PPM, XBM, XPM and PDF. The line above the picture has the size and format, its tooltip the number of mipmaps, pages or sizes. **Same pixels** means that only other data in the file changed. An SVG also has its text, <kbd>Ctrl</kbd>+<kbd>R</kbd> switches to it.

## Look up names

Hover a name for its declaration, value, comment and what it was before the patch. A right-click on it has the same entries as the table.

![The card over an enum value](images/hover.png)

| What you want | How |
| --- | --- |
| Declaration | <kbd>F12</kbd> or <kbd>Ctrl</kbd>+click |
| Every use | <kbd>Shift</kbd>+<kbd>F12</kbd> |
| Back to the comparison | <kbd>Esc</kbd> or a click on a file |

Answers open in an inspector tab with its own history. With <kbd>Ctrl</kbd> as well, the other tab is used: the open inspector from the comparison, a new one from an inspector. In the list, a green check is a line the patch changes. An amber ring is one it leaves as it is, which is how you spot a forgotten caller.

![References of a function](images/references.png)

This works for C, C++, C#, Java, JavaScript, TypeScript, Go, Rust, Python, AutoIt, assembler, SQL, shell and CMake. The code is read without a compiler, so names built by macros are not found.

## Annotations

Click beside a line number, or mark some code and press <kbd>Ctrl</kbd>+<kbd>&lt;</kbd> (<kbd>Ctrl</kbd>+<kbd>`</kbd> on American keyboards), to write a note for the author of the patch. <kbd>Ctrl</kbd>+<kbd>Enter</kbd> saves it.

![Writing an annotation on a line](images/comments.png)

The bubbles in the bar at the left list all of them. A click on one goes to its file and highlights the code that was marked. On an empty line, the line itself is highlighted.

![The list of annotations](images/annotations.png)

**Copy all** puts them on the clipboard, in the format that is shown beside it. The one you pick is used from then on:

| Format | For |
| --- | --- |
| For agents | Claude and other agents. Every note is between tags, with its file, lines and function. The code is exact, so an agent can search for it, and the marked part has a tag of its own |
| For people | Chats, tickets and mails. Numbered blocks with line numbers and a line between them |

```text
<annotations count="1" patch="hub.patch" repository="sensor-hub">
<annotation id="1" file="src/hub.cpp" lines="6" version="patched" function="Hub::record">
<lines_before>
void Hub::record(int value)
{
</lines_before>
<target>
    total = 0;
</target>
<lines_after>
    last = value;
}
</lines_after>
<selected>
total = 0
</selected>
<note>
Why is it reset here?
</note>
</annotation>
</annotations>
```

## Code comments

The crossed-out bubble removes code comments that the patch adds. Above the code it does that for the file on screen, in the bar at the left for all files. The code itself stays exactly the same.

## Edit a patch

The pencil above a file (<kbd>Ctrl</kbd>+<kbd>F2</kbd>) opens the result for editing. <kbd>Ctrl</kbd>+<kbd>S</kbd> writes your version into the patch file or the ZIP. The old patch is kept in `patch-edits` in the data folder.

## Apply, commit and push

The main button does what you chose in **Settings → Commit**. The arrow beside it has the same switches.

1. **Update check.** If the server has new commits, you decide whether to get them first. Only fast-forwards are possible.
2. **Test.** The patch is compiled in a copy. Repositories with a Visual Studio solution are tested without any setup.
   **Try** (<kbd>F10</kbd>) also starts the program from the copy, so you can look at a new interface before it is in your repository. What you change there stays in the copy. The button is **Stop** until the program ends.
3. **Apply.** The original files go to a recovery ZIP, then Git applies all of the patch or nothing.
4. **Commit.** It contains the files of the patch and nothing else.
5. **Push.** A plain push to the upstream branch, never forced.

The last button closes the patch. It says **Back** when you came from somewhere else, such as the history, and leads there. It closes FlowCodr only when a patch opened it.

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

## Private words

Some names must not get into some repositories, such as the one of an unreleased project in a public repository. **Settings**, **Private words** has lists for them. They are searched together with the secrets, before an apply, a commit and a push, and the same question comes up.

Type a word or a phrase and press <kbd>Enter</kbd>. Each row is one entry. `Blue Harbor` is private as a whole, and `blue` or `harbor` alone is fine. At its right a row shows the other spellings it stands for. If you paste several lines, each one becomes an entry. A double click changes a row, <kbd>Del</kbd> removes it.

![A list of private words and phrases](images/private-words.png)

| Field | Meaning |
| --- | --- |
| Try | Says whether a text is private |
| Where | Public, all or chosen repositories |
| Except owners | Accounts or organizations whose repositories are left alone |
| Protected | How many repositories the list is for, with their names in the tooltip |

**More** has the rest:

| Field | Meaning |
| --- | --- |
| Match | **Similar spellings** finds `Blue Harbor`, `blue_harbor` and `BlueHarbor` with one entry. The others are a whole word, any text, and a regular expression |
| Allowed | Text that is fine although a private word is in it |
| Except files | Such as `*.lock; third_party` |
| Match case | Upper and lower case have to be the same |
| File names, Commit messages and author | Search there too |

The buttons at the right end above the lists write them to a file and read them from one. A text file with one entry per line works too. The file has your private words in it, so keep it out of your repositories. A list for projects that are not on the other computer protects all repositories there.

Whether a repository is public is found out by asking its server without signing in. If there is no answer, it counts as public.

Words are only searched in what is new. Names that are in the history already stay there.

## Builds

The hammer at the bottom left (<kbd>Alt</kbd>+<kbd>W</kbd>) shows every repository with a Visual Studio solution or a .NET project, and Python projects below them. <kbd>Del</kbd> removes one from the list, **Add** brings it back. A solution that is only an example or a library in a repository does not count, but **Add** and **Setup** still offer it. The list has the same [favorites, projects](#favorites-and-projects) and search as **Repositories**. A favorite has a second icon for what builds it, such as the purple one of Visual Studio.

![A build with its output and the memory it uses](images/build.png)

**Build** (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>B</kbd>) builds the configuration beside it. The dropdown has the names from the solution, so your own are there too. A click on a name picks only this one. Its box adds it, and several are built in the order you added them. It starts with the release build. The button you started with is **Stop** until the build is over.

| Button | Does |
| --- | --- |
| Pull, build | Gets the new commits first. Only there when the server has some |
| Rebuild, Clean | The same as in Visual Studio |
| Run | Starts the program that was built |
| Solution | Opens it in Visual Studio |
| Result | Shows the built file in Explorer |
| Logs | The full log, the output to copy, and earlier builds |

Choose several repositories with <kbd>Ctrl</kbd> or <kbd>Shift</kbd> to build them one after the other. The hammer that appears in a row builds this one at once. A right-click has all of this too, and **Build only** for a single configuration.

A build is **Outdated** when a file is newer than it, whether you changed it, committed it or pulled it. Texts such as a README do not count. The numbers at the top choose all outdated or failed repositories with one click, and then **Build** builds them.

**Problems** lists errors with their code, and a double click opens the line in your editor. Above them, **New** shows only the warnings since the last patch, and **All** every one.

| Setup | Meaning |
| --- | --- |
| Visual Studio, Toolset | Found automatically. 2017 to 2026 and the Build Tools work |
| Pull first | Gets new commits before every build. If that is not possible nothing is built, and **Build anyway** goes on without them |
| One patch | Whether a patch is tested before it is applied, whether the real folder is built afterwards, and with which configuration |
| Quick apply | The same for **Apply, commit, push** in one click and for **Patch all** |
| Commands | Your own steps, each with a name and a program, such as a code generator or a packer. They are in the dropdown beside **Build** and can be part of a test |
| Start | The program that **Run** and **Try** start, and its folder. Found automatically for most projects |
| Program | Runs after each build. `{output}` `{folder}` `{repository}` `{configuration}` `{platform}` are filled in. **Runs for** limits it to some configurations |
| Options | More options for MSBuild |

**Settings**, **Build** decides for all repositories whether patches are tested and built. A repository with its own choice keeps it.

### Test builds

The copy lies in the data folder and stays there, so the next test only compiles what changed. It also has files Git ignores when a compiler needs them, such as libraries. Post-build events and your own program do not run in a test. Other steps a project has of its own do, such as signing or packing. To save that time, choose another configuration for **Test before applying**.

If a test fails, nothing is applied. **Problems** are on the **Build** page of the patch. **Test again** repeats it, **Apply anyway** skips it.

If a project uses files outside of its repository, a copy would miss them. The patch is then applied first and only committed when the real folder builds.

### .NET projects

Solutions and projects for C#, F# and Visual Basic are built with Visual Studio when it has what they need, otherwise with the .NET SDK. **Setup** can fix one of them. Packages are restored first, also in the copy.

**Tests** in the dropdown runs `dotnet test`. Failed tests are in **Problems**, with the line and the message. Choose it under **Test before applying** to run them with every patch.

### Python projects

A repository with a `pyproject.toml`, `setup.py` or `requirements.txt` has steps instead of configurations:

| Step | Does |
| --- | --- |
| Tests | Runs pytest |
| Syntax | Checks that every file compiles. Needs no packages |
| Lint | Runs Ruff, if the project uses it |
| Package | Runs `scripts/build.py`, `tools/build.py`, `build.py` or a PyInstaller `.spec` file |

FlowCodr uses the `.venv` of the repository and installs nothing. A test of a patch takes the code from the copy and the packages from the `.venv`. Because tests can take minutes, patches for Python are only tested when you switch it on under **Setup** or in the settings.

## Investigator

Something is broken, and you do not know since when. **Investigator** in the build view finds the commit:

1. Choose in the dropdown how to tell, such as the release build, the tests or a command of your own. **By hand** is for a fault that only you can see.
2. If you know a commit that worked, choose it in the list and click **Worked here**. Otherwise older commits are tried until one works.
3. Click **Search**.

It halves the commits that are left with every build, so a hundred commits take about seven. They are compiled in a copy of their own, and your files and branch stay as they are. With **By hand** the program of each commit is started, and you answer **Works** or **Broken**. **Skip** is for one that cannot tell.

![The commit that broke the tests](images/investigator.png)

The result names the commit. **Copy for Claude** has its changed lines and what fails since then.

## Crashes

![A crash with its calls and the line](images/crash.png)

When a program that you started with **Run** or **Try** crashes, its page comes up with the reason, the function, the line and the calls that led there. A click on a call shows its line, a double click opens it in your editor. Calls outside of the repository are gray. **Copy for Claude** has the calls with the code around them.

This works for C++, .NET and Python. For a C++ program the lines need its `.pdb` file, which the usual release build of Visual Studio makes. **Settings**, **Build**, **Crash catcher** switches it off.

## Project settings

**Project** in the build view edits the `.vcxproj`, `.csproj`, `.fsproj` and `.vbproj` files. For C++ all pages of Visual Studio are there, from the toolset to manifest, resources and build events, for one configuration or for all. Gray values are inherited or the default, colored ones are changed. Settings the app does not know are listed under **Other**.

![Changed project settings](images/project.png)

**Review** turns them into a patch with a commit message. It is tested, applied and committed like any other. Only the changed lines of the file differ.

## Build guard

A single file with a huge table can make the compiler fill all memory. Everything that FlowCodr builds or tests has a limit, by default 70 % of your memory and never more than what is free.

| Build | At the limit |
| --- | --- |
| C++ | Goes on with one file at a time. If one file alone needs too much, the message names it and the tables that are likely the cause |
| .NET | Goes on with one project at a time |
| Tests, Python, your own commands | Stops, and the message says why. They do not run a second time, because they may have done something already |

The number of compilers at once depends on the free memory. CMake, Cargo and NumPy get the same number when a step or a command of yours starts them.

A patch that adds a huge table to C++ code gets a warning when you open it.

## History

The clock at the bottom left (<kbd>Alt</kbd>+<kbd>E</kbd>) lists every applied patch with its commit, by day. Open one again, undo it, or search for a file. A right-click has more, such as its folder and its commit. The search, the star and the filter at the end of the list show only what you look for, favorites or [projects](#favorites-and-projects). **Back** in the patch returns to the list.

![The history of applied patches](images/history.png)

## Hotkeys

**Settings**, **Hotkeys** lists every action. Click its keys and press the new ones. <kbd>Esc</kbd> cancels, <kbd>Backspace</kbd> removes them, and the arrow brings the default back. **Reset to defaults** does it for all. If another action had the same keys, it loses them, and a line at the bottom says which one.

![The hotkeys in the settings](images/hotkeys.png)

The defaults are made for the left hand, with the right one at the mouse. They follow the keyboard that Windows uses. Keys that depend on their place, such as the ones for the views, are where they are on every keyboard. Your own choices stay as you made them.

## Settings

| Page | What is there |
| --- | --- |
| General | Theme (system, dark, light), profile pictures, Git, code font, how pictures are compared, editor |
| Hotkeys | The keys of every action |
| Projects | Names, colors and repositories of your projects |
| Notifications | Events, sounds, quiet times, place and duration of the messages, how often servers are asked |
| Review | Important files, sections, moved code |
| Rules | What is marked in the code |
| Private words | Words that must not get out |
| Commit | What follows a review and an apply, secret check |
| Build | Which repositories test and build their patches, memory limit, compilers at once, MSBuild, variables for every build, crash catcher, folder of the test copies |
| Code-Patcher | How reports are used |
| System | Explorer menu, self-update, data folder |

A name with a small info icon explains itself when the mouse is on it.

![FlowCodr with the light theme](images/light.png)
