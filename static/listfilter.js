// Search, and where it helps a choice of repository, above each list of six rows or more.
//
// It works on the rows as drawn, so a view draws its list and knows nothing of the filter: rows that
// miss are hidden, with the headings and sections left empty, and a fold holding a match is opened
// until the filter goes. The address keeps the filter of the list on screen as `find` and `pick`.

import { button, element } from './dom.js';

// Fewer rows than this are read at a glance.
const MIN_ROWS = 6;
// More choices than this are a pulldown, not a wall of buttons.
const MAX_CHIPS = 8;
// Words every row shares, or that explain a row rather than name what is in it.
const UNSAID = ['why', 'task-edit'];

const classes = (node) => (node.className || '').split(' ');
const isText = (node) => typeof node === 'string' || node.nodeType === 3;
const childrenOf = (node) => Array.from(node.childNodes ?? node.children ?? []);
const tagOf = (node) => String(node.tagName).toLowerCase();

// Every element under `node` that `wanted` accepts, not looking inside one it has accepted.
function findAll(node, wanted) {
  return childrenOf(node).filter((child) => !isText(child))
    .flatMap((child) => (wanted(child) ? [child] : findAll(child, wanted)));
}

// A row's words with a space between its cells, without its buttons and explanations.
function wordsOf(node) {
  if (isText(node)) return node.textContent ?? node;
  if (tagOf(node) === 'button' || classes(node).some((name) => UNSAID.includes(name))) return '';
  const children = childrenOf(node);
  return children.length ? children.map(wordsOf).join(' ') : node.textContent;
}

const matches = (text, typed) => {
  const said = text.toLowerCase();
  return typed.toLowerCase().split(/\s+/).every((word) => said.includes(word));
};

export class ListFilter {
  // `facet` is { className, all }: the cell naming each row's repository, and the words for every one of them.
  constructor({ container, host, noun, label, facet, onChange }) {
    this.container = container;
    this.host = host;
    this.noun = noun;
    this.facet = facet;
    this.onChange = onChange;
    this.find = '';
    this.picked = new Set();
    this.choicesDrawn = null;
    this.build(label);
  }

  build(label) {
    this.input = element('input');
    this.input.type = 'search';
    this.input.autocomplete = 'off';
    this.input.placeholder = label;
    this.input.setAttribute('aria-label', label);
    this.choices = element('span', 'find-choices');
    this.count = element('span', 'muted');
    this.count.setAttribute('role', 'status');
    this.clearButton = button('Clear filters', 'clear-filters');
    this.input.addEventListener('input', () => this.set(this.input.value.trim(), this.picked));
    this.clearButton.addEventListener('click', () => {
      this.set('', new Set());
      this.input.focus();
    });
    this.host.append(this.input, this.choices, this.count, this.clearButton);
  }

  get isOn() {
    return Boolean(this.find || this.picked.size);
  }

  set(find, picked) {
    this.restore(find, picked);
    this.onChange();
  }

  // Takes on a filter without writing the address.
  restore(find, picked) {
    this.find = find;
    this.picked = new Set(picked);
    if ((this.input.value ?? '').trim() !== find) this.input.value = find;
    this.draw();
  }

  facetOf(row) {
    const [cell] = findAll(row, (node) => classes(node).includes(this.facet.className));
    return cell ? cell.textContent.trim() : '';
  }

  draw() {
    const rows = findAll(this.container, (node) => classes(node).includes('row'));
    // A pulldown shows one choice, so it never narrows by more than it shows.
    if (this.facet && this.picked.size > 1 && this.values(rows).length > MAX_CHIPS) this.picked = new Set([[...this.picked][0]]);
    this.host.hidden = rows.length < MIN_ROWS && !this.isOn;
    if (this.facet) this.drawChoices(rows);
    const isShown = (row) => (!this.picked.size || this.picked.has(this.facetOf(row)))
      && (!this.find || matches(wordsOf(row), this.find));
    const shown = new Set(rows.filter(isShown));
    rows.forEach((row) => { row.hidden = !shown.has(row); });
    this.drawHeadings(this.container, shown);
    this.drawSections(shown);
    this.clearButton.hidden = !this.isOn;
    const words = this.isOn ? `${shown.size} of ${rows.length} ${this.noun[rows.length === 1 ? 0 : 1]}` : '';
    // Written only when it changes, so a screen reader is not told again on every refresh.
    if (this.count.textContent !== words) this.count.textContent = words;
  }

  // A group's heading leaves with its rows; the column names leave when no row is left at all.
  drawHeadings(node, shown) {
    const children = childrenOf(node).filter((child) => !isText(child));
    children.forEach((child, at) => {
      if (classes(child).includes('row-group')) {
        const next = children.findIndex((other, later) => later > at && classes(other).includes('row-group'));
        const members = children.slice(at + 1, next < 0 ? children.length : next);
        child.hidden = !members.some((member) => shown.has(member));
      } else if (classes(child).includes('row-head')) {
        child.hidden = this.isOn && !shown.size;
      }
    });
  }

  // Each check is a section: one with no match is put away, and its fold opens only while it holds one.
  drawSections(shown) {
    const search = JSON.stringify([this.find, [...this.picked]]);
    for (const section of findAll(this.container, (node) => classes(node).includes('check'))) {
      const holdsMatch = findAll(section, (node) => shown.has(node)).length > 0;
      section.hidden = this.isOn && !holdsMatch;
      const [fold] = findAll(section, (node) => tagOf(node) === 'details');
      if (!fold || classes(fold).includes('row')) continue;
      const openedFor = fold.dataset.openedFor;
      // Opened once for each search, so a fold the person closes is not reopened by the next refresh.
      if (this.isOn && holdsMatch && (openedFor !== undefined || !fold.open) && openedFor !== search) {
        fold.open = true;
        fold.dataset.openedFor = search;
      } else if (!this.isOn && openedFor !== undefined) {
        fold.open = false;
        delete fold.dataset.openedFor;
      }
    }
  }

  values(rows) {
    return [...new Set([...rows.map((row) => this.facetOf(row)), ...this.picked])].filter(Boolean)
      .sort((one, other) => one.localeCompare(other));
  }

  // Redrawn only when the choices change, so the one a person is on keeps the focus.
  drawChoices(rows) {
    const values = this.values(rows);
    const key = JSON.stringify(values);
    if (this.choicesDrawn !== key) {
      this.choicesDrawn = key;
      this.choices.replaceChildren(...(values.length < 2 && !this.picked.size ? [] : this.choiceNodes(values)));
    }
    for (const node of this.choices.children) {
      if (tagOf(node) === 'select') node.value = [...this.picked][0] ?? '';
      else node.setAttribute('aria-pressed', String(this.picked.has(node.textContent)));
    }
  }

  choiceNodes(values) {
    if (values.length > MAX_CHIPS) {
      const select = element('select');
      select.setAttribute('aria-label', this.facet.all);
      select.append(...[['', this.facet.all], ...values.map((value) => [value, value])].map(([value, words]) => {
        const option = element('option', null, words);
        option.value = value;
        return option;
      }));
      select.addEventListener('change', () => this.set(this.find, new Set(select.value ? [select.value] : [])));
      return [select];
    }
    return values.map((value) => {
      const chip = button(value, 'filter-choice');
      chip.addEventListener('click', () => {
        const picked = new Set(this.picked);
        if (!picked.delete(value)) picked.add(value);
        this.set(this.find, picked);
      });
      return chip;
    });
  }
}

// By list: the element its rows are drawn into, what one is called, and its choice of repository.
const LISTS = {
  services: { into: 'services', noun: ['service', 'services'], facet: { className: 'project', all: 'All repositories' } },
  repos: { into: 'repos', noun: ['repository', 'repositories'] },
  changes: { into: 'changes', noun: ['change', 'changes'] },
  issues: { into: 'issues', noun: ['issue', 'issues'], facet: { className: 'slug', all: 'All repositories' } },
  checks: { into: 'panel-checks', noun: ['row', 'rows'] },
  tasks: { into: 'tasks', noun: ['task', 'tasks'], facet: { className: 'project', all: 'All repositories' } },
  ideas: { into: 'ideas', noun: ['idea', 'ideas'] },
  alerts: { into: 'alerts', noun: ['alert', 'alerts'] },
  roots: { into: 'roots', noun: ['folder', 'folders'] },
};

// Every filter on the page. A list whose elements the page does not have is passed over.
export class ListFilters {
  // `current` names the list on screen; `onChange` asks for the address to be written.
  constructor(doc, current, onChange) {
    this.current = current;
    this.lists = new Map();
    for (const [name, list] of Object.entries(LISTS)) {
      const container = doc.getElementById(list.into);
      const host = doc.getElementById(`find-${name}`);
      if (!container || !host) continue;
      this.lists.set(name, new ListFilter({ container, host, noun: list.noun, facet: list.facet, onChange,
        label: `Search ${list.noun[1]}` }));
    }
  }

  draw() {
    this.lists.forEach((list) => list.draw());
  }

  // What the address keeps: the filter of the list on screen, as query text.
  address() {
    const list = this.lists.get(this.current());
    const query = new URLSearchParams();
    if (list?.find) query.set('find', list.find);
    list?.picked.forEach((choice) => query.append('pick', choice));
    return query.size ? `&${query}` : '';
  }

  // Puts the address's filter on the list it opens.
  restore(query) {
    this.lists.get(this.current())?.restore(query.get('find') || '', query.getAll('pick'));
  }
}
