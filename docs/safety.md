# Safety

What FlowCodr checks, what it refuses, and what it never does.

## Applying

- Git applies the whole patch or nothing. There are no rejects, three-way merges, ignored whitespace or unsafe paths.
- A patch only counts as fitting when it applies forward and does not apply in reverse.
- Apply compares the patch, the files, the branch and the attributes with what you reviewed. If something differs, it stops and asks for a new review. The only exception is a file that an earlier patch from the same window left exactly like that.
- The original files are saved to a recovery ZIP first, and the result is compared byte for byte with the preview.
- Nothing is staged, and your other changes stay.

**Undo apply** works while every file is as the apply left it, nothing was committed or staged, and the branch is the same. If a file cannot be replaced, the ones done so far get the applied version back.

## Commit, push and update

- A commit contains the files of the patch only. Other staged work stays staged.
- You are asked first when a file had local changes before the patch, changed after the apply, or is ignored by Git.
- A push is a plain `git push` to the existing upstream. It is never forced.
- An update is a fast-forward to the commit you were shown. It is refused if it would replace a file you changed, an untracked or an ignored one.
- There is no reset, stash, merge, rebase or amend.
- New lines are searched for keys, passwords and your private words before a commit and before a push. If the search fails, you are asked as well. The push sends exactly the commit that was searched, or stops.
- A found value is never saved or written to the log. For ignored ones a SHA-256 fingerprint is kept.
- The server is asked for its branches and tags, for the repository of an open patch, for the saved ones while **Repositories** or **Builds** is on screen, and for notifications. HTTPS servers are asked directly, all others with `git ls-remote`. The sign-in comes from your Git credential helper, stays in the memory and only goes to the server it belongs to. New commits are downloaded without changing a branch. You can switch this off per repository.
- A pull is the same fast-forward, so own commits and changed files are never merged or replaced.

## Builds

- A test build runs in a copy in the data folder. The repository is only read for it.
- Nothing in a repository changes while a build reads it. An apply waits, and a build waits for an apply.
- Building runs the build steps of your projects, exactly as Visual Studio would. `dotnet test`, a Python test and your own commands run code of the project. Only build code you trust. A test build leaves out post-build events and your own program.
- **Try** runs the program of a patch with your rights. It starts from the copy, but it can still change files elsewhere.
- The Investigator checks older commits out into a folder of its own in the data folder, with an index of its own. Your branch, index and files are not touched.
- MSBuild and everything it starts run in one Windows job object with a memory limit and low priority. When the build ends or the app closes, all of them end. Visual Studio itself is not touched.
- Changed project settings go through a patch, so nothing is written without a review.
- A program started with **Run** or **Try** is no part of a build and has no memory limit. It goes on when FlowCodr closes. C++ programs are watched with the debugger interface of Windows until they end. For .NET, the event log is read after a crash. Debug information is only read from files on your computer. **Settings**, **Build**, **Crash catcher** switches it off.

## Self-update

After a patch for its own repository, an installed FlowCodr runs `Setup-Windows.cmd` of that folder, after a countdown that you can stop. It does not search for versions online. If a build of the repository failed after the patch, nothing is installed. **Settings**, **System**, **Self-update** switches it off.

## Names, comments and messages

- Looking up names only reads files. Nothing is compiled for it.
- Removing comments has to leave the same code, checked by two independent readers.
- Messages for Claude go to the clipboard when you click, and nowhere else. Paths are relative to the repository, and your home folder becomes `~`.
- The only connections are the update check, updates and pushes to your Git server, the question whether a repository is public, and the profile pictures from GitHub.
- The question whether a repository is public only comes up when there are private words for public repositories. It asks the server of the repository without a sign-in. The words themselves are never sent or logged. They only leave the settings in a file that you export.
- A build may load packages, because NuGet does that before a .NET project is compiled.
- For a picture, the mail address of a commit goes to GitHub. That only happens for commits that are on GitHub already, never for one you have not pushed, and never for repositories on another server. **Settings**, **General**, **Profile pictures** switches it off.

## Not supported

These are refused with a message:

- Combined merge diffs, patches that are not in Git format, patches without context lines, UTF-16 patches
- Submodule pointers, symlinks, junctions, hard links, sparse checkouts
- Renames that only change upper and lower case, file names Windows reserves, paths outside of the repository
- Files with external Git filters, such as Git LFS

## Limits

| What | Limit |
| --- | --- |
| Patch | 32 MiB, 2,000 files |
| One file / all files of a patch | 32 MiB / 256 MiB |
| Comparison as text | 2 MiB, 20,000 lines |
| Formatted Markdown | 512 KiB, 6,000 lines |
| Picture | 67 megapixels, shown with up to 4,096 pixels per side |
| Secret check of a push | 128 MiB of changes |
| Open patches, patches in a ZIP | 30 |
| Saved repositories | 1,000 |
| Applied patches in the history | 5,000 |
| Build reports per repository | 15 |
| Commits for the Investigator | 3,000 |
| Commit hooks / push | 300 / 180 seconds |

## What cannot be guaranteed

The app lock coordinates FlowCodr with itself. Another program can still write a file in the moment Git does. The check afterwards notices this, and the recovery ZIP has the original. FlowCodr then leaves the file alone, because it may hold newer work.

The secret check knows formats and typical names, the private words only what you entered. Together they miss passwords that look like ordinary words, values that are encoded or put together from parts, and secrets inside pictures and archives. A push from another program is not checked, and binary files are only searched before they are committed here.

A patch that fits and compiles can still be wrong. Review it.
