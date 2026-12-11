# Getting started with CS Powerhouse Hub

About ten minutes, from nothing installed to a service started from the page. Each step says
what you should see, so you know when something is wrong. The installer and the page both walk you
through it; this guide is the same path with what to expect at each step.

## 1. What you need

- Windows 10 or 11.
- **Python 3.12 or later** and **git**. You do not have to check: the installer does, and offers to
  install what is missing (see step 2). To check yourself, run `python --version` and `git --version`
  in a Command Prompt.
- An internet connection for the install (it downloads one small package).
- Optional: the GitHub CLI (`gh`), only to read GitHub issues. You can skip it.

## 2. Install

Unpack the download, open the folder, and double-click `Install CS Powerhouse Hub.cmd`.

You should see a console window. If Python 3.12 or later or git is missing, it says which, and asks
"Install it now with winget? (Y/N)". Answer **Y** and Windows installs it (a permission prompt from
Windows may appear). Answer **N**, or if `winget` is not on your machine, it opens the download page;
install from there, then double-click the installer again. Nothing is installed without your yes.

Then it runs for a minute or so, adds **CS Powerhouse Hub** to your Start menu, starts the app and
opens your browser on its page. If it stops with a message, the message says what to do: stop a copy
that is running, or choose another folder with `--target`. A failed install leaves any earlier
install working. Running the installer again later upgrades the program and keeps your data.

## 3. The first start, and starting it later

The installer has already started it: you should see a console window that says
`CS Powerhouse Hub is running. Open: http://...`, and your browser open on the page, which begins
**Set up CS Powerhouse Hub**. **Keep the console window open: closing it stops the Hub.**
(Services you started from the page keep running.)

To start it another day, open **CS Powerhouse Hub** from the Start menu. A refresh of the page keeps
working, but an old bookmark does not, because each start makes a new link. If the window closes at
once or shows a message about a port or a data folder, the message says how to fix it.

## 4. Add the folder your projects live in

The setup page's second step asks for it. Type or paste the folder that holds your repositories (for
example `C:\code`; a path copied with quotes works) and press **Add folder**.

You should see "Folder added and scanned", then a list of what was found. Repositories are found up to
two folders below the one you add. A folder with no repositories says so. You can add more folders
later on the **Folders** tab, and **Help** at the top of the page opens the setup again.

## 5. Look around

- **Repositories**: each repository's branch, uncommitted files, and commits ahead of or behind its remote.
- **Checks**: leftover branches, documents that point at files that are gone, package versions that
  disagree between projects, and ports claimed twice.
- Press **Scan again** (Repositories tab) after you change something; the page also refreshes by itself every few seconds.

## 6. Declare a service, then start and stop it

A service is a command a repository can run, such as a web server. The setup page's fourth step shows
the shape below and, for a repository that declares nothing, offers to write the file: it suggests a
command from what the repository holds, shows the whole file, and writes it only when you press the
button. You can skip the step and write the file yourself. A repository declares a service in a file
named `.claude\launch.json` at its top:

```json
{
  "version": "0.0.1",
  "configurations": [
    { "name": "web", "runtimeExecutable": "node", "runtimeArgs": ["server.js"], "port": 3000 }
  ]
}
```

Name the real program in `runtimeExecutable` (not `npm run dev`). If you wrote the file yourself, save
it and press **Scan again**.

On the **Services** tab you should see a row `web  <repository>  port 3000  Stopped`, with **Start**
and **Log** buttons. Until a repository declares one, that tab says "No services declared yet".

- **Start** runs exactly that command, as you. The status changes to **Running** within a few seconds.
- **Log** shows what it printed.
- **Stop** ends it and everything it started.

What the status words mean: **Port in use by another program** means something else already holds
that port, so Start is not offered. **Stopped on its own** means it exited without you asking; read
its Log. If Start says a program "is not installed or not on PATH", install it or correct
`runtimeExecutable`.

## 7. GitHub issues (optional)

The setup page's last step says whether the GitHub CLI is installed and signed in. If it is not, it
tells you to run `gh auth login` in a Command Prompt (install `gh` from https://cli.github.com/
first, or let the installer offer it). Skipping it changes nothing else.

Afterward, on the **Repositories** tab, press **Refresh GitHub issues**. If `gh` is missing or you are
not signed in, the notice says so and names the repositories it could not read.

## 8. Remove it

Run `python scripts\install\install.py --uninstall` from the unpacked download (stop the Hub
first). It removes the program and the Start menu entry, and leaves your folders list and logs in
`%LOCALAPPDATA%\CS Powerhouse Hub`; delete that folder too if you want them gone.
