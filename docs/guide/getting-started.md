# Getting started with CS Powerhouse Hub

From download to your first service started from the page, in about ten minutes.
Each step says what you should see, so you know when something is wrong.

The pictures were taken with five made-up repositories, so yours will show your own.

## What you need

- Windows 10 or 11. No administrator rights are needed for the app itself.
- An internet connection while installing.
- Python 3.12 or later, and git. You do not have to check: the installer looks for both and offers to install them.
- Optional: the GitHub CLI (`gh`), only to list GitHub issues.

Linux and macOS: see [Linux and macOS](#linux-and-macos) at the end.

## 1. Download and extract

1. Download `cs-powerhouse-hub-<version>-windows.zip` from the [Releases page](https://github.com/CS-Powerhouse/cs-powerhouse-hub/releases).
2. Right-click the zip and choose **Extract All...**, then **Extract**.
3. Open the extracted folder. You should see `Install CS Powerhouse Hub.cmd` at its top.

Run the installer from the extracted folder, not from inside the zip.

## 2. Run the installer

Double-click **`Install CS Powerhouse Hub.cmd`**.

Windows may show a blue box that says **"Windows protected your PC"**.
That is because the installer is not code-signed, not because anything is wrong with it.

1. Click **More info**.
2. Click **Run anyway**.

Some machines show an "Open File - Security Warning" box instead. Click **Run**.

A console window opens and says `CS Powerhouse Hub: checking what this machine has.`

## 3. Let it fetch Python and git, if they are missing

For each one, the window says `found`, or asks first:

```
Python 3.12 or later was not found.
Install Python 3.12 or later now with winget? [Y/n]
```

- Press **Enter** (or **Y**) to install it with `winget`, Windows' own installer. Windows may ask you to allow it.
- Press **n** to install it yourself. The window shows the download page and offers to open it. Install from there, then double-click the installer again.
- Without `winget`, it shows the download page straight away.

Next it looks for the GitHub CLI (`gh`). That one is optional, and the default answer is no.

Nothing is installed without your yes.

## 4. The page opens

The installer then works for a minute or so. It:

- copies the program to `%LOCALAPPDATA%\Programs\CS Powerhouse Hub`,
- downloads its one dependency into a private Python environment,
- adds **CS Powerhouse Hub** to your Start menu,
- starts the app, and opens its page in your browser.

You should see a second console window that says `CS Powerhouse Hub is running. Open: http://...`.

**Keep that window open. Closing it stops the Hub.** Services you started from the page keep running.

The page opens on **Set up CS Powerhouse Hub**. Press **Get started**.

If the installer stops with a message, the message says what to do.
A failed install leaves any earlier install working.

## 5. Add the folder your repositories live in

1. Paste the folder that holds your repositories, for example `C:\code`. A path copied with quotes works.
2. Press **Add folder**.

You should see "Folder added and scanned", then a list of what was found.
Each repository shows its branch, its uncommitted files, and whether it is ahead of or behind its remote.

![Step 3 of the setup walkthrough: five repositories found, each with its branch, uncommitted files and whether it is ahead of or behind its remote](images/setup-found.png)

Repositories are found up to two folders below the one you add.
Press **Next**.

## 6. Declare a service

A service is a command a repository can run, such as a web server.
A repository declares it in a file named `.claude\launch.json` at its top.

1. Press **Declare a service** beside a repository that declares nothing yet.
2. The Hub suggests a command from what the repository holds. Change anything that is not right.
3. Check the file shown below the form. Nothing is written until you press the button.
4. Press **Write .claude/launch.json**.

![The declare form for notes-app: name web, program python, arguments server.py 5000, port 5000, and the exact launch.json it will write](images/setup-declare.png)

Name the real program (`node`, `python`), not `npm run dev`.
The Hub recognizes a running service by its command line.

You can skip this step and write the file yourself. The [README](../../README.md#declaring-a-service) shows the format.

## 7. Start it, then stop it

1. Press **Start** beside the service. Within a few seconds its status reads **Running**.
2. Press **Log** to see what it printed.
3. Press **Stop**. It ends, along with everything it started.

![The start-and-stop step: the web service in notes-app reads Running with a Stop button, the other two read Stopped](images/setup-start-stop.png)

What the other status words mean:

- **Port in use by another program**: something else holds that port, so Start is not offered.
- **Stopped on its own**: it exited without you asking. Read its Log.

If Start says a program "is not installed or not on PATH", install it or correct `runtimeExecutable`.

## 8. Sign in to GitHub (optional)

This step lets the Hub list each repository's open issues. Everything else works without it.

The step says whether `gh` is installed and signed in. To sign in, open a Command Prompt and run:

```
gh auth login
```

Then press **Check again**. Press **Finish** when you are done, signed in or not.

![The GitHub step: gh is installed but not signed in, with the gh auth login command and a Check again button](images/setup-github.png)

## 9. Day to day

Open **CS Powerhouse Hub** from the Start menu. Each start makes a new link, so an old bookmark does not work. A refresh does.

The Hub keeps your folders list, logs, tasks and ideas in one data folder, `%LOCALAPPDATA%\CS Powerhouse Hub` (or the one `CSP_HUB_DATA_DIR` names). **Run one Hub for each data folder**: two at once can overwrite each other's saved state.

The top of the page answers first: how many services are running, how many repositories have uncommitted work or are behind, and what needs attention. Each number opens the tab that lists it.

![The Services tab: two of three services running, each with its port, status and Stop or Start button](images/overview.png)

- **Services**: start, stop and read the log of every declared service. They are grouped Needs a look, Running and Stopped.
- **Repositories**: three views. **List** shows each repository's branch, uncommitted files, and commits ahead or behind; a blank cell is the usual state (on the main branch, nothing uncommitted, in step). Repositories with something to look at come first. **Changes** shows what changed since the last scan, and **Issues** the open GitHub issues. **Scan again** after you change something.
- **Tasks**: your open work, grouped by state. Type a title, pick a repository or none, and press **Add task**; **Add task** beside a repository does the same with it chosen. Open a task to rename it, change its state, set a due date (saved when you leave the box or press Enter), keep a checklist or remove it. **Ideas** is one box for a thought, with a button that makes a task of it. **Export tasks and ideas** saves a file, and **Import a file** adds what it holds that is not already there: it never adds twice and never writes over what you have. That file is your only copy besides the data folder.
- **Alerts**: everything that needs a look, worst first, each line saying what to do, with a number on the tab. A line leaves by itself once its cause is gone, after the next scan where it comes from one. Uncommitted or unpushed work appears after 14 quiet days.
- **Checks**: [exposed secrets](#exposed-secrets), leftover branches, documents that point at files that are gone, package versions that disagree, and ports claimed twice. A check with nothing wrong is one line you can open. A row with a small triangle opens to say why.
- **Search**: a list of six rows or more has a search box above it. Services and issues can also be narrowed to one repository, and **Clear filters** shows everything again.
- **Folders**: add or remove folders, and see when each answer was last read.

![The Repositories tab: the list of five repositories in mixed states, under column headings](images/repositories.png)

![The Tasks tab: open work grouped by state, what is waiting on you first, with each task's repository and due date where it has them](images/tasks.png)

![The Alerts tab: one line, for a repository with no remote, saying what is wrong and what to do](images/alerts.png)

**Help**, in the menu, opens the setup walkthrough again. In a wide window the menu runs down the left side, and **Collapse menu** at its foot shrinks it to icons.

The page follows your system's light or dark setting, and fits a phone-width window.

![The Services tab at phone width: a compact header and summary, and the services grouped by state with Stop or Start below each name](images/phone.png)

![The Repositories tab in the dark theme](images/dark.png)

### Exposed secrets

Each scan looks for secrets where they can leak, and lists them in **Alerts** and on the **Checks**
tab: the repository, file, line, kind, and for a `name=value` line the name. The value is never shown, saved or logged. The same goes for a key or password the Hub would otherwise show from
somewhere else, such as a repository's address or a service's launch command: it reads as `[hidden]` or `[key]`.
A service's own log file holds whatever the service prints; the page hides what it recognizes when it shows it.

**What it looks at**

- Files git tracks: the file as it is now, and the last commit's and the staged copy where they differ.
- Untracked files git does not ignore, one `git add .` from being committed.
- Ignored files are not opened. An ignored `.env` is where a secret belongs.

**What it finds**

- Keys with a published shape: Stripe live, AWS access key ID, GitHub, GitLab, Slack, Anthropic, OpenAI, Google,
  SendGrid, npm and PyPI.
- Private key blocks, PuTTY keys, and `.pfx`, `.p12`, `.jks` and `.keystore` files.
- In `.env` files, lines named as a password, secret, token or key, and addresses that carry a password.

Replace a found key first. Removing the line, or the file, leaves it in the repository's history.

**What it misses.** It prefers few false alarms to catching everything.

- **Older history is not searched.** A secret committed once and removed since is not reported.
- A password written into code, or into a YAML, JSON or other settings file, unless it has one of the shapes above.
- Keys of services not listed, Stripe test keys, and temporary AWS keys.
- Files whose name has `example`, `sample`, `template` or `dist` as a part; made-up values such as `changeme`.
- Binary files, submodules, and repositories nested inside another.
- A Google key inside a Firebase web or app configuration, where it is published on purpose.

A repository with files it could not read (over 5 MB, past 20,000 files, or 30 seconds) says so, and is never
counted as clear.

**A false alarm?** Write `hub:not-a-secret` on that line or the line above, usually in a comment, then press
**Scan again**. The Hub keeps no list of its own. A key store file cannot hold a comment: put `example` in its name.

## 10. Upgrade, or go back to an earlier version

1. Download the version you want from the [Releases page](https://github.com/CS-Powerhouse/cs-powerhouse-hub/releases) and extract it.
2. Close the Hub's console window.
3. Double-click `Install CS Powerhouse Hub.cmd` in the new folder.

It replaces the program and keeps your folders list, logs, tasks and ideas. Going back to 0.3.0 or earlier leaves tasks and ideas in the data folder, unshown. It says `upgraded from <old> to <new>`,
or `went back from <new> to <old>`. The installers of 0.1.2 and before say `upgraded` both ways.

An earlier version has none of the later fixes. To return, run the newest installer again.

## 11. Uninstall

1. Close the Hub's console window. Stop any services you started first, if you want them stopped.
2. Open a Command Prompt in the extracted download folder.
3. Run `"Install CS Powerhouse Hub.cmd" --uninstall`

It removes the program and the Start menu entry.
It leaves your folders list, logs, tasks and ideas in `%LOCALAPPDATA%\CS Powerhouse Hub`. Delete that folder too if you want them gone.

## Linux and macOS

The installer and starting or stopping services are Windows only.

- **Linux**: the page, the scan and the repository views work (checked in a clean container). Start is refused, because the Hub could not find the service again or stop it. Run it from the extracted folder with `python3 -m pip install -r requirements.txt`, then `python3 server.py --open`.
- **macOS**: not tried. The same commands should start the page. If you try it, an issue saying how it went is welcome.
