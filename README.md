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

![The Repositories tab in the dark theme: five repositories under column headings, with words only for a feature branch, uncommitted files or commits ahead of or behind a remote](docs/guide/images/dark.png)

![The setup walkthrough's first look at a folder: five repositories found, each with its branch, uncommitted files and remote state](docs/guide/images/setup-found.png)

![The setup walkthrough's start-and-stop step: a service just started reads Running, the other two read Stopped](docs/guide/images/setup-start-stop.png)

## What it needs

| Need | Detail | If it is missing |
|---|---|---|
| Windows 10 or 11 | Process control uses job objects, `netstat` and PowerShell, all part of Windows. | Not supported elsewhere (see "Windows only"). |
| Python 3.12 or later | Runs the app and builds its private environment (`venv` and `pip` come with the python.org installer). | The installer offers `winget install Python.Python.3.12`, or shows the download page. |
| git | On `PATH`: the scan reads each repository with it, and the install fetches the dependency with it. | The installer offers `winget install Git.Git`, or shows the download page. |
| `winget` | Optional: only for the installer's offers above (it ships with current Windows 10 and 11). | The installer shows the download pages instead. |
| `sturdykit` 0.1.2 | The one Python package it needs, pinned in `requirements.txt`, standard library only, MIT licensed. | Installed for you, into the private environment. |
| GitHub CLI (`gh`) | Optional: only the GitHub issues view, and only when signed in (`gh auth login`). | The rest works without it. |
| Internet, at install time only | `github.com` (the dependency, through git) and `pypi.org` (pip's build tool). Behind a proxy or firewall, allow both. | The installer stops with a message naming both, and changes nothing. |
| Port `8765` | On `127.0.0.1` only. `--port N` moves it. Nothing else is opened. | The app says it could not listen on that port, and how to use another. |
| Node.js | Only to run the page's own tests when changing the code. | Those tests are skipped. |

A service you start from the page needs whatever its own repository's command needs (Node, Python, ...);
the Hub does not install those.

## What it does

- **Services.** Every repository that declares its dev servers in `.claude/launch.json` gets a row:
  start, stop, read its log, and see whether its port is free, held by it, or held by something else.
  A service started here is kept in a Windows job object, so stopping it stops everything it started.
- **Repositories.** Each scan folder is walked two levels down. Every repository shows its branch,
  uncommitted files, and commits ahead of and behind its remote.
- **Repository hygiene.** Merged branches never deleted, a detached HEAD, a stale stash.
- **What changed.** What moved between the last two scans.
- **GitHub issues.** Open issues for each repository on github.com, refreshed when you ask.
- **Tasks and ideas.** A task belongs to a repository or to none, shows beside that repository, and is open,
  waiting on you, on hold or done, with an optional due date and checklist. An idea is one line you can save and later
  make into a task. Both export to a file and import back; an import only adds what is not already there.
- **Alerts.** One list of what needs a look, worst first, each line saying what to do: services that crashed or
  lost their port, failing tests, contested ports, hygiene findings, documents that drifted and pins that disagree.
  Uncommitted or unpushed work is listed after 14 quiet days. A line leaves when its cause does; nobody ticks it off.
- **Exposed secrets.** After a scan, which repositories hold a secret where it can leak: in a file git
  tracks, or an untracked one it does not ignore. By name only: file, line, kind and variable, never the value.
  [What it looks at and what it misses](docs/guide/getting-started.md#exposed-secrets).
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

The GitHub CLI is offered, never required. From a Command Prompt in the extracted folder,
`"Install CS Powerhouse Hub.cmd" --target FOLDER` installs elsewhere, and
`"Install CS Powerhouse Hub.cmd" --uninstall` removes the program and the shortcut and leaves your data folder alone.
`THIRD_PARTY_NOTICES.txt` in the package lists every package it installs and that package's license.

### Upgrading, and going back to an earlier version

Every version stays on the [Releases page](https://github.com/CS-Powerhouse/cs-powerhouse-hub/releases). To move to
another one, newer or older, close the Hub, download that version's zip, extract it and double-click its installer. It
replaces the program and keeps your data folder, and there is no need to uninstall first. An older version has none
of the later fixes, so use one to get past a problem, and [report the problem](https://github.com/CS-Powerhouse/cs-powerhouse-hub/issues/new/choose).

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

What it keeps (the scan folders, the last two scans, the last issue counts, which services it started,
their logs, and your tasks and ideas in `work.sqlite3`) is in `%LOCALAPPDATA%\CS Powerhouse Hub`, or the folder named by `CSP_HUB_DATA_DIR`. The app writes one
file anywhere else: a repository's `.claude/launch.json`, when you press the button that shows it to you first.
The installer adds the program folder and the Start menu entry. The app sends nothing anywhere except the
`gh` calls you ask for; a service you start does whatever its own command does.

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

Name the real program, not `npm run dev`. A service is recognized when the page started
the very program that holds its port. Started some other way, or by a script that hands over to another program,
it is recognized only when the program on its port shows whose it is, by one of these on its command line:

- the repository's own folder;
- a file path or `app.main:app` style name from `runtimeArgs`;
- the module after `python -m`, unless many projects start the same one (`flask`, `http.server`, `uvicorn`);
- the declared program itself, unless it is a general one (`node`, `python`, `npm`).

Otherwise it reads "Port in use by another program", and the Hub will not stop it.

Start runs exactly the command a repository declares, as you. Add only folders whose
repositories you trust, as you would before running their code yourself.

## Windows only

Process control uses Windows job objects, `netstat` and PowerShell. Other systems are not supported.
On Linux the page, the scan and the repository views work (checked headless in a clean container), but
Start is refused, because the Hub could not find a service again or stop it. macOS is untested.

## Reading the code

[docs/guide/how-it-is-built.md](docs/guide/how-it-is-built.md) maps the packages, says what each one is for and how to run the tests and the quality check before a change. The design-system page shows what the page is drawn with.
