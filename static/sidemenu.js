// The left menu a wide window draws the header as (app.css). The tabs are the header's own buttons;
// this adds what a stylesheet cannot: the Collapse menu button, remembered for this browser, and
// telling a screen reader which way the tabs run.

const KEY = 'cs-powerhouse-hub-menu';
const COLLAPSED = 'collapsed';

export class SideMenu {
  // `wide` is the media query under which the header is a left menu.
  constructor(doc, storage, wide) {
    this.doc = doc;
    this.storage = storage;
    this.wide = wide;
  }

  start() {
    this.button = this.doc.getElementById('nav-collapse');
    this.button.addEventListener('click', () => this.set(!this.collapsed));
    this.wide.addEventListener('change', () => this.orient());
    this.orient();
    this.set(this.storage.getItem(KEY) === COLLAPSED);
  }

  get collapsed() {
    return this.doc.documentElement.dataset.menu === COLLAPSED;
  }

  set(collapsed) {
    const root = this.doc.documentElement;
    if (collapsed) root.dataset.menu = COLLAPSED;
    else delete root.dataset.menu;
    this.storage.setItem(KEY, collapsed ? COLLAPSED : 'open');
    this.button.setAttribute('aria-expanded', String(!collapsed));
    this.doc.getElementById('nav-collapse-name').textContent = collapsed ? 'Expand menu' : 'Collapse menu';
  }

  orient() {
    const wide = this.wide.matches;
    this.doc.getElementById('tablist').setAttribute('aria-orientation', wide ? 'vertical' : 'horizontal');
    // The order read and tabbed through is the order seen: in the menu the tabs lead, across the top they follow the pages.
    const [menu, foot] = ['menu', 'menu-foot'].map((id) => this.doc.getElementById(id));
    this.doc.getElementById('topbar').append(...(wide ? [menu, foot] : [foot, menu]));
  }
}
