// Turns the state document into rows. Text goes in with textContent only, and a link is
// made only for an http or https address, so nothing a repository says can run as script.

import { button, element, empty, nameCell, row, safeLink, tabLink, withCode } from './dom.js';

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

export function serviceRows({ services, scanned }) {
  if (!scanned) return [nothingScanned()];
  if (!services.length) return [empty('No services declared yet. A repository declares what it can run in .claude/launch.json: a name, a '
    + 'runtimeExecutable, its runtimeArgs and a port. Add one (the README shows the format), then press Scan again '
    + 'on the Repositories tab.')];
  return services.map((service) => {
    const state = service.state || 'unknown';
    const status = element('span', `status status-${state}`, STATE_WORDS[state] || state);
    const actions = element('span', 'actions');
    const named = (verb) => `${verb} ${service.name} in ${service.project}`;
    if (state === 'running') actions.append(button('Stop', 'stop', { id: service.id }, named('Stop')));
    else if (state === 'stopped' || state === 'crashed') actions.append(button('Start', 'start', { id: service.id }, named('Start')));
    actions.append(button('Log', 'log', { id: service.id }, named('Log of')));
    const name = element('span', 'name');
    name.append(element('strong', null, service.name), element('span', 'muted', ` ${service.project}`));
    const where = service.port ? safeLink(service.url, `port ${service.port}`) : element('span', 'muted', 'no port');
    return row(name, where, status, actions);
  });
}

function issueCell(counts) {
  if (!counts) return element('span', 'muted', 'not on GitHub');
  if (counts.open !== null && counts.open !== undefined) {
    return safeLink(counts.url, `${counts.open} open issue${counts.open === 1 ? '' : 's'}`);
  }
  if (counts.error) return element('span', 'status status-failure', `issues not read: ${counts.error}`);
  return element('span', 'muted', 'issues not read yet');
}

export function repoRows({ projects, issues, roots }) {
  if (!roots.length) return [nothingScanned()];
  if (!projects.length) return [empty('No repositories found in these folders. A repository is a folder with .git, at most two folders down.')];
  return projects.map((project) => {
    if (project.scan_error) {
      return row(nameCell(project.name), element('span', 'status status-failure', project.scan_error));
    }
    const git = project.git || {};
    if (git.unreadable) return unreadableRow(project, git, issues);
    const tree = git.dirty ? `${git.dirty} uncommitted` : 'clean';
    // "In step" is a claim about a remote; a repository with none has nothing to be in step with.
    const sync = git.ahead || git.behind ? `${git.ahead || 0} ahead, ${git.behind || 0} behind`
      : (git.remote ? 'in step' : 'no remote');
    return row(nameCell(project.name), element('span', null, git.branch || 'no branch'),
      element('span', null, tree), element('span', null, sync), issueCell((issues.projects || {})[project.id]));
  });
}

// Git refused the repository: say why, and claim nothing about a tree or remote that was never read.
function unreadableRow(project, git, issues) {
  return row(nameCell(project.name), element('span', 'status status-failure', `${git.branch}: ${git.unreadable}`),
    element('span', null, 'not read'), element('span', null, 'not read'), issueCell((issues.projects || {})[project.id]));
}

export function hygieneRows({ hygiene, scanned }) {
  if (!hygiene.rows.length) return allClear(scanned, 'Nothing to report: every repository is pushed, committed and on its main branch.');
  return hygiene.rows.flatMap((entry) => entry.findings.map((finding) =>
    row(nameCell(entry.name), withCode(finding.detail), withCode(finding.why, 'muted'))));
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

export function issueRows(issues) {
  const items = (issues.repos_list || []).flatMap((repo) => (repo.items || []).map((item) => ({ repo, item })));
  if (!items.length) return [empty('No open issues read. Press "Refresh GitHub issues" to read them with gh.')];
  return items.map(({ repo, item }) =>
    row(element('span', 'muted', repo.slug), safeLink(item.url, `#${item.number} ${item.title}`)));
}

export function rootRows(roots) {
  if (!roots.length) return [empty('No folders yet. Add the folder your repositories live in.')];
  return roots.map((root) => row(element('span', 'name', root), button('Remove', 'remove-root', { path: root }, `Remove folder ${root}`)));
}
