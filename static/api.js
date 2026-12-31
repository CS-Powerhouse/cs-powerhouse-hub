// The one client for this app's API: it carries the launch token and turns a refusal into an error.
//
// The token arrives in the launch link's fragment (#token=...), which the browser never
// sends to a server. It is kept for this tab only, and taken out of the address bar so a
// copied link does not carry it.

const TOKEN_HEADER = 'X-Hub-Token';
const TOKEN_KEY = 'cs-powerhouse-hub-token';
// A page opened from a bookmark or a new tab has no token: the link with it was printed when the app started.
const NO_LINK_MESSAGE = 'This page was not opened from the launch link, so the app will not answer it. '
  + 'Start CS Powerhouse Hub again and open the link it prints (its start file does this for you).';

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export class HubApi {
  constructor(location, storage, history) {
    this.token = HubApi.takeToken(location, storage, history);
  }

  static takeToken(location, storage, history) {
    const match = /(?:^|[#&])token=([^&]+)/.exec(location.hash);
    if (match) {
      const token = decodeURIComponent(match[1]);
      storage.setItem(TOKEN_KEY, token);
      history.replaceState(null, '', location.pathname + location.search);
      return token;
    }
    return storage.getItem(TOKEN_KEY);
  }

  get hasToken() {
    return Boolean(this.token);
  }

  state() {
    return this.request('GET', '/api/state');
  }

  scan() {
    return this.request('POST', '/api/scan');
  }

  refreshIssues() {
    return this.request('POST', '/api/issues/refresh');
  }

  addRoot(path) {
    return this.request('POST', '/api/roots/add', { path });
  }

  removeRoot(path) {
    return this.request('POST', '/api/roots/remove', { path });
  }

  start(id) {
    return this.request('POST', '/api/services/start', { id });
  }

  stop(id) {
    return this.request('POST', '/api/services/stop', { id });
  }

  suggestService(id) {
    return this.request('GET', `/api/services/suggest?id=${encodeURIComponent(id)}`);
  }

  declareService(body) {
    return this.request('POST', '/api/services/declare', body);
  }

  githubStatus() {
    return this.request('GET', '/api/github/status');
  }

  // A change to tasks or ideas: `name` is the route after /api/.
  change(name, body) {
    return this.request('POST', `/api/${name}`, body);
  }

  exportWork() {
    return this.request('GET', '/api/work/export');
  }

  log(id, offset) {
    return this.request('GET', `/api/services/log?id=${encodeURIComponent(id)}&offset=${offset}`);
  }

  async request(method, path, body) {
    const headers = { [TOKEN_HEADER]: this.token || '' };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    let response;
    try {
      response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    } catch (error) {
      throw new ApiError(`CS Powerhouse Hub is not answering (${error.message}). Is it still running?`, 0);
    }
    // A refusal may come with no body; an answer that was asked for must be readable.
    const payload = await response.json().catch(() => {
      if (response.ok) throw new ApiError('CS Powerhouse Hub answered with something this page could not read. Reload the page.', response.status);
      return {};
    });
    if (response.status === 401 && !this.token) throw new ApiError(NO_LINK_MESSAGE, 401);
    if (!response.ok) throw new ApiError(payload.error || `request failed (${response.status})`, response.status);
    return payload;
  }
}
