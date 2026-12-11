// What the setup walkthrough shows for a given state of the machine: pure data in, plain data out,
// so every state of it can be tested without a page. setup-view.js draws it; setup.js wires it.

const STEPS = {
  welcome: { title: 'What this does', optional: false },
  folder: { title: 'Choose your repositories folder', optional: false },
  found: { title: 'See what was found', optional: false },
  declare: {
    title: 'Declare a service',
    optional: true,
    adds: "Start and Stop buttons, and a log, for a repository's dev server.",
  },
  run: {
    title: 'Start and stop it',
    optional: true,
    adds: 'A first Start and Stop, so you see a service run and end from this page.',
  },
  github: {
    title: 'Sign in to GitHub',
    optional: true,
    adds: "Each repository's open issues and pull requests, beside its row on the Repositories tab.",
  },
};

export const STEP_IDS = Object.keys(STEPS);
export const FIRST_STEP = STEP_IDS[0];
// The line a blocked "Next" explains itself with.
export const FOLDER_REQUIRED = 'Add a folder to go on. Everything after this reads from it.';

export class SetupModel {
  // `state` is the page's state document; `github` is {installed, signed_in, detail} or null before it is asked.
  constructor(state, github) {
    this.state = state;
    this.github = github;
  }

  get hasFolders() {
    return this.state.roots.length > 0;
  }

  get hasRepositories() {
    return this.state.projects.length > 0;
  }

  get hasServices() {
    return this.state.services.length > 0;
  }

  // Repositories that declare no service: the ones the walkthrough offers to write a launch.json for.
  get undeclared() {
    const declared = new Set(this.state.services.map((service) => service.project_id));
    return this.state.projects.filter((project) => !project.scan_error && !declared.has(project.id));
  }

  // The steps in order. "Start and stop it" has nothing to act on until a service is declared, so it is left out until then.
  get stepIds() {
    return STEP_IDS.filter((id) => id !== 'run' || this.hasServices);
  }

  // A requested step that does not exist, or is not reachable yet, falls back to the nearest one that is.
  resolve(requested) {
    // Nothing after choosing a folder can be shown before a folder is chosen.
    if (!this.hasFolders && STEP_IDS.indexOf(requested) > STEP_IDS.indexOf('folder')) return 'folder';
    if (this.stepIds.includes(requested)) return requested;
    return requested === 'run' ? 'declare' : FIRST_STEP;
  }

  isSatisfied(id) {
    switch (id) {
      case 'folder': return this.hasFolders;
      case 'found': return this.hasRepositories;
      case 'declare': return this.hasServices;
      case 'run': return this.state.services.some((service) => service.state === 'running');
      case 'github': return Boolean(this.github && this.github.signed_in);
      default: return false;
    }
  }

  // One step's status word: current, done, skipped (an optional step passed without doing it) or todo.
  status(id, current) {
    const ids = this.stepIds;
    if (id === current) return 'current';
    if (this.isSatisfied(id)) return 'done';
    if (ids.indexOf(id) < ids.indexOf(current)) return STEPS[id].optional ? 'skipped' : 'done';
    return 'todo';
  }

  canAdvance(current) {
    return current !== 'folder' || this.hasFolders;
  }

  view(requested) {
    const current = this.resolve(requested);
    const ids = this.stepIds;
    const at = ids.indexOf(current);
    return {
      current,
      title: STEPS[current].title,
      optional: STEPS[current].optional,
      adds: STEPS[current].adds || null,
      position: at + 1,
      total: ids.length,
      steps: ids.map((id) => ({ id, title: STEPS[id].title, optional: STEPS[id].optional, status: this.status(id, current) })),
      previous: at > 0 ? ids[at - 1] : null,
      next: at < ids.length - 1 ? ids[at + 1] : null,
      canAdvance: this.canAdvance(current),
      blockedReason: this.canAdvance(current) ? null : FOLDER_REQUIRED,
    };
  }
}

// The exact file the walkthrough would write for the fields typed so far, so the person sees it before pressing the button.
// It is laid out the way hub/services/declare.py writes the file: one configuration on one line.
export function launchFilePreview({ name, program, args, port }) {
  const entry = { name: name.trim(), runtimeExecutable: program.trim(), runtimeArgs: splitArguments(args) };
  const number = Number(port);
  if (String(port).trim() && Number.isInteger(number)) entry.port = number;
  return formatLaunchFile(entry);
}

// Python's json.dumps puts a space after each comma inside a list; JSON.stringify does not, so lists are joined here.
function encode(value) {
  return Array.isArray(value) ? `[${value.map(encode).join(', ')}]` : JSON.stringify(value);
}

export function formatLaunchFile(entry) {
  const inline = Object.entries(entry).map(([key, value]) => `${JSON.stringify(key)}: ${encode(value)}`).join(', ');
  return `{
  "version": "0.0.1",
  "configurations": [
    { ${inline} }
  ]
}
`;
}

// The arguments line as the program will receive it: split at spaces, except inside double quotes.
export function splitArguments(text) {
  const pieces = (text || '').match(/"[^"]*"|\S+/g) || [];
  return pieces.map((piece) => piece.replace(/^"(.*)"$/, '$1'));
}

// Why the form cannot be submitted yet, or null when it can.
export function declarationProblem({ name, program, port }) {
  if (!name.trim()) return 'Give the service a name, such as web.';
  if (!program.trim()) return 'Type the program that starts it, such as node or python.';
  const text = String(port).trim();
  if (text && (!/^\d+$/.test(text) || Number(text) < 1 || Number(text) > 65535)) return 'The port is a whole number from 1 to 65535, or leave it empty.';
  return null;
}
