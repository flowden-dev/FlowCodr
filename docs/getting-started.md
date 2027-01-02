# Getting started

## Install or update

Close FlowCodr and run `Setup-Windows.cmd`. It needs no administrator rights. Settings, repositories and history stay, also when you come from Patch2Repo.

When you apply patches to your own copy of this repository, FlowCodr does this by itself: it closes, runs the setup and opens again. **Settings**, **System**, **Self-update** switches that off.

## Set it up once

### Repositories

Click **Add repositories** and choose a repository, or a folder with several. From then on, FlowCodr finds the right one when you open a patch, and shows what is new in all of them. With many of them, [favorites and projects](user-guide.md#favorites-and-projects) keep the list short.

### What one click does

Open **Settings → Commit** and choose what follows an apply. Everything that writes to your Git history is off at first.

![The Commit page in the settings](images/settings.png)

### Builds

Open **Builds** at the bottom left. Every repository with a Visual Studio solution or a .NET project is listed with its release build. Choose another configuration beside **Build** if you need one, then click it.

![The setup of a build](images/build-setup.png)

Patches for these repositories are compiled before they are applied, and the real folder is built afterwards. **Setup** changes both for one repository, **Settings**, **Build** for all.

### Notifications

FlowCodr tells you in a corner of the screen when somebody pushes or a build fails. **Settings**, **Notifications** decides what is worth a message, how it sounds and how long it stays. Switch on **Keep running when closed** to hear of it without the window.

### Your own checks

Two pages of the settings are worth a look before the first patch. **Rules** marks code that is not written the way you like it. **Private words** stops names that must not get into a public repository.

## Stay up to date

FlowCodr opens with your repositories. The number in a row says how many commits are new on the server, and a click on it pulls them. **Pull all** does it for every repository. The numbers at the top right show where you have something to do, and the list in the middle who changed what.

## Handle a patch

![The three steps in the window](images/steps.png)

1. Go through the files with <kbd>↓</kbd> and through their changes with <kbd>→</kbd>, or click **Next change**, until every file has a green check.
2. Tick **Changes reviewed**.
3. Click the main button.

FlowCodr asks the server for new commits, compiles the patch in a copy, saves the original files, and applies. With the switches from above it also commits and pushes. The bar at the bottom shows the step that is running.

In a hurry, click the yellow **Patch all** and press <kbd>Enter</kbd>. Every open patch is tested, applied, committed and pushed without a review.

## When it does not continue

| What you see | What to do |
| --- | --- |
| A new interface | Click **Try** to start the program from the copy before you apply |
| Test failed | Click **Copy for Claude** and paste the message into your chat. **Apply anyway** skips the test |
| The patch does not fit | Click **Copy for Claude**, or **Update** if your branch is behind its server |
| No repository fits | Add the right one, or apply an earlier part of the change first |
| Several repositories fit | Pick one in the list |
| The repository has an update | **Update and apply** gets it first. **Apply only** leaves the commit to you |
| Not in sync | You and the server both have new commits. Pull in your Git program |
| It asks before committing | The patch touches files you had changed before. Your changes would be in the commit |
| The push fails | Your commit is safe. Publish the branch or pull, then click **Push** |
| You want the files back | Click **Undo apply** |

## Hotkeys worth learning

| Keys | Action |
| --- | --- |
| <kbd>↑</kbd> <kbd>↓</kbd> | File above and below |
| <kbd>←</kbd> <kbd>→</kbd> | Changes that are not on screen, a screen at a time |
| <kbd>F1</kbd> <kbd>F2</kbd> | Previous and next patch |
| <kbd>F3</kbd> | Patch all, or pull all repositories |
| <kbd>F4</kbd> | Apply, commit and push this patch |
| <kbd>F5</kbd> <kbd>F6</kbd> | Previous and next change |
| <kbd>F7</kbd> <kbd>F8</kbd> | Previous and next file |
| <kbd>F9</kbd> | Next line that breaks a rule |
| <kbd>F10</kbd> | Try the patch, or start the program |
| <kbd>Ctrl</kbd>+<kbd>&lt;</kbd> | Annotate. <kbd>Ctrl</kbd>+<kbd>`</kbd> on American keyboards |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd> | Copy the annotations |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>B</kbd> | Test the patch, or build |
| <kbd>Alt</kbd>+<kbd>A</kbd> | Repositories |
| <kbd>Alt</kbd>+<kbd>Q</kbd> <kbd>W</kbd> <kbd>E</kbd> | Patches, builds, history |
| <kbd>Alt</kbd>+<kbd>F</kbd> | Favorite |
| <kbd>Ctrl</kbd>+<kbd>Enter</kbd> | The main button |

**Settings**, **Hotkeys** has all of them and changes them. The [user guide](user-guide.md) covers the rest.
