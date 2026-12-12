// The top of the page: a one-line answer, then the counts behind it, each linking to the tab that
// holds its rows. Counting is kept apart from drawing so the numbers can be tested on their own.

import { element, tabLink } from './dom.js';

const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;
const findings = (rows) => rows.reduce((sum, entry) => sum + entry.findings.length, 0);

// The numbers the band shows; every one is a count of rows somewhere on the page.
export function summarize(state) {
  const { projects } = state;
  const git = projects.map((project) => project.git || {});
  const issues = Object.values(state.issues.projects || {}).filter((counts) => Number.isInteger(counts.open));
  return {
    folders: state.roots.length,
    repositories: projects.length,
    uncommitted: git.filter((info) => info.dirty).length,
    behind: git.filter((info) => info.behind).length,
    running: state.services.filter((service) => service.state === 'running').length,
    services: state.services.length,
    attention: findings(state.hygiene.rows) + findings(state.drift.rows) + state.package_drift.rows.length
      + state.contested_ports.rows.length + (state.test_results.failing || 0),
    openIssues: issues.reduce((sum, counts) => sum + counts.open, 0),
    issuesRead: issues.length,
  };
}

export function answerText(counts) {
  if (!counts.folders) return 'Nothing scanned yet: add the folder your repositories live in to begin.';
  if (!counts.repositories) return 'No repositories found in the folders added so far.';
  const across = `across ${plural(counts.repositories, 'repository', 'repositories')}`;
  if (!counts.attention) return `All clear ${across}.`;
  return `${plural(counts.attention, 'thing needs', 'things need')} attention ${across}.`;
}

// One link per count; `tab` is the panel it opens, `detail` the muted words after it.
export function bandItems(counts) {
  if (!counts.folders) return [{ tab: 'folders', target: 'root-path', count: null, label: 'Add a folder to scan' }];
  const items = [
    { tab: 'services', count: counts.running, label: `of ${plural(counts.services, 'service', 'services')} running` },
    { tab: 'repositories', count: counts.repositories, label: counts.repositories === 1 ? 'repository' : 'repositories',
      detail: `${counts.uncommitted} uncommitted, ${counts.behind} behind` },
    { tab: 'checks', count: counts.attention, label: counts.attention === 1 ? 'needs attention' : 'need attention', tone: counts.attention ? 'failure' : 'passed' },
  ];
  if (counts.issuesRead) items.push({ tab: 'repositories', count: counts.openIssues, label: 'open issues', target: 'issues-title' });
  return items;
}

export function bandNodes(items) {
  return items.map((item) => {
    const node = element('li', item.tone ? `status status-${item.tone}` : null);
    const link = tabLink(item.tab, item.target);
    if (item.count !== null && item.count !== undefined) link.append(element('strong', 'count', item.count), ' ');
    link.append(item.label);
    node.append(link);
    if (item.detail) node.append(' ', element('span', 'muted', item.detail));
    return node;
  });
}
