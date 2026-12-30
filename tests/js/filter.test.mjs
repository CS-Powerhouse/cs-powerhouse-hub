// Search and filtering over the page's lists, given / when / then, run by `node --test` (tests/test_page_scripts.py).

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FakeDocument, installDocument } from './fakedom.mjs';

const doc = installDocument(new FakeDocument(['list', 'find']));
const { element, row, button } = await import('../../static/dom.js');
const { ListFilter, ListFilters } = await import('../../static/listfilter.js');
const { TabSet } = await import('../../static/tabs.js');

function service(name, project) {
  const cell = element('span', 'name');
  cell.append(element('strong', null, name), element('span', 'project', project));
  const actions = element('span', 'actions');
  actions.append(button('Stop', 'stop', {}));
  return row(cell, actions);
}

function filterOver(nodes, facet) {
  const container = doc.createElement('div');
  container.append(...nodes);
  const host = doc.createElement('div');
  const changes = [];
  const filter = new ListFilter({ container, host, noun: ['service', 'services'], label: 'Search services',
    facet, onChange: () => changes.push(true) });
  filter.draw();
  const [input, choices, count, clear] = host.children;
  const type = (words) => { input.value = words; input.fire('input'); };
  return { filter, container, host, input, choices, count, clear, type, changes };
}

const shown = (nodes) => nodes.filter((node) => !node.hidden).map((node) => node.textContent);
const many = (count, project = 'storefront') => Array.from({ length: count }, (_, at) => service(`web${at}`, project));

test('a list of fewer than six rows offers no search', () => {
  assert.equal(filterOver(many(5)).host.hidden, true);
  assert.equal(filterOver(many(6)).host.hidden, false);
});

test('every word typed must be in the row, in any order and case', () => {
  const rows = [...many(5), service('api', 'billing')];
  const page = filterOver(rows);
  // When the person types two words backwards and in capitals
  page.type('BILLING Api');
  // Then only that row shows, and the list says how much is left out
  assert.deepEqual(shown(rows), ['apibillingStop']);
  assert.equal(page.count.textContent, '1 of 6 services');
  page.clear.fire('click');
  assert.equal(shown(rows).length, 6);
  assert.equal(page.count.textContent, '');
});

test('the words on a row\'s buttons are not searched', () => {
  const rows = many(6);
  const page = filterOver(rows);
  page.type('stop');
  assert.deepEqual(shown(rows), []);
});

test('a group heading with no match leaves with its rows and comes back with them', () => {
  const running = element('h4', 'row-group', 'Running');
  const stopped = element('h4', 'row-group', 'Stopped');
  const page = filterOver([running, ...many(5), stopped, service('api', 'billing')]);
  page.type('billing');
  assert.equal(running.hidden, true);
  assert.equal(stopped.hidden, false);
  page.type('');
  assert.equal(running.hidden, false);
});

test('a list over two repositories can be narrowed to one', () => {
  const rows = [...many(5), service('api', 'billing')];
  const page = filterOver(rows, { className: 'project', all: 'All repositories' });
  const chips = page.choices.children;
  assert.deepEqual(chips.map((chip) => chip.textContent), ['billing', 'storefront']);
  chips[0].fire('click');
  assert.deepEqual(shown(rows), ['apibillingStop']);
  assert.equal(page.choices.children[0].getAttribute('aria-pressed'), 'true');
});

test('a folded check holding a match opens, and folds again when the search goes', () => {
  const section = element('section', 'check');
  const fold = element('details');
  fold.append(...many(6, 'billing'));
  section.append(fold);
  const other = element('section', 'check');
  other.append(row(element('span', 'name', 'port 8080')));
  const page = filterOver([section, other]);
  page.type('web3');
  assert.equal(fold.open, true);
  assert.equal(other.hidden, true);
  page.type('');
  assert.equal(fold.open, false);
  assert.equal(other.hidden, false);
});

test('the address keeps the search of the list on screen, and a reload puts it back', () => {
  const page = new FakeDocument(['tab-services', 'panel-services', 'services', 'find-services']);
  const rows = [...many(5), service('api', 'billing')];
  page.getElementById('services').append(...rows);
  let address = '';
  const history = { replaceState: (_state, _title, url) => { address = url; } };
  const tabs = new TabSet(page, { pathname: '/', search: '', hash: '' }, history, ['services']);
  const filters = new ListFilters(page, () => 'services', () => tabs.remember());
  tabs.extra = () => filters.address();
  tabs.show('services', { remember: false });
  filters.restore(new URLSearchParams('find=billing'));
  filters.draw();
  assert.deepEqual(shown(rows), ['apibillingStop']);
  tabs.remember();
  assert.equal(address, '/?tab=services&find=billing');
});

test('a fold the person closes during a search stays closed until the search changes', () => {
  const section = element('section', 'check');
  const fold = element('details');
  fold.append(...many(6));
  section.append(fold);
  const page = filterOver([section]);
  page.type('web');
  // When the person closes it and the page refreshes
  fold.open = false;
  page.filter.draw();
  assert.equal(fold.open, false);
  // Then a new search opens it again, and dropping the search leaves it folded
  page.type('web1');
  assert.equal(fold.open, true);
  page.type('');
  assert.equal(fold.open, false);
});

test('a pulldown never hides that it narrows to more than one: only the first choice is kept', () => {
  const rows = Array.from({ length: 10 }, (_, at) => service('web', `repo${at}`));
  const page = filterOver(rows, { className: 'project', all: 'All repositories' });
  page.filter.restore('', ['repo1', 'repo2']);
  assert.equal(page.choices.children[0].value, 'repo1');
  assert.deepEqual(shown(rows), ['webrepo1Stop']);
});

test('a repository with a comma in its name comes back from the address as one choice', () => {
  const page = new FakeDocument(['services', 'find-services']);
  const rows = [...many(5), service('api', 'a,b')];
  page.getElementById('services').append(...rows);
  const filters = new ListFilters(page, () => 'services', () => {});
  filters.draw();
  page.getElementById('find-services').children[1].children[0].fire('click');
  const address = filters.address();
  const reloaded = new ListFilters(page, () => 'services', () => {});
  reloaded.restore(new URLSearchParams(address));
  assert.deepEqual(shown(rows), ['apia,bStop']);
});
