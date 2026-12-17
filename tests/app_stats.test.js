const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

class Element {
  constructor() {
    this.textContent = '';
    this.innerHTML = '';
    this.listeners = {};
    this.classList = { add() {}, remove() {} };
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }
}

function runApp(fetch) {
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
  const source = fs.readFileSync(path.join(__dirname, '..', 'app.js'), 'utf8');
  vm.runInNewContext(source, {
    Date,
    Math,
    URLSearchParams,
    console: { warn() {} },
    document,
    fetch,
    setTimeout() {}
  });
  return elements;
}

test('catalog stats reflect live model results and aggregate downloads', async () => {
  const now = new Date();
  const fetch = async () => ({
    ok: true,
    json: async () => [
      { id: 'org/model-a', author: 'org', downloads: 1200, lastModified: now.toISOString(), tags: [] },
      { id: 'org/model-b', author: 'org', downloads: 800, lastModified: '2020-01-01T00:00:00Z', tags: [] }
    ]
  });
  const elements = runApp(fetch);
  await new Promise(setImmediate);
  await new Promise(setImmediate);

  assert.equal(elements.get('#catalogCount').textContent, '2');
  assert.equal(elements.get('#catalogDownloads').textContent, '2K');
  assert.equal(elements.get('#catalogUpdated').textContent, 'today');
  assert.match(elements.get('#catalogStatus').textContent, /Live Hugging Face results/);
});

test('catalog stats do not present sample fallback data as live metrics', async () => {
  const elements = runApp(async () => {
    throw new Error('offline');
  });
  await new Promise(setImmediate);
  await new Promise(setImmediate);

  assert.equal(elements.get('#catalogCount').textContent, '—');
  assert.equal(elements.get('#catalogDownloads').textContent, '—');
  assert.equal(elements.get('#catalogUpdated').textContent, '—');
  assert.match(elements.get('#catalogStatus').textContent, /unavailable.*sample models/);
  assert.match(elements.get('#modelGrid').innerHTML, /Preview data/);
});
