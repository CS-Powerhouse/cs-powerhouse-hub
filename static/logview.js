// Shows one service's log and follows it, one read at a time.
//
// Two reads from the same offset append the same text twice, and a read that answers
// after another service's log was opened would append the wrong service's lines. So
// a read already in flight is shared rather than repeated, and an answer for a log
// that is no longer the one open is dropped.

//: The most log text kept on the page; older text is trimmed from the front.
export const MAX_LOG_CHARS = 200000;

export class LogView {
  constructor(api, output) {
    this.api = api;
    this.output = output;
    this.id = null;
    this.offset = -1;
    this.opened = 0;
    this.pending = null;
  }

  get isOpen() {
    return this.id !== null;
  }

  // Starts showing `id`'s log from its tail; answers when the first read is in.
  open(id) {
    this.id = id;
    this.offset = -1;
    this.opened += 1;
    this.pending = null;
    this.output.textContent = '';
    return this.read();
  }

  close() {
    this.id = null;
    this.opened += 1;
    this.pending = null;
  }

  // Appends what the log gained since the last read. Rejects with the API's error.
  read() {
    if (!this.isOpen) return Promise.resolve();
    if (this.pending) return this.pending;
    const opened = this.opened;
    const pending = this.api.log(this.id, this.offset).then((chunk) => {
      if (opened !== this.opened) return;
      this.append(chunk.text);
      this.offset = chunk.offset;
    }).finally(() => {
      if (this.pending === pending) this.pending = null;
    });
    this.pending = pending;
    return pending;
  }

  append(text) {
    if (!text) return;
    const combined = this.output.textContent + text;
    this.output.textContent = combined.length > MAX_LOG_CHARS ? combined.slice(-MAX_LOG_CHARS) : combined;
  }
}
