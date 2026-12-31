// Tasks, ideas and alerts on the page, given / when / then, run by `node --test` (tests/test_page_scripts.py).

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FakeDocument, installDocument } from './fakedom.mjs';

installDocument(new FakeDocument());
const { alertRows, ideaRows, repositoryTasks, taskRows } = await import('../../static/work-render.js');
const { formatDay, todayIso } = await import('../../static/dates.js');
const { importNotice } = await import('../../static/notices.js');
const { repoRows } = await import('../../static/render.js');
const { SectionPainter } = await import('../../static/painter.js');
const { WorkPage } = await import('../../static/work.js');

const task = (fields) => ({ id: 't1', title: 'Ship', state: 'open', due: null, project_id: null, repository: null,
  repository_path: null, steps: [], ...fields });
const rows = (nodes) => nodes.filter((node) => node.className === 'row');
const texts = (nodes) => nodes.map((node) => node.textContent);
const draw = (tasks) => taskRows({ tasks, projects: [], today: '2027-03-10', open: new Set() });
// Every node under `node`, itself included.
const all = (node) => [node, ...(node.children || []).filter((child) => typeof child !== 'string').flatMap(all)];

test('a stored day reads as mm/dd/YYYY and today is written the same way it is stored', () => {
  assert.equal(formatDay('2027-03-05'), '03/05/2027');
  assert.equal(todayIso(new Date(2027, 0, 9, 23, 59)), '2027-01-09');
});

test('tasks are grouped by state, what waits on you first, and the soonest due first', () => {
  const drawn = draw([task({ id: 'a', title: 'someday' }), task({ id: 'b', title: 'soon', due: '2027-03-20' }),
    task({ id: 'c', title: 'mine to answer', state: 'waiting' }), task({ id: 'd', title: 'finished', state: 'done' })]);
  assert.deepEqual(texts(drawn.filter((node) => node.className === 'row-group')), ['Waiting on you', 'Open', 'Done']);
  assert.deepEqual(rows(drawn).map((node) => node.dataset.task), ['c', 'b', 'a', 'd']);
});

test('a task past its day says it is overdue, and a finished one does not', () => {
  const [late] = rows(draw([task({ due: '2027-03-09' })]));
  assert.match(late.textContent, /Overdue 03\/09\/2027/);
  const [finished] = rows(draw([task({ due: '2027-03-09', state: 'done' })]));
  assert.doesNotMatch(finished.textContent, /Overdue/);
});

test('a task whose repository left the scan still names it and says it was not found', () => {
  const [line] = rows(draw([task({ repository: 'shop', repository_path: 'C:\\code\\shop' })]));
  assert.match(line.textContent, /shop not found/);
});

test('a title or idea with markup in it is shown as the words typed', () => {
  const words = '<img src=x onerror=alert(1)>';
  const [line] = rows(draw([task({ title: words })]));
  assert.ok(all(line).some((node) => node.tagName === 'strong' && node.textContent === words));
  assert.ok(all(line).every((node) => node.tagName !== 'img'));
  const [idea] = ideaRows([{ id: 'i', text: words, created_at: 0 }], () => 'then');
  assert.equal(idea.children[0].textContent, words);
});

test('empty lists say what would fill them', () => {
  assert.match(texts(draw([]))[0], /No tasks yet/);
  assert.match(ideaRows([], String)[0].textContent, /No ideas yet/);
  assert.equal(alertRows({ alerts: [], scanned: 2 })[0].textContent, 'Nothing needs a look.');
  assert.match(alertRows({ alerts: [], scanned: 0 })[0].textContent, /add a folder/);
});

test('an alert says what is wrong, what to do, and links to where its rows are', () => {
  const alert = { tone: 'failure', about: 'shop: web', what: 'stopped on its own', action: 'Read its log.', tab: 'services' };
  const [line] = rows(alertRows({ alerts: [alert], scanned: 1 }));
  assert.match(line.textContent, /Fixshop: webstopped on its ownRead its log\.Open/);
  assert.ok(all(line).some((node) => node.dataset?.tab === 'services'));
});

test('a repository row shows its unfinished tasks and offers to add one', () => {
  const tasks = [task({ project_id: 'shop', title: 'one' }), task({ project_id: 'shop', title: 'two', state: 'waiting' }),
    task({ project_id: 'shop', title: 'old', state: 'done' }), task({ project_id: 'blog', title: 'other' })];
  const { cell, list } = repositoryTasks({ id: 'shop', name: 'shop' }, tasks, '2027-03-10');
  assert.equal(cell.children[0].dataset.action, 'task-new');
  assert.deepEqual(texts(list.children), ['one', 'two (waiting on you)']);
});

test('a repository with many tasks names three and links to the rest', () => {
  const tasks = [1, 2, 3, 4, 5].map((number) => task({ id: `t${number}`, project_id: 'shop', title: `${number}` }));
  const { list } = repositoryTasks({ id: 'shop', name: 'shop' }, tasks, '2027-03-10');
  assert.equal(list.children.length, 4);
  assert.equal(list.children[3].textContent, '2 more');
});

test('a repository with no task adds no line under its row', () => {
  const projects = [{ id: 'shop', name: 'shop', git: { branch: 'main' } }];
  const [quiet] = rows(repoRows({ projects, issues: {}, roots: ['C:\\code'], tasks: [] }));
  assert.equal(quiet.children.length, 5);
  const [busy] = rows(repoRows({ projects, issues: {}, roots: ['C:\\code'], tasks: [task({ project_id: 'shop' })] }));
  assert.equal(busy.children.length, 6);
});

test('the import notice says what was added and that nothing here was overwritten', () => {
  const counts = { tasks_added: 1, ideas_added: 2, already_here: 0, kept_yours: 0 };
  assert.deepEqual(importNotice(counts), ['Added 1 task and 2 ideas.', false]);
  const [text] = importNotice({ tasks_added: 0, ideas_added: 0, already_here: 3, kept_yours: 1 });
  assert.equal(text, 'Added 0 tasks and 0 ideas. 3 already here. 1 differs from the file; yours was kept.');
});

// The page's work lists over a fake document, recording what is sent instead of sending it.
function workPage({ confirm = true, fail = false } = {}) {
  const doc = new FakeDocument(['tasks', 'ideas', 'alerts', 'work-error', 'task-repository', 'task-title', 'task-due',
    'idea-text', 'add-task']);
  const sent = [];
  const notices = [];
  const api = { change: async (path, body) => { sent.push([path, body]); if (fail) throw new Error('no'); return {}; } };
  const run = async (call, done) => {
    try {
      const state = await call();
      notices.push(typeof done === 'function' ? done(state)[0] : done);
    } catch (error) {
      notices.push(error.message);
    }
  };
  const page = new WorkPage({ api, doc, painter: new SectionPainter(doc), run, ask: () => confirm,
    notify: (text) => notices.push(text), open: () => { page.shown = true; } });
  return { page, doc, sent, notices };
}

test('adding a task sends the words, repository and day, and empties the box once the app has it', async () => {
  const { page, doc, sent } = workPage();
  Object.assign(doc.getElementById('task-title'), { value: 'Ship' });
  Object.assign(doc.getElementById('task-repository'), { value: 'shop' });
  Object.assign(doc.getElementById('task-due'), { value: '2027-03-05' });
  assert.equal(page.onSubmit({ id: 'add-task', dataset: {} }), true);
  await new Promise(setImmediate);
  assert.deepEqual(sent, [['tasks/add', { title: 'Ship', project: 'shop', due: '2027-03-05' }]]);
  assert.equal(doc.getElementById('task-title').value, '');
});

test('a save empties its boxes of what was sent and keeps what was typed since', async () => {
  const { page, doc } = workPage();
  const [title, due, idea] = ['task-title', 'task-due', 'idea-text'].map((id) => doc.getElementById(id));
  Object.assign(title, { value: 'Ship' });
  Object.assign(due, { value: '2027-03-05' });
  Object.assign(idea, { value: 'dark mode' });
  const step = { value: 'tape', dataset: { keep: '' } };
  // Given three saves on their way
  page.onSubmit({ id: 'add-task', dataset: {} });
  page.onSubmit({ id: 'add-idea', dataset: {} });
  page.onSubmit({ id: '', dataset: { form: 'step-add', task: 't1' }, elements: { text: step } });
  // When the person types on before the answers
  title.value = 'Ship Pack';
  due.value = '2027-04-01';
  idea.value = 'print view';
  step.value = 'tape boxes';
  await new Promise(setImmediate);
  // Then only the words sent are gone
  assert.deepEqual([title.value, due.value, idea.value, step.value], ['Pack', '2027-04-01', 'print view', 'boxes']);
});

test('a refused idea stays in the box to be fixed', async () => {
  const { page, doc, notices } = workPage({ fail: true });
  Object.assign(doc.getElementById('idea-text'), { value: 'dark mode', dataset: {} });
  page.onSubmit({ id: 'add-idea', dataset: {} });
  await new Promise(setImmediate);
  assert.equal(doc.getElementById('idea-text').value, 'dark mode');
  assert.deepEqual(notices, ['no']);
});

test('a task or idea is removed only after the person says yes', async () => {
  const press = async (answer) => {
    const { page, sent } = workPage({ confirm: answer });
    page.onClick({ dataset: { action: 'task-remove', id: 't1', title: 'Ship' } });
    page.onClick({ dataset: { action: 'idea-remove', id: 'i1', title: 'dark' } });
    await new Promise(setImmediate);
    return sent.map(([path]) => path);
  };
  assert.deepEqual(await press(false), []);
  assert.deepEqual(await press(true), ['tasks/remove', 'ideas/remove']);
});

test('Add task beside a repository opens the task list with that repository chosen', () => {
  const { page, doc } = workPage();
  assert.equal(page.onClick({ dataset: { action: 'task-new', id: 'shop' } }), true);
  assert.equal(page.shown, true);
  assert.equal(doc.getElementById('task-repository').value, 'shop');
  assert.equal(doc.activeElement, doc.getElementById('task-title'));
});

test('ticking a step and choosing a state send just that change', async () => {
  const { page, sent } = workPage();
  page.onChange({ dataset: { change: 'step', task: 't1', step: '4' }, checked: true });
  page.onChange({ dataset: { change: 'task-state', task: 't1' }, value: 'done' });
  page.onChange({ dataset: { change: 'task-project', task: 't1' }, value: '__missing' });
  await new Promise(setImmediate);
  assert.deepEqual(sent, [['tasks/steps/set', { id: 't1', step: 4, done: true }], ['tasks/update', { id: 't1', state: 'done' }]]);
});

test('a redraw keeps what was typed and not sent, and the focus', () => {
  const { page, doc } = workPage();
  const list = doc.getElementById('tasks');
  const state = (title) => ({ projects: [], tasks: [task({ title })], ideas: [], alerts: [] });
  page.render(state('Ship'));
  // Given words half typed in a task's step box
  const typing = { id: 'add-step-t1', value: 'half a st', dataset: { keep: '' } };
  list.contains = (node) => node === typing;
  list.querySelectorAll = () => [typing];
  doc.activeElement = typing;
  const redrawnBox = doc.createElement('input');
  doc.byId.set('add-step-t1', redrawnBox);
  // When the list is drawn again because something changed
  page.render(state('Ship it'));
  // Then the new box holds the words and has the focus
  assert.match(list.textContent, /Ship it/);
  assert.equal(redrawnBox.value, 'half a st');
  assert.equal(doc.activeElement, redrawnBox);
});

test('a refused step is still the words of the person, so a redraw keeps them', async () => {
  const { page } = workPage({ fail: true });
  const box = { value: 'a step', dataset: { keep: '' } };
  await page.sendBox(box, 'tasks/steps/add', {}, 'Step added.');
  assert.equal(box.dataset.keep, '');
});

test('the summary counts the tasks that are open or waiting on you, and links to them', async () => {
  const { bandItems, summarize } = await import('../../static/summary.js');
  const counts = summarize({ roots: ['C:\\code'], projects: [{ id: 'a' }], services: [], issues: {}, alerts: [],
    tasks: [task({}), task({ state: 'waiting' }), task({ state: 'on_hold' }), task({ state: 'done' })] });
  const item = bandItems(counts).find((one) => one.tab === 'tasks');
  assert.deepEqual([item.count, item.label, item.view], [2, 'tasks to do', 'todo']);
});
