// The page's tabs. Each tab is a button with role="tab" and data-tab; its panel is "panel-<name>".
// The chosen tab is kept in the address as ?tab=<name>, so a reload or a copied link opens the same
// one. replaceState keeps the path and drops any fragment: the launch token has already been taken
// out of it (api.js), and a stale #target must not scroll a later visit.

const KEYS = { ArrowRight: 1, ArrowLeft: -1 };

export class TabSet {
  constructor(doc, location, history, names) {
    this.doc = doc;
    this.location = location;
    this.history = history;
    this.names = names;
    this.current = null;
  }

  // The tab the address asks for, or null when it names none of ours.
  get requested() {
    const name = new URLSearchParams(this.location.search).get('tab');
    return this.names.includes(name) ? name : null;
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
    if (remember) this.history.replaceState(null, '', `${this.location.pathname}?tab=${name}`);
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
