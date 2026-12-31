// Turns tasks, ideas and alerts into rows. Text goes in with textContent only (dom.js), so
// nothing a person typed or imported can run as script. What a press or a change does is work.js's.

import { formatDay } from './dates.js';
import { button, element, empty, headRow, tabLink, withCode } from './dom.js';

// The most characters a title, a step or an idea may hold: hub/work/rules.py refuses more (a test holds the two equal).
export const TEXT_MAX = 500;
export const STATE_WORDS = { waiting: 'Waiting on you', open: 'Open', on_hold: 'On hold', done: 'Done' };
// How many of a repository's tasks its row names before it only counts the rest.
const NAMED_TASKS = 3;

export const isOverdue = (task, today) => Boolean(task.due && task.state !== 'done' && task.due < today);

function option(value, words) {
  const node = element('option', null, words);
  node.value = value;
  return node;
}

// The choice of repository, on the add form and on each task. A task whose repository left the scan keeps it as a choice.
export function repositoryOptions(projects, missingName) {
  const kept = missingName ? [option('__missing', `${missingName} (not found)`)] : [];
  return [option('', 'No repository'), ...kept, ...[...projects]
    .sort((one, other) => one.name.localeCompare(other.name))
    .map((project) => option(project.id, project.name))];
}

function control(tag, { id, label, change, task, value }) {
  const node = element(tag);
  node.id = id;
  node.setAttribute('aria-label', label);
  node.dataset.change = change;
  node.dataset.task = task;
  if (value !== undefined) node.value = value;
  return node;
}

// A text box with its own button; pressing Enter in it does the same.
function lineForm({ kind, task, id, label, value, verb }) {
  const form = element('form', 'toolbar');
  form.dataset.form = kind;
  form.dataset.task = task;
  const input = element('input');
  Object.assign(input, { id, type: 'text', name: 'text', maxLength: TEXT_MAX, autocomplete: 'off', required: true, value });
  input.setAttribute('aria-label', label);
  input.dataset.keep = value;
  const submit = element('button', null, verb);
  submit.type = 'submit';
  form.append(input, submit);
  return form;
}

function checklist(task) {
  const list = element('ul', 'steps');
  task.steps.forEach((step) => {
    const item = element('li');
    const label = element('label');
    const box = control('input', { id: `step-${step.id}`, label: step.text, change: 'step', task: task.id });
    box.type = 'checkbox';
    box.checked = step.done;
    box.dataset.step = step.id;
    label.append(box, ' ', element('span', null, step.text));
    item.append(label, button('Remove', 'step-remove', { id: task.id, step: step.id }, `Remove step ${step.text}`));
    list.append(item);
  });
  return list;
}

function editor(task, projects) {
  const box = element('div', 'task-edit');
  const state = control('select', { id: `state-${task.id}`, label: 'State', change: 'task-state', task: task.id });
  state.append(...Object.entries(STATE_WORDS).map(([value, words]) => option(value, words)));
  state.value = task.state;
  const due = control('input', { id: `due-${task.id}`, label: 'Due date', change: 'task-due', task: task.id });
  due.type = 'date';
  due.value = task.due || '';
  due.dataset.keep = due.value;
  const missing = task.repository_path && !task.project_id;
  const repository = control('select', { id: `repository-${task.id}`, label: 'Repository', change: 'task-project', task: task.id });
  repository.append(...repositoryOptions(projects, missing ? task.repository : null));
  repository.value = missing ? '__missing' : task.project_id || '';
  const facts = element('div', 'toolbar');
  facts.append(state, due, repository, button('Remove task', 'task-remove', { id: task.id, title: task.title }));
  box.append(
    lineForm({ kind: 'step-add', task: task.id, id: `add-step-${task.id}`, label: 'New checklist step', value: '', verb: 'Add step' }),
    facts,
    lineForm({ kind: 'rename', task: task.id, id: `title-${task.id}`, label: 'Task', value: task.title, verb: 'Rename' }),
  );
  return box;
}

function repositoryCell(task) {
  if (!task.repository) return element('span');
  if (task.project_id) return element('span', 'project', task.repository);
  const cell = element('span', 'status status-notice');
  cell.append(element('span', 'project', task.repository), ' not found');
  return cell;
}

function taskRow(task, { projects, today, open }) {
  const node = element('details', 'row');
  node.dataset.task = task.id;
  node.open = open.has(task.id);
  const summary = element('summary');
  summary.id = `task-${task.id}`;
  const due = element('span', isOverdue(task, today) ? 'status status-failure' : null,
    task.due ? `${isOverdue(task, today) ? 'Overdue ' : ''}${formatDay(task.due)}` : '');
  const made = task.steps.filter((step) => step.done).length;
  summary.append(element('strong', 'name', task.title), repositoryCell(task), due,
    element('span', 'muted', task.steps.length ? `${made} of ${task.steps.length}` : ''));
  const body = element('div', 'task-body');
  body.append(checklist(task), editor(task, projects));
  node.append(summary, body);
  return node;
}

// Grouped by state, what is waiting on the person first; within a group, the soonest due first.
export function taskRows({ tasks, projects, today, open }) {
  if (!tasks.length) return [empty('No tasks yet. Write one above, or press Add task beside a repository.')];
  const soonest = (one, other) => (one.due || '9999').localeCompare(other.due || '9999');
  const groups = Object.entries(STATE_WORDS).flatMap(([state, words]) => {
    const members = tasks.filter((task) => task.state === state).sort(soonest);
    return members.length ? [element('h4', 'row-group', words), ...members.map((task) => taskRow(task, { projects, today, open }))] : [];
  });
  return [headRow('', 'Task', 'Repository', 'Due', 'Checklist'), ...groups];
}

export function ideaRows(ideas, formatWhen) {
  if (!ideas.length) return [empty('No ideas yet. Save a thought above; turn it into a task when you mean to do it.')];
  return ideas.map((idea) => {
    const node = element('div', 'row');
    const actions = element('span', 'idea-actions');
    actions.append(button('Make a task', 'idea-promote', { id: idea.id }, `Make a task of: ${idea.text}`),
      button('Remove', 'idea-remove', { id: idea.id, title: idea.text }, `Remove idea: ${idea.text}`));
    node.append(element('span', 'name', idea.text), element('span', 'muted', formatWhen(idea.created_at)), actions);
    return node;
  });
}

const ALERT_WORDS = { failure: 'Fix', notice: 'Look' };

export function alertRows({ alerts, scanned }) {
  if (!alerts.length) {
    return [empty(scanned ? 'Nothing needs a look.' : 'Nothing to list yet: add a folder and this fills from what the checks find.')];
  }
  const rows = alerts.map((alert) => {
    const node = element('div', 'row');
    const where = element('span');
    where.append(tabLink(alert.tab, null, 'Open'));
    node.append(element('span', `status status-${alert.tone}`, ALERT_WORDS[alert.tone]), element('strong', 'name', alert.about),
      withCode(alert.what), withCode(alert.action), where);
    return node;
  });
  return [headRow('', 'About', 'What is wrong', 'What to do', ''), ...rows];
}

// A repository row's tasks: the button that adds one, and the unfinished ones it already has.
export function repositoryTasks(project, tasks, today) {
  const cell = element('span', 'tasks-cell');
  cell.append(button('Add task', 'task-new', { id: project.id }, `Add a task for ${project.name}`));
  const mine = tasks.filter((task) => task.project_id === project.id && task.state !== 'done');
  if (!mine.length) return { cell, list: null };
  const list = element('ul', 'row-tasks');
  mine.slice(0, NAMED_TASKS).forEach((task) => {
    const words = [task.state === 'open' ? '' : STATE_WORDS[task.state].toLowerCase(),
      task.due ? `${isOverdue(task, today) ? 'overdue' : 'due'} ${formatDay(task.due)}` : ''].filter(Boolean).join(', ');
    const item = element('li');
    item.append(element('span', null, task.title), element('span', 'muted', words ? ` (${words})` : ''));
    list.append(item);
  });
  if (mine.length > NAMED_TASKS) {
    const more = element('li');
    more.append(tabLink('tasks', null, `${mine.length - NAMED_TASKS} more`, 'todo'));
    list.append(more);
  }
  return { cell, list };
}
