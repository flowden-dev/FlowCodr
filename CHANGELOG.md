# Changelog

## 2.5.1 (2027-01-02)

### Added

- **Quiet times** for notifications: what happens during a game or anything else in full screen, while a video plays, and while FlowCodr is in front. Games in a window can be named
- One switch for the sound of all notifications
- **Settings**, **Projects** with the names, colors and repositories of all projects
- Rules and private words can be exported and imported
- The pattern of a rule has a field that grows with it, colors for the parts of an expression, and a larger window with an example of several lines
- **Undo** after something was removed from a list in the settings
- A small info icon with an explanation behind options that are not clear by their name
- Favorites in **Builds** have an icon for what builds them

### Changed

- Private words are a list with one row for each word or phrase. A row shows the other spellings it finds, and a phrase only counts as a whole
- **Risky** files are called **Important**, and **Group files by kind** replaces **Lines between sections**
- The build guard also explains when a test, a Python step or an own command needed too much memory. CMake, Cargo and NumPy get its limit for compilers
- A build that ends on another page is reported while FlowCodr is in front
- Commits that were held back during a game become one message for each repository
- The side panel slides in and out
- The search of the history ends at the edge of the list
- The list of people above the commits begins with **All** and has the numbers at the right edge
- The search is the first button above the list of repositories
- Less work in the background and on the screen. A commit opens with half as many Git programs, and one you looked at before with none. The settings open faster, and so do lists with profile pictures

### Fixed

- Red and green blocks over the names of files in a commit
- A repository with a file named `config` at its top was treated as one without a server, so its private words were not checked
- A rule with an expression that can take forever froze the review. It is refused now
- A damaged choice in the settings could stop FlowCodr from starting

## 2.5.0 (2027-01-01)

### Added

- **Notifications** in a corner of the screen when something happens in a repository: new commits, branches and tags, builds, crashed programs, the Investigator and **Patch all**. Every kind has its own switch and sound. The new settings page also has the volume, a sound file of your own, the corner, how long a message stays, and which repositories count. On request FlowCodr keeps running beside the clock when the window is closed
- **Try** (<kbd>F10</kbd>) compiles a patch in a copy and starts the program from there, before anything is applied
- **Sections** in the file list of a patch. Risky files come first, such as those with a removed check, a changed struct or SQL. Code, interface, tests, settings, docs and the rest follow, each under a line with its name. Sections of your own are possible
- Code that a patch only moved is dimmed
- **Rules** for your style, for example no semicolon in a C++ comment. A line that breaks one is marked in the review, and <kbd>F9</kbd> goes to the next. All of them become annotations with one click
- **Private words** that must not get into a repository, for example the name of an unreleased project in a public one. They are searched together with the secret check, in code, file names, commit messages and author names. Similar spellings are found too
- **Investigator** in **Builds** compiles older commits in a copy until it knows which one broke something. For a fault that only you can see, it starts the program of each commit and asks
- **Crash catcher**: when a started program crashes, you get the reason, the function, the line and the calls that led there, ready for Claude
- **New** in **Problems** shows only the warnings that a patch brought, **All** every one
- **.NET**: solutions with C#, F# and Visual Basic are built with Visual Studio or the .NET SDK and tested with `dotnet test`. Their settings are edited like those of C++ projects
- Commands of your own for a repository. They run like a build step, also before a patch is applied
- **Self-update**: after a patch for its own repository, FlowCodr closes, runs the setup and opens again. A countdown lets you stop it
- A project can have any color. The picker takes RGB, HSV, a hex code, or a color from the screen
- A right-click in the history has its actions

### Changed

- The button that started a build, a test or a program turns into **Stop** while it runs
- A commit shows its message and its files. A click on a name opens the changed lines below it, in a frame of their own. The code that was always there is gone
- The suggested colors for projects are easy to tell apart
- New icon for **Open in browser**
- Many repositories cost much less work. Windows reports which ones changed, so only those are read again. GitHub and other HTTPS servers are asked over one open connection, without starting Git. The commits are kept between two starts
- The names of records, local functions, `foreach` and `out` variables in C# are found by the lookup
- A running build says whether it is a test, a try or the work of the Investigator

### Fixed

- Folders that were dropped during another search were ignored
- The note about patches that could not be opened was replaced at once by the next message
- A file that was deleted and not committed was shown as empty
- Damaged settings could stop FlowCodr from starting. They fall back to their defaults
- A project that was changed in Visual Studio to use files outside of its repository was still tested in a copy

## 2.4.2 (2026-12-31)

### Added

- **Favorites**: the star behind a name, or <kbd>Alt</kbd>+<kbd>F</kbd>, puts a repository at the top of the lists
- **Projects**: give some repositories a name. Each project gets a color of its own, and its repositories have a tag and a tile in it
- The star and the filter above the lists show only favorites, one project or several. The choice is the same in **Repositories**, **Builds** and **History**, and stays after a restart
- A click on a commit shows every changed line beside the list, with colors and the names of the files. A click on a name opens the whole file before and after
- A search, groups, an order and narrow rows for the lists of repositories
- A right-click on a group pulls or builds all of it. One on a repository also leads to its applied patches
- Icons for the numbers in **Repositories** and **Builds**
- The page of a commit names its repository, and the list of all commits shows it in smaller windows too

### Changed

- The lists of repositories have a new look: a dot for the state, a tile with the first letter, and the project at the right. The colored icons in every row are gone
- There is room for 1,000 repositories, and the setting for the limit is gone. The merged list of commits stays quick with hundreds of them
- A new commit has the word **New** instead of a dot, and a click on it takes the word away
- Check boxes are round
- **Add** is the last row of the list, also in **Builds**
- The button **Options** in **Repositories** is gone. A right-click has its entries
- **Open patch** in the history is called **Open**
- Projects are shown in the history, in **Patch all** and in the repository list of a patch

### Fixed

- A click on an SVG picture could close FlowCodr

## 2.4.1 (2026-12-31)

### Added

- **Repositories** has a bar at the top with everything you can do, and the numbers of all repositories beside it: **Updates**, **Not pushed**, **Changed** and **Problems**. A click on a number shows only these repositories and what was counted. The small chart has the commits of the last two weeks, and a click on a day goes there
- **Push** sends the commits of a repository after the secret check
- The files you changed and did not commit are the first line of a repository. Open them like a commit
- Commits have the profile picture of the person on GitHub, and their tags. **Settings**, **General**, **Profile pictures** switches the pictures off
- Buttons for the folder, a terminal, the solution in Visual Studio, the page on GitHub, and a build
- **Builds** marks a build as **Outdated** when files are newer than it, and shows how many commits are missing. **Pull, build** gets them first. **Setup**, **Pull first** does it before every build, and builds nothing when the pull fails
- Several repositories can be built at once, and the button in a row builds one without choosing it
- A right-click under **Builds** has everything: build, a single configuration, rebuild, clean, pull and build, start the program, terminal, Visual Studio and folder
- **Run** starts the program that was built
- **Settings**, **Hotkeys**, **Reset to defaults**

### Changed

- The actions of **Repositories**, **Builds** and **History** are at the top instead of the bottom
- Commits and applied patches are separated by a line with the name of the day and its date. The day stays in sight while you scroll
- A commit is easier to read: a larger title and picture, the full date, its state, and how much was added and removed
- **Builds** opens with **Output**, followed by **Problems**, **Project** and **Setup**. **Problems** only comes to the front when a build failed. The configuration is chosen beside **Build**
- **Back** takes the place of **Close** for a patch from the history, the overview of **Patch all** or the project settings, and leads there. A patch that you opened while you were in another view leads back to it as well. A patch that started FlowCodr still closes it
- The list of annotations shows the format they are copied in, with a robot for agents and a person for people
- The keyboard in use is no longer named in the settings

### Fixed

- The days were missing above commits that were not pulled yet
- **Today** stayed above the commits of yesterday when the window was open over midnight
- A pull that began while a patch was being applied could stay in the list without an end

## 2.4.0 (2026-12-31)

### Added

- **Repositories** is a view of its own, at the top of the four buttons at the bottom left (<kbd>Alt</kbd>+<kbd>A</kbd>). It lists every saved repository with its branch, new commits on the server, commits that are not pushed, changed files and problems
- **Pull** gets the new commits of one repository, of the chosen ones, or of all with **Pull all**. Several are pulled at the same time, and those that cannot be pulled are left as they are, with the reason
- The latest commits of all repositories in one list, or those of a single one: who, what, where and when. New ones since your last visit are marked. Search them, or show those of one person
- A commit opens with its whole message and its files. A click on a file shows it before and after, like in a patch
- Several repositories can be added at once by choosing or dropping the folder they are in
- The button of the view shows how many repositories have an update while another view is open

### Changed

- FlowCodr starts with the repositories when it is opened without a patch
- The page **Repositories** is gone from the settings. Adding, removing, the limit, **Check for updates** and **Only apply** are in the new view
- A repository that was removed from the list comes back with **Undo**, together with its options and its build setup
- When the list is full, a button raises the limit

### Fixed

- Lists, tables and menus had another font than the rest of the window

## 2.3.0 (2026-12-30)

### Added

- **Patches**, **Builds** and **History** are three views of the same window, with a button each at the bottom left. The history is no longer a window of its own
- The list of repositories under **Builds** is a side panel like the one of the patches. It can be hidden, docked left or right, or float, and keeps its own place
- <kbd>→</kbd> goes to the next changes of a file that are not on screen yet, a screen at a time. <kbd>←</kbd> goes back. At the end it starts over and says so. <kbd>↑</kbd> and <kbd>↓</kbd> change the file, and all four also work with the focus in the code
- **Settings**, **Hotkeys** has every hotkey. Click one and press the new keys. It replaces the window with the shortcuts
- The hotkeys fit the keyboard in use, for example <kbd>Ctrl</kbd>+<kbd>&lt;</kbd> on a German one, and change with it
- The search shows how many matches there are and goes through all files of a patch with the button beside it or <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>F</kbd>. <kbd>Shift</kbd>+<kbd>Enter</kbd> goes back
- Annotations can be copied in a format for agents or one for people. The arrow beside **Copy all** has both
- A click on an annotation in the list highlights exactly the code that was marked for it
- **Settings**, **Repositories** has a limit for the list, up to 50

### Changed

- Your comments are now called **Annotations**
- Many hotkeys moved to where the left hand reaches them: <kbd>Alt</kbd>+<kbd>Q</kbd> <kbd>W</kbd> <kbd>E</kbd> for the views, <kbd>Ctrl</kbd>+<kbd>B</kbd> for the side panel, <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>B</kbd> to build, <kbd>Ctrl</kbd>+<kbd>&lt;</kbd> to annotate, <kbd>Ctrl</kbd>+<kbd>G</kbd> to filter files, <kbd>Ctrl</kbd>+<kbd>R</kbd> for the raw text, <kbd>Ctrl</kbd>+<kbd>D</kbd> to remove new comments, <kbd>Ctrl</kbd>+<kbd>T</kbd> for the inspector. F1 to F8 are as before
- The buttons above the code are in the order of the work, and **Raw text** is one of them. Declaration and references are in the menu of a right-click
- The squares show the 20 most relevant repositories, sorted by how well they fit. The number beside them stands for the rest
- A repository never disappears from a full list because another one is added
- The program always starts with its side panel
- A patch that comes to the front gives its file list the focus

### Fixed

- A click on the bubble beside an annotated line opened a tiny window that closed again at once
- After a change to another patch, the arrow keys could choose another repository
- Settings could not be saved on a computer without Git

## 2.2.2 (2026-12-30)

### Added

- **Patch all** opens a tab of its own. It shows the progress of every patch and every build, says what failed, and **Show** goes to the patch or to the errors of the build. **Stop** finishes what is started and leaves the rest
- When everything worked, the tab counts down five seconds before FlowCodr closes. **Keep open** or <kbd>Esc</kbd> stops that. **Settings**, **Commit**, **Close after Patch all** switches the closing off

### Changed

- After **Patch all** the overview stays in front, also when a patch or a build failed. Before, FlowCodr changed to the failed patch or to the builds
- Opening many patches is about twice as fast and starts far fewer Git processes
- FlowCodr needs less than half of the memory with many large files open
- Looking up names and searching for new comments is faster

### Fixed

- Dragging the side panel and the lines between areas was slow, most of all with many open patches
- The window stood still for up to half a second again and again while several patches were opened. The pauses are fewer and shorter now
- A click into the floating side panel made FlowCodr check all repositories again
- The colors of a large file were worked out in the window after every pause while typing

## 2.2.1 (2026-12-30)

### Added

- The side panel can be dragged to the other side or out of the window, and hidden with <kbd>Ctrl</kbd>+<kbd>L</kbd> or a button. The layout is kept, **Reset layout** in the menu restores the original one
- Comments that a patch adds can be removed from the file on screen only, <kbd>Ctrl</kbd>+<kbd>K</kbd>
- **Settings** has a button at the bottom left

### Changed

- Pictures are compared side by side. **Settings**, **General** has the slider as the default instead
- The buttons for declaration, references and comments are above the code
- **Copy comments** copies only the place, the lines around it and the comment

### Fixed

- A click on a file did not leave an inspector, the log or another page
- Blocked buttons with an icon looked almost like the others

## 2.2.0 (2026-12-30)

### Added

- Pictures and PDF files are shown, before and after with a slider or side by side, with zoom, size and format. Works for PNG, JPEG, GIF, BMP, ICO, SVG, WebP, AVIF, TIFF, TGA, DDS, BLP, PSD, PDF and more
- **Secret check** looks for keys, tokens and passwords in new lines. It points them out during the review and asks before a commit and before a push, also for commits from other programs. **Settings**, **Commit** switches it off

### Fixed

- The Start menu and the search of Windows showed an empty page instead of the icon. Run `Setup-Windows.cmd` once to fix the shortcut

## 2.1.0 (2026-12-29)

### Added

- Each step has its own configuration: the build button, the test before applying, the build after applying, and both again for a quick apply. All of them start with the release build
- **Settings**, **Build** switches tests and builds of patches on or off for all repositories. A repository can have its own choice
- **Project** has every page of Visual Studio, about 200 settings, and lists settings it does not know
- Python projects: tests, syntax, lint and packaging with the `.venv` of the repository, also as a test before a patch is applied
- The program after a build can be limited to some configurations, and the settings have variables for every build
- Repositories can be added to the list of builds and removed from it

### Changed

- Repositories with a Visual Studio solution are tested and built without a setup
- After a build, **Output** opens when all is well and **Problems** when there are any
- A click on a configuration picks it, and its box adds it
- Configurations that build nothing are not offered

### Fixed

- The setup and project settings of a build stayed empty on Windows when the folder of the solution was in a path such as `C:\Users` or `D:\dev`
- Repositories that only have a solution in an example or a library were in the list of builds
- Project settings in groups with an unusual label were not shown
- A test copy no longer takes files from a `.venv`

## 2.0.0 (2026-12-28)

Patch2Repo is now **FlowCodr**. Setup moves your settings, history and Explorer menu.

### Added

- **Visual Studio builds** (Ctrl+B) for solutions, C++ projects and every version from 2017 to 2026, with several configurations, rebuild, clean, problems with their code, the full log and earlier builds
- **Test build**: a patch is compiled in a copy of the repository before it is applied. If it fails, nothing changes and **Copy for Claude** has the errors with their code
- Builds after applying, once per repository after **Patch all**. The window stays open until they are done
- **Project** edits compiler, linker and build event settings. The changes become a patch with a commit message
- **Build guard**: every build has a memory limit. At the limit it goes on with one file at a time, then it stops and names the file and the tables that are likely the cause
- A warning when a patch adds a table that can fill the memory while compiling
- Light theme, and a setting that follows Windows
- F9 for a test build or a build, Ctrl+F9 to rebuild, Shift+F9 to stop
- Colors for Visual Studio project files and `.inl`, `.ipp`, `.tpp` and `.ixx`

### Changed

- New name, icon, README and shorter docs
- `FLOWCODR_DATA` replaces `PATCH2REPO_DATA`, which still works

### Fixed

- Declarations, references and the card over a name work in patches that were applied a while ago, also when their files changed since. The status bar names the commit

## 1.11.0 (2026-12-28)

### Added

- The card over a name shows the class, the number of an enum value, the comment, the lines around the declaration, the body of a short function, both the definition and the header, and how often the name is used
- When the patch changes a declaration, the card shows the old one in red. This includes enum values that get another number because of a new value above them
- **Inspector**: declarations and references open in tabs behind **Log**. Several can be open, each has its own history and can be closed, and they stay while you look at other pages. Every question can go to a new tab or to an open one
- The card and the search in the file also work inside an inspector
- Names can be looked up in patches that are already applied
- A short note over the code when a hotkey starts over at the first patch, file or change

### Changed

- New hotkeys: F1 and F2 for the previous and next patch, F3 for **Patch all**, F4 to apply, commit and push this patch, F5 and F6 for the changes of a file, F7 and F8 for the files, Ctrl+1 to Ctrl+9 for the patches
- Other hotkeys moved: Alt+1 to Alt+9 for the pages, Ctrl+F1 for the shortcuts, Ctrl+F2 to edit the result, Ctrl+F5 to check, Ctrl+F6 to scan, Ctrl+F7 and Ctrl+F8 to go through the changes of all files
- F4 asks once when the review is not confirmed
- The patch in front is checked first, the others follow a few at a time. The window stays responsive while a ZIP with many patches opens
- Settings can be opened while patches are checked
- The window for declarations and references is gone

### Fixed

- A name before `::` leads to the class instead of its constructor
- A repository that is added during a scan is no longer left out of it

## 1.10.6 (2026-12-28)

### Added

- Every file of a patch can be read, even when the patch is already applied, fits no repository or no repository was added. The whole file comes from the Git history, the working files or the `changed-files` folder of a delivery ZIP. Without them the changed parts of the patch are shown with their line numbers
- **Use changed files** in **Settings → Code-Patcher**, on by default

### Changed

- A patch that does not fit or is already applied opens on **Compare**. The log still has the details
- **Copy for Claude** is only in the status bar, at its right end. While the patch fits, the menu has **Copy a problem for Claude**
- The squares of the repository scan always fill two lines, with room for 26 repositories. A third line follows after that

## 1.10.5 (2026-12-28)

### Changed

- **Patch all** works in up to eight repositories at the same time. Patches for the same repository still run in order
- A failed patch no longer stops the other repositories, only later patches for its own. The tab with the problem comes to the front
- Apply, commit and push start Git about a third less often
- The status bar counts the finished patches, and the open tab stays in front while **Patch all** runs
- New design in neutral dark gray with one accent color, IBM Plex Mono for code, and much less text
- The menu, the code tools and the history are in a narrow bar at the left edge. The repository, the patch and its files share one sidebar, so the code gets more room
- **Previous**, **Next change** and the change counter sit beside the main button. **Close** takes its place when the patch is done
- Repositories that do not fit are gray instead of red, and the file filter only appears for longer lists
- The settings have a list of pages and switches, and need no **Save**. A wrong Git path or editor command no longer discards the other changes
- The menu lists only what has no button of its own

## 1.10.4 (2026-12-27)

### Added

- **Patch all** in yellow at the top applies, commits and pushes every open patch after one question, and then closes the app. It needs no review and ignores the switches for commit, push and **Only apply**. <kbd>Enter</kbd> confirms
- Patches that cannot go through are named in the question and stay open. Outdated repositories are updated first

### Changed

- **Patch all** replaces **Apply all** at the top. **Apply all reviewed patches** is still in the menu and follows the switches
- <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Enter</kbd> starts **Patch all** while a patch is not applied yet

## 1.10.3 (2026-12-27)

### Added

- **Add** in **Settings → Repositories** saves a repository without an open patch. Open patches that have no repository yet are checked against it when the settings close
- **Settings → Code-Patcher** has two switches, both on. **Use reports** off ignores the `__README.html` of a ZIP: no **Notes** tab, no commit message or patch order from it. **Keep the program open for notes** off lets the tab and the window close even if a report has open to-do items

### Changed

- Shorter names in the settings: **Code review**, **Font**, **Default editor**, **Path**, **Auto-confirm review**, **Commit**, **Push**, **Close the tab**, **Copy the commit message to clipboard**, **Repositories**, **Remove missing**, **Context menu installation** and **App data**
- Shorter names in the menu beside the main button
- The **Notes** tab is only there when the patch comes with a report. <kbd>Ctrl</kbd>+<kbd>1</kbd> to <kbd>Ctrl</kbd>+<kbd>5</kbd> count the tabs that are shown

### Fixed

- Saving the settings threw away every open preview and left the main button disabled until a manual check. Previews, review marks and the ticked review box now stay
- After choosing another Git, open patches are checked again by themselves
- After discarding edits to the patch text, the patch is checked again by itself

## 1.10.2 (2026-12-27)

### Added

- When a patch closes by itself after the push, the status bar of the next one shows its name with **pushed** in green
- A repository added in one tab is also checked for the other patches that still have none

### Changed

- After a patch closes, the next patch that fits is shown. Before, it was the neighboring tab, even one that did not fit
- A patch named after a repository, such as `app.patch` or `01-app.patch`, says **Does not match app** when it does not fit there
- The repository buttons are ordered **Add**, **Open**, **Check**, **Scan**
- The top right has **History** and **Menu**. Opening patches and the settings are in the menu

### Fixed

- After a push, the warning of the next patch looked like the result of the push
- A patch no longer waits for an earlier one that belongs to another repository or changes other files

## 1.10.1 (2026-12-26)

### Added

- A turning circle at the bottom right while the tool works, also while it asks the server for updates in the background
- **Recovery folder** in **History** opens the folder with all recovery copies

### Changed

- When a patch does not fit, the result waits until the server has answered. Until then the status bar shows that the repository is being checked for updates
- The status bar has short status texts without the words Info and Note. The full message of an error is in the tooltip, in the Log and on the Commit page
- The repository with **Scan**, **Check**, **Add** and **Open** is the first row of a patch. Name, size and title of the patch are below it
- The pages of a patch are ordered **Compare**, **Notes**, **Commit**, **Patch**, **Log**, and so are <kbd>Ctrl</kbd>+<kbd>1</kbd> to <kbd>Ctrl</kbd>+<kbd>5</kbd>
- Buttons that belong together all show their text. In narrow windows they all show only the icon
- Tooltips read like **Apply (Ctrl+Enter)**, and the tooltip of a patch tab starts with the full file name
- **Settings → System** has the titles **Windows context menu** and **Storage folder**
- The code font size in Settings has visible buttons
- The review box goes away after the apply, and the Commit page has its own button only where the main button does not commit
- Same margins on all pages, one font for all buttons, and less text on the start page

### Removed

- **Copy commit message** from the bottom bar. The Commit and Notes pages and <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd> still copy it
- **Recovery** from the bottom bar, see **History**

### Fixed

- A patch that was partly committed in another program ended in an internal error. The status bar now shows how many files are left

## 1.10.0 (2026-12-25)

### Added

- Back and forward arrows in the windows for declarations and references. They go through the names you looked up in this patch, also with <kbd>Alt</kbd>+<kbd>←</kbd>, <kbd>Alt</kbd>+<kbd>→</kbd> and the side buttons of the mouse
- These windows can be moved and resized. They open much larger and come back where you left them, with more room for the code than for the list
- A right-click menu for names inside these windows
- The files in **History** are a real list with language, folder and changed lines. Select files and press <kbd>Ctrl</kbd>+<kbd>C</kbd> to copy their paths

### Changed

- The window stays fluent while patches are applied, committed and pushed. Large files are compared in helper processes, and Git answers several questions at once
- A push no longer holds up other repositories: you can apply and commit the next patch right away
- You can read the code, change files and look up names while a patch is committed or pushed
- **History** opens at once. Entries, recovery copies and commits come in while the window is open
- In **History** the buttons are above the details of the patch
- **Find usages** is now **Find references**
- Settings explain themselves without the small print. The switches have clear names, the editor in use is shown in the field **Program**, and the Git version is only in About
- Opening a bundle builds the tabs faster and one after another
- The buttons above the code react to the mouse

### Fixed

- The saved code font was only used after opening Settings, not when a patch was opened
- The windows for declarations and references and the editor for results ignored the code font

## 1.9.0 (2026-12-25)

### Added

- **Apply, commit, push** next to the main button for repositories set to **Only apply**. It takes this one patch all the way with the commit message that came with it, and the setting stays as it is. The shortcut <kbd>Alt</kbd>+<kbd>Enter</kbd> does the same in every repository
- **Close** at the end of the bottom bar, or <kbd>Ctrl</kbd>+<kbd>Q</kbd>. It closes the patch, and the window with the last one. It turns green when a patch is done
- When everything is done and the report still has something for you to do, the **Notes** tab opens by itself with that list at the top
- A tool palette to the right of the code
- Hover a name to see its declaration and comment, taken from the patched version. <kbd>Ctrl</kbd>+click, <kbd>F12</kbd> or a right-click opens the declaration in a small window that <kbd>Esc</kbd> closes
- **Find usages** (<kbd>Shift</kbd>+<kbd>F12</kbd>) lists where a name is used in the repository. An amber ring marks the places the patch does not change, and one click shows only those
- The class and function you are in, above each side of the comparison
- Review comments: click beside a line number and write. **Copy comments** puts all of them into one message. They are still there when you open the patch again
- **Remove code comments the patch adds**, for one file or the whole patch, with a list to choose from. Comments that were there before stay, and so do those that compilers and linters read
- **Undo apply** puts back the files from before, as long as nothing was changed, staged or committed since
- **Copy for Claude** when a patch does not fit: one message with the error, the part that fails and your current code. For a failed build, copy the output first and click the stars in the palette
- **History** (<kbd>Ctrl</kbd>+<kbd>H</kbd>) lists applied patches with date, repository and commit. Search it, open a patch again or undo an apply. It starts with the recovery copies of earlier versions

### Changed

- **Open in editor** goes to the current line in a Visual Studio that is already running. It uses the window that has the repository open
- Cursor, Sublime Text, Zed, JetBrains IDEs and a few others open at the current line when the custom command only names the program
- The keyboard shortcuts window has three columns with the new shortcuts
- The buttons at the bottom lose their text before they run out of space

### Safety

- Undo writes only after it has compared every file with the result of the apply. If one file cannot be written, all of them keep the applied version
- Looking up names only reads, and it stops before anything writes to the repository
- Removing comments compares the code before and after. If anything else would change, the comment stays

## 1.8.0 (2026-12-25)

### Added

- Before a patch is applied, Patch2Repo asks the server whether the branch has new commits. If it does, you choose: update first, apply without updating, or cancel. **Apply all** asks once for all repositories
- An **Update** button next to the repository shows how many commits are missing and installs them. It also helps when a patch was made for a newer version than yours: update, and the patch is checked again
- You can switch the check off for single repositories in Settings → Repositories, in the menu next to the main button, or in the question itself. It is on for all others
- The question tells you whether the update changes files of the patch and whether the patch still fits afterwards
- If someone pushed between your apply and your commit, **Commit** offers the update too

### Changed

- When you apply without the update, commit and push wait for you, because the server would refuse the push
- A push that is refused because of newer commits on the server says so, and no longer suggests to click Push again
- Several patches for one repository keep the order in which you started them
- Edits in the result are kept when the repository changes in the background

### Safety

- An update only moves the branch forward. It never merges, rebases, stashes or overwrites a file you changed, including ignored files and files hidden from Git. If it cannot finish, your files are put back

## 1.7.0 (2026-12-24)

### Added

- **Only apply** for single repositories: tick the ones you commit and push in Visual Studio or another program, in Settings → Repositories or in the menu next to the main button. Patch2Repo never commits there on its own, and all other repositories keep the one-click route
- Commits from Visual Studio, GitHub Desktop or any other Git program are noticed. The main button then changes to **Push**
- **Push all** pushes every committed patch, across all repositories. A failed push does not stop the others
- A patch or ZIP that is committed but not pushed offers **Push** when you open it again

### Changed

- Close when done keeps a committed patch open until it is pushed, here or in another program. On a branch without an upstream it still closes after the commit
- Tabs show patch names without the file extension, and Apply all, Commit all and Push all only appear when they have something to do
- A push is refused when the repository has been switched to another branch since the commit

### Fixed

- With Push after commit off and Close when done on, the tab closed after the commit, before you could push

## 1.6.0 (2026-12-24)

### Added

- A patch that is already applied but not committed can be committed after you open it again. This works for ZIPs with several patches too
- The README and guides explain how to get patches from an AI agent with the code-patcher skill

### Changed

- You can go through several patches for the same repository one after another, even while the one before is still being committed or pushed. The next patch waits, is checked again and keeps your review if only the earlier patches changed its files
- You can close a tab or the window while Patch2Repo only reads. The read is cancelled right away. Only an apply, a commit, a push or a save still has to finish
- Opening patches needs far fewer Git calls, because repositories without the patched files are skipped early
- When an apply stops before it changes anything, your review stays and you can try again
- A patch that stops fitting names the file with the conflicting lines
- Close when done now waits until the patch is committed, and pushed when Push after commit is on
- Push after commit turns on Commit after apply. Turning off Commit after apply turns off Push after commit
- After an apply without a commit, the status bar says that the change is not committed yet and what to click

### Fixed

- Applying the next patch for the same repository failed with "The repository changed since review", and the review was lost
- Git activity from other programs, such as Visual Studio refreshing its status, counted as a change and blocked the apply
- When another program held Git's index lock for a moment, the check or the commit failed right away. Patch2Repo now waits up to three seconds
- With Commit after apply off and Close when done on, patches and the window closed after the apply and left the changes uncommitted

## 1.5.0 (2026-12-24)

### Added

- An animation while work is running: a spinner, a moving line and the elapsed time in the status bar
- The status bar lists Apply, Commit and Push and marks the finished steps
- After the last step, the status bar says that you can close the window

### Changed

- The status bar is now at the bottom of the window
- Green in the status bar now means that an action worked. Hints about the next click are blue
- The main button shows Applying, Committing or Pushing with a spinner while that step runs

### Fixed

- During a push, the main button showed a green Committed and looked finished
- A message during a running step, such as a refused close, replaced the progress message for good
- The Ready message at startup could cover the error of a patch that did not open

## 1.4.0 (2026-12-22)

### Added

- Markdown files open formatted, before and after the patch side by side, with changed blocks and words marked. Raw text (Alt+M) switches to the plain file and back
- Editing a Markdown file shows the formatted result next to the text while you type

### Changed

- Removed hint texts from the keyboard shortcuts window and from the Commit and Repositories pages in Settings

### Fixed

- Previous and Next looked active while a file was being edited

## 1.3.0 (2026-12-22)

### Added

- Labeled Previous and Next buttons above the comparison. Next says whether it leads to the next change, file or patch
- Confirm when all files are reviewed: an optional switch that ticks the review box after the last change, so one click can apply, commit and push
- Settings show what the main button will do with the chosen switches
- A getting started guide

### Changed

- The Explorer entry is Open with Patch2Repo for patch files, ZIP archives and folders. Run setup again to update it
- The keyboard shortcuts window starts with the three steps every patch needs and lists the rest in aligned rows
- Edit comes before Reviewed above the comparison
- Settings and the menu next to the main button use the same names for the same switches
- Status messages name the button to click
- Close when done keeps the last patch of a report open while the report has required to-do items
- Shorter README

### Fixed

- The clear icon in the search fields and the close icon on patch tabs were off center
- The main button showed "commit _push" instead of "commit & push"
- A search field stayed red after its text was cleared
- Required to-do items were not repeated after a push

## 1.2.0 (2026-12-22)

Patch to Repo is now called Patch2Repo.

### Added

- Tabs: every open patch gets its own tab, and patches opened from Explorer while you review land in new tabs
- ZIP bundles and folders open directly, one tab per patch, in the order the bundle's `__README.html` lists them
- Commit from the app: only the patch's files are committed with the message from the report, which you can edit in the new Commit tab
- Optional push after commit, plus Commit after apply and Close when done switches next to the Apply button
- Apply all and Commit all for every patch that is ready, across repositories (Ctrl+Shift+Enter)
- F8 continues into the next patch once the current one is reviewed
- A patch that needs an earlier one is checked again after each apply and becomes ready by itself
- Other tabs on the same repository are checked again after an apply or commit and keep their review marks when their files did not change
- Required to-do items from the report are repeated after Apply and after the commit
- Settings choose which Explorer menu entries are installed: patch files, ZIP archives, folders
- A program file can be chosen for Visual Studio Code, Visual Studio and Notepad++
- Edit the result of a file in the Compare view (F2) and save it into the patch (Ctrl+S). Only that file's section of the patch is rewritten, a copy of the old patch is kept, and a patch inside a ZIP bundle is updated in place together with its `changed-files` copy

### Changed

- Settings are split into General, Commit, Repositories and System pages; the data folder button moved to System
- About shows only the version details and a GitHub link, and About and Keyboard shortcuts no longer have a Close button
- Settings, saved repositories and recovery copies move from `%LOCALAPPDATA%\PatchToRepo` to `%LOCALAPPDATA%\Patch2Repo` on the first start; the old menu entry and program files are removed by setup
- The Python package is `patch2repo`, so the app starts with `python -m patch2repo`
- The window opens maximized, and a patch opened from Explorer brings it to the front without changing its size

### Fixed

- YAML files such as `.github/workflows/ci.yml` could not be compared (`Token.Literal.Scalar.Plain`), which dropped the whole review. Unknown token types now use their closest known color, and a coloring failure only turns the colors off
- Notepad++ could be reported as missing although it was installed. It is now also found through the registry, `PATH` and Scoop, and its program file can be chosen in Settings

## 1.1.0 (2026-12-20)

### Added

- New dark interface with its own icon set, a new app icon and bundled Inter and JetBrains Mono NL fonts
- Review checklist: files are marked reviewed as you visit their changes, and F8 continues into the next file
- Notes tab for `__README.html` delivery reports and `git format-patch` messages, with a commit message copy button
- Commit message copied to the clipboard after a verified apply (can be turned off)
- Scan strip with the result for every saved repository; click a square to select it
- Open in editor (Visual Studio Code, Visual Studio, Notepad++ or a custom command) and Show in Explorer
- Show spaces and tabs, Go to file, keyboard shortcut overview and an About dialog
- `Uninstall-Windows.cmd` for a complete removal
- Several patches can be opened from Explorer at once; the queue keeps numbered patches in order

### Changed

- Comparisons render in the background and the next file is prefetched, so switching files never locks the window
- Settings manage saved repositories, the code font and the editor, and show the Explorer menu state
- Setup recreates a broken private Python environment and refuses the Microsoft Store Python

### Fixed

- Files in OneDrive folders were refused as symlinks
- Git bundled with Visual Studio or GitHub Desktop was not found
- A patch opened while the first window was still starting could fail to hand over
- Repositories saved with different letter case appeared twice after a scan
- Old installed copies piled up after every menu install
- A failed Start menu shortcut reported the whole menu install as failed
- UTF-16 and BOM patches produced a misleading error, and line-ending conflicts now name the cause
- A damaged settings file stopped the app from starting; it is now set aside and replaced

## 1.0.0 (2026-11-14)

- First public release
