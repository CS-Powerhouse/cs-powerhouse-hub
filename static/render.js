// Turns the state document into rows. Text goes in with textContent only, and a link is
// made only for an http or https address, so nothing a repository says can run as script.

import { todayIso } from './dates.js';
import { button, element, empty, headRow, nameCell, openableRow, row, safeLink, tabLink, withCode } from './dom.js';
import { repositoryTasks } from './work-render.js';

// A repository on one of these says nothing about its branch: it is where one is expected to be.
const MAIN_BRANCHES = new Set(['main', 'master', 'trunk', 'develop']);

const STATE_WORDS = {
  running: 'Running',
  stopped: 'Stopped',
  occupied: 'Port in use by another program',
  crashed: 'Stopped on its own',
  unknown: 'Unknown: ports could not be read',
};

// The empty state before any folder is scanned: says so, and links to where a folder is added.
export function nothingScanned() {
  const note = empty('Nothing scanned yet. ');
  note.append(tabLink('folders', 'root-path', 'Add the folder your repositories live in'), '.');
  return note;
}

// An all-clear that says how much was looked at, so "nothing found" never stands for "nothing read".
export function allClear(scanned, text) {
  if (!scanned) return [nothingScanned()];
  return [empty(`${text} Looked at ${scanned} ${scanned === 1 ? 'repository' : 'repositories'}.`)];
}

// The services list, in the order a person needs it: what is wrong, then what runs, then what does not.
// The heading says which, so a row only words a state that is not the usual one of its group (app.css).
const SERVICE_GROUPS = [
  { title: 'Needs a look', tone: 'failure', holds: (state) => state !== 'running' && state !== 'stopped' },
  { title: 'Running', tone: 'running', holds: (state) => state === 'running' },
  { title: 'Stopped', tone: 'stopped', holds: (state) => state === 'stopped' },
];

function serviceRow(service) {
  const state = service.state || 'unknown';
  const status = element('span', `status status-${state}`, STATE_WORDS[state] || state);
  const actions = element('span', 'actions');
  const named = (verb) => `${verb} ${service.name} in ${service.project}`;
  if (state === 'running') actions.append(button('Stop', 'stop', { id: service.id }, named('Stop')));
  else if (state === 'stopped' || state === 'crashed') actions.append(button('Start', 'start', { id: service.id }, named('Start')));
  actions.append(button('Log', 'log', { id: service.id }, named('Log of')));
  const name = element('span', 'name');
  name.append(element('strong', null, service.name), element('span', 'muted project', ` ${service.project}`));
  const where = service.port ? safeLink(service.url, `port ${service.port}`) : element('span', 'muted', 'no port');
  return row(name, where, status, actions);
}

export function serviceRows({ services, scanned }) {
  if (!scanned) return [nothingScanned()];
  if (!services.length) return [empty('No services declared yet. A repository declares what it can run in .claude/launch.json: a name, a '
    + 'runtimeExecutable, its runtimeArgs and a port. Add one (the README shows the format), then press Scan again '
    + 'on the Repositories tab.')];
  const rows = SERVICE_GROUPS.flatMap((group) => {
    const members = services.filter((service) => group.holds(service.state || 'unknown'));
    return members.length ? [element('h4', `row-group status-${group.tone}`, group.title), ...members.map(serviceRow)] : [];
  });
  return [headRow('Service', 'Port', 'Status', ''), ...rows];
}

// Blank when there is nothing to say: no open issue.
function issueCell(counts) {
  if (!counts) return element('span', 'muted', 'not on GitHub');
  if (counts.open !== null && counts.open !== undefined) {
    return counts.open ? safeLink(counts.url, `${counts.open} open issue${counts.open === 1 ? '' : 's'}`) : element('span');
  }
  if (counts.error) return element('span', 'status status-failure', `issues not read: ${counts.error}`);
  return element('span', 'muted', 'issues not read yet');
}

const wasRead = (counts) => Boolean(counts && (counts.error || Number.isInteger(counts.open)));

// What the list says once, above its rows, in place of the same words on every row: no repository
// is on GitHub, or no issue has been read. Either drops the column.
function githubNote(projects, counts) {
  if (projects.every((project) => !counts[project.id])) {
    return projects.length === 1 ? 'This repository is not on GitHub.' : `None of these ${projects.length} repositories is on GitHub.`;
  }
  if (!projects.some((project) => wasRead(counts[project.id]))) return 'GitHub issues have not been read yet: press Refresh GitHub issues.';
  return null;
}

// A repository's facts, then its tasks: the cell that adds one, and under the row the unfinished ones.
function repoRow(project, githubCells, tasks) {
  const { cell, list } = repositoryTasks(project, tasks, todayIso());
  const node = row(...repoCells(project, githubCells), cell);
  if (list) {
    list.className += ` span-${githubCells.length + 5}`;
    node.append(list);
  }
  return node;
}

// A row shows only what is unusual: a cell is blank on the main branch, with nothing uncommitted and
// in step with the remote.
function repoCells(project, githubCells) {
  if (project.scan_error) {
    return [nameCell(project.name), element('span', 'status status-failure wide', project.scan_error), ...githubCells.map(() => element('span'))];
  }
  const git = project.git || {};
  // Git refused the repository: say why, across the columns, so no blank cell claims a tree or remote that was never read.
  if (git.unreadable) return [nameCell(project.name), element('span', 'status status-failure wide', `${git.branch}: ${git.unreadable}`), ...githubCells];
  const branch = MAIN_BRANCHES.has(git.branch) ? '' : git.branch || 'no branch';
  const tree = git.dirty ? `${git.dirty} uncommitted` : '';
  // "In step" is a claim about a remote; a repository with none has nothing to be in step with.
  const drift = [git.ahead && `${git.ahead} ahead`, git.behind && `${git.behind} behind`].filter(Boolean).join(', ');
  const sync = drift || (git.remote ? '' : 'no remote');
  return [nameCell(project.name), element('span', 'branch', branch), element('span', null, tree),
    element('span', null, sync), ...githubCells];
}

// Problems first: a repository that could not be read, then one with something unusual to say, then the rest.
function repoRank(project) {
  const git = project.git || {};
  if (project.scan_error || git.unreadable) return 0;
  const unusual = !MAIN_BRANCHES.has(git.branch) || git.dirty || git.ahead || git.behind || !git.remote;
  return unusual ? 1 : 2;
}

export function repoRows({ projects, issues, roots, tasks = [] }) {
  if (!roots.length) return [nothingScanned()];
  if (!projects.length) return [empty('No repositories found in these folders. A repository is a folder with .git, at most two folders down.')];
  const counts = issues.projects || {};
  const note = githubNote(projects, counts);
  const rows = [...projects].sort((one, other) => repoRank(one) - repoRank(other))
    .map((project) => repoRow(project, note ? [] : [issueCell(counts[project.id])], tasks));
  const head = headRow('Repository', 'Branch', 'Uncommitted', 'Remote', ...(note ? [] : ['GitHub issues']), 'Tasks');
  return [...(note ? [element('p', 'hint', note)] : []), head, ...rows];
}

export function hygieneRows({ hygiene, scanned }) {
  if (!hygiene.rows.length) return allClear(scanned, 'Nothing to report: every repository has a remote, and none has sat for two weeks with work left mid-way.');
  return hygiene.rows.flatMap((entry) => entry.findings.map((finding) =>
    openableRow([nameCell(entry.name), withCode(finding.detail)], withCode(finding.why, 'muted why'))));
}

export function changeRows({ changes, scanned }) {
  if (!scanned) return [nothingScanned()];
  const rows = [
    ...changes.added.map((name) => row(nameCell(name), element('span', null, 'new repository'))),
    ...changes.removed.map((name) => row(nameCell(name), element('span', null, 'no longer found'))),
    ...changes.updated.map((item) => row(nameCell(item.name), element('span', null, item.reasons.join('; ')))),
  ];
  return rows.length ? rows : [empty('Nothing changed since the scan before this one.')];
}

const slugCell = (repo) => element('span', 'muted slug', repo.slug);

// A repository that could not be read is named first, with why, so its missing issues are never taken for none.
// Its issues from an earlier read, if any, stay listed.
export function issueRows(issues) {
  const repos = issues.repos_list || [];
  const failed = repos.filter((repo) => repo.error)
    .map((repo) => row(slugCell(repo), element('span', 'status status-failure', `issues not read: ${repo.error}`)));
  const items = repos.flatMap((repo) => (repo.items || []).map((item) =>
    row(slugCell(repo), safeLink(item.url, `#${item.number} ${item.title}`))));
  return [...failed, ...issueNotes(repos, items.length), ...items];
}

// What the rows cannot say: why there are none, or that some repositories have not been asked yet.
function issueNotes(repos, listed) {
  if (!repos.length) return [empty('No scanned repository is on GitHub.')];
  const unread = repos.filter((repo) => !wasRead(repo)).length;
  if (unread === repos.length) return [empty('GitHub issues have not been read yet: press Refresh GitHub issues.')];
  if (unread) return [empty(`Not read yet: ${unread} of ${repos.length} repositories. Press Refresh GitHub issues.`)];
  return listed || repos.some((repo) => repo.error) ? [] : [empty('No open issues.')];
}

export function rootRows(roots) {
  if (!roots.length) return [empty('No folders yet. Add the folder your repositories live in.')];
  return roots.map((root) => row(element('span', 'name', root), button('Remove', 'remove-root', { path: root }, `Remove folder ${root}`)));
}
