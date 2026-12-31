// The cross-repository checks: what each one is, how many faults it holds, and its rows. A check
// with nothing wrong folds to one line; one with a fault is drawn in full and never folds. Also the
// rows for when each answer was last read. Text goes in with textContent only.

import { formatWhen } from './dates.js';
import { element, empty, nameCell, openableRow, row } from './dom.js';
import { allClear, hygieneRows } from './render.js';

const DRIFT_WORDS = {
  'broken-link': 'Links to a file that is not there',
  'aged-promise': 'Says "not built yet" for over thirty days',
  'moved-section': 'Points at a section the other doc no longer has',
  'not-read': 'Not checked in full: too many documents, or too slow to read',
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
  return drift.rows.map((entry) => openableRow(
    [nameCell(`${entry.name} (${entry.ecosystem})`),
      element('span', `status status-${entry.severity}`, SEVERITY_WORDS[entry.severity] || entry.severity)],
    element('span', 'muted', entry.pins.map((pin) => `${pin.project} ${pin.spec || '(any)'}`).join('; '))));
}

const WHERE_WORDS = {
  tracked: ['failure', 'Tracked by git'],
  staged: ['failure', 'Staged for the next commit'],
  committed: ['failure', 'In the last commit, no longer in the file'],
  untracked: ['notice', 'Untracked and not ignored'],
};

export function secretRows({ secrets, scanned }) {
  if (!secrets.rows.length && !secrets.not_looked) return allClear(scanned, 'No exposed secret found in what git tracks or would add.');
  const rows = secrets.rows.flatMap((entry) => {
    const found = entry.findings.map((finding) => {
      const [tone, words] = WHERE_WORDS[finding.where] || WHERE_WORDS.tracked;
      const at = finding.line ? `${finding.path}:${finding.line}` : finding.path;
      const what = element('span', null, finding.kind);
      if (finding.variable) what.append(' ', element('code', null, finding.variable));
      return row(nameCell(`${entry.name}: ${at}`), element('span', `status status-${tone}`, words), what);
    });
    if (entry.more) found.push(row(nameCell(entry.name), element('span', 'status status-failure', `${entry.more} more not listed`)));
    if (entry.unread) found.push(row(nameCell(entry.name), element('span', 'status status-notice', `Not all read: ${entry.unread}`)));
    return found;
  });
  if (secrets.not_looked) rows.push(empty(`Not looked at yet: ${secrets.not_looked}. Press Scan again.`));
  return rows;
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

const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;
const findings = (report) => report.rows.reduce((sum, entry) => sum + entry.findings.length, 0);

function passingLine({ suites }) {
  if (!suites.length) return 'no reports yet';
  const oldest = Math.min(...suites.map((suite) => suite.finished_at).filter(Boolean));
  const ran = Number.isFinite(oldest) ? `, oldest ran ${formatWhen(oldest)}` : '';
  return `${plural(suites.length, 'suite', 'suites')} passing${ran}`;
}

// The Checks tab, in order. `faults` says whether a check is drawn open; `clear` is the folded line of one that has none.
export const CHECKS = [
  { id: 'secrets', title: 'Exposed secrets', state: 'secrets', faults: (report) => report.rows.length + report.not_looked,
    clear: (report) => `none found in ${plural(report.read_in_full, 'repository', 'repositories')}`,
    rows: (report, scanned) => secretRows({ secrets: report, scanned }),
    hint: 'By name only. Replace a key before removing it: the old one stays in history, which is not searched. '
      + 'For a false alarm, write hub:not-a-secret on that line or the line above, then press Scan again.' },
  { id: 'hygiene', title: 'Repo hygiene', state: 'hygiene', faults: findings, clear: () => 'nothing to report',
    rows: (report, scanned) => hygieneRows({ hygiene: report, scanned }),
    hint: 'Work that exists on this machine only, or was left mid-way. A row leaves when the work is pushed or picked up.' },
  { id: 'drift', title: 'Doc drift', state: 'drift', faults: findings, clear: () => 'no dead links or stale promises',
    rows: (report, scanned) => driftRows({ drift: report, scanned }),
    hint: 'Documents that stopped describing the repository: a dead link, a section that moved away, a "not built yet" left standing.' },
  { id: 'packages', title: 'Package pins that disagree', state: 'package_drift', faults: (report) => report.rows.length,
    clear: () => 'every package is pinned one way', rows: (report, scanned) => packageRows({ drift: report, scanned }),
    hint: "One package pinned at different versions in different repositories. Python repositories sharing one interpreter undo each other's installs." },
  { id: 'ports', title: 'Contested ports', state: 'contested_ports', faults: (report) => report.rows.length,
    clear: () => 'no port is claimed twice', rows: (report, scanned) => portRows({ ports: report, scanned }),
    hint: 'Ports more than one declared service would listen on; only one of them can run at a time.' },
  { id: 'tests', title: 'Test results', state: 'test_results', faults: (report) => report.failing || 0, clear: passingLine,
    rows: (report) => testRows(report),
    hint: "Each repository's latest JUnit report. A repository with no report is absent, never counted as passing." },
];

// What goes inside one check's section.
export function checkNodes(check, report, scanned) {
  const title = element('h3', null, check.title);
  title.id = `${check.id}-title`;
  const list = element('div', 'rows');
  list.append(...check.rows(report, scanned));
  const body = [element('p', 'hint', check.hint), list];
  if (check.faults(report)) return [title, ...body];
  const summary = element('summary');
  summary.append(title, element('span', 'muted', scanned ? check.clear(report) : 'not checked: nothing scanned yet'));
  const fold = element('details');
  fold.append(summary, ...body);
  return [fold];
}

export function freshnessRows(sources) {
  return sources.map((source) => row(nameCell(source.source),
    element('span', null, formatWhen(source.at)), element('span', 'muted', `${source.covers}; ${source.how}`)));
}
