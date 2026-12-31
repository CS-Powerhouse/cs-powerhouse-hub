// The page's own behavior, given / when / then, run by `node --test` (tests/test_page_scripts.py).

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FakeDocument, FakeNode, installDocument } from './fakedom.mjs';

installDocument(new FakeDocument());
const { SectionPainter } = await import('../../static/painter.js');
const { LogView } = await import('../../static/logview.js');
const { formatWhen } = await import('../../static/dates.js');
const { issueRefreshNotice } = await import('../../static/notices.js');
const { hygieneRows, issueRows, repoRows, serviceRows } = await import('../../static/render.js');
const { CHECKS, checkNodes, driftRows, secretRows, testRows } = await import('../../static/checks.js');
const { answerText, bandItems, bandNodes, paintFaultCount, summarize } = await import('../../static/summary.js');
const { TabSet } = await import('../../static/tabs.js');
const { ActionCount, PendingKeys } = await import('../../static/pending.js');
const { ApiError, HubApi } = await import('../../static/api.js');

// The rows of a drawn list, without its column names and notes, and the names themselves.
const bodyRows = (nodes) => nodes.filter((node) => node.className === 'row');
const columns = (nodes) => nodes.find((node) => node.className === 'row-head')?.children.map((cell) => cell.textContent);
const cells = (rowNode) => rowNode.children.map((cell) => cell.textContent);

test('a refresh with unchanged data leaves the section, and the button holding focus, in place', () => {
  const doc = new FakeDocument(['services']);
  const painter = new SectionPainter(doc);
  const build = (data) => data.map((name) => new FakeNode(name));
  painter.paint('services', ['web'], build);
  const drawn = doc.getElementById('services').children[0];
  // When the same data arrives again
  const redrawn = painter.paint('services', ['web'], build);
  // Then nothing is rebuilt, so the node a person had focused is still the one on the page
  assert.equal(redrawn, false);
  assert.equal(doc.getElementById('services').children[0], drawn);
  assert.equal(painter.paint('services', ['web', 'api'], build), true);
});

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

class SlowLogApi {
  constructor() {
    this.calls = [];
  }

  log(id, offset) {
    const call = { id, offset, ...deferred() };
    this.calls.push(call);
    return call.promise;
  }
}

test('opening a log twice quickly shows its text once', async () => {
  const api = new SlowLogApi();
  const view = new LogView(api, new FakeNode('pre'));
  const first = view.open('app::web');
  const second = view.read();
  api.calls.forEach((call) => call.resolve({ text: 'Serving\n', offset: 8 }));
  await Promise.all([first, second]);
  assert.equal(view.output.textContent, 'Serving\n');
});

test('a log read that answers after another log was opened is dropped', async () => {
  const api = new SlowLogApi();
  const view = new LogView(api, new FakeNode('pre'));
  const web = view.open('app::web');
  const worker = view.open('app::worker');
  // When the first service's answer arrives last
  api.calls[1].resolve({ text: 'worker line\n', offset: 12 });
  api.calls[0].resolve({ text: 'web line\n', offset: 9 });
  await Promise.all([web, worker]);
  // Then only the open service's lines are shown
  assert.equal(view.output.textContent, 'worker line\n');
  assert.equal(view.offset, 12);
});

test('a time reads as mm/dd/YYYY and an unpadded hour', () => {
  const seconds = new Date(2026, 10, 29, 14, 9, 47).getTime() / 1000;
  assert.equal(formatWhen(seconds), '11/29/2026 2:09 PM');
  assert.equal(formatWhen(null), 'never');
});

test('Refresh GitHub issues that could not reach GitHub is an error naming why, not "read"', () => {
  const [text, isError] = issueRefreshNotice({ issue_refresh: { asked: 2, failed: [{ slug: 'o/app', error: 'gh unavailable' }] } });
  assert.equal(isError, true);
  assert.match(text, /1 of 2 repositories could not be read/);
  assert.match(text, /gh unavailable/);
  assert.deepEqual(issueRefreshNotice({ issue_refresh: { asked: 0, failed: [] } })[1], false);
});

test('with nothing scanned, a check does not claim everything is fine', () => {
  const [note] = hygieneRows({ hygiene: { rows: [] }, scanned: 0 });
  assert.match(note.textContent, /Nothing scanned yet/);
  assert.doesNotMatch(note.textContent, /every repository/);
  const [counted] = driftRows({ drift: { rows: [] }, scanned: 3 });
  assert.match(counted.textContent, /Looked at 3 repositories/);
  assert.match(serviceRows({ services: [], scanned: 0 })[0].textContent, /Nothing scanned yet/);
});

test('a repository the scan could not read shows why; one whose issues failed shows the reason', () => {
  const projects = [
    { id: 'broken', name: 'broken', scan_error: 'could not be read (TypeError: x)' },
    { id: 'app', name: 'app', git: { branch: 'main' } },
  ];
  const issues = { projects: { app: { open: null, error: 'gh unavailable', url: 'https://github.com/o/app/issues' } } };
  const rows = bodyRows(repoRows({ projects, issues, roots: ['C:\\code'] })).map((node) => node.textContent);
  assert.match(rows[0], /could not be read/);
  assert.match(rows[1], /issues not read: gh unavailable/);
});

test('when no repository is on GitHub the list says so once at its top, not on every row', () => {
  // Given two repositories, neither with a GitHub remote
  const projects = ['shop', 'blog'].map((id) => ({ id, name: id, git: { branch: 'main', remote: null } }));
  // When the list is drawn
  const drawn = repoRows({ projects, issues: {}, roots: ['C:\\code'] });
  const rows = bodyRows(drawn);
  // Then one line above the rows says it, there is no GitHub column, and no row repeats it
  assert.equal(drawn[0].textContent, 'None of these 2 repositories is on GitHub.');
  assert.deepEqual(columns(drawn), ['Repository', 'Branch', 'Uncommitted', 'Remote', 'Tasks']);
  assert.equal(rows.length, 2);
  rows.forEach((rowNode) => assert.doesNotMatch(rowNode.textContent, /GitHub/));
});

test('when some repositories are on GitHub and some are not, each row keeps its own GitHub state', () => {
  const projects = ['shop', 'blog'].map((id) => ({ id, name: id, git: { branch: 'main' } }));
  const issues = { projects: { shop: { open: 2, url: 'https://github.com/o/shop/issues' } } };
  const rows = bodyRows(repoRows({ projects, issues, roots: ['C:\\code'] })).map((node) => node.textContent);
  assert.equal(rows.length, 2);
  assert.match(rows[0], /2 open issues/);
  assert.match(rows[1], /not on GitHub/);
});

test('the test-report hint keeps the backslashes of the folder it names', () => {
  const [hint] = testRows({ suites: [], folder: 'C:\\data\\test-results' });
  assert.match(hint.textContent, /C:\\data\\test-results\\<repository>\\<suite>\.xml/);
});

test('the repository list names its columns', () => {
  const projects = [{ id: 'app', name: 'app', git: { branch: 'main' } }];
  const issues = { projects: { app: { open: 1, url: 'https://github.com/o/app/issues' } } };
  assert.deepEqual(columns(repoRows({ projects, issues, roots: ['C:\\code'] })),
    ['Repository', 'Branch', 'Uncommitted', 'Remote', 'GitHub issues', 'Tasks']);
});

test('a repository in its usual state shows its name and blank cells; only what is unusual has words', () => {
  // Given one repository with nothing to report and one with everything to report
  const projects = [
    { id: 'tidy', name: 'tidy', git: { branch: 'main', remote: 'https://github.com/o/tidy', dirty: 0, ahead: 0, behind: 0 } },
    { id: 'busy', name: 'busy', git: { branch: 'spike', remote: 'https://github.com/o/busy', dirty: 3, ahead: 1, behind: 2 } },
  ];
  const issues = { projects: { tidy: { open: 0, url: 'https://github.com/o/tidy/issues' }, busy: { open: 1, url: 'https://github.com/o/busy/issues' } } };
  // When the list is drawn
  const [busy, tidy] = bodyRows(repoRows({ projects, issues, roots: ['C:\\code'] }));
  // Then the usual one says only its name, and the unusual one, listed first, says each thing under its column
  assert.deepEqual(cells(tidy), ['tidy', '', '', '', '', 'Add task']);
  assert.deepEqual(cells(busy), ['busy', 'spike', '3 uncommitted', '1 ahead, 2 behind', '1 open issue', 'Add task']);
});

test('only the side of the remote that has drifted is named', () => {
  const git = { branch: 'main', remote: 'https://github.com/o/r', dirty: 0 };
  const projects = [{ id: 'ahead', name: 'ahead', git: { ...git, ahead: 2, behind: 0 } },
    { id: 'behind', name: 'behind', git: { ...git, ahead: 0, behind: 1 } }];
  const [first, second] = bodyRows(repoRows({ projects, issues: {}, roots: ['C:\\code'] }));
  assert.equal(cells(first)[3], '2 ahead');
  assert.equal(cells(second)[3], '1 behind');
});

test('a repository with no remote says so, so a blank remote cell means in step', () => {
  const projects = [{ id: 'solo', name: 'solo', git: { branch: 'main', remote: null, ahead: 0, behind: 0 } }];
  const [solo] = bodyRows(repoRows({ projects, issues: {}, roots: ['C:\\code'] }));
  assert.equal(cells(solo)[3], 'no remote');
});

test('before any GitHub issue is read, the list says so once and draws no issue column', () => {
  // Given repositories that are on GitHub, with nothing read yet
  const projects = ['shop', 'blog'].map((id) => ({ id, name: id, git: { branch: 'main' } }));
  const issues = { projects: { shop: { open: null, url: 'u' }, blog: { open: null, url: 'u' } } };
  const drawn = repoRows({ projects, issues, roots: ['C:\\code'] });
  assert.match(drawn[0].textContent, /press Refresh GitHub issues/);
  assert.equal(columns(drawn).includes('GitHub issues'), false);
  bodyRows(drawn).forEach((rowNode) => assert.doesNotMatch(rowNode.textContent, /issues/));
});

test('the service list names its columns', () => {
  const services = [{ id: 'app::web', name: 'web', project: 'app', port: 8100, url: 'u', state: 'stopped' }];
  assert.deepEqual(columns(serviceRows({ services, scanned: 1 })), ['Service', 'Port', 'Status', '']);
});

const check = (id) => CHECKS.find((one) => one.id === id);
const finding = { kind: 'dead-link', detail: 'a link is dead', why: 'a reader is sent nowhere' };

test('a check with nothing wrong folds to one line that says how much was looked at', () => {
  const [fold] = checkNodes(check('drift'), { rows: [] }, 3);
  assert.equal(fold.tagName, 'details');
  const [summary] = fold.children;
  assert.equal(summary.textContent, 'Doc driftno dead links or stale promises');
  assert.match(fold.textContent, /Looked at 3 repositories/);
});

test('a check with a fault is drawn in full and never folded', () => {
  const nodes = checkNodes(check('drift'), { rows: [{ name: 'app', findings: [finding] }] }, 3);
  assert.equal(nodes.some((node) => node.tagName === 'details'), false);
  assert.match(nodes.map((node) => node.textContent).join(' '), /a link is dead/);
});

test('a failing test report keeps its check open, and passing ones fold with the age of the oldest', () => {
  const suite = (failed, day) => ({ project: 'app', suite: 's', failed, error: null, tests: 1, failures: [], slowest: [], finished_at: new Date(2026, 10, day, 9, 0).getTime() / 1000 });
  const failing = checkNodes(check('tests'), { suites: [suite(1, 2)], failing: 1, folder: 'C:\\d' }, 1);
  assert.equal(failing.some((node) => node.tagName === 'details'), false);
  const [fold] = checkNodes(check('tests'), { suites: [suite(0, 9), suite(0, 2)], failing: 0, folder: 'C:\\d' }, 1);
  assert.match(fold.children[0].textContent, /2 suites passing, oldest ran 11\/02\/2026 9:00 AM/);
});

test('with nothing scanned, a folded check says it has not looked', () => {
  const [fold] = checkNodes(check('ports'), { rows: [] }, 0);
  assert.match(fold.children[0].textContent, /nothing scanned yet/);
});

test('the Alerts tab shows how many lines it holds, and nothing when there are none', () => {
  const badge = new FakeNode('span');
  paintFaultCount(badge, summarize(pageState()).attention);
  assert.deepEqual([badge.textContent, badge.hidden], ['5', false]);
  paintFaultCount(badge, 0);
  assert.deepEqual([badge.textContent, badge.hidden], ['', true]);
});

test('hygiene text shows the code in a finding as code, with no literal backticks', () => {
  const finding = { kind: 'no-upstream', detail: '`main` tracks nothing', why: 'a bare `git push` will not work' };
  const [rowNode] = hygieneRows({ hygiene: { rows: [{ name: 'app', findings: [finding] }] }, scanned: 1 });
  assert.doesNotMatch(rowNode.textContent, /`/);
  assert.match(rowNode.textContent, /main tracks nothing/);
  assert.match(rowNode.textContent, /a bare git push will not work/);
});

test('each Stop button names the service it stops, for a screen reader', () => {
  const services = [
    { id: 'app::web', name: 'web', project: 'app', port: 8100, url: 'http://127.0.0.1:8100', state: 'running' },
    { id: 'site::web', name: 'web', project: 'site', port: 8200, url: 'http://127.0.0.1:8200', state: 'running' },
  ];
  const names = bodyRows(serviceRows({ services, scanned: 2 })).map((rowNode) =>
    rowNode.children.flatMap((cell) => cell.children).filter((node) => node.dataset?.action === 'stop')
      .map((node) => node.getAttribute('aria-label')));
  assert.deepEqual(names, [['Stop web in app'], ['Stop web in site']]);
});

function pageState(overrides = {}) {
  return {
    roots: ['C:\code'],
    projects: [{ id: 'a', git: { dirty: 2, behind: 0 } }, { id: 'b', git: { dirty: 0, behind: 3 } }, { id: 'c', git: {} }],
    services: [{ state: 'running' }, { state: 'stopped' }],
    issues: { projects: { a: { open: 4 }, b: { open: null, error: 'gh unavailable' } } },
    hygiene: { rows: [{ findings: [{}, {}] }] },
    drift: { rows: [{ findings: [{}] }] },
    package_drift: { rows: [{}] },
    contested_ports: { rows: [] },
    test_results: { failing: 1 },
    alerts: [{}, {}, {}, {}, {}],
    tasks: [],
    ...overrides,
  };
}

test('the summary counts every line of the alert list, and only issues that were read', () => {
  const counts = summarize(pageState());
  assert.deepEqual(counts, { folders: 1, repositories: 3, uncommitted: 1, behind: 1, running: 1, services: 2,
    attention: 5, toDo: 0, openIssues: 4, issuesRead: 1 });
  assert.equal(answerText(counts), '5 things need attention across 3 repositories.');
});

test('the one-line answer says all clear only after a scan found repositories', () => {
  const clear = { alerts: [] };
  assert.equal(answerText(summarize(pageState(clear))), 'All clear across 3 repositories.');
  assert.match(answerText(summarize(pageState({ ...clear, roots: [], projects: [] }))), /Nothing scanned yet/);
  assert.match(answerText(summarize(pageState({ ...clear, projects: [] }))), /No repositories found/);
});

test('each count in the band links to the tab holding its rows', () => {
  const links = bandNodes(bandItems(summarize(pageState()))).map((item) => item.children[0]);
  assert.deepEqual(links.map((link) => [link.dataset.tab, link.textContent]), [
    ['services', '1 of 2 services running'],
    ['repositories', '3 repositories'],
    ['alerts', '5 need attention'],
    ['repositories', '4 open issues'],
  ]);
  assert.equal(links[3].href, '?tab=repositories&view=issues');
  assert.equal(links[3].dataset.view, 'issues');
});

test('one thing needing attention reads as one, in the answer and in the band', () => {
  const one = { alerts: [{}] };
  const counts = summarize(pageState(one));
  assert.equal(answerText(counts), '1 thing needs attention across 3 repositories.');
  const checks = bandNodes(bandItems(counts)).map((item) => item.children[0]).find((link) => link.dataset.tab === 'alerts');
  assert.equal(checks.textContent, '1 needs attention');
});

test('before any folder is added, the band is one link to the Folders tab', () => {
  const [item] = bandNodes(bandItems(summarize(pageState({ roots: [], projects: [] }))));
  assert.equal(item.children[0].dataset.tab, 'folders');
  assert.match(item.textContent, /Add a folder/);
});

function tabPage(search) {
  const names = ['services', 'checks', 'folders'];
  const doc = new FakeDocument(names.flatMap((name) => [`tab-${name}`, `panel-${name}`]));
  const history = { calls: [], replaceState(...args) { this.calls.push(args[2]); } };
  return { doc, history, tabs: new TabSet(doc, { pathname: '/', search }, history, names) };
}

test('showing a tab hides the other panels and keeps the choice in the address', () => {
  const { doc, history, tabs } = tabPage('');
  tabs.show('checks');
  assert.deepEqual(['services', 'checks', 'folders'].map((name) => doc.getElementById(`panel-${name}`).hidden), [true, false, true]);
  assert.equal(doc.getElementById('tab-checks').getAttribute('aria-selected'), 'true');
  assert.equal(doc.getElementById('tab-services').tabIndex, -1);
  assert.deepEqual(history.calls, ['/?tab=checks']);
});

test('the address chooses the opening tab, and a name that is not a tab chooses none', () => {
  assert.equal(tabPage('?tab=folders').tabs.requested, 'folders');
  assert.equal(tabPage('?tab=nope').tabs.requested, null);
});

// The page's tabs with the repository views nested inside one of them, as app.js builds them.
function nestedPage(search, hash = '') {
  const names = ['services', 'repositories'];
  const views = ['list', 'changes', 'issues'];
  const doc = new FakeDocument([...names, ...views].flatMap((name) => [`tab-${name}`, `panel-${name}`]));
  const history = { calls: [], replaceState(...args) { this.calls.push(args[2]); } };
  const location = { pathname: '/', search, hash };
  const inner = new TabSet(doc, location, history, views, { param: 'view', anchors: { '#issues-title': 'issues' } });
  return { history, inner, tabs: new TabSet(doc, location, history, names).nest('repositories', inner) };
}

test('a repository view is kept in the address with its tab, and the first view needs no name', () => {
  const { history, inner, tabs } = nestedPage('');
  inner.show('list', { remember: false });
  tabs.show('repositories');
  inner.show('changes');
  tabs.show('services');
  tabs.show('repositories');
  inner.show('list');
  assert.deepEqual(history.calls, ['/?tab=repositories', '/?tab=repositories&view=changes', '/?tab=services',
    '/?tab=repositories&view=changes', '/?tab=repositories']);
});

test('a link made before the views were tabs still opens the one that holds its heading', () => {
  assert.equal(nestedPage('?tab=repositories&view=changes').inner.requested, 'changes');
  assert.equal(nestedPage('?tab=repositories', '#issues-title').inner.requested, 'issues');
  assert.equal(nestedPage('?tab=repositories').inner.requested, null);
});

test('arrow keys move between tabs and wrap at either end', () => {
  const { doc, tabs } = tabPage('');
  tabs.show('services', { remember: false });
  const press = (key) => tabs.onKey({ key, preventDefault() {} });
  press('ArrowLeft');
  assert.equal(tabs.current, 'folders');
  assert.equal(doc.activeElement, doc.getElementById('tab-folders'));
  press('ArrowRight');
  press('End');
  press('Home');
  assert.equal(tabs.current, 'services');
});

test('with folders scanned and no service declared, the services tab says what a declaration is and where to put it', () => {
  // Given a scan that found repositories but no declared service
  const [note] = serviceRows({ services: [], scanned: 2 });
  // Then the empty state names the file, the fields that matter, and the next step
  assert.match(note.textContent, /\.claude\/launch\.json/);
  assert.match(note.textContent, /runtimeExecutable/);
  assert.match(note.textContent, /Scan again/);
});

function apiAnswering(status, body, token) {
  const storage = { getItem: () => token ?? null, setItem() {} };
  globalThis.fetch = async () => ({ ok: status < 400, status, json: async () => body });
  return new HubApi({ hash: '', pathname: '/', search: '' }, storage, { replaceState() {} });
}

test('a page opened without its launch link is told how to get one, not just that the token is missing', async () => {
  // Given a page with no token (a bookmark of the bare address), when the server refuses it
  const api = apiAnswering(401, { error: 'open this app from its launch link; this request has no valid token' });
  // Then the error says to start the app again and open the link it prints
  await assert.rejects(api.state(), (error) => error instanceof ApiError && error.status === 401
    && /start CS Powerhouse Hub again/i.test(error.message) && /link/.test(error.message));
});

test('a refusal for a page that does hold a token keeps the servers own reason', async () => {
  const api = apiAnswering(409, { error: 'web is already running' }, 'tok');
  await assert.rejects(api.state(), (error) => error.message === 'web is already running');
});

test('a second press of the same control while its request is out is ignored, a different control is not', async () => {
  const pending = new PendingKeys();
  const sent = [];
  const slow = deferred();
  const press = (key) => pending.once(key, () => { sent.push(key); return slow.promise; });
  const first = press('start:web');
  const doubled = press('start:web');
  const other = press('start:api');
  slow.resolve('done');
  assert.equal(await doubled, undefined);
  await Promise.all([first, other]);
  assert.deepEqual(sent, ['start:web', 'start:api']);
  // and once the first has answered, the control works again
  await press('start:web');
  assert.equal(sent.length, 3);
});

test('a failed request frees its control for the next press', async () => {
  const pending = new PendingKeys();
  await assert.rejects(pending.once('scan', () => Promise.reject(new Error('down'))), /down/);
  assert.equal(await pending.once('scan', () => 'ok'), 'ok');
});

test('a repository git could not open says why, and claims nothing about its tree or remote', () => {
  const git = { branch: '(unreadable)', unreadable: "fatal: cannot change to 'C:\deep'", dirty: 0, ahead: 0, behind: 0, remote: null };
  const [text] = repoRows({ projects: [{ id: 'deep', name: 'deep', git }], issues: {}, roots: ['C:\code'] })
    .filter((node) => node.className === 'row').map((node) => node.textContent);
  assert.match(text, /cannot change to/);
  assert.doesNotMatch(text, /clean|no remote|in step/);
});

const issueRepo = (slug, fields) => ({ slug, open: 0, error: null, items: [], ...fields });
const said = (repos) => issueRows({ repos_list: repos }).map((node) => node.textContent);

test('a repository whose issues could not be read is named with why, above the issues that were read', () => {
  const item = { number: 4, title: 'Fix the total', url: 'https://github.com/o/shop/issues/4' };
  assert.deepEqual(said([issueRepo('o/shop', { open: 1, items: [item] }), issueRepo('o/gone', { open: null, error: 'HTTP 404' })]),
    ['o/goneissues not read: HTTP 404', 'o/shop#4 Fix the total']);
});

test('when no repository can be read the view says why, not to press Refresh', () => {
  assert.deepEqual(said([issueRepo('o/shop', { open: null, error: 'run gh auth login' })]),
    ['o/shopissues not read: run gh auth login']);
});

test('the empty issues view tells no issues apart from not read yet and nothing on GitHub', () => {
  assert.deepEqual(said([issueRepo('o/shop')]), ['No open issues.']);
  assert.deepEqual(said([issueRepo('o/shop', { open: null })]), ['GitHub issues have not been read yet: press Refresh GitHub issues.']);
  assert.deepEqual(said([issueRepo('o/shop'), issueRepo('o/new', { open: null })]),
    ['Not read yet: 1 of 2 repositories. Press Refresh GitHub issues.']);
  assert.deepEqual(said([]), ['No scanned repository is on GitHub.']);
});

test('a state asked for before an action was answered is not drawn over the answer', async () => {
  const actions = new ActionCount();
  const slow = deferred();
  const reading = actions.unlessOvertaken(() => slow.promise);
  // When an action is answered while that read is still out
  actions.note();
  slow.resolve({ tasks: ['as they were'] });
  assert.equal(await reading, null);
  assert.deepEqual(await actions.unlessOvertaken(async () => 'now'), 'now');
});

const secretsCheck = () => CHECKS.find((one) => one.id === 'secrets');

test('exposed secrets are listed by place, kind and variable, and a partial read is said', () => {
  const report = { rows: [{ name: 'shop', unread: '1 file over the size limit', more: 0, findings: [
    { path: '.env', line: 3, kind: 'password in an env file', variable: 'DB_PASSWORD', where: 'tracked' },
    { path: 'store.pfx', line: 0, kind: 'private key store file', variable: '', where: 'untracked' }] }],
  read_in_full: 0, not_looked: 0 };
  const rows = secretRows({ secrets: report, scanned: 1 });
  assert.deepEqual(rows.map(cells), [
    ['shop: .env:3', 'Tracked by git', 'password in an env file DB_PASSWORD'],
    ['shop: store.pfx', 'Untracked and not ignored', 'private key store file'],
    ['shop', 'Not all read: 1 file over the size limit']]);
});

test('the secrets check folds as clear only when every repository was looked at and nothing was missed', () => {
  const clear = { rows: [], read_in_full: 2, not_looked: 0 };
  const [fold] = checkNodes(secretsCheck(), clear, 2);
  assert.match(fold.textContent, /none found in 2 repositories/);
  const unread = checkNodes(secretsCheck(), { rows: [], read_in_full: 0, not_looked: 2 }, 2);
  assert.doesNotMatch(unread.map((node) => node.textContent).join(' '), /none found|No exposed secret/);
  assert.match(unread.map((node) => node.textContent).join(' '), /Not looked at yet: 2/);
});
