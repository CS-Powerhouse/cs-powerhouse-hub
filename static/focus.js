// Keeps the keyboard where it was when a list is redrawn under it.
//
// A redraw replaces every element, so the focused one is gone and the browser drops focus on the
// body. What the element was is remembered before the redraw and looked for after it.

const FOCUSABLE = 'a[href], button, input, select, textarea, summary, [tabindex]';

// What a control is, apart from where it sits: its own `data-*` and that of the row or form around it.
function traits(node) {
  const around = node.closest?.('[data-task], [data-form]');
  return {
    tag: node.tagName,
    name: node.id,
    own: JSON.stringify({ ...node.dataset }),
    about: node.dataset.id || node.dataset.task || (around && around.dataset.task) || '',
    around: around ? JSON.stringify({ ...around.dataset }) : '',
    words: node.matches?.('input, select, textarea') ? '' : node.textContent,
  };
}

const same = (one, other, keys) => keys.every((key) => one[key] === other[key]);

// The control that stands where the remembered one stood: the very same one, or else one of the same
// kind about the same thing (Start becomes Stop).
function successor(container, was) {
  const nodes = [...container.querySelectorAll(FOCUSABLE)].map((node) => ({ node, ...traits(node) }));
  const found = nodes.find((each) => same(each, was, ['tag', 'own', 'around', 'words']))
    || (was.about && nodes.find((each) => same(each, was, ['tag', 'about'])));
  return found && found.node;
}

// The nearest heading above what was redrawn, so that a removed row leaves the keyboard at its list
// and not at the top of the page.
function heading(container) {
  for (let around = container; around; around = around.parentElement) {
    const found = around.querySelector?.('h2, h3');
    if (found) return found;
  }
  return null;
}

// Runs `redraw` on `container`, then puts focus back if the redraw took it.
export function keepingFocus(doc, container, redraw) {
  const active = doc.activeElement;
  const was = active && container.contains?.(active) ? traits(active) : null;
  redraw();
  if (!was) return;
  // An element with an id is looked up by it; the rest by what they are.
  const target = (was.name && doc.getElementById(was.name)) || successor(container, was) || heading(container);
  if (!target) return;
  if (target.matches?.(FOCUSABLE) === false) target.tabIndex = -1;
  target.focus();
}
