const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

class Element {
  constructor() {
    this.value = '';
    this.listeners = {};
    this.classList = { add() {}, remove() {}, toggle() {} };
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  showModal() {
    this.open = true;
  }

  close() {
    this.open = false;
  }

  scrollIntoView() {
    this.scrolledIntoView = true;
  }

  focus() {
    this.focused = true;
  }
}

test('model details can prepare a deployment review in the DOWE runtime', async () => {
  const elements = new Map();
  const document = {
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, new Element());
      return elements.get(selector);
    },
    querySelectorAll() {
      return [];
    },
    addEventListener() {}
  };
  const context = {
    Date,
    Math,
    URLSearchParams,
    console: { warn() {} },
    document,
    fetch: async () => ({ ok: true, json: async () => [] }),
    setTimeout() {},
    window: { open() {} }
  };
  const source = fs.readFileSync(path.join(__dirname, '..', 'app.js'), 'utf8');
  vm.runInNewContext(source, context);

  const model = {
    name: 'org/edge-model',
    author: 'org',
    icon: '◈',
    type: 'TEXT GENERATION',
    tags: ['small', 'chat'],
    downloads: '1K',
    updated: 'today',
    summary: 'A sample model.',
    url: 'https://huggingface.co/org/edge-model',
    license: 'apache-2.0'
  };
  context.openModel(model);
  await elements.get('#prepareRuntimeReview').listeners.click();

  assert.match(elements.get('#promptInput').value, /org\/edge-model/);
  assert.match(elements.get('#promptInput').value, /apache-2.0/);
  assert.equal(elements.get('#modelDialog').open, false);
  assert.equal(elements.get('#runtime').scrolledIntoView, true);
  assert.equal(elements.get('#promptInput').focused, true);
});
