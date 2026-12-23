// A strip of tabs: the page's own, or one inside a tab. Each tab is a button with role="tab" whose id
// is "tab-<name>"; its panel is "panel-<name>". The chosen tab is kept in the address as ?tab=<name>,
// and a nested strip adds &view=<name> unless its first view is showing, so a reload or a copied link
// opens the same one. replaceState keeps the path and drops any fragment: the launch token has already been taken
// out of it (api.js), and a stale #target must not scroll a later visit.

const KEYS = { ArrowRight: 1, ArrowLeft: -1 };

export class TabSet {
  // `param` is the address key; `anchors` maps an older link's fragment to the tab that now holds it.
  constructor(doc, location, history, names, { param = 'tab', anchors = {} } = {}) {
    this.doc = doc;
    this.location = location;
    this.history = history;
    this.names = names;
    this.param = param;
    this.anchors = anchors;
    this.current = null;
    this.owner = null;
    this.nested = new Map();
  }

  // Puts `child`, a strip of views, inside the tab `name`, whose address then carries the view.
  nest(name, child) {
    child.owner = this;
    this.nested.set(name, child);
    return this;
  }

  // The tab the address asks for, or null when it names none of ours.
  get requested() {
    const name = new URLSearchParams(this.location.search).get(this.param);
    if (this.names.includes(name)) return name;
    return this.anchors[this.location.hash] || null;
  }

  // Writes the tab, and the view inside it, into the address.
  remember() {
    let query = `?${this.param}=${this.current}`;
    const child = this.nested.get(this.current);
    if (child && child.current && child.current !== child.names[0]) query += `&${child.param}=${child.current}`;
    this.history.replaceState(null, '', `${this.location.pathname}${query}`);
  }

  tab(name) {
    return this.doc.getElementById(`tab-${name}`);
  }

  show(name, { focus = false, remember = true } = {}) {
    if (!this.names.includes(name)) return;
    this.names.forEach((each) => {
      const chosen = each === name;
      const tab = this.tab(each);
      tab.setAttribute('aria-selected', String(chosen));
      tab.tabIndex = chosen ? 0 : -1;
      this.doc.getElementById(`panel-${each}`).hidden = !chosen;
    });
    this.current = name;
    if (remember) (this.owner || this).remember();
    if (focus) this.tab(name).focus();
  }

  // Arrow keys move along the tabs and wrap; Home and End go to either end (WAI-ARIA tabs pattern).
  onKey(event) {
    const at = this.names.indexOf(this.current);
    let next = null;
    if (event.key in KEYS) next = (at + KEYS[event.key] + this.names.length) % this.names.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = this.names.length - 1;
    if (next === null) return;
    event.preventDefault();
    this.show(this.names[next], { focus: true });
  }
}
