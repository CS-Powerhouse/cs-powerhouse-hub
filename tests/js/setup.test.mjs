// The setup walkthrough, given / when / then, run by `node --test` (tests/test_page_scripts.py).

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FakeDocument, installDocument } from './fakedom.mjs';

const ids = ['answer', 'summary', 'tablist', 'main', 'setup', 'setup-body', 'setup-folder', 'setup-name',
  'setup-program', 'setup-args', 'setup-port', 'setup-preview'];
installDocument(new FakeDocument(ids));
const { SetupModel, declarationProblem, launchFilePreview, splitArguments } = await import('../../static/setup-model.js');
const { setupNodes } = await import('../../static/setup-view.js');
const { SetupFlow } = await import('../../static/setup.js');

const project = (id, extra = {}) => ({ id, name: id, path: `C:\\code\\${id}`, git: { branch: 'main', dirty: 0, remote: null }, ...extra });
const service = (projectId, state = 'stopped') => ({ id: `${projectId}::web`, name: 'web', project: projectId, project_id: projectId, port: 3000, state });
const machine = (extra = {}) => ({ roots: [], projects: [], services: [], issues: { projects: {} }, ...extra });
const withFolder = (extra = {}) => machine({ roots: ['C:\\code'], projects: [project('shop'), project('blog')], ...extra });
const textOf = (nodes) => nodes.map((node) => node.textContent).join('\n');
const render = (state, step, ui = { declaring: null }, github = null) => {
  const model = new SetupModel(state, github);
  const view = model.view(step);
  return { view, text: textOf(setupNodes(view, model, ui)), nodes: setupNodes(view, model, ui) };
};
const statuses = (view) => Object.fromEntries(view.steps.map((step) => [step.id, step.status]));

test('with no folder the walkthrough starts at what the app does, and going past the folder step is blocked with a reason', () => {
  const { view, text } = render(machine(), undefined);
  assert.equal(view.current, 'welcome');
  assert.match(text, /works on its own/);
  assert.match(text, /needs no CS Powerhouse/);
  // When the person is on the folder step with nothing added
  const folder = render(machine(), 'folder');
  // Then Next is blocked and says why
  assert.equal(folder.view.canAdvance, false);
  assert.match(folder.view.blockedReason, /Add a folder/);
});

test('an address that jumps ahead of the folder step lands on the folder step', () => {
  for (const step of ['found', 'declare', 'github']) assert.equal(new SetupModel(machine(), null).view(step).current, 'folder', step);
  assert.equal(new SetupModel(machine(), null).view('found').current, 'folder');
  assert.equal(new SetupModel(machine(), null).view('nonsense').current, 'welcome');
});

test('the folder step takes a pasted path and shows an example', () => {
  const { text, nodes } = render(machine(), 'folder');
  assert.match(text, /C:\\code/);
  assert.match(text, /with or without quotes/);
  const form = nodes.find((node) => node.id === 'setup-folder-form');
  const input = form.children.find((node) => node.id === 'setup-folder');
  assert.equal(input.type, 'text');
  assert.equal(input.required, true);
});

test('after a folder is added, found lists what was found, and says so plainly when it is nothing', () => {
  const found = render(withFolder(), 'found');
  assert.match(found.text, /Found 2 repositories/);
  assert.match(found.text, /shop/);
  // When the folder holds no repositories
  const none = render(machine({ roots: ['C:\\empty'] }), 'found');
  // Then it names the folder and says what a repository is
  assert.match(none.text, /No repositories were found in C:\\empty/);
  assert.match(none.text, /folder with \.git/);
});

test('the declare step shows the launch.json shape and offers every repository that declares nothing', () => {
  const { text, nodes, view } = render(withFolder({ services: [service('shop')] }), 'declare');
  assert.match(text, /runtimeExecutable/);
  assert.match(text, /not `?npm run dev`?|not npm run dev/);
  // Then only the repository without a service is offered, and the step is optional with what it adds
  const offered = nodes.flatMap((node) => node.children).filter((node) => node.dataset && node.dataset.action === 'setup-pick');
  assert.deepEqual(offered.map((node) => node.dataset.id), ['blog']);
  assert.equal(view.optional, true);
  assert.match(text, /Adds: Start and Stop buttons/);
});

test('the declare step counts the services already declared and reads right for one or several', () => {
  assert.match(render(withFolder({ services: [service('shop')] }), 'declare').text, /1 declared\. Go on to start it\./);
  const two = withFolder({ services: [service('shop'), service('blog')] });
  assert.match(render(two, 'declare').text, /2 declared\. Go on to start one\./);
});

test('declaring shows the exact file that will be written and says nothing is written until the button is pressed', () => {
  const declaring = { id: 'blog', repository: 'blog', name: 'web', program: 'node', args: 'server.js', port: '3000', reason: 'it holds server.js' };
  const { text } = render(withFolder(), 'declare', { declaring });
  assert.match(text, /Declare a service for blog/);
  assert.match(text, /Suggested because it holds server\.js/);
  assert.match(text, /Nothing is written until you press the button/);
  assert.match(text, /"runtimeExecutable": "node"/);
  assert.match(text, /Write \.claude\/launch\.json/);
});

test('with nothing to suggest the form says so and starts empty', () => {
  const declaring = { id: 'blog', repository: 'blog', name: 'web', program: '', args: '', port: '', reason: '' };
  assert.match(render(withFolder(), 'declare', { declaring }).text, /Nothing was found to suggest/);
});

test('the run step does not exist until a service does, and a request for it lands on declare', () => {
  assert.equal(new SetupModel(withFolder(), null).view('run').current, 'declare');
  assert.ok(!new SetupModel(withFolder(), null).stepIds.includes('run'));
  const shown = render(withFolder({ services: [service('shop')] }), 'run');
  assert.equal(shown.view.current, 'run');
  assert.match(shown.text, /Press Start/);
  assert.match(shown.text, /Start/);
});

test('each optional step can be skipped, and the last one finishes', () => {
  const declare = render(withFolder(), 'declare');
  assert.match(declare.text, /Skip this step/);
  assert.match(declare.text, /Skip setup/);
  const github = render(withFolder(), 'github');
  assert.equal(github.view.next, null);
  assert.match(github.text, /Finish/);
  assert.match(github.text, /Adds: Each repository's open issues/);
  // And a required step offers no skip
  assert.doesNotMatch(render(machine(), 'folder').text, /Skip this step/);
});

test('step status words follow what is done and what was passed', () => {
  // When on declare with a folder and repositories but no service
  assert.deepEqual(statuses(new SetupModel(withFolder(), null).view('declare')),
    { welcome: 'done', folder: 'done', found: 'done', declare: 'current', github: 'todo' });
  // When on github having passed declare without declaring
  assert.equal(statuses(new SetupModel(withFolder(), null).view('github')).declare, 'skipped');
  // And a signed-in gh is done before it is reached
  assert.equal(statuses(new SetupModel(withFolder(), { signed_in: true }).view('declare')).github, 'done');
});

test('the github step says what is missing and how to fix it, and a signed-in gh needs nothing', () => {
  const missing = render(withFolder(), 'github', { declaring: null }, { installed: false, signed_in: false, detail: 'The GitHub CLI (gh) is not installed. Get it from https://cli.github.com/' });
  assert.match(missing.text, /not installed/);
  assert.match(missing.text, /gh auth login/);
  const signedIn = render(withFolder(), 'github', { declaring: null }, { installed: true, signed_in: true, detail: 'gh is installed and signed in.' });
  assert.match(signedIn.text, /signed in/);
  assert.doesNotMatch(signedIn.text, /gh auth login/);
});

test('the file preview and the argument splitter match what the server will write', () => {
  assert.deepEqual(splitArguments('server.js --name "My App"'), ['server.js', '--name', 'My App']);
  assert.deepEqual(splitArguments('serve.py --name="My App" --open'), ['serve.py', '--name=My App', '--open']);
  const preview = JSON.parse(launchFilePreview({ name: ' web ', program: 'node', args: 'server.js', port: '3000' }));
  assert.deepEqual(preview.configurations, [{ name: 'web', runtimeExecutable: 'node', runtimeArgs: ['server.js'], port: 3000 }]);
  assert.equal('port' in JSON.parse(launchFilePreview({ name: 'web', program: 'node', args: '', port: '' })).configurations[0], false);
});

test('the preview is the exact text the server writes (the same literal tests/test_declare.py asserts)', () => {
  assert.equal(launchFilePreview({ name: 'web', program: 'node', args: 'server.js', port: '3000' }),
    '{\n  "version": "0.0.1",\n  "configurations": [\n'
    + '    { "name": "web", "runtimeExecutable": "node", "runtimeArgs": ["server.js"], "port": 3000 }\n  ]\n}\n');
});

test('several arguments and quotes preview as the exact file the server writes (same literal as tests/test_declare.py)', () => {
  assert.equal(launchFilePreview({ name: 'web', program: 'python', args: 'manage.py runserver --name "my app" \'x y\'', port: '8000' }),
    '{\n  "version": "0.0.1",\n  "configurations": [\n    { "name": "web", "runtimeExecutable": "python", "runtimeArgs": ["manage.py", "runserver", "--name", "my app", "\'x", "y\'"], "port": 8000 }\n  ]\n}\n');
});

test('the form refuses what the server would refuse, with a reason', () => {
  assert.match(declarationProblem({ name: '', program: 'node', port: '' }), /name/);
  assert.match(declarationProblem({ name: 'web', program: ' ', port: '' }), /program/);
  assert.match(declarationProblem({ name: 'web', program: 'node', port: '99999' }), /port/);
  assert.match(declarationProblem({ name: 'web', program: 'node', port: 'abc' }), /port/);
  assert.equal(declarationProblem({ name: 'web', program: 'node', port: '3000' }), null);
});

// --- SetupFlow: when it opens, and what its buttons do ---

class Browser {
  constructor(search = '') {
    this.location = { pathname: '/', search };
    this.history = { replaceState: (_state, _title, url) => { this.location.search = url.includes('?') ? url.slice(url.indexOf('?')) : ''; } };
    this.items = new Map();
    this.storage = { getItem: (key) => this.items.get(key) ?? null, setItem: (key, value) => this.items.set(key, value) };
  }
}

function flow(search = '', api = {}) {
  const doc = new FakeDocument(ids);
  installDocument(doc);
  const browser = new Browser(search);
  const notices = [];
  const setup = new SetupFlow({
    api, doc, ...browser, notify: (text, isError) => notices.push({ text, isError }),
    run: async (call, _done) => { setup.state = await call(); setup.render(setup.state); },
    clear: () => notices.push({ cleared: true }),
  });
  return { setup, doc, browser, notices };
}

test('a first run with no folder opens the walkthrough, and nothing else does', () => {
  const first = flow();
  first.setup.maybeOpen(machine(), false);
  assert.equal(first.browser.location.search, '?setup=welcome');
  // But not when a tab was asked for, a folder exists, or it was put away
  for (const [search, state, closed] of [['?tab=services', machine(), false], ['', withFolder(), false], ['', machine(), true]]) {
    const other = flow(search);
    if (closed) other.browser.storage.setItem('cs-powerhouse-hub-setup-closed', '1');
    other.setup.maybeOpen(state, search.includes('tab'));
    assert.ok(!other.browser.location.search.includes('setup'), `${search} ${closed}`);
  }
});

test('while it shows, the page it replaces is hidden, and putting it away brings that page back and keeps it away', () => {
  const { setup, doc, browser } = flow('?setup=welcome');
  setup.render(machine());
  assert.equal(doc.getElementById('setup').hidden, false);
  assert.equal(doc.getElementById('main').hidden, true);
  // When the person skips setup
  setup.close();
  // Then the tabs are back, the address is clean, and a later first run does not reopen it
  assert.equal(doc.getElementById('main').hidden, false);
  assert.equal(doc.getElementById('setup').hidden, true);
  assert.equal(browser.location.search, '');
  const again = flow();
  again.browser.items = browser.items;
  again.setup.maybeOpen(machine(), false);
  assert.equal(again.browser.location.search, '');
});

test('Help reopens it even after it was put away', () => {
  const { setup, browser } = flow();
  setup.state = withFolder();
  browser.storage.setItem('cs-powerhouse-hub-setup-closed', '1');
  const handled = setup.onClick({ dataset: { action: 'setup-go', step: 'welcome' } });
  assert.equal(handled, true);
  assert.equal(browser.location.search, '?setup=welcome');
});

test('adding a folder moves on to what was found, but a refused folder stays put', async () => {
  const added = flow('?setup=folder', { addRoot: async () => withFolder() });
  added.setup.state = machine();
  added.doc.getElementById('setup-folder').value = 'C:\\code';
  await added.setup.addFolder();
  assert.equal(added.browser.location.search, '?setup=found');
  assert.equal(added.doc.getElementById('setup-folder').value, '');
  const refused = flow('?setup=folder', { addRoot: async () => machine() });
  refused.setup.state = machine();
  await refused.setup.addFolder();
  assert.equal(refused.browser.location.search, '?setup=folder');
});

test('declaring writes only what the person confirmed, then moves on to starting it', async () => {
  const sent = [];
  const api = {
    suggestService: async () => ({ suggestion: { executable: 'node', args: ['server.js'], reason: 'it holds server.js' }, has_manifest: false }),
    declareService: async (body) => { sent.push(body); return withFolder({ services: [service('blog')] }); },
  };
  const { setup, doc, browser, notices } = flow('?setup=declare', api);
  setup.state = withFolder();
  await setup.pick('blog');
  // The suggestion fills the form, and nothing has been written yet
  assert.equal(setup.declaring.program, 'node');
  assert.deepEqual(sent, []);
  // When the person presses the button with the fields as suggested
  Object.assign(doc.getElementById('setup-name'), { value: 'web' });
  Object.assign(doc.getElementById('setup-program'), { value: 'node' });
  Object.assign(doc.getElementById('setup-args'), { value: 'server.js' });
  Object.assign(doc.getElementById('setup-port'), { value: '' });
  await setup.writeDeclaration();
  // Then exactly those fields were sent, with no port, and the walkthrough moved to the run step
  assert.deepEqual(sent, [{ id: 'blog', name: 'web', program: 'node', args: 'server.js', port: null }]);
  assert.equal(browser.location.search, '?setup=run');
  assert.deepEqual(notices, []);
});

test('a refresh that changes a service while the form is open keeps what was typed', async () => {
  const api = { suggestService: async () => ({ suggestion: { executable: 'node', args: ['server.js'], reason: 'it holds server.js' }, has_manifest: false }) };
  const { setup, doc } = flow('?setup=declare', api);
  setup.state = withFolder();
  await setup.pick('blog');
  Object.assign(doc.getElementById('setup-name'), { value: 'typed by the person' });
  // When the page's refresh brings a state in which some other repository's service started
  let redrawn = 0;
  const paint = setup.painter.paint.bind(setup.painter);
  setup.painter.paint = (panel, key, build) => paint(panel, key, () => { redrawn += 1; return build(); });
  setup.render(withFolder({ services: [service('shop')] }));
  // Then the form was not redrawn: it is still the one the person was typing in
  assert.equal(redrawn, 0);
});

test('a form that is not valid sends nothing and says why', async () => {
  const sent = [];
  const { setup, doc, notices } = flow('?setup=declare', { declareService: async (body) => { sent.push(body); return machine(); } });
  setup.state = withFolder();
  setup.declaring = { id: 'blog', repository: 'blog', name: '', program: '', args: '', port: '' };
  for (const id of ['setup-name', 'setup-program', 'setup-args', 'setup-port']) doc.getElementById(id).value = '';
  await setup.writeDeclaration();
  assert.deepEqual(sent, []);
  assert.equal(notices.length, 1);
  assert.equal(notices[0].isError, true);
});

test('a repository that already has a launch file is flagged when it is picked', async () => {
  const api = { suggestService: async () => ({ suggestion: null, has_manifest: true }) };
  const { setup, notices } = flow('?setup=declare', api);
  setup.state = withFolder();
  await setup.pick('shop');
  assert.match(notices[0].text, /already has a \.claude\/launch\.json/);
  assert.equal(notices[0].isError, true);
});

test('the GitHub step asks the machine, and a failed ask reads as not signed in rather than as success', async () => {
  const ok = flow('?setup=github', { githubStatus: async () => ({ installed: true, signed_in: true, detail: 'gh is installed and signed in.' }) });
  ok.setup.state = withFolder();
  await ok.setup.checkGithub();
  assert.equal(ok.setup.github.signed_in, true);
  const failed = flow('?setup=github', { githubStatus: async () => { throw new Error('Hub not answering'); } });
  failed.setup.state = withFolder();
  await failed.setup.checkGithub();
  assert.equal(failed.setup.github.signed_in, false);
  assert.match(failed.setup.github.detail, /not answering/);
});

test('a declaration that produced no service leaves the walkthrough on the declare step', async () => {
  const { setup, doc, browser } = flow('?setup=declare', { declareService: async () => withFolder() });
  setup.state = withFolder();
  setup.declaring = { id: 'blog', repository: 'blog', name: 'web', program: 'node', args: '', port: '' };
  Object.assign(doc.getElementById('setup-name'), { value: 'web' });
  Object.assign(doc.getElementById('setup-program'), { value: 'node' });
  Object.assign(doc.getElementById('setup-args'), { value: '' });
  Object.assign(doc.getElementById('setup-port'), { value: '' });
  await setup.writeDeclaration();
  assert.equal(browser.location.search, '?setup=declare');
});

test('moving on in the walkthrough puts away the last notice instead of leaving it on every later step', () => {
  const { setup, notices } = flow('?setup=found');
  setup.render(machine());
  notices.length = 0;
  // When the person presses Next, a notice from the step they left is cleared
  setup.onClick({ dataset: { action: 'setup-go', step: 'run' } });
  assert.deepEqual(notices[0], { cleared: true });
  // A click the walkthrough does not own leaves the notice alone
  notices.length = 0;
  assert.equal(setup.onClick({ dataset: { action: 'start' } }), false);
  assert.deepEqual(notices, []);
});
