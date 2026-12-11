// What the page says after an action whose outcome is more than "done".

function repositories(count) {
  return `${count} ${count === 1 ? 'repository' : 'repositories'}`;
}

// The notice after "Refresh GitHub issues": [text, isError]. It says how many were read,
// and when gh failed, which and why, so a missing or signed-out gh never reads as success.
export function issueRefreshNotice(state) {
  const { asked, failed } = (state && state.issue_refresh) || { asked: 0, failed: [] };
  if (!asked) return ['No scanned repository has a GitHub remote, so there was nothing to read.', false];
  if (!failed.length) return [`Read ${repositories(asked)} from GitHub.`, false];
  const first = failed[0];
  const others = failed.length > 1 ? ` and ${failed.length - 1} more` : '';
  return [`${failed.length} of ${repositories(asked)} could not be read from GitHub: ${first.slug}: ${first.error}${others}. `
    + 'Is the GitHub CLI (gh) installed and signed in (gh auth login)?', true];
}
