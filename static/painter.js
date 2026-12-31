// Repaints a section only when the data it is drawn from has changed.
//
// The page refreshes every few seconds. Rebuilding a section whose data is the same
// removes the button that had keyboard focus, drops a text selection and makes a
// screen reader announce it again, so an unchanged section is left as it is, and a changed one
// gives focus back (focus.js).

import { keepingFocus } from './focus.js';

export class SectionPainter {
  constructor(doc) {
    this.doc = doc;
    this.painted = new Map();
  }

  // Makes the next `paint` of `id` draw even when its data is unchanged (the section's own state changed).
  forget(id) {
    this.painted.delete(id);
  }

  // Draws `build(data)` into the element `id`; answers whether anything was redrawn.
  paint(id, data, build) {
    const key = JSON.stringify(data);
    if (this.painted.get(id) === key) return false;
    const section = this.doc.getElementById(id);
    keepingFocus(this.doc, section, () => section.replaceChildren(...build(data)));
    this.painted.set(id, key);
    return true;
  }
}
