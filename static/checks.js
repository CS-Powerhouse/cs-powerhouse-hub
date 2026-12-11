// Rows for the cross-repository checks: doc drift, package pins, contested ports, test
// results, and when each answer was last read. Text goes in with textContent only.

import { formatWhen } from './dates.js';
import { element, empty, nameCell, row } from './dom.js';
import { allClear } from './render.js';

const DRIFT_WORDS = {
  'broken-link': 'Links to a file that is not there',
  'aged-promise': 'Says "not built yet" for over thirty days',
  'moved-section': 'Points at a section the other doc no longer has',
  'not-read': 'Not read: too many documents to check them all',
};
const SEVERITY_WORDS = { failure: 'Fails: one interpreter, two versions', notice: 'Notice: npm keeps a copy each' };

export function driftRows({ drift, scanned }) {
  if (!drift.rows.length) return allClear(scanned, 'Every document links to files that exist, and keeps no stale promise.');
  return drift.rows.flatMap((entry) => entry.findings.map((finding) =>
    row(nameCell(`${entry.name}: ${finding.doc}`),
      element('span', null, DRIFT_WORDS[finding.kind] || finding.kind), element('code', null, finding.detail))));
}

export function packageRows({ drift, scanned }) {
  if (!drift.rows.length) return allClear(scanned, 'Every package is pinned one way across the repositories.');
  return drift.rows.map((entry) => row(
    nameCell(`${entry.name} (${entry.ecosystem})`),
    element('span', `status status-${entry.severity}`, SEVERITY_WORDS[entry.severity] || entry.severity),
    element('span', null, entry.pins.map((pin) => `${pin.project} ${pin.spec || '(any)'}`).join('; '))));
}

export function portRows({ ports, scanned }) {
  if (!ports.rows.length) return allClear(scanned, 'No port is declared by more than one service.');
  return ports.rows.map((entry) => row(
    nameCell(`port ${entry.port}`),
    element('span', null, entry.claims.map((claim) => `${claim.project} ${claim.service}`).join('; '))));
}

export function testRows(results) {
  if (!results.suites.length) {
    return [empty(`No test reports yet. Have a test run write JUnit XML to ${results.folder}\\<repository>\\<suite>.xml.`)];
  }
  return results.suites.map((suite) => {
    const failing = suite.error || suite.failed;
    const verdict = suite.error ? suite.error
      : `${suite.failed} of ${suite.tests} failed${suite.skipped ? `, ${suite.skipped} skipped` : ''}`;
    const slowest = suite.slowest.length ? `slowest: ${suite.slowest[0].name} ${suite.slowest[0].seconds}s` : '';
    return row(nameCell(`${suite.project}: ${suite.suite}`),
      element('span', `status status-${failing ? 'failure' : 'passed'}`, failing ? `Failing: ${verdict}` : `Passing: ${verdict}`),
      element('span', 'muted', suite.failures.length ? suite.failures.join(', ') : slowest),
      element('span', 'muted', `ran ${formatWhen(suite.finished_at)}`));
  });
}

export function freshnessRows(sources) {
  return sources.map((source) => row(nameCell(source.source),
    element('span', null, formatWhen(source.at)), element('span', 'muted', `${source.covers}; ${source.how}`)));
}
