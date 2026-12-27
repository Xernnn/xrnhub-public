// As much of a browser as web/search.js and web/today.js touch, so its tests run in Node alone (the repo has no node
// packages). Text stays text: there is no way to put markup in, as there must not be.

class Node {
  constructor() {
    this.parent = null;
  }

  remove() {
    if (this.parent) this.parent.childNodes = this.parent.childNodes.filter((kid) => kid !== this);
    this.parent = null;
  }

  get isConnected() {
    for (let at = this; at; at = at.parent) if (at === document.body) return true;
    return false;
  }
}

class Text extends Node {
  nodeType = 3;

  constructor(data) {
    super();
    this.textContent = data;
  }
}

export class Element extends Node {
  nodeType = 1;
  childNodes = [];
  attributes = {};
  listeners = {};
  value = "";
  scrolled = 0;
  style = { setProperty(name, value) { this[name] = value; } }; // sizes and colours, never markup

  constructor(tag) {
    super();
    this.tagName = tag.toUpperCase();
    this.classList = {
      add: (name) => this.classList.contains(name) || (this.className = `${this.className} ${name}`.trim()),
      contains: (name) => this.className.split(" ").includes(name),
    };
  }

  get className() { return this.attributes.class ?? ""; }
  set className(value) { this.attributes.class = value; }
  get id() { return this.attributes.id ?? ""; }
  set id(value) { this.attributes.id = value; }
  get children() { return this.childNodes.filter((kid) => kid.nodeType === 1); }
  get textContent() { return this.childNodes.map((kid) => kid.textContent).join(""); }
  set textContent(value) { this.replaceChildren(...(value ? [new Text(String(value))] : [])); }
  set innerHTML(value) { throw new Error("markup from a string"); }

  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; }

  append(...kids) {
    for (const kid of kids) {
      const node = kid.nodeType ? kid : new Text(String(kid));
      node.remove();
      node.parent = this;
      this.childNodes.push(node);
    }
  }

  replaceChildren(...kids) {
    for (const kid of this.childNodes) kid.parent = null;
    this.childNodes = [];
    this.append(...kids);
  }

  addEventListener(type, run) { (this.listeners[type] ??= []).push(run); }

  emit(type, event = {}) {
    const sent = { type, target: this, prevented: false, preventDefault() { this.prevented = true; }, ...event };
    for (const run of this.listeners[type] ?? []) run(sent);
    return sent;
  }

  /** A link goes where it says: in this page the address changes, elsewhere it's written down. */
  click() {
    const sent = this.emit("click");
    const href = this.attributes.href;
    if (this.tagName !== "A" || !href || sent.prevented) return;
    if (href.startsWith("#")) go(href);
    else opened.push(href);
  }

  focus() { document.activeElement = this; }
  select() {}
  scrollIntoView() { this.scrolled += 1; }
  showModal() { this.open = true; }

  close() {
    if (!this.open) return;
    this.open = false;
    queueMicrotask(() => this.emit("close")); // as a browser does: later, not within close()
  }

  /** By tag alone: "a". */
  querySelectorAll(tag) { return this.all((el) => el.tagName === tag.toUpperCase()); }

  /** Everything inside, in order, that [test] holds for. */
  all(test) { return this.children.flatMap((kid) => [...(test(kid) ? [kid] : []), ...kid.all(test)]); }
  byClass(name) { return this.all((el) => el.classList.contains(name)); }
}

export const opened = []; // addresses followed out of the page
export const asked = []; // what was fetched
export const pressed = new Set(); // selectors with :active that hold just now
let answer = async () => ({});
let changed = () => {};

function go(hash) {
  location.hash = hash;
  changed();
}

/** What fetch answers: (path) -> a document, or a status, or a thrown error for no network. */
export const answers = (run) => { answer = run; };
export const onHash = (run) => { changed = run; };
export const visit = go;

globalThis.document = {
  activeElement: null,
  createElement: (tag) => new Element(tag),
  createElementNS: (_, tag) => new Element(tag),
  createTextNode: (text) => new Text(text),
  querySelector: (asked) => pressed.has(asked) || null,
  addEventListener() {},
};
document.body = new Element("body");
globalThis.location = { hash: "#search" };
globalThis.history = { replaceState: (_, __, address) => { location.hash = address; } };
globalThis.matchMedia = () => ({ matches: true });
globalThis.fetch = async (path, { signal } = {}) => {
  asked.push(path);
  const said = await answer(path);
  if (signal?.aborted) throw new DOMException("aborted", "AbortError");
  if (typeof said === "number") return { ok: false, status: said, text: async () => "" };
  return { ok: true, status: 200, json: async () => said };
};
