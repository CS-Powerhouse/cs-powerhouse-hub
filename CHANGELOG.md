# Changelog

## 0.4.0 (early preview)

New

- Tasks: keep your open work in one place, tied to a repository or to none, with four states, an optional due date and a checklist. A repository shows its tasks beside it.
- Ideas: save a thought in one line and make a task of it later.
- Alerts: one list of everything that needs a look, worst first, each line saying what to do. A line leaves by itself once its cause is gone. The "need attention" count now counts these lines, so it may be higher than before, and the Checks tab no longer carries its own number.
- Exposed secrets: a scan names the repositories holding a key, private key or password that git tracks or would take on the next `git add .`, by file and line, never showing the value. The first scan after updating takes longer.
- Export your tasks and ideas to a file and import them again, without duplicates or overwriting.

Keys and passwords

- A key or password in a repository's address, a launch command, a package line, a link or a commit message is hidden before the Hub shows or saves it. Starting a service still runs the command as written.

Starting and stopping

- `python`, `node` or `npm` in a launch file now means the one on your PATH, not the Hub's own, and npm starts.
- A `.bat` or `.cmd` service gets its arguments exactly as written.
- Stop no longer ends a program that another service started, even when two repositories declare the same command. A program started by hand that could be either one's now reads as another program's and is left alone.
- Services are recognized on Windows in any language.
- If the Hub cannot record a service it has just started, it stops it again instead of leaving it running unseen.
- Two services whose names differ only by capitals are told apart.

Scanning

- Scanning a repository runs none of the programs its git settings name, and downloads nothing.
- A document with very long lines no longer stalls a scan, and links that lead outside the repository are not followed.

The page

- When a list redraws, the keyboard stays where it was.
- A second folder typed while the first is still being added is no longer wiped.

Installing

- A failed install no longer leaves a half-installed copy that blocks the next one.
- The installer now sees a running Hub even after a second one on the same data folder has been closed.
- The one library it installs is fixed to an exact version.

## 0.3.0 (early preview)

New look

- In a wide window the menu runs down the left side and can shrink to icons; narrower, the tabs run across the top.
- Each tab opens with one heading line that holds its views and buttons.
- What needs a look comes first: services are grouped Needs a look, Running and Stopped, and repositories with something to say lead the list.
- Hygiene and package rows open to say why. Long names wrap.
- Any list of six rows or more can be searched, and services and issues narrowed to one repository.

Checks

- Repository hygiene names merged branches never deleted and a stale stash, so the number needing attention may rise after you update.
- A link to a section that is no longer there is named.
- A scan no longer follows a Windows folder link, which could list a repository twice or bring in outside ones.
- A quoted phrase such as "coming soon", or a case being described, is no longer named as a promise.
- The month before a "not built yet" line is named now counts from when git says the line was written, so a fresh clone no longer starts it again.

Starting and stopping

- Stop leaves alone a program it cannot identify, including one that has taken over a finished service's process number, and `app.py` no longer claims `myapp.py`.
- Stop also ends a helper a service starts the moment it opens.
- A service that ended by itself reads "Stopped on its own", one with no port no longer reads "Running" after it has ended, and reopening the Hub no longer reads your own service as another program.
- An argument with quotes inside it is no longer split in two, and starting a program that is not installed says so.

Sturdiness

- Damaged data or project files no longer stop the dashboard, and a malformed request is answered instead of failing.
- An answer the page cannot read, such as one cut short by a restart, is said in plain words.
- The installer refuses to go on when it cannot read whether the Hub is running, instead of taking it as stopped.
- Installs sturdykit 0.1.2, up from 0.1.1.

## 0.2.0 (early preview)

- Repositories has three views: the list, what changed, and the open GitHub issues. The list has column headings, and a row has words only for what is unusual.
- The issues view names a repository it could not read, and no longer asks for a refresh when there are simply no open issues.
- A check with nothing wrong is one line; the Checks tab shows how many faults there are.
- Services has column headings.
- On a phone the header is compact, without the description, so the content starts near the top.
- Going back to an earlier version is supported and tested: run that version's installer over this one. Your folders and services stay, and the installer says which way it went.
- A service started as `python -m <module>` outside the Hub is recognized. One started through a module many projects share (`flask`, `http.server`) no longer counts as yours on that alone, so Stop cannot end another project's server.
- When Windows does not answer a question about running programs, a service keeps its last known state instead of reading as stopped.
- A git or `gh` command that runs past its time limit is ended with everything it started, so a scan cannot hang on it.
- Writing a repository's first `launch.json` refuses a `.claude` folder that is a link to somewhere else.
- The summary says all is clear only for what was checked.
- Uninstalling works on a machine that no longer has git.

## 0.1.2 (early preview)

- A service that is running no longer shows as down on a machine that sends web traffic through a proxy.
- Paging back through a long service log no longer cuts a line in two and drops its second half.
- Two services whose names differ only in punctuation (`shop::web-api` and `shop-web::api`) each get their own log; before, they wrote into one file. Logs from 0.1.1 are moved to the new names the next time each service starts.

## 0.1.1 (early preview)

- The "GitHub issues" link in the README opens this repository's issues; before, it led to a page that does not exist.
- The license names the company that owns the app as its copyright holder.

## 0.1.0 (early preview)

The first public release.

- Start and stop the dev services your repositories declare, and read their logs.
- See every git repository's branch, uncommitted files and how far it is ahead or behind.
- Checks for repository hygiene, document drift, package pins that disagree and contested ports.
- Open GitHub issues and pull requests per repository.
- A setup walkthrough on first run, and an installer that offers Python and git if they are missing.
- Windows only. The dashboard also runs on Linux, but starting and stopping services does not. macOS is untested.
- The version is shown beside the name at the top of the page, and `python server.py --version` prints it.
