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

// A state asked for before an action was answered shows things as they were, so it must not be drawn over
// the action's own answer. Reads an answer only if no action was answered while it was on its way.
export class ActionCount {
  #answered = 0;

  note() {
    this.#answered += 1;
  }

  async unlessOvertaken(read) {
    const before = this.#answered;
    const answer = await read();
    return before === this.#answered ? answer : null;
  }
}
