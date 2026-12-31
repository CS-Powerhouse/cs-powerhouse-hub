// Empties a box of the words a save took, and of nothing typed since.
//
// The answer can be a while coming (adding a folder scans it), and the person goes on typing. A box
// written over in the meantime is left as it is.

export class SentWords {
  constructor(doc) {
    this.doc = doc;
    // The boxes whose words are being saved, watched for being written over before the answer.
    this.onTheWay = new Set();
  }

  watch() {
    this.doc.addEventListener('input', ({ target }) => this.onTheWay.forEach((each) => {
      if (target.id === each.id && !target.value.startsWith(each.words)) each.writtenOver = true;
    }));
  }

  // Runs `save(empty)`, which sends what `boxes` hold and calls `empty` once the app has taken it.
  async emptyOnSave(boxes, save) {
    const sent = boxes.map((box) => ({ box, id: box.id, words: box.value, writtenOver: false }));
    sent.forEach((each) => this.onTheWay.add(each));
    try {
      await save(() => sent.forEach((each) => this.empty(each)));
    } finally {
      sent.forEach((each) => this.onTheWay.delete(each));
    }
  }

  // The box is found again by its id: a redraw may have replaced it since it was sent.
  empty({ box, id, words, writtenOver }) {
    const now = (id && this.doc.getElementById(id)) || box;
    if (words && !writtenOver && now.value.startsWith(words)) now.value = now.value.slice(words.length).trimStart();
  }
}
