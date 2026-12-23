// Draws one step of the setup walkthrough from the model's view. Text goes in with textContent only (render.js),
// so nothing a repository says can run as script. Which step shows and what it does next is setup.js's.

import { formatLaunchFile, launchFilePreview } from './setup-model.js';
import { button, element, empty, row, withCode } from './dom.js';
import { repoRows, serviceRows } from './render.js';

const STATUS_WORDS = { current: 'Now', done: 'Done', skipped: 'Skipped', todo: 'Next' };
const LAUNCH_EXAMPLE = formatLaunchFile({ name: 'web', runtimeExecutable: 'node', runtimeArgs: ['server.js'], port: 3000 });
const FIELDS = [
  ['setup-name', 'Name', 'name', 'web'],
  ['setup-program', 'Program', 'program', 'node'],
  ['setup-args', 'Arguments', 'args', 'server.js'],
  ['setup-port', 'Port (optional)', 'port', '3000'],
];

function paragraph(text, className) {
  return withCode(text, className ? `${className} setup-text` : 'setup-text');
}

function sample(text, id) {
  const node = element('pre', 'sample', text);
  if (id) node.id = id;
  return node;
}

// Rows inside the list that gives them their columns (app.css).
function listOf(columns, rows) {
  const list = element('div', `rows ${columns}`);
  list.append(...rows);
  return list;
}

function stepList(view) {
  const list = element('ol', 'setup-steps');
  view.steps.forEach((step, index) => {
    const item = element('li', `setup-step setup-step-${step.status}`);
    item.append(element('span', 'setup-step-number', `${index + 1}. `), element('span', null, step.title),
      element('span', 'muted', ` (${step.optional ? 'optional, ' : ''}${STATUS_WORDS[step.status].toLowerCase()})`));
    list.append(item);
  });
  return list;
}

function welcome() {
  return [
    paragraph('CS Powerhouse Hub starts and stops the dev servers on this machine and shows the state of every git repository you point it at, in one page.'),
    paragraph('It works on its own: it needs no CS Powerhouse and no account. Nothing leaves this machine except the GitHub CLI call you ask for in the last step.', 'muted'),
    paragraph('Setup takes about two minutes: choose a folder, look at what was found, and, if you like, start a service. Reopen it any time from Help.'),
  ];
}

function folder(model) {
  const form = element('form', 'toolbar');
  form.id = 'setup-folder-form';
  const label = element('label', null, 'Folder that holds your repositories');
  label.htmlFor = 'setup-folder';
  const input = element('input');
  Object.assign(input, { id: 'setup-folder', name: 'path', type: 'text', placeholder: 'C:\\code', autocomplete: 'off', required: true });
  const submit = element('button', null, 'Add folder');
  submit.type = 'submit';
  form.append(label, input, submit);
  const added = model.state.roots.map((root) => row(element('span', 'name', root), element('span', 'muted', 'added')));
  return [
    paragraph('Paste the full path of the folder your repositories live in, with or without quotes, for example `C:\\code` or `C:\\Users\\you\\projects`. Repositories are found up to two folders below it.', 'hint'),
    form,
    ...added,
  ];
}

function found(model) {
  const { projects, roots } = model.state;
  if (!projects.length) {
    return [empty(`No repositories were found in ${roots.join(', ')}. A repository is a folder with .git in it, at most two folders down. Go back and add the folder that holds them.`)];
  }
  const noun = projects.length === 1 ? 'repository' : 'repositories';
  return [paragraph(`Found ${projects.length} ${noun}. A blank cell is the usual state: on the main branch, nothing uncommitted, in step with its remote.`),
    listOf('rows-repos', repoRows({ projects, issues: model.state.issues, roots }))];
}

function declarationForm(declaring) {
  const form = element('form', 'setup-declare');
  form.id = 'setup-declare-form';
  form.append(element('strong', null, `Declare a service for ${declaring.repository}`));
  const fields = element('div', 'toolbar');
  FIELDS.forEach(([id, label, key, example]) => {
    const text = element('label', null, label);
    text.htmlFor = id;
    const input = element('input');
    Object.assign(input, { id, name: key, type: 'text', placeholder: example, autocomplete: 'off', value: declaring[key] || '' });
    fields.append(text, input);
  });
  const preview = sample(launchFilePreview({ name: declaring.name, program: declaring.program || '', args: declaring.args || '', port: declaring.port || '' }), 'setup-preview');
  const submit = element('button', null, 'Write .claude/launch.json');
  submit.type = 'submit';
  const actions = element('div', 'toolbar');
  actions.append(submit, button('Cancel', 'setup-cancel'));
  form.append(paragraph(declaring.reason ? `Suggested because ${declaring.reason}. Change anything that is not right.` : 'Nothing was found to suggest, so fill in the command yourself.', 'hint'),
    fields, paragraph('This is the whole file that will be written. Nothing is written until you press the button:', 'hint'), preview, actions);
  return form;
}

function declare(model, ui) {
  const nodes = [
    paragraph('A service is a command a repository can run, such as a web server. A repository declares it in a file named `.claude/launch.json` at its top, like this:'),
    sample(LAUNCH_EXAMPLE),
    paragraph('Name the real program (`node`, `python`), not `npm run dev`: the Hub recognizes a running service by its command line.', 'hint'),
  ];
  const undeclared = model.undeclared;
  if (model.hasServices) {
    nodes.push(paragraph(`${model.state.services.length} declared. Go on to start ${model.state.services.length === 1 ? 'it' : 'one'}.`));
  }
  if (undeclared.length) {
    nodes.push(paragraph('These repositories declare nothing yet. Choose one and the Hub will suggest a command and write the file once you confirm it:'));
    undeclared.forEach((project) => nodes.push(row(element('strong', 'name', project.name),
      button('Declare a service', 'setup-pick', { id: project.id }, `Declare a service for ${project.name}`))));
  }
  if (ui.declaring) nodes.push(declarationForm(ui.declaring));
  return nodes;
}

function run(model) {
  return [
    paragraph('Press Start on a service. Its status changes to Running within a few seconds; Log shows what it printed; Stop ends it and everything it started.'),
    listOf('rows-services', serviceRows({ services: model.state.services, scanned: model.state.projects.length })),
  ];
}

function github(model) {
  const status = model.github;
  const nodes = [
    paragraph("The GitHub CLI (`gh`) lets the Hub list each repository's open issues. Without it everything else still works."),
    paragraph(status ? status.detail : 'Checking for the GitHub CLI...', status && status.signed_in ? '' : 'muted'),
  ];
  if (!status || !status.signed_in) {
    nodes.push(paragraph('To sign in, open a Command Prompt and run:'), sample('gh auth login'));
  } else {
    nodes.push(paragraph('Press Refresh GitHub issues on the Repositories tab to read them.'));
  }
  nodes.push(button('Check again', 'setup-gh-check'));
  return nodes;
}

const BODIES = { welcome, folder, found, declare, run, github };

function footer(view) {
  const bar = element('div', 'toolbar');
  if (view.previous) bar.append(button('Back', 'setup-go', { step: view.previous }));
  const next = button(view.next ? (view.current === 'welcome' ? 'Get started' : 'Next') : 'Finish', view.next ? 'setup-go' : 'setup-close', view.next ? { step: view.next } : {});
  next.disabled = !view.canAdvance;
  bar.append(next);
  if (view.optional && view.next) bar.append(button('Skip this step', 'setup-go', { step: view.next }));
  bar.append(button('Skip setup', 'setup-close'));
  if (view.blockedReason) bar.append(element('span', 'muted', view.blockedReason));
  return bar;
}

// The nodes for the setup panel: heading, the steps, the current step, and its buttons.
export function setupNodes(view, model, ui) {
  const heading = element('h2', null, 'Set up CS Powerhouse Hub');
  const where = element('p', 'hint', `Step ${view.position} of ${view.total}: ${view.title}${view.optional ? ' (optional)' : ''}`);
  const nodes = [heading, where, stepList(view)];
  if (view.adds) nodes.push(paragraph(`Adds: ${view.adds} Skip it and nothing else changes.`, 'hint'));
  return [...nodes, ...BODIES[view.current](model, ui), footer(view)];
}
