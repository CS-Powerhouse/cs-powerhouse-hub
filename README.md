# CS Powerhouse Hub

**Start and stop the dev services on your Windows machine, and see every git repository's state, in one page.**

Works on its own: it does not need CS Powerhouse or any other app installed. It needs Python 3.12
or later and git, and the installer offers to fetch them for you; the GitHub issues view also uses
the GitHub CLI (`gh`) when it is signed in, which is optional.

> **Early preview.** Windows only so far; the dashboard has also been checked on Linux in a headless
> container, but starting and stopping services is not available there. Tested on a small number of
> machines, so expect rough edges. It comes with no warranty, as the [license](LICENSE) says. Problems
> are welcome as [GitHub issues](../../issues/new/choose).

## What it looks like

Taken with two throwaway repositories made for the picture.

![The setup walkthrough listing the two repositories it found](docs/guide/images/setup-walkthrough.png)

![A service started from the page](docs/guide/images/start-and-stop.png)

![The dashboard's repositories tab, with what changed since the last scan](docs/guide/images/repositories.png)

## What it does

- **Services.** Every repository that declares its dev servers in `.claude/launch.json` gets a row:
  start, stop, read its log, and see whether its port is free, held by it, or held by something else.
  A service started here is kept in a Windows job object, so stopping it stops everything it started.
- **Repositories.** Each scan folder is walked two levels down. Every repository shows its branch,
  uncommitted files, commits ahead of and behind its remote, and when it last changed.
- **Repository hygiene.** Merged branches never deleted, a detached HEAD, a stale stash.
- **What changed.** What moved between the last two scans.
- **GitHub issues.** Open issues and pull requests for each repository on github.com, refreshed when you ask.
- **Doc drift.** A document that links to a file no longer there, points at a section another
  document lost, or has said "not built yet" for over a month.
- **Package pins that disagree.** One package pinned at different versions across repositories
  (`requirements*.txt`, `pyproject.toml`, `package.json`).
- **Contested ports.** One port declared by more than one service.
- **Test results.** Each repository's latest JUnit report, if its test run writes one to
  `<data folder>\test-results\<repository>\<suite>.xml`.
- **Last checked.** When each answer on the page was last read.

## Installing it

**New here?** [docs/guide/getting-started.md](docs/guide/getting-started.md) walks the first ten minutes
and says what you should see at each step.

Unpack the download and double-click **`Install CS Powerhouse Hub.cmd`**. It does the rest:

1. It checks for Python 3.12 or later and for git. If one is missing it says so and offers to install
   it with Windows' own `winget`, asking you first in the window; if you decline, or `winget` is not
   there, it prints the download page (and offers to open it) and tells you to run the installer again.
2. It copies the program to `%LOCALAPPDATA%\Programs\CS Powerhouse Hub`, makes a private Python
   environment beside it and downloads the one dependency into that.
3. It adds **CS Powerhouse Hub** to your Start menu, starts the app and opens its page, which walks you
   through choosing a folder of repositories and starting a first service. Every step after the first
   three can be skipped, and Help on the page reopens the walkthrough.

The GitHub CLI is offered, never required. Run the installer again to upgrade: it replaces the program
and keeps your data folder. `--target FOLDER` installs elsewhere; `--uninstall` (with
`python scripts\install\install.py`) removes the program and the shortcut and leaves your data
folder alone. It needs a connection to the internet to fetch the dependency.
`THIRD_PARTY_NOTICES.txt` in the package lists every package it installs and that package's license.

## Running it

From a checkout, without installing:

```
python -m pip install -r requirements.txt
python server.py --open
```

It listens on `127.0.0.1:8765` (`--port N` to change it, `--port 0` for any free port) and opens the
page with a link carrying a token made for this launch. The link is shown on the console and is not
saved to disk, and the page keeps the token for its tab, so a refresh works but a bookmark of the
address alone does not (start it again for a fresh link). The API answers only the page holding that
token, only on this machine's own address, which keeps other programs and other websites out. It
does not guard against a program running as you that can read your screen or your browser's memory.
`--no-token` turns the token off; do that only on a machine nobody else uses.

What it keeps (the scan folders, the last two scans, service logs) is in
`%LOCALAPPDATA%\CS Powerhouse Hub`, or the folder named by `CSP_HUB_DATA_DIR`. Nothing else on the
machine is written to, and nothing leaves it except the `gh` call you ask for.

The design-system page (`/design-system`, linked from the page's header) shows every color, size and
component the page is drawn with. Set `DESIGN_SYSTEM_PAGE=off` to stop serving it and drop the link;
it is on when unset, and any value other than on/off, true/false, 1/0 or yes/no stops the launch.

## Declaring a service

```json
{
  "version": "0.0.1",
  "configurations": [
    { "name": "web", "runtimeExecutable": "node", "runtimeArgs": ["server.js"], "port": 3000 }
  ]
}
```

Name the real program, not `npm run dev`: a service started some other way is recognized as its own
only when its command line names the declared program or a file path from `runtimeArgs`. `npm` could
be any npm process, so a service declared through it always reads as "occupied" when it runs.

Start runs exactly the command a repository declares, as you. Add only folders whose
repositories you trust, as you would before running their code yourself.

## Windows only

Process control uses Windows job objects, `netstat` and PowerShell. Other systems are not supported.
On Linux the page, the scan and the repository views work (checked headless in a clean container), but
Start is refused, because the Hub could not find a service again or stop it. macOS is untested.

## Reading the code

[docs/guide/how-it-is-built.md](docs/guide/how-it-is-built.md) maps the packages, says what each one is for and how to run the tests and the quality check before a change. The design-system page shows what the page is drawn with.
