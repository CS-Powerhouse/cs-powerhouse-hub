# How CS Powerhouse Hub is built

For anyone reading or changing the code. It is a small Python program (the standard library plus one
dependency) that serves a page made of plain JavaScript modules; there is no build step.

## The shape of it

One request, end to end: the page asks `/api/state` every five seconds; `hub/http/routes.py` forwards
it to `HubApp`; `HubApp` asks `StateBuilder` to assemble the document from the stored scan and one look
at the machine's ports; the page paints it. Buttons go the other way, as `POST /api/...` calls that
`HubApp` carries out and refuses with a reason a person can act on.

| Package | Its one job |
|---|---|
| `hub/settings.py`, `hub/identity.py` | What one launch runs with (port, data folder, token), and what this edition is called. Read once, passed in. |
| `hub/datalock.py` | The lock each running copy holds on its data folder, which the installer looks for. |
| `hub/http/` | The HTTP surface: the launch's wiring (`server.py`), routes and static files (`routes.py`), the per-launch token (`token.py`). No operation's logic lives here. |
| `hub/app.py`, `hub/state.py` | `HubApp` is every operation the page can ask for; `StateBuilder` is the one document the page renders. |
| `hub/data/` | The documents kept in the data folder, each written whole so a crash leaves the previous copy. |
| `hub/scan/` | Finding repositories and reading them: git state, hygiene, documents that drifted, GitHub issue counts, what changed between scans. |
| `hub/services/` | Reading a repository's `.claude/launch.json`, writing its first one, re-reading a command that had something hidden (`runnable.py`), and asking the GitHub CLI. |
| `hub/process/` | Starting, stopping and recognizing the services: job objects, sockets, process ownership, logs. |
| `hub/exposed/` | Finding secrets where they can leak: the rules (`rules.py`), the bounded read of one repository (`finder.py`), and hiding a value in anything shown or saved (`redact.py`). A finding never carries the value. |
| `hub/checks/` | Checks across repositories: package pins, contested ports, test reports, when each answer was read, and the ranked alert list made from all of them, with the exposed secrets the scan found. |
| `hub/work/` | Tasks and ideas: the rules, the one SQLite file and its versions, and export and import. |
| `static/` | The page: `dom.js` builds elements, `render.js`, `checks.js` and `work-render.js` turn state into rows, `work.js` runs the Tasks tab, `app.js` wires them to the API. |

## Rules the code keeps

- **Nothing outside the machine's own state is assumed.** The program starts with an empty home
  folder and nothing installed beyond Python, git and its one dependency; a test starts it that way.
- **The edge is thin.** Files, processes, the clock and the network are touched in a few classes
  (`GitCommand`, `SocketProbe`, `ProcessProbe`, `JsonDocument`) and passed in, so the logic in the
  middle is tested with fakes.
- **Failures say what happened.** A scan that could not read something reports it as unread, never as
  "nothing found"; an operation that cannot be done raises `OperationRefused` with the reason.
- **Text from a repository never runs.** The page sets text with `textContent` only, links only
  `http` and `https` addresses, and is served with a policy that forbids inline script.

## Running the checks

The page's JavaScript tests need Node.js; without it they are skipped, and the test run says so. `requirements-dev.txt`
adds the pinned linter (`ruff`) and, for the release checks that are not part of the download, `playwright`.

```
python -m pip install -r requirements-dev.txt   # once: the app's dependency and the two tools
python -m unittest discover -s tests            # the Python tests, and the page's JavaScript tests under node
python scripts/quality/code_quality_ratchet.py  # lint findings and file sizes may only go down
git config core.hooksPath .githooks             # once per clone: runs both before every commit
```

The ratchet holds each file to its recorded count of linter findings (configured in `pyproject.toml`)
and to 600 lines. When you pay some down, `--tighten` records it; the baseline never goes up.

## Fuzz tests

`tests/test_fuzz_*.py` feed damaged and odd input to the readers, the request handler and Stop. Three modes
(Windows Command Prompt):

```
python -m unittest discover -s tests -p "test_fuzz_*.py"                 # fixed: seed 1, a fixed number of cases
python scripts\quality\fuzz.py --seed random --cases 5000                 # explore: a new seed, printed first
set FUZZ_SEED=12345&& set FUZZ_CASES=5000&& python -m unittest discover -s tests -p "test_fuzz_*.py"   # replay a run
```

A failure prints the seed, the case number, the input and one command that runs only that case. `FUZZ_CASES` is per
test. The commit hook clears these variables, so it always runs the fixed mode; close the window, or clear them with
`set FUZZ_SEED=` and `set FUZZ_CASES=`, when done. An input that finds a bug is added to `tests/test_hostile_input.py`
as a test of its own, because a seed stops reproducing it once the generator changes.
