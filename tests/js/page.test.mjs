// The page's own behavior, given / when / then, run by `node --test` (tests/test_page_scripts.py).

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FakeDocument, FakeNode, installDocument } from './fakedom.mjs';

installDocument(new FakeDocument());
const { SectionPainter } = await import('../../static/painter.js');
const { LogView } = await import('../../static/logview.js');
const { formatWhen } = await import('../../static/dates.js');
const { issueRefreshNotice } = await import('../../static/notices.js');
const { hygieneRows, repoRows, serviceRows } = await import('../../static/render.js');
const { driftRows, testRows } = await import('../../static/checks.js');
const { answerText, bandItems, bandNodes, summarize } = await import('../../static/summary.js');
const { TabSet } = await import('../../static/tabs.js');
const { PendingKeys } = await import('../../static/pending.js');
const { ApiError, HubApi } = await import('../../static/api.js');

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
  const rows = repoRows({ projects, issues, roots: ['C:\\code'] }).map((node) => node.textContent);
  assert.match(rows[0], /could not be read/);
  assert.match(rows[1], /issues not read: gh unavailable/);
});

test('when no repository is on GitHub the list says so once at its top, not on every row', () => {
  // Given two repositories, neither with a GitHub remote
  const projects = ['shop', 'blog'].map((id) => ({ id, name: id, git: { branch: 'main', remote: null } }));
  // When the list is drawn
  const [first, ...rows] = repoRows({ projects, issues: {}, roots: ['C:\\code'] });
  // Then one line above the rows says it, and no row repeats it
  assert.equal(first.textContent, 'None of these 2 repositories is on GitHub.');
  assert.equal(rows.length, 2);
  rows.forEach((rowNode) => assert.doesNotMatch(rowNode.textContent, /GitHub/));
});

test('when some repositories are on GitHub and some are not, each row keeps its own GitHub state', () => {
  const projects = ['shop', 'blog'].map((id) => ({ id, name: id, git: { branch: 'main' } }));
  const issues = { projects: { shop: { open: 2, url: 'https://github.com/o/shop/issues' } } };
  const rows = repoRows({ projects, issues, roots: ['C:\\code'] }).map((node) => node.textContent);
  assert.equal(rows.length, 2);
  assert.match(rows[0], /2 open issues/);
  assert.match(rows[1], /not on GitHub/);
});

test('the test-report hint keeps the backslashes of the folder it names', () => {
  const [hint] = testRows({ suites: [], folder: 'C:\\data\\test-results' });
  assert.match(hint.textContent, /C:\\data\\test-results\\<repository>\\<suite>\.xml/);
});

test('a repository with no remote says so instead of "in step"', () => {
  const projects = [
    { id: 'solo', name: 'solo', git: { branch: 'main', remote: null, ahead: 0, behind: 0 } },
    { id: 'shared', name: 'shared', git: { branch: 'main', remote: 'https://github.com/o/shared', ahead: 0, behind: 0 } },
  ];
  const [solo, shared] = repoRows({ projects, issues: {}, roots: ['C:\code'] }).filter((node) => node.className === 'row')
    .map((node) => node.textContent);
  assert.match(solo, /no remote/);
  assert.doesNotMatch(solo, /in step/);
  assert.match(shared, /in step/);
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
  const names = serviceRows({ services, scanned: 2 }).map((rowNode) =>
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
    ...overrides,
  };
}

test('the summary counts every finding the Checks tab lists, and only issues that were read', () => {
  const counts = summarize(pageState());
  assert.deepEqual(counts, { folders: 1, repositories: 3, uncommitted: 1, behind: 1, running: 1, services: 2,
    attention: 5, openIssues: 4, issuesRead: 1 });
  assert.equal(answerText(counts), '5 things need attention across 3 repositories.');
});

test('the one-line answer says all clear only after a scan found repositories', () => {
  const clear = { hygiene: { rows: [] }, drift: { rows: [] }, package_drift: { rows: [] }, test_results: { failing: 0 } };
  assert.equal(answerText(summarize(pageState(clear))), 'All clear across 3 repositories.');
  assert.match(answerText(summarize(pageState({ ...clear, roots: [], projects: [] }))), /Nothing scanned yet/);
  assert.match(answerText(summarize(pageState({ ...clear, projects: [] }))), /No repositories found/);
});

test('each count in the band links to the tab holding its rows', () => {
  const links = bandNodes(bandItems(summarize(pageState()))).map((item) => item.children[0]);
  assert.deepEqual(links.map((link) => [link.dataset.tab, link.textContent]), [
    ['services', '1 of 2 services running'],
    ['repositories', '3 repositories'],
    ['checks', '5 need attention'],
    ['repositories', '4 open issues'],
  ]);
  assert.equal(links[3].href, '?tab=repositories#issues-title');
});

test('one thing needing attention reads as one, in the answer and in the band', () => {
  const one = { hygiene: { rows: [] }, drift: { rows: [] }, package_drift: { rows: [] }, test_results: { failing: 1 } };
  const counts = summarize(pageState(one));
  assert.equal(answerText(counts), '1 thing needs attention across 3 repositories.');
  const checks = bandNodes(bandItems(counts)).map((item) => item.children[0]).find((link) => link.dataset.tab === 'checks');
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
