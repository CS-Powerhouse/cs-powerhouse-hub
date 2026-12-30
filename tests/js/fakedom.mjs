// The few DOM calls the page's modules make, so they can be tested under Node with no browser.

export class FakeNode {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = '';
    this.dataset = {};
    this.ownText = '';
    this.attributes = {};
  }

  addEventListener(type, listener) {
    this.listeners = { ...this.listeners, [type]: listener };
  }

  fire(type, event = {}) {
    this.listeners[type]({ target: this, ...event });
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  get textContent() {
    return this.ownText + this.children.map((child) => (typeof child === 'string' ? child : child.textContent)).join('');
  }

  set textContent(value) {
    this.ownText = String(value);
    this.children = [];
  }

  append(...nodes) {
    this.children.push(...nodes);
  }

  focus() {
    this.ownerDocument.activeElement = this;
  }

  replaceChildren(...nodes) {
    this.ownText = '';
    this.children = [...nodes];
    this.replaced = (this.replaced || 0) + 1;
  }
}

export class FakeDocument {
  constructor(ids = []) {
    this.byId = new Map(ids.map((id) => [id, new FakeNode('div')]));
    this.byId.forEach((node) => { node.ownerDocument = this; });
    this.activeElement = null;
  }

  getElementById(id) {
    return this.byId.get(id);
  }

  createElement(tag) {
    const node = new FakeNode(tag);
    node.ownerDocument = this;
    return node;
  }

  createTextNode(text) {
    return String(text);
  }
}

// Puts a fake document where the page's modules look for `document`.
export function installDocument(doc) {
  globalThis.document = doc;
  return doc;
}
