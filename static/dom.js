// The page's DOM building blocks: elements made with textContent only, safe links, buttons, rows.
// Nothing here knows what the state document holds; render.js and checks.js turn state into rows with these.

export function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

export function safeLink(href, text) {
  const isWeb = /^https?:\/\//i.test(href || '');
  const node = element(isWeb ? 'a' : 'span', null, text);
  if (isWeb) {
    node.href = href;
    node.rel = 'noopener noreferrer';
    node.target = '_blank';
  }
  return node;
}

// `describedAs` is the accessible name when the visible label alone would repeat down the page.
export function button(label, action, detail, describedAs) {
  const node = element('button', null, label);
  if (describedAs) node.setAttribute('aria-label', describedAs);
  node.type = 'button';
  node.dataset.action = action;
  Object.entries(detail || {}).forEach(([key, value]) => { node.dataset[key] = value; });
  return node;
}

// Text with `code` in backticks, as a span whose odd pieces are <code>, so no backtick is shown.
export function withCode(text, className) {
  const node = element('span', className);
  String(text).split('`').forEach((piece, index) => {
    node.append(index % 2 ? element('code', null, piece) : document.createTextNode(piece));
  });
  return node;
}

export function row(...cells) {
  const node = element('div', 'row');
  cells.forEach((cell) => node.append(cell));
  return node;
}

// A row that says what and where; opening it says why.
export function openableRow(cells, ...detail) {
  const node = element('details', 'row');
  const line = element('summary');
  line.append(...cells);
  node.append(line, ...detail);
  return node;
}

// The column names above a list of rows; hidden where the rows stack (app.css).
export function headRow(...labels) {
  const node = element('div', 'row-head');
  labels.forEach((label) => node.append(element('span', null, label)));
  return node;
}

export function empty(text) {
  return element('p', 'empty', text);
}

// A link that opens one of the page's tabs, and optionally moves to an element inside it.
// The href is real, so it also works opened in a new tab; app.js handles a plain click in place.
export function tabLink(tab, target, text, view) {
  const link = element('a', null, text);
  link.href = `?tab=${tab}${view ? `&view=${view}` : ''}${target ? `#${target}` : ''}`;
  if (view) link.dataset.view = view;
  link.dataset.tab = tab;
  if (target) link.dataset.target = target;
  return link;
}

// A row's bold first cell: the repository, service or port the row is about.
export function nameCell(text) {
  return element('strong', 'name', text);
}
