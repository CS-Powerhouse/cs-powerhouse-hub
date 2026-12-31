// The Tasks, Ideas and Alerts lists: draws them from the state and sends what a person does.

import { formatWhen, todayIso } from './dates.js';
import { importNotice } from './notices.js';
import { SentWords } from './sent-words.js';
import { alertRows, ideaRows, repositoryOptions, taskRows } from './work-render.js';

// The largest file the app imports: hub/work/transfer.py refuses more.
export const MAX_IMPORT_BYTES = 5 * 1024 * 1024;

export class WorkPage {
  // `run(call, done, key)` runs an action and shows its outcome; `open()` shows the task list.
  constructor({ api, doc, painter, run, notify, open, ask, sent = new SentWords(doc) }) {
    Object.assign(this, { api, doc, painter, run, notify, open, ask, sent });
    this.opened = new Set();
    this.projects = [];
  }

  byId(id) {
    return this.doc.getElementById(id);
  }

  start() {
    this.doc.addEventListener('submit', (event) => { if (this.onSubmit(event.target)) event.preventDefault(); });
    this.doc.addEventListener('change', (event) => this.onChange(event.target));
    // A date box reports each date it passes through while one is typed, so a typed date is sent when the
    // box is left, or on Enter. One picked from the calendar is whole and is sent at once.
    this.doc.addEventListener('focusout', (event) => {
      this.sendDue(event.target);
      if (this.typing === event.target) this.typing = null;
    });
    this.doc.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') this.sendDue(event.target);
      else if (event.target.dataset?.change === 'task-due') this.typing = event.target;
    });
    // `toggle` does not bubble, so it is caught on the way down: a redraw keeps open what was open.
    this.byId('tasks').addEventListener('toggle', (event) => {
      const { task } = event.target.dataset;
      if (event.target.open) this.opened.add(task);
      else this.opened.delete(task);
    }, true);
  }

  render(state) {
    this.projects = state.projects;
    const names = state.projects.map((project) => [project.id, project.name]);
    this.painter.paint('task-repository', names, () => repositoryOptions(state.projects));
    this.byId('work-error').textContent = state.work_error || '';
    this.byId('work-error').hidden = !state.work_error;
    this.paintTasks({ tasks: state.tasks, names, today: todayIso() });
    this.painter.paint('ideas', state.ideas, (ideas) => ideaRows(ideas, formatWhen));
    this.painter.paint('alerts', { alerts: state.alerts, scanned: state.projects.length }, alertRows);
  }

  // A redraw replaces the boxes, so what was typed and not yet sent is carried over (the painter keeps the
  // focus). A box's `data-keep` is what it was drawn with: a value that differs from it is the person's.
  // While a date box has focus the list is left alone (a redraw would move the cursor inside the date),
  // except to show a date just picked.
  paintTasks(data) {
    const list = this.byId('tasks');
    const active = this.doc.activeElement;
    const { picked } = this;
    this.picked = false;
    if (!picked && active?.dataset?.change === 'task-due' && list.contains?.(active)) return;
    const typed = [...(list.querySelectorAll?.('input[data-keep]') || [])]
      .filter((input) => input.type !== 'date' && input.value !== input.dataset.keep).map(({ id, value }) => ({ id, value }));
    const drawn = this.painter.paint('tasks', data, ({ tasks, today }) =>
      taskRows({ tasks, today, projects: this.projects, open: this.opened }));
    if (!drawn) return;
    typed.forEach(({ id, value }) => {
      const input = this.byId(id);
      if (input) input.value = value;
    });
  }

  // Sends a task's due date if the box holds a whole one that differs from what was saved.
  sendDue(input) {
    if (input?.dataset?.change !== 'task-due' || input.validity?.badInput || input.value === input.dataset.keep) return;
    this.sendBox(input, 'tasks/update', { id: input.dataset.task, due: input.value }, 'Task saved.');
  }

  send(path, body, done, key = path) {
    return this.run(() => this.api.change(path, body), done, `${key}:${JSON.stringify(body)}`);
  }

  // Sends what a box in the task list holds and keeps showing it (a title, a due date). While it is on
  // its way the box counts as sent, so the redraw that answers shows what was saved; if the app refuses
  // it, the words count as the person's again.
  async sendBox(input, path, body, done) {
    const drawnWith = input.dataset.keep;
    input.dataset.keep = input.value;
    let taken = false;
    await this.send(path, body, () => {
      taken = true;
      return [done, false];
    });
    if (!taken) input.dataset.keep = drawnWith;
  }

  // Sends what `boxes` hold and, once the app has taken it, takes those words out of them.
  sendAndEmpty(boxes, path, body, done) {
    return this.sent.emptyOnSave(boxes, (empty) => this.send(path, body, () => {
      empty();
      return [done, false];
    }));
  }

  onSubmit(form) {
    if (form.id === 'add-task') {
      const title = this.byId('task-title');
      const due = this.byId('task-due');
      const body = { title: title.value, project: this.byId('task-repository').value, due: due.value };
      this.sendAndEmpty([title, due], 'tasks/add', body, 'Task added.');
      return true;
    }
    if (form.id === 'add-idea') {
      const input = this.byId('idea-text');
      this.sendAndEmpty([input], 'ideas/add', { text: input.value }, 'Idea saved.');
      return true;
    }
    const { form: kind, task } = form.dataset;
    const input = form.elements?.text;
    if (kind === 'step-add') {
      this.sendAndEmpty([input], 'tasks/steps/add', { id: task, text: input.value }, 'Step added.');
      return true;
    }
    if (kind === 'rename') {
      this.sendBox(input, 'tasks/update', { id: task, title: input.value }, 'Task renamed.');
      return true;
    }
    return false;
  }

  onChange(target) {
    if (target.id === 'import-file') return this.importFile(target);
    const { change, task, step } = target.dataset;
    if (change === 'task-due' && this.typing !== target) {
      this.picked = true;
      this.sendDue(target);
    } else if (change === 'step') this.send('tasks/steps/set', { id: task, step: Number(step), done: target.checked }, 'Checklist saved.');
    else if (change === 'task-state') this.send('tasks/update', { id: task, state: target.value }, 'Task saved.');
    else if (change === 'task-project' && target.value !== '__missing') {
      this.send('tasks/update', { id: task, project: target.value }, 'Task saved.');
    }
    return undefined;
  }

  // Answers whether the press was one of these lists'.
  onClick(target) {
    const { action, id, step, title } = target.dataset;
    const actions = {
      'task-new': () => this.startTask(id),
      'task-remove': () => this.ask(`Remove the task "${title}"? This cannot be undone.`) && this.send('tasks/remove', { id }, 'Task removed.'),
      'step-remove': () => this.send('tasks/steps/remove', { id, step: Number(step) }, 'Step removed.'),
      'idea-promote': () => this.send('ideas/promote', { id }, 'Moved to Tasks.'),
      'idea-remove': () => this.ask(`Remove the idea "${title}"? This cannot be undone.`) && this.send('ideas/remove', { id }, 'Idea removed.'),
      'export-work': () => this.exportWork(),
    };
    if (!actions[action]) return false;
    actions[action]();
    return true;
  }

  startTask(projectId) {
    this.open();
    this.byId('task-repository').value = projectId;
    this.byId('task-title').focus();
  }

  async exportWork() {
    try {
      const document_ = await this.api.exportWork();
      const link = this.doc.createElement('a');
      link.href = URL.createObjectURL(new Blob([JSON.stringify(document_, null, 2)], { type: 'application/json' }));
      link.download = `hub-tasks-and-ideas-${todayIso()}.json`;
      link.click();
      URL.revokeObjectURL(link.href);
      this.notify(`Exported ${document_.tasks.length} tasks and ${document_.ideas.length} ideas.`, false);
    } catch (error) {
      this.notify(error.message, true);
    }
  }

  async importFile(input) {
    const file = input.files[0];
    input.value = '';
    if (!file) return;
    let document_;
    try {
      if (file.size > MAX_IMPORT_BYTES) throw new Error('it is larger than 5 MB');
      document_ = JSON.parse(await file.text());
    } catch (error) {
      this.notify(`${file.name} was not imported: ${error.message}`, true);
      return;
    }
    await this.run(() => this.api.change('work/import', document_), (state) => importNotice(state.imported), 'import');
  }
}
