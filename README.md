# CS Powerhouse Hub

**Start and stop the dev services on your Windows machine, and see every git repository's state, in one page.**

Works on its own: it does not need CS Powerhouse or any other app installed. It needs Python 3.12
or later and git, and the installer offers to fetch them for you; the GitHub issues view also uses
the GitHub CLI (`gh`) when it is signed in, which is optional. [What it needs](#what-it-needs) lists
everything.

Screenshots and the download are on [its home page](https://tools.belchamber.us/cs-powerhouse-hub/).

> **Early preview, and a free utility provided as is, with no warranty** (see the [license](LICENSE)).
> Its developer tested it on Windows 11. The dashboard was also checked on Linux in a headless
> container, where starting and stopping services is not available. macOS has not been tried, and
> an issue saying how it went is welcome. Expect rough edges, and report problems as
> [GitHub issues](https://github.com/CS-Powerhouse/cs-powerhouse-hub/issues/new/choose).

## What it looks like

Taken with five made-up repositories. The [getting-started guide](docs/guide/getting-started.md) has a picture of every setup step.

![The Services tab: two of three services running, each with its port, status and a Stop or Start button, under a summary of services, repositories and what needs attention](docs/guide/images/overview.png)

![The Repositories tab in the dark theme: five repositories on main or a feature branch, clean or with uncommitted files, in step with, ahead of or behind their remotes](docs/guide/images/dark.png)

![The setup walkthrough's first look at a folder: five repositories found, each with its branch, uncommitted files and remote state](docs/guide/images/setup-found.png)

![The setup walkthrough's start-and-stop step: a service just started reads Running, the other two read Stopped](docs/guide/images/setup-start-stop.png)

## What it needs

| Need | Detail | If it is missing |
|---|---|---|
| Windows 10 or 11 | Process control uses job objects, `netstat` and PowerShell, all part of Windows. | Not supported elsewhere (see "Windows only"). |
| Python 3.12 or later | Runs the app and builds its private environment (`venv` and `pip` come with the python.org installer). | The installer offers `winget install Python.Python.3.12`, or shows the download page. |
| git | On `PATH`: the scan reads each repository with it, and the install fetches the dependency with it. | The installer offers `winget install Git.Git`, or shows the download page. |
| `winget` | Optional: only for the installer's offers above (it ships with current Windows 10 and 11). | The installer shows the download pages instead. |
| `sturdykit` 0.1.0 | The one Python package it needs, pinned in `requirements.txt`, standard library only, MIT licensed. | Installed for you, into the private environment. |
| GitHub CLI (`gh`) | Optional: only the GitHub issues view, and only when signed in (`gh auth login`). | The rest works without it. |
| Internet, at install time only | `github.com` (the dependency, through git) and `pypi.org` (pip's build tool). Behind a proxy or firewall, allow both. | The installer stops with a message naming both, and changes nothing. |
| Port `8765` | On `127.0.0.1` only. `--port N` moves it. Nothing else is opened. | Start says which program holds it. |
| Node.js | Only to run the page's own tests when changing the code. | Those tests are skipped. |

A service you start from the page needs whatever its own repository's command needs (Node, Python, ...);
the Hub does not install those.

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

Download `cs-powerhouse-hub-<version>-windows.zip` from the [Releases page](https://github.com/CS-Powerhouse/cs-powerhouse-hub/releases), extract it, and double-click **`Install CS Powerhouse Hub.cmd`**. It does the rest:

1. It checks for Python 3.12 or later and for git. If one is missing it says so and offers to install
   it with Windows' own `winget`, asking you first in the window; if you decline, or `winget` is not
   there, it prints the download page (and offers to open it) and tells you to run the installer again.
2. It copies the program to `%LOCALAPPDATA%\Programs\CS Powerhouse Hub`, makes a private Python
   environment beside it and downloads the one dependency into that (from `github.com`, with git).
3. It adds **CS Powerhouse Hub** to your Start menu, starts the app and opens its page, which walks you
   through choosing a folder of repositories and starting a first service. Every step after the first
   three can be skipped, and Help on the page reopens the walkthrough.

The GitHub CLI is offered, never required. Run the installer again to upgrade: it replaces the program
and keeps your data folder. `--target FOLDER` installs elsewhere; `--uninstall` (with
`python scripts\install\install.py`) removes the program and the shortcut and leaves your data
folder alone. It needs a connection to the internet to fetch the dependency, from `github.com` and `pypi.org`.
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
