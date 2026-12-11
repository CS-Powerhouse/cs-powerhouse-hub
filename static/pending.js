// Keeps one press from being answered twice: a second press of the same control, while its first
// request is still out, is ignored instead of sent (a double-click on Start answered "already running").

export class PendingKeys {
  constructor() {
    this.keys = new Set();
  }

  // Runs `action` unless one with this key is still running; returns its promise, or undefined when skipped.
  async once(key, action) {
    if (this.keys.has(key)) return undefined;
    this.keys.add(key);
    try {
      return await action();
    } finally {
      this.keys.delete(key);
    }
  }
}
