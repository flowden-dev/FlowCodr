# Architecture

Python with Qt Widgets (PySide6). Git does all the patching, MSBuild or the .NET SDK all the compiling. Everything below the window works without Qt and is tested with real, temporary repositories.

```mermaid
flowchart LR
    open["Patch, ZIP<br>or folder"] --> find["Find the<br>repository"]
    find --> review["Preview<br>and review"]
    review --> test["Test build<br>in a copy"]
    test --> apply["Recovery ZIP<br>and apply"]
    apply --> commit["Commit<br>and push"]
    commit --> build["Build the<br>real folder"]
```

## Modules

| Module | Job |
| --- | --- |
| `sources`, `patch`, `binary`, `notes` | Files, ZIPs and folders to patches, strict parsing, delivery reports |
| `gitfiles`, `wire`, `watcher`, `looks` | What is known about a repository without starting Git: its plain files, its server over HTTPS, changed folders, the commits since the last start |
| `git`, `engine`, `updates`, `commits` | Git processes, checks, preview, apply, commit, push, undo, fast-forward, state and commits of a repository |
| `preview` | Patches that do not fit: whole files from the bundle, the history or the working files |
| `symbols`, `lookup`, `glance` | Scopes, declarations and references without a compiler |
| `pictures`, `leaks` | Pictures and PDF pages as pixels, secrets in new lines |
| `words`, `protection`, `exchange` | Private words, everything that is looked for before something gets out, rules and words as files |
| `changed`, `triage`, `moved`, `rules`, `study` | One file of a patch for these checks, its section and why it is important, code that only moved, the rules of the user, all of it for a whole patch |
| `cleanup`, `edits` | Removing new comments, changing the result of a patch |
| `toolchain`, `dotnet`, `solution`, `vcxproj`, `csproj`, `catalog` | Visual Studio installations, the .NET SDK, `.sln` and `.slnx`, reading and changing projects, every project setting |
| `testcopy` | The copy of a repository that a patch is compiled in |
| `guard`, `builder`, `buildmodel`, `buildlog`, `baseline`, `hazards` | Memory limit, one build from start to end, its data, output, which warnings are new, tables that fill the memory |
| `bisection`, `pastcopy` | Which commit to look at next, and the folder it is built in |
| `programs`, `crash`, `debugger`, `windowslog` | The program of a repository, what is known about a crash, the helper that watches a program, the event log |
| `pythonproject` | The steps of Python projects and how each one is called |
| `feedback` | Messages for the author of a patch |
| `storage`, `integration`, `desktop`, `visualstudio` | Settings and history, Explorer menu, editors, a running Visual Studio |
| `diff`, `lines`, `comparison`, `markdown`, `helpers` | Aligned lines, their compact form, colors, formatted Markdown, helper processes |
| `search`, `glide` | Matches in the files of a patch, where to scroll for the next changes |
| `cancel`, `schedule`, `keys`, `keyboard`, `days`, `util` | Cancelling, which jobs may run together, hotkeys and the keyboard they fit, names of days and times |
| `theme`, `appearance`, `icons` | Colors of both themes, the choice of the system, SVG icons |
| `actionbar`, `repomenu` | The bar at the top of a view, the places a repository leads to |
| `avatars` | Profile pictures from GitHub |
| `widgets`, `overview`, `formatted`, `pictureview`, `hover`, `inspector`, `popups`, `components`, `hints` | Parts of the window, tooltips with their hotkey |
| `review`, `codetools`, `sidepanel` | One patch tab, the place of a side panel |
| `batchview` | The tab of Patch all |
| `repos`, `repopage`, `commitview` | What is known about the repositories and the work for it, their view and commits |
| `projects`, `scopes`, `repolist`, `repopanel` | Favorites and projects, choosing and editing them, the list of repositories, the side panel around it |
| `merge`, `excerpt`, `changefeed` | One list from the commits of many repositories, the changed lines of a commit, and their place on its page |
| `builds`, `buildpage`, `buildview`, `buildsetup`, `projectpage` | Build queue, build view and its pages |
| `window`, `dialogs`, `hotkeypage`, `history`, `jobs`, `app` | Main window, settings, history, background jobs, start |
| `launcher`, `runs`, `investigator`, `investigatorpage` | Started programs and their crashes, the search for the commit that broke something |
| `news`, `sounds`, `notifications`, `toast`, `notifypage` | What is new, how it sounds, when it is told, its window, its settings |
| `patchfiles`, `reviewstudy`, `reviewpage` | The file list with its sections, the results of `study` in the review, their settings |
| `rulepage`, `wordpage`, `projectsettings`, `entries`, `patternfield`, `phraselist` | Settings with lists: rules, private words, projects, and the parts they share |
| `colorpicker`, `commandrows`, `selfupdate` | Any color, the commands of a repository, the setup after a patch for this repository |

The rows up to `storage` import no Qt widgets, and neither do `search`, `glide`, `news`, `sounds` and the row with `cancel`.

## A patch in a tab

`Engine.review` checks a patch in an isolated work tree that uses the Git folder of the repository, so line endings, encodings and attributes are the real ones. The result is a `Review` with the exact bytes before and after. `Engine.apply` takes a lock, repeats the check, compares it with the review (`still_reviewed`), saves the recovery ZIP, applies, and compares the result.

`ReviewTab.view` is the `review`, or else a `Preview` that is only for reading. Code tools ask `view.sides()`, so they work in both. `Engine.landed` finds the commit that once left every file as the patch does. It explains old patches whose files changed again.

`ReviewTab._doing` names the running step from the click to the end of the chain: `check`, `update`, `test`, `apply`, `build`, `commit`, `push`. `_with_update_check` and `_test_first` stand before the apply. `_chain_end` closes every chain.

## Views

`MainWindow.stack` holds the patch tabs, the overview of Patch all, `RepositoriesView`, `BuildView` and `HistoryView`. `other_view()` is the one that is in front of the patches, and `shown_tab()` is `None` then, so a hotkey for a patch never reaches one that nobody sees. The history reads everything again each time it opens.

`ActionBar` holds the buttons and the numbers of a view. `spare` names the parts that a narrow window loses first. A number is a filter: `Row.marks` says which numbers count a repository.

`way_back` decides what closing a patch leads to. `ReviewTab.opened_from` is the view that opened it to be looked at. `_before` is the view that was in front when the first patch came, and it counts for the last one. Without both, the last patch closes the window.

## Side panels

There are three `SidePanels`, for the patches, the builds and the repositories, with the settings `side_panel`, `build_panel` and `repo_panel`. Each `ReviewTab` has its own `sidebar`, and `SidePanels` puts all of them in the same place: in the splitter of the tab, or in the stack of the one `FloatingPanel`. A drag never moves a docked panel to another window before the drop, because a widget loses the mouse then. `DragGhost` is a picture of it in the meantime. `Layout.hidden` is not saved.

Only the tab in front is laid out. `SidePanels` keeps the others in `_late` until they are shown. `DockGuides` stands on a picture of the area, so the editors below are not painted again with every step. `components.Pace` hands on one step per picture on the screen, because a mouse reports up to a thousand a second. The splitters use it too.

## Patch all

`MainWindow._batch` is the run: queue, running patches and results. `BatchView` only reads it. An `Entry` per patch and per build outlives the tab of the patch, so the overview is complete after the finished tabs close. Its tab is in the same `tab_bar`, but `tabs()`, `tab_count()` and `current_tab()` only know patches.

`_close_everything` closes the finished tabs and calls `settle`. When no build is left either, the overview is `over`. It counts down only if everything worked, nothing is open and somebody can see it.

## Hotkeys

`keys.GROUPS` is the list of all actions with their defaults, and the page in the settings shows it as it is. `KEYS` is one object that changes in place. A default such as `Alt+[Q]` names a place on the keyboard, and `keyboard.detect` tells which key is there. `Hotkeys.worked_out` puts the defaults and the choices of the user together, and a default gives way when a choice has the same keys.

`MainWindow.hotkeys_changed` runs after a change and when Windows switches the keyboard. `hints.hint` keeps the text and the action of a tooltip apart, so `refresh_hints` can write it again.

## State of the repositories

`Repos` has two facts per repository. `Look` comes from this computer: `commits.look` runs `git status`, and reads the commits only when `history_mark` or the answer of the server changed. `looks.Looks` keeps them between two starts, so a start needs no `git log` where nothing happened. `UpdateState` comes from the server and is shared with the patches. `state_of` drops it as soon as the branch is at another commit.

Nothing of this runs while another view is in front. What would have been read then is kept in `_missed`. Somebody who comes back within half a minute only gets that and what `history_mark` finds, otherwise everything is read again. A few lanes keep the number of Git processes small. The first forty repositories are read as fast as possible, the rest behind them in fewer lanes and with a low priority. A repository somebody clicks goes first.

With Windows, `Watcher` gives every repository a number that moves on with each change below its folder. A `Look` with the same number is still right, so coming back to the view starts nothing. Without a number, such as for a network drive, the repository is read as before.

`Wire` asks an HTTPS server with the protocol of Git and one open connection per server. `updates.check` uses it first and starts `git ls-remote` when `Wire` says `Unfit`. `Notifier` asks the repository with the oldest answer, one at a time, so the questions spread over the chosen minutes. Every answer goes through `news.Ledger`, whoever asked, so nothing is told twice.

Incoming commits are listed before they are pulled: the check downloads their objects without moving a ref, and `git log` starts at the commit the server named.

A `Pull` answers the questions of `schedule.may_start` like a patch tab, so both wait for each other. `commits.pull` checks again unless the last answer is young, then runs `updates.update`. A `Push` first runs `Engine.leaks_in_push`, and then sends the commit that was searched.

Changed files are a `Commit` with the ID `WORK`. `commits.details` and `commits.comparison` compare them with the last commit, so the pages need nothing of their own for them.

`Avatars` keeps the pictures in the folder `people` for a week. GitHub also answers for an address nobody has, so that answer is asked for once and everybody who gets the same one keeps the initials. The downloads run in a thread of their own that ends with the program, because a download cannot be stopped.

The rows only change their place when a round is through and the mouse is not over them.

`Tallies` keeps what each repository adds to the merged list of commits until it is read again, so a list from hundreds of repositories only merges sorted parts.

`excerpt.read` gets all changed lines of a commit with one `git diff`. `excerpt.built` makes one text of them and colors it in a helper process. `ChangeFeed` draws the names of the files over rows of that text.

## Favorites and projects

`Projects` has the favorites, the projects with their repositories, and the `Scope`, which is the part of the list that is shown. The window has one, so a filter is the same in every view. It is saved with `set_many` before it counts. `free_color` takes the next color of `theme.PROJECT_COLORS` that looks different from those in use.

`RepoPanel` is the side panel of `RepositoriesView` and `BuildView`. A view gives it `Row` objects in sections, `arranged` leaves out the closed ones, and `RepoList` only makes items for the rest. `Row.state` is the dot, and `RepoDelegate` decides what fits into a row: the name and what is up come first, then the projects, then the branch and quiet words.

## Study of a patch

`study` sorts the files, finds moved blocks and checks the rules. It runs in a helper process after the patch is on screen, and `ReviewStudy` puts the result into the file list and the editors. Every sign of a risk comes from the changed lines alone.

`Order`, `Rule` and `WordGroup` are what the user set. They load any saved value and fall back to the default for a wrong one. `triage.patterns` reads the file patterns of all three.

`protection` joins `leaks` and `words`. Both return `Leak` objects, so the question before a commit is the same. `words.Target` says what is known about a repository, and one that nobody could ask counts as public.

## Repositories of a patch

`Engine.detect` compares a patch with all repositories and sorts them by relevance. `ScanStrip` shows the first 20. `Store.repos` has the last used ones first, which decides between equals. `_missing_file` and `_foreign_file` rule most of them out without starting Git, so 50 take a quarter of a second.

## Jobs

Work runs in a `Job`, a thread with a cancel token. `Git.run` registers its process there, so cancelling ends it. `schedule.may_start` decides what may run together:

| Job | Waits for |
| --- | --- |
| Write | Scans, and every job on the same repository |
| Scan of all repositories | Writes, and its turn behind the patch in front |
| Check | Writes to the same repository |
| Pull | The same as a write, and a running Patch all in its repository |
| Build | Writes to the same repository. While it reads files, writes wait for it |

After a write, the other tabs of the repository check again. Review marks stay when every file is as reviewed or as an earlier patch from this window left it. Patch all runs one lane per repository, up to eight at a time.

Reads are cancelled when a tab closes. Writes are never cancelled, and the window waits for them.

## Secrets

`leaks.RULES` holds the known formats. `_likely` decides about values that only their name gives away. `Leak` has a masked value and a fingerprint, never the value itself.

`ReviewTab._after_secret_check` runs a search as a job and goes on when nothing is found or the user agrees. `Engine.leaks_in_commit` reads the diff against `HEAD`, `Engine.leaks_in_push` the patches of all commits the upstream lacks. `Engine.push` gets the commit that was searched and refuses any other.

## Builds

`Builds` is a queue that runs one build at a time, because each may use most of the memory. A `Setup` per repository is saved in the setting `builds`. Without one, `Builds.plan` has a proposal, which is the release build of the first solution that is no example and no library.

Every step has its own modes: `BUILD` for the button, `TEST` and `LATER` around a patch, and both again for a quick apply. `Setup.wanted` and `Builds.wants` resolve what is left open, from the quick apply to one patch to the settings `auto_test` and `auto_later`.

A report has the commit it was built from. `commits.written_since` looks at the time of every file that is changed or differs between that commit and the current one, so a commit of files that were built before is not newer. `Builds.newer` has the result.

`BuildView.build_all` starts every build of the view. Repositories that want new commits first wait in `_pull_first` until `Repos.pulled`.

A Python project is a `Solution` whose modes are its steps. `PythonBuilder` replaces the parts of `Builder` that are about MSBuild, `DotnetBuilder` those for the .NET SDK. Copy, memory limit, queue, reports and pages are the same. A command of the user is a mode too, `Name|$`.

`baseline` keeps the warnings of earlier builds beside their logs. A warning is new when none of them had it. Without an earlier build the changed lines of the patch decide.

`Builder.run` executes an `Order`:

1. Read the solution and pick the Visual Studio that has its toolsets.
2. For a test, bring the copy up to date. `Mirror` only writes files that differ, so MSBuild compiles only what changed.
3. Run MSBuild for each configuration, without a shell, in a `guard.Container`.
4. Run the program after the build. Not in a test.
5. Save the report and the log. Paths of the copy are replaced by the real ones.

`Container` is a Windows job object: memory limit, below normal priority, and all programs end with it. The limit is the chosen share of the memory, and at most what is free minus a reserve. `Builder._watch` looks four times a second and ends the build when it uses more, or when the free memory stays under the reserve. The first time, it starts again with one compiler. If that is not enough, the file the compiler named last is the cause, and `hazards` lists the tables that are likely behind it.

`testcopy.leads_outside` finds projects with files outside of the repository. A copy would miss them, so `_build_before_commit` builds the real folder between the apply and the commit.

`Builds.prepare` finds this out in the background when a patch is open, and `prepared` says whether it is through. Until then the buttons for a test are not there, and an apply waits.

`ProjectFile` changes a `.vcxproj` by splicing bytes, and `SharpProject` a `.csproj`, so everything else in it stays as it is. `Engine.patch_for` turns the changes into a patch for a normal tab.

## Programs and crashes

`Launcher` starts a program with its output in a file, so it goes on when the window closes. A native program for Windows runs under `debugger.py`, in a process of its own: a debugger sees the calls of a crash, and damaged debug information can only end the helper. It reads one line with the order and writes events as JSON. When its input ends, it lets the program go. For .NET and Python `crash` reads what the program wrote, and `windowslog` the event log.

**Try** is a test build with `Order.start`. The program runs in the copy, and FlowCodr itself gets a data folder of its own there.

`Investigation` runs one search. `bisection.Search` picks the commits, `pastcopy` checks them out into a folder with an index of its own, and the builds stand in the same queue as all others. The first failure is the one that is looked for. A commit that fails with another one is skipped.

## Self-update

`SelfUpdate` waits until the patch and everything that follows are done, then counts down. `start_setup` starts `Setup-Windows.cmd` in a console of its own when the window is closed, and the setup waits for the end of the process in `FLOWCODR_WAIT_FOR`. Only a program in the `runtime` folder of an installation does this.

## Names in the code

`symbols.CodeFile` masks comments and strings, then finds scopes and declarations by their shape. It needs no include paths, which a patch does not come with. `lookup.Workspace` answers from the files of the patch and, with `git grep`, from the rest of the repository. Candidates are ranked by class, scope, includes and distance.

## A window that never waits

- `lines.Lines` holds a side of a comparison as one text and a few arrays. With an object per line, Python's garbage collector stopped the window for a quarter of a second.
- `Store` keeps settings and repositories in the memory and looks at the file again after a few seconds.
- Tabs are built before their patches are checked. The other way round, both take several times as long.
- `_missing_file` and `_foreign_file` rule out a repository without starting Git. They may only say no when Git would.
- Comparisons run in helper processes, because a busy Python thread makes the window stutter. If they end, the same function runs in a thread.
- Pictures are read in the helper processes too. If one ends over a broken file, the window does not open that file again.
- Editors color only the lines on screen.
- `MainWindow.writer` saves settings and history on one thread.
- `engine.together` asks Git independent questions at the same time.
- Containers are added to their parent before they are filled, because Qt works out styles again whenever a widget moves.

## Themes

`theme.C` holds the colors in use, and `theme.use` swaps them. Widgets read `C` while they paint. Colors that are stored in text, such as syntax colors, are made for the dark theme and go through `theme.shown`. Labels with colors in their text are rewritten by `Appearance`.
