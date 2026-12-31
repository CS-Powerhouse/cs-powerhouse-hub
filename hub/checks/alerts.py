"""One ranked list of what needs a look, read from what the other checks already found.

Nothing here is stored and nothing is ticked off: the list is built again from each state,
so a line leaves when its cause does. Each line says what is wrong and what to do.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass
from typing import Any

from hub.exposed.finder import COMMITTED, STAGED, TRACKED, UNTRACKED

#: Worst first. Within one rank, lines read in the order of their subject.
EXPOSED, BROKEN, FAILING, AT_RISK, UNTIDY = 0, 1, 2, 3, 4
_TONES = {EXPOSED: "failure", BROKEN: "failure", FAILING: "failure", AT_RISK: "notice", UNTIDY: "notice"}

#: For each repository finding the scan can raise: its rank and what to do about it.
_HYGIENE = {
    "unreadable": (BROKEN, "Fix what stops git reading it, then press Scan again."),
    "uncommitted": (AT_RISK, "Commit the work, or discard it."),
    "unpushed": (AT_RISK, "Push the branch."),
    "no-remote": (AT_RISK, "Add a remote and push, so the work is not only on this machine."),
    "no-upstream": (AT_RISK, "Push the branch with `git push -u`."),
    "off-trunk": (UNTIDY, "Finish the branch and merge it, or switch back to the main branch."),
    "merged-branch": (UNTIDY, "Delete the merged branches."),
    "stale-stash": (UNTIDY, "Apply or drop the stash."),
    "leftovers-unread": (UNTIDY, "Press Scan again."),
    "worktree-ignore-missing": (UNTIDY, "Add the worktree folder to `.gitignore`."),
    "scripts-unindexed": (UNTIDY, "List the script in the scripts index."),
}
_HYGIENE_OTHER = (UNTIDY, "Open Checks to see why.")
#: For each document finding: the words around its detail (often only a path or a phrase), and what to do.
_DRIFT = {
    "broken-link": ("links to {}, which is not there", "Fix or remove the link."),
    "aged-promise": ('still says "{}"', "Build it, or take the sentence out."),
    "moved-section": ("points at a section that is not there: {}", "Point at the section's new name."),
    "not-read": ("not checked in full: {}", "Trim the documents; they are too many or too large to check."),
}

#: For each place a secret sits: its rank, the words for it, and what to do. A tracked one is the worse.
_REPLACE = ("Replace the key or password first: removing the line does not remove it from history. "
            "Then take it out and commit.")
_SECRET_WHERE = {
    TRACKED: (EXPOSED, "tracked by git", _REPLACE),
    STAGED: (EXPOSED, "staged for the next commit", _REPLACE),
    COMMITTED: (EXPOSED, "in the last commit, though the file here no longer has it", _REPLACE),
    UNTRACKED: (AT_RISK, "untracked, one `git add .` from being committed",
                "Add the file to `.gitignore` or take the value out before the next commit. "
                "If it was ever committed or shared, replace it."),
}


@dataclass(frozen=True)
class Alert:
    rank: int
    about: str
    what: str
    action: str
    tab: str

    def to_record(self) -> dict[str, Any]:
        return {**asdict(self), "tone": _TONES[self.rank]}


def alert_list(state: dict[str, Any]) -> list[dict[str, Any]]:
    found = [*_secrets(state), *_work(state), *_services(state), *_tests(state), *_hygiene(state), *_ports(state),
             *_drift(state), *_packages(state), *_issues(state)]
    return [alert.to_record() for alert in sorted(found, key=lambda alert: (alert.rank, alert.about.lower(), alert.what))]


def _secrets(state: dict[str, Any]) -> Iterator[Alert]:
    report = state.get("secrets") or {}
    for row in report.get("rows") or []:
        for finding in row["findings"]:
            rank, where, action = _SECRET_WHERE.get(finding["where"], _SECRET_WHERE[TRACKED])
            line = f":{finding['line']}" if finding["line"] else ""
            variable = f" (`{finding['variable']}`)" if finding["variable"] else ""
            yield Alert(rank, f"{row['name']}: {finding['path']}{line}", f"{finding['kind']}{variable}, {where}",
                        action, "checks")
        if row["more"]:
            yield Alert(EXPOSED, row["name"], f"{row['more']} more exposed secrets not listed",
                        "Fix the ones listed, then press Scan again.", "checks")
        if row["unread"]:
            yield Alert(UNTIDY, row["name"], f"not all looked at for secrets: {row['unread']}",
                        "Do not take this repository as clear of secrets.", "checks")
    if report.get("not_looked"):
        count = report["not_looked"]
        yield Alert(UNTIDY, "Exposed secrets", f"{count} repositor{'ies' if count != 1 else 'y'} not looked at yet",
                    "Press Scan again.", "repositories")


def _work(state: dict[str, Any]) -> Iterator[Alert]:
    if state.get("work_error"):
        yield Alert(BROKEN, "Tasks and ideas", state["work_error"],
                    "Close the app, move that file somewhere safe, and start again; or update the app.", "tasks")


def _services(state: dict[str, Any]) -> Iterator[Alert]:
    for service in state["services"]:
        about = f"{service.get('project')}: {service.get('name')}"
        if service["state"] == "crashed":
            yield Alert(BROKEN, about, "stopped on its own", "Read its log, then press Start.", "services")
        elif service["state"] == "occupied":
            yield Alert(BROKEN, about, f"port {service.get('port')} is held by another program",
                        "Close that program, or give the service another port in `.claude/launch.json`.", "services")


def _tests(state: dict[str, Any]) -> Iterator[Alert]:
    for suite in state["test_results"]["suites"]:
        if suite["failed"] or suite["error"]:
            what = suite["error"] or f"{suite['failed']} of {suite['tests']} tests failed"
            yield Alert(FAILING, f"{suite['project']}: {suite['suite']}", what,
                        "Fix the tests and run them again.", "checks")


def _hygiene(state: dict[str, Any]) -> Iterator[Alert]:
    for entry in state["hygiene"]["rows"]:
        for finding in entry["findings"]:
            rank, action = _HYGIENE.get(finding["kind"], _HYGIENE_OTHER)
            yield Alert(rank, entry["name"], finding["detail"], action, "repositories")


def _ports(state: dict[str, Any]) -> Iterator[Alert]:
    for row in state["contested_ports"]["rows"]:
        claims = ", ".join(f"{claim['project']} {claim['service']}" for claim in row["claims"])
        yield Alert(AT_RISK, f"port {row['port']}", f"declared more than once: {claims}",
                    "Give one of them another port in its `.claude/launch.json`.", "checks")


def _drift(state: dict[str, Any]) -> Iterator[Alert]:
    for entry in state["drift"]["rows"]:
        for finding in entry["findings"]:
            words, action = _DRIFT.get(finding["kind"], ("{}", "Open Checks to see why."))
            yield Alert(UNTIDY, f"{entry['name']}: {finding['doc']}", words.format(finding["detail"]), action, "checks")


def _packages(state: dict[str, Any]) -> Iterator[Alert]:
    for row in state["package_drift"]["rows"]:
        specs = ", ".join(sorted({pin["spec"] or "(any)" for pin in row["pins"]}))
        yield Alert(AT_RISK if row["severity"] == "failure" else UNTIDY, f"{row['name']} ({row['ecosystem']})",
                    f"pinned {specs} in different repositories", "Pin one version everywhere.", "checks")


def _issues(state: dict[str, Any]) -> Iterator[Alert]:
    for repo in state["issues"].get("repos_list") or []:
        if repo.get("error"):
            yield Alert(UNTIDY, repo["slug"], f"issues not read: {repo['error']}",
                        "Check `gh auth login`, then press Refresh GitHub issues.", "repositories")
