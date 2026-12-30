// Draws the design-system page from the live stylesheet: every value shown is read with
// getComputedStyle, so the page shows what app.css says now, never a copy typed here.
// tests/test_design_system_page.py holds this list to the tokens app.css defines.

import { element, row } from './dom.js';

export const TOKENS = {
  colors: ['--bg', '--surface', '--surface-raised', '--border', '--text', '--text-muted', '--accent', '--accent-soft',
    '--ok', '--warn', '--danger', '--info', '--info-soft', '--row-stripe', '--row-hover'],
  space: ['--space-1', '--space-2', '--space-3', '--space-4', '--space-6', '--target-min', '--radius-control',
    '--content-max', '--menu-width', '--menu-collapsed', '--icon', '--transition'],
  type: ['--text-sm', '--text-md', '--text-lg', '--text-xl', '--font', '--mono'],
};
// Sizes too wide to draw as a bar at phone width are listed by value only.
const NO_BAR = new Set(['--content-max', '--menu-width', '--transition']);

export class DesignSystemPage {
  constructor(doc, view) {
    this.doc = doc;
    this.view = view;
  }

  value(name) {
    return this.view.getComputedStyle(this.doc.documentElement).getPropertyValue(name).trim();
  }

  swatch(name) {
    const chip = element('span', 'swatch');
    chip.style.background = `var(${name})`;
    const card = element('div', 'swatch-card');
    card.append(chip, element('code', null, name), element('span', 'muted', this.value(name)));
    return card;
  }

  spaceRow(name) {
    const cells = [element('code', 'name', name), element('span', 'muted', this.value(name))];
    if (!NO_BAR.has(name)) {
      const bar = element('span', 'space-bar');
      bar.style.width = `var(${name})`;
      cells.unshift(bar);
    }
    return row(...cells);
  }

  typeRow(name) {
    const sample = element('span', 'name', 'Every repository on this machine');
    if (name.startsWith('--text-')) sample.style.fontSize = `var(${name})`;
    else sample.style.fontFamily = `var(${name})`;
    return row(sample, element('code', null, name), element('span', 'muted', this.value(name)));
  }

  draw() {
    this.doc.getElementById('colors').replaceChildren(...TOKENS.colors.map((name) => this.swatch(name)));
    this.doc.getElementById('space').replaceChildren(...TOKENS.space.map((name) => this.spaceRow(name)));
    this.doc.getElementById('type').replaceChildren(...TOKENS.type.map((name) => this.typeRow(name)));
    const chosen = this.doc.documentElement.dataset.theme;
    this.doc.getElementById('theme-now').textContent = chosen ? `Showing: ${chosen}` : 'Showing: the system theme';
  }

  // "" follows the system; "light" and "dark" use the stylesheet's [data-theme] hooks.
  choose(theme) {
    if (theme) this.doc.documentElement.dataset.theme = theme;
    else delete this.doc.documentElement.dataset.theme;
    this.draw();
  }

  start() {
    this.doc.addEventListener('click', (event) => {
      const choice = event.target.closest('[data-theme-choice]');
      if (choice) this.choose(choice.dataset.themeChoice);
    });
    this.view.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => this.draw());
    this.draw();
  }
}

if (typeof window !== 'undefined') new DesignSystemPage(document, window).start();
