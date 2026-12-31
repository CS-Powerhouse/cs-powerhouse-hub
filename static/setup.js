// The setup walkthrough's wiring: when it opens, which step shows, and what each of its buttons does.
// What a step contains is setup-model.js and setup-view.js; this keeps the one piece of state they need
// (the repository being declared, the last GitHub answer) and the address (?setup=<step>).

import { SectionPainter } from './painter.js';
import { SentWords } from './sent-words.js';
import { SetupModel, declarationProblem, launchFilePreview } from './setup-model.js';
import { setupNodes } from './setup-view.js';

const CLOSED_KEY = 'cs-powerhouse-hub-setup-closed';
const PANEL = 'setup-body';
// Hidden while the walkthrough shows: the page's own answer, summary and tabs, which it replaces.
const REPLACED = ['answer', 'summary', 'tablist', 'main'];

export class SetupFlow {
  // `notify(text, isError)` shows a notice; `run(call, done, key)` (a second press with the same key while one is out is ignored) is the page's way to run an action and show its outcome.
  // `clear()` puts away the notice on screen: a click in the walkthrough supersedes whatever the last one said.
  constructor({ api, doc, location, history, storage, notify, run, clear = () => {}, sent = new SentWords(doc) }) {
    Object.assign(this, { api, doc, location, history, storage, notify, run, clear, sent });
    this.painter = new SectionPainter(doc);
    this.github = null;
    this.declaring = null;
    this.state = null;
    this.autoOpened = false;
  }

  get requested() {
    return new URLSearchParams(this.location.search).get('setup');
  }

  get active() {
    return this.requested !== null;
  }

  // The first state decides: a first run with no folder and no other address opens the walkthrough, unless it was put away.
  maybeOpen(state, hasTabRequest) {
    if (this.autoOpened) return;
    this.autoOpened = true;
    if (hasTabRequest || this.active || state.roots.length || this.storage.getItem(CLOSED_KEY)) return;
    this.go('welcome');
  }

  go(step) {
    this.history.replaceState(null, '', `${this.location.pathname}?setup=${step}`);
    if (step === 'github') this.checkGithub();
    if (this.state) this.render(this.state);
  }

  // Puts the walkthrough away, and remembers it for this browser so an empty page does not bring it back.
  close() {
    this.storage.setItem(CLOSED_KEY, '1');
    this.declaring = null;
    this.history.replaceState(null, '', this.location.pathname);
    this.render(this.state);
  }

  render(state) {
    this.state = state;
    const shown = this.active;
    REPLACED.forEach((id) => { this.doc.getElementById(id).hidden = shown; });
    this.doc.getElementById('setup').hidden = !shown;
    if (!shown) return;
    const model = new SetupModel(state, this.github);
    const view = model.view(this.requested);
    if (view.current !== this.requested) this.history.replaceState(null, '', `${this.location.pathname}?setup=${view.current}`);
    // While a form is open the page's data is left out of the key (the view is built from it): a refresh must not redraw the form and drop what is typed.
    const data = { view, state: this.shown(state) };
    const key = { github: this.github, declaring: this.declaring && this.declaring.id, ...(this.declaring ? { step: view.current } : data) };
    // A second folder typed while the first is added is carried into the box the redraw makes.
    const typed = this.doc.getElementById('setup-folder')?.value;
    if (!this.painter.paint(PANEL, key, () => setupNodes(view, model, { declaring: this.declaring })) || !typed) return;
    const box = this.doc.getElementById('setup-folder');
    if (box) box.value = typed;
  }

  // The parts of the state the walkthrough draws, so a refresh that changed none of them redraws nothing and keeps what was typed.
  shown(state) {
    return { roots: state.roots, projects: state.projects, services: state.services, issues: state.issues && state.issues.projects };
  }

  // Answers whether the click was the walkthrough's.
  onClick(target) {
    const { action, step, id } = target.dataset;
    const handlers = {
      'setup-go': () => this.go(step),
      'setup-close': () => this.close(),
      'setup-pick': () => this.pick(id),
      'setup-cancel': () => { this.declaring = null; this.repaint(); },
      'setup-gh-check': () => this.checkGithub(),
    };
    if (!handlers[action]) return false;
    this.clear();
    handlers[action]();
    return true;
  }

  // Answers whether the submitted form was the walkthrough's.
  onSubmit(form) {
    const handlers = { 'setup-folder-form': () => this.addFolder(), 'setup-declare-form': () => this.writeDeclaration() };
    if (!handlers[form.id]) return false;
    handlers[form.id]();
    return true;
  }

  // Keeps the file preview in step with what is being typed, without redrawing (which would drop the cursor).
  onInput() {
    const preview = this.doc.getElementById('setup-preview');
    if (preview && this.declaring) preview.textContent = this.fields().preview;
  }

  repaint() {
    this.painter.forget(PANEL);
    this.render(this.state);
  }

  // Adds the folder and asks for the next step. The person stays on this one while the box still holds
  // words (another folder typed since, or one the app refused); the model keeps them here with no folder.
  async addFolder() {
    const input = this.doc.getElementById('setup-folder');
    await this.sent.emptyOnSave([input], (empty) => this.run(() => this.api.addRoot(input.value)
      .then((state) => { empty(); return state; }), 'Folder added and scanned.', 'add-root'));
    if (!this.doc.getElementById('setup-folder')?.value) this.go('found');
  }

  async pick(projectId) {
    const project = this.state.projects.find((each) => each.id === projectId);
    try {
      const answer = await this.api.suggestService(projectId);
      const suggestion = answer.suggestion;
      this.declaring = { id: projectId, repository: project.name, name: 'web', program: suggestion ? suggestion.executable : '',
        args: suggestion ? suggestion.args.join(' ') : '', port: '', reason: suggestion ? suggestion.reason : '' };
      if (answer.has_manifest) this.notify(`${project.name} already has a .claude/launch.json, so it will not be overwritten. Edit it to add a service.`, true);
    } catch (error) {
      this.notify(error.message, true);
      return;
    }
    this.repaint();
  }

  // The values in the form and the file they would make.
  fields() {
    const value = (id) => this.doc.getElementById(id).value;
    const typed = { name: value('setup-name'), program: value('setup-program'), args: value('setup-args'), port: value('setup-port') };
    return { ...typed, preview: launchFilePreview(typed) };
  }

  // Writes the file the person confirmed and asks for the run step; the model holds the person on declare until a service exists.
  async writeDeclaration() {
    const typed = this.fields();
    const problem = declarationProblem(typed);
    if (problem) {
      this.notify(problem, true);
      return;
    }
    const body = { id: this.declaring.id, name: typed.name.trim(), program: typed.program.trim(), args: typed.args,
      port: typed.port.trim() ? Number(typed.port) : null };
    await this.run(() => this.api.declareService(body).then((state) => { this.declaring = null; return state; }),
      `Wrote .claude/launch.json for ${body.name}.`, `declare:${body.id}`);
    this.go('run');
  }

  async checkGithub() {
    try {
      this.github = await this.api.githubStatus();
    } catch (error) {
      this.github = { installed: false, signed_in: false, detail: error.message };
    }
    if (this.state) this.render(this.state);
  }
}

