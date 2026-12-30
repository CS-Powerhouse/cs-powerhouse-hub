// Wires the page: loads the state, paints each section, and forwards each button to the API.

import { HubApi } from './api.js';
import { CHECKS, checkNodes, freshnessRows } from './checks.js';
import { formatWhen } from './dates.js';
import { ListFilters } from './listfilter.js';
import { LogView } from './logview.js';
import { issueRefreshNotice } from './notices.js';
import { SectionPainter } from './painter.js';
import { PendingKeys } from './pending.js';
import { SetupFlow } from './setup.js';
import { button } from './dom.js';
import { changeRows, issueRows, repoRows, rootRows, serviceRows } from './render.js';
import { answerText, bandItems, bandNodes, paintFaultCount, summarize } from './summary.js';
import { SideMenu } from './sidemenu.js';
import { TabSet } from './tabs.js';

const REFRESH_MS = 5000;
const TAB_NAMES = ['services', 'repositories', 'checks', 'folders'];
const REPOSITORY_VIEWS = ['list', 'changes', 'issues'];
// The list each tab, or repository view, shows (listfilter.js).
const LIST_OF = { services: 'services', list: 'repos', changes: 'changes', issues: 'issues', checks: 'checks', folders: 'roots' };
// Links made before the repository views were tabs named a heading.
const OLD_ANCHORS = { '#changes-title': 'changes', '#issues-title': 'issues' };

class HubPage {
  constructor(api, doc, tabs, views, browser) {
    this.api = api;
    this.doc = doc;
    this.tabs = tabs;
    this.views = views;
    this.filters = new ListFilters(doc, () => this.listOnScreen(), () => tabs.remember());
    tabs.extra = () => this.filters.address();
    this.setup = new SetupFlow({ api, doc, ...browser, notify: (text, isError) => this.notify(text, isError),
      run: (call, done, key) => this.run(call, done, key), clear: () => this.dismiss() });
    // The first state decides the opening tab when the address names none: Folders on a first run.
    this.placed = false;
    this.painter = new SectionPainter(doc);
    this.logView = new LogView(api, doc.getElementById('log'));
    // Set when the last failure was the refresh itself, so the next good refresh can clear it.
    this.refreshFailed = false;
    this.pending = new PendingKeys();
  }

  start() {
    this.doc.addEventListener('click', (event) => this.onClick(event));
    this.byId('tablist').addEventListener('keydown', (event) => this.tabs.onKey(event));
    this.byId('repo-views').addEventListener('keydown', (event) => this.views.onKey(event));
    this.views.show(this.views.requested || REPOSITORY_VIEWS[0], { remember: false });
    this.tabs.show(this.tabs.requested || TAB_NAMES[0], { remember: false });
    this.filters.restore(new URLSearchParams(this.tabs.location.search));
    this.byId('add-root').addEventListener('submit', (event) => this.onAddRoot(event));
    this.doc.addEventListener('submit', (event) => { if (this.setup.onSubmit(event.target)) event.preventDefault(); });
    this.doc.addEventListener('input', () => this.setup.onInput());
    this.refresh();
    setInterval(() => this.refresh(), REFRESH_MS);
  }

  listOnScreen() {
    return LIST_OF[this.tabs.current === 'repositories' ? this.views.current : this.tabs.current];
  }

  byId(id) {
    return this.doc.getElementById(id);
  }

  async refresh() {
    try {
      this.render(await this.api.state());
      if (this.refreshFailed) this.dismiss();
      this.refreshFailed = false;
    } catch (error) {
      this.refreshFailed = true;
      this.notify(error.message, true);
      return;
    }
    if (this.logView.isOpen) await this.readLog();
  }

  // Runs one action; `done` is the confirmation, or a function of the answer giving [text, isError].
  // A second press with the same `key` while the first is out is ignored.
  run(call, done, key = null) {
    return key ? this.pending.once(key, () => this.perform(call, done)) : this.perform(call, done);
  }

  async perform(call, done) {
    try {
      const state = await call();
      if (state && state.projects) this.render(state);
      const [text, isError] = typeof done === 'function' ? done(state) : [done, false];
      this.notify(text, isError);
    } catch (error) {
      this.notify(error.message, true);
    }
    // What the person did now owns the notice; a later good refresh must not clear it.
    this.refreshFailed = false;
  }

  render(state) {
    const scanned = state.projects.length;
    const counts = summarize(state);
    this.byId('answer').textContent = answerText(counts);
    this.byId('version').textContent = state.version ? `v${state.version}` : '';
    this.painter.paint('summary', counts, (data) => bandNodes(bandItems(data)));
    if (!this.placed) {
      this.placed = true;
      this.setup.maybeOpen(state, Boolean(this.tabs.requested));
      if (!this.tabs.requested && !state.roots.length) this.tabs.show('folders', { remember: false });
    }
    this.painter.paint('services', { services: state.services, scanned }, serviceRows);
    this.painter.paint('repos', { projects: state.projects, issues: state.issues, roots: state.roots }, repoRows);
    this.painter.paint('changes', { changes: state.changes, scanned }, changeRows);
    this.painter.paint('issues', state.issues, issueRows);
    CHECKS.forEach((check) => this.painter.paint(check.id, { report: state[check.state], scanned },
      (data) => checkNodes(check, data.report, data.scanned)));
    paintFaultCount(this.byId('checks-count'), counts.attention);
    this.painter.paint('freshness', state.last_checked, freshnessRows);
    this.painter.paint('roots', state.roots, rootRows);
    this.byId('scanned-at').textContent = state.scanned_at ? `Scanned ${formatWhen(state.scanned_at)}` : 'Not scanned yet';
    this.setup.render(state);
    this.filters.draw();
  }

  onClick(event) {
    const target = event.target.closest('a[data-tab], a[data-action], button');
    if (!target) return;
    if (this.setup.onClick(target)) {
      event.preventDefault();
      return;
    }
    if (target.dataset.tab) {
      event.preventDefault();
      this.openTab(target.dataset.tab, target.dataset.target, target.dataset.view);
      return;
    }
    if (target.dataset.view) {
      this.views.show(target.dataset.view);
      return;
    }
    const { action, id, path } = target.dataset;
    const actions = {
      start: () => this.run(() => this.api.start(id).then(() => this.api.state()), 'Started.', `start:${id}`),
      stop: () => this.run(() => this.api.stop(id).then(() => this.api.state()), 'Stopped.', `stop:${id}`),
      log: () => this.openLog(id),
      'remove-root': () => this.run(() => this.api.removeRoot(path), 'Folder removed.', `remove-root:${path}`),
      dismiss: () => this.dismiss(),
    };
    if (actions[action]) actions[action]();
    else if (target.id === 'scan') this.run(() => this.api.scan(), 'Scanned.', 'scan');
    else if (target.id === 'refresh-issues') this.run(() => this.api.refreshIssues(), issueRefreshNotice);
    else if (target.id === 'close-log') this.closeLog();
  }

  // A tab button, a count in the summary, or an empty state's link: show the tab, then its target.
  openTab(name, targetId, view) {
    if (view) this.views.show(view, { remember: false });
    this.tabs.show(name, { focus: !targetId });
    this.setup.render(this.setup.state);
    const target = targetId && this.byId(targetId);
    if (!target) return;
    target.scrollIntoView({ block: 'start' });
    if (target.matches('input, button')) target.focus();
  }

  onAddRoot(event) {
    event.preventDefault();
    const input = this.byId('root-path');
    this.run(() => this.api.addRoot(input.value).then((state) => { input.value = ''; return state; }),
      'Folder added and scanned.', 'add-root');
  }

  async openLog(id) {
    this.byId('log-title').textContent = `Log: ${id}`;
    this.tabs.show('services');
    this.setup.render(this.setup.state);
    this.byId('log-section').hidden = false;
    try {
      await this.logView.open(id);
    } catch (error) {
      this.notify(error.message, true);
    }
    this.byId('log').focus();
  }

  closeLog() {
    this.logView.close();
    this.byId('log-section').hidden = true;
  }

  async readLog() {
    try {
      await this.logView.read();
    } catch (error) {
      this.notify(error.message, true);
    }
  }

  notify(text, isError) {
    const notice = this.byId('notice');
    notice.replaceChildren(this.doc.createTextNode(`${text} `), button('Dismiss', 'dismiss'));
    notice.classList.toggle('is-error', isError);
    notice.hidden = false;
  }

  dismiss() {
    const notice = this.byId('notice');
    notice.classList.remove('is-error');
    notice.hidden = true;
  }
}

// The API is built first: it takes the launch token out of the address before the tabs write to it.
const api = new HubApi(window.location, window.sessionStorage, window.history);
const browser = { location: window.location, history: window.history, storage: window.localStorage };
const views = new TabSet(document, window.location, window.history, REPOSITORY_VIEWS, { param: 'view', anchors: OLD_ANCHORS });
const tabs = new TabSet(document, window.location, window.history, TAB_NAMES).nest('repositories', views);
// Kept in step with the media query in app.css under which the header becomes a left menu.
new SideMenu(document, window.localStorage, window.matchMedia('(min-width: 1024px)')).start();
new HubPage(api, document, tabs, views, browser).start();
