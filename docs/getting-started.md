# Getting started

## Install or update

Close FlowCodr and run `Setup-Windows.cmd`. It needs no administrator rights. Settings, repositories and history stay, also when you come from Patch2Repo.

## Set it up once

### Repositories

Click **Add repository** and choose a folder. From then on, FlowCodr finds the right one when you open a patch.

### What one click does

Open **Settings → Commit** and choose what follows an apply. Everything that writes to your Git history is off at first.

![The Commit page in the settings](images/settings.png)

### Builds

Press <kbd>Ctrl</kbd>+<kbd>B</kbd>. Every repository with a Visual Studio solution is listed with a configuration that fits. Click **Build**, or change it under **Setup** first.

![The setup of a build](images/build-setup.png)

After the first build, patches for this repository are compiled before they are applied. Without a setup, the **Test build** button in a patch does the same once and keeps the proposal.

## Handle a patch

![The three steps in the window](images/steps.png)

1. Click **Next change** until every file has a green check.
2. Tick **Changes reviewed**.
3. Click the main button.

FlowCodr asks the server for new commits, compiles the patch in a copy, saves the original files, and applies. With the switches from above it also commits and pushes. The bar at the bottom shows the step that is running.

In a hurry, click the yellow **Patch all** and press <kbd>Enter</kbd>. Every open patch is tested, applied, committed and pushed without a review.

## When it does not continue

| What you see | What to do |
| --- | --- |
| Test build failed | Click **Copy for Claude** and paste the message into your chat. **Apply anyway** skips the test |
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
| <kbd>F1</kbd> <kbd>F2</kbd> | Previous and next patch |
| <kbd>F3</kbd> | Patch all |
| <kbd>F4</kbd> | Apply, commit and push this patch |
| <kbd>F5</kbd> <kbd>F6</kbd> | Previous and next change |
| <kbd>F7</kbd> <kbd>F8</kbd> | Previous and next file |
| <kbd>F9</kbd> | Test build, or build |
| <kbd>Ctrl</kbd>+<kbd>Enter</kbd> | The main button |

<kbd>Ctrl</kbd>+<kbd>F1</kbd> shows all of them. The [user guide](user-guide.md) covers the rest.
