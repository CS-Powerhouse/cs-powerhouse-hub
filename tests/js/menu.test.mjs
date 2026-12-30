// The left menu and the problems-first lists, given / when / then, run by `node --test` (tests/test_page_scripts.py).

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FakeDocument, FakeNode, installDocument } from './fakedom.mjs';

installDocument(new FakeDocument());
const { SideMenu } = await import('../../static/sidemenu.js');
const { repoRows, serviceRows } = await import('../../static/render.js');
const { TabSet } = await import('../../static/tabs.js');

class FakeStorage {
  constructor(entries = {}) {
    this.entries = { ...entries };
  }

  getItem(key) {
    return this.entries[key] ?? null;
  }

  setItem(key, value) {
    this.entries[key] = String(value);
  }
}

class FakeMedia {
  constructor(matches) {
    this.matches = matches;
    this.listeners = [];
  }

  addEventListener(_type, listener) {
    this.listeners.push(listener);
  }

  change(matches) {
    this.matches = matches;
    this.listeners.forEach((listener) => listener());
  }
}

function menuPage(storage, wide = new FakeMedia(true)) {
  const doc = new FakeDocument(['nav-collapse', 'nav-collapse-name', 'tablist', 'topbar', 'menu', 'menu-foot']);
  doc.getElementById('menu').tagName = 'menu';
  doc.getElementById('menu-foot').tagName = 'foot';
  doc.documentElement = new FakeNode('html');
  const button = doc.getElementById('nav-collapse');
  button.addEventListener = (_type, listener) => { button.press = listener; };
  new SideMenu(doc, storage, wide).start();
  return { doc, button, name: doc.getElementById('nav-collapse-name'), root: doc.documentElement, wide };
}

test('collapsing the menu renames the button and is remembered for the next visit', () => {
  const storage = new FakeStorage();
  const page = menuPage(storage);
  // When the person presses Collapse menu
  page.button.press();
  // Then the menu is collapsed, the button offers to expand it, and the next load starts collapsed
  assert.equal(page.root.dataset.menu, 'collapsed');
  assert.equal(page.name.textContent, 'Expand menu');
  assert.equal(page.button.getAttribute('aria-expanded'), 'false');
  assert.equal(menuPage(storage).root.dataset.menu, 'collapsed');
});

test('expanding a collapsed menu puts its names back and stays that way', () => {
  const storage = new FakeStorage();
  const page = menuPage(storage);
  page.button.press();
  page.button.press();
  assert.equal(page.root.dataset.menu, undefined);
  assert.equal(page.name.textContent, 'Collapse menu');
  assert.equal(menuPage(storage).root.dataset.menu, undefined);
});

test('the tabs say they run downward only while the window is wide enough for the menu', () => {
  const page = menuPage(new FakeStorage());
  const tablist = page.doc.getElementById('tablist');
  assert.equal(tablist.getAttribute('aria-orientation'), 'vertical');
  page.wide.change(false);
  assert.equal(tablist.getAttribute('aria-orientation'), 'horizontal');
});

test('in the left menu the down and up arrows move between tabs', () => {
  const doc = new FakeDocument(['tab-a', 'tab-b', 'panel-a', 'panel-b']);
  const tabs = new TabSet(doc, { search: '', pathname: '/', hash: '' }, { replaceState() {} }, ['a', 'b']);
  tabs.show('a');
  const menu = new FakeNode('div');
  menu.setAttribute('aria-orientation', 'vertical');
  tabs.onKey({ key: 'ArrowDown', currentTarget: menu, preventDefault() {} });
  assert.equal(tabs.current, 'b');
  tabs.onKey({ key: 'ArrowUp', currentTarget: menu, preventDefault() {} });
  assert.equal(tabs.current, 'a');
});

const service = (name, state) => ({ id: name, name, project: 'shop', state, port: 3000, url: 'http://127.0.0.1:3000' });
const names = (nodes) => nodes.filter((node) => node.className === 'row').map((node) => node.children[0].children[0].textContent);
const groups = (nodes) => nodes.filter((node) => node.className.startsWith('row-group')).map((node) => node.textContent);

test('services that need a look come first, then the running ones, then the stopped ones', () => {
  const nodes = serviceRows({ scanned: 1, services: [service('idle', 'stopped'), service('up', 'running'),
    service('taken', 'occupied'), service('fell', 'crashed')] });
  assert.deepEqual(names(nodes), ['taken', 'fell', 'up', 'idle']);
  assert.deepEqual(groups(nodes), ['Needs a look', 'Running', 'Stopped']);
});

test('a group with no service in it has no heading', () => {
  assert.deepEqual(groups(serviceRows({ scanned: 1, services: [service('up', 'running')] })), ['Running']);
});

test('repositories that need a look come first and the usual ones last, each group in scan order', () => {
  const repo = (name, git) => ({ id: name, name, git: { branch: 'main', remote: 'o', ...git } });
  const projects = [repo('quiet', {}), repo('edited', { dirty: 2 }), repo('broken', { unreadable: 'refused' }),
    repo('also-quiet', {}), repo('ahead', { ahead: 1 })];
  const rows = repoRows({ projects, issues: { projects: {} }, roots: ['C:/code'] })
    .filter((node) => node.className === 'row');
  assert.deepEqual(rows.map((node) => node.children[0].textContent), ['broken', 'edited', 'ahead', 'quiet', 'also-quiet']);
});

test('an answer that is not readable, as one cut short by a restart, is named in words a person can act on', async () => {
  const { HubApi } = await import('../../static/api.js');
  globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => { throw new SyntaxError('Unexpected token'); } });
  const api = new HubApi({ hash: '' }, new FakeStorage(), { replaceState() {} });
  await assert.rejects(api.state(), /answered with something this page could not read/);
});

test('the header reads in the order it is seen: pages before the tabs across the top, after them in the menu', () => {
  const page = menuPage(new FakeStorage());
  const order = () => page.doc.getElementById('topbar').children.slice(-2).map((node) => node.tagName);
  assert.deepEqual(order(), ['menu', 'foot']);
  page.wide.change(false);
  assert.deepEqual(order(), ['foot', 'menu']);
});
