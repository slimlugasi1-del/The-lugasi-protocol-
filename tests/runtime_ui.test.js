const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

class Element {
  constructor(value = '') {
    this.value = value;
    this.textContent = '';
    this.innerHTML = '';
    this.className = '';
    this.attributes = {};
    this.listeners = {};
    this.children = [];
    this.classList = {
      toggle: (name, enabled) => {
        this.classList[name] = enabled;
      }
    };
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  getAttribute(name) {
    return this.attributes[name] ?? (name === 'aria-pressed' ? 'false' : null);
  }

  setAttribute(name, value) {
    this.attributes[name] = value;
  }

  append(...children) {
    this.children.push(...children);
  }

  replaceChildren(...children) {
    this.children = children;
  }
}

test('runtime controls call the router and render chat responses', async () => {
  const elements = new Map([
    ['#networkToggle', new Element()],
    ['.runtime-panel', new Element()],
    ['#networkStatus', new Element()],
    ['#routeMessage', new Element()],
    ['#memoryBudget', new Element('4')],
    ['#workloadType', new Element('short')],
    ['#modelProfiles', new Element()],
    ['#promptInput', new Element('Explain edge inference.')],
    ['#runPrompt', new Element()],
    ['#executionResult', new Element()],
    ['#routeHistory', new Element()]
  ]);
  const requests = [];
  let hasHistory = false;
  const document = {
    querySelector(selector) {
      const element = elements.get(selector);
      assert.ok(element, `unexpected selector ${selector}`);
      return element;
    },
    createElement() {
      return new Element();
    }
  };
  const fetch = async (url, options = {}) => {
    const body = options.body ? JSON.parse(options.body) : undefined;
    requests.push({ url, body });
    let data;
    if (url === '/api/health') {
      data = { cloud_configured: true, local_configured: false };
    } else if (url === '/api/models') {
      data = { models: [{ name: 'Edge 3B Q4', local_size: 1.9 }] };
    } else if (url === '/api/history') {
      data = {
        history: hasHistory
          ? [{ route: 'cloud', workload: 'short', memory_budget_gb: 4, model_name: 'Edge 3B Q4' }]
          : []
      };
    } else if (url === '/api/route') {
      data = body.network_available
        ? { route: 'cloud', reason: 'Using cloud route.', memory_scope: 'cloud', estimated_memory_gb: 6.9 }
        : { route: 'defer', reason: 'Cloud is offline.', memory_scope: null, estimated_memory_gb: null };
    } else if (url === '/api/chat') {
      hasHistory = true;
      data = {
        route: 'cloud',
        execution: { provider_model: 'test/model' },
        response: 'Generated response.'
      };
    } else {
      throw new Error(`unexpected URL ${url}`);
    }
    return { ok: true, status: 200, json: async () => data };
  };

  const source = fs.readFileSync(path.join(__dirname, '..', 'runtime.js'), 'utf8');
  vm.runInNewContext(source, { document, fetch, console });
  await new Promise(setImmediate);
  await new Promise(setImmediate);

  assert.match(elements.get('#networkStatus').innerHTML, /OpenRouter ready/);
  assert.equal(elements.get('#modelProfiles').children.length, 1);
  assert.match(elements.get('#routeMessage').textContent, /CLOUD/);

  elements.get('#networkToggle').listeners.click();
  await new Promise(setImmediate);
  assert.equal(elements.get('#networkToggle').getAttribute('aria-pressed'), 'true');
  assert.match(elements.get('#routeMessage').textContent, /DEFER/);
  assert.equal(requests.findLast(request => request.url === '/api/route').body.network_available, false);

  elements.get('#networkToggle').listeners.click();
  await new Promise(setImmediate);

  await elements.get('#runPrompt').listeners.click();
  assert.equal(requests.findLast(request => request.url === '/api/chat').body.prompt, 'Explain edge inference.');
  assert.match(elements.get('#executionResult').textContent, /test\/model/);
  assert.match(elements.get('#executionResult').textContent, /Generated response/);
  assert.equal(elements.get('#routeHistory').children.length, 1);
});
