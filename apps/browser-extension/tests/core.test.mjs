import assert from 'node:assert/strict';
import { RecorderCore, originOf, permitted, sanitizeFragment, sanitizeUrl, sensitive } from '../dist/core.js';

assert.equal(originOf('https://example.test/a'), 'https://example.test');
assert.equal(originOf('https://user:secret@example.test/a'), null);
assert.equal(originOf('file:///tmp/x'), null);

assert.equal(sanitizeUrl('https://example.test/next?token=secret-marker&state=active#frag'), 'https://example.test/next?state=active#frag');
assert.equal(sanitizeUrl('https://example.test/app#Account/view/123'), 'https://example.test/app#Account/view/123');
assert.equal(sanitizeUrl('https://example.test/app#Account/token/secret-val/view'), 'https://example.test/app#Account/view');
assert.equal(sanitizeUrl('https://example.test/app#Account/view?tab=1&token=secret'), 'https://example.test/app#Account/view?tab=1');
assert.equal(sanitizeUrl('https://example.test/app#access_token=abc&tab=info'), 'https://example.test/app#tab=info');
assert.equal(sanitizeUrl('https://example.test/app#?code=oauth123&view=list'), 'https://example.test/app#?view=list');
assert.equal(sanitizeUrl('https://example.test/app?code=oauth123&state=ok#home'), 'https://example.test/app?state=ok#home');
assert.equal(sanitizeUrl('https://example.test/app?note=bearer%20abc.def&tab=1'), 'https://example.test/app?tab=1');
assert.equal(sanitizeUrl('https://example.test/app?note=-----BEGIN%20RSA%20PRIVATE%20KEY-----&tab=1'), 'https://example.test/app?tab=1');
assert.equal(sanitizeUrl('https://example.test/app?customer_code=C100&session_date=2026-01-01#cards'), 'https://example.test/app?customer_code=C100&session_date=2026-01-01#cards');
assert.equal(sanitizeUrl('https://example.test/app?session_id=s123&totp=123456&pin=1234&otp=5678&sid=999&tab=1'), 'https://example.test/app?tab=1');
assert.equal(sanitizeUrl('https://user:secret@example.test/next'), null);
assert.equal(sanitizeFragment('/token/abc/'), '');
assert.equal(sanitizeFragment('Account/view?k=bearer abc'), '');

assert.equal(permitted('https://example.test/a', new Set(['https://example.test'])), true);
assert.equal(permitted('https://example.test/a', new Set(['https://other.test'])), false);

const makeInput = (overrides = {}) => ({
  type: 'text',
  hidden: false,
  name: '',
  id: '',
  autocomplete: '',
  getAttribute: () => null,
  ...overrides,
});

assert.equal(sensitive(makeInput({ type: 'password' })), true);
assert.equal(sensitive(makeInput({ type: 'hidden', name: 'step', id: 'step' })), true);
assert.equal(sensitive(makeInput({ name: 'user_field', id: 'f1', placeholder: 'Enter API_KEY' })), true);
assert.equal(sensitive(makeInput({ name: 'totp' })), true);
assert.equal(sensitive(makeInput({ name: 'session_id' })), true);
assert.equal(sensitive(makeInput({ name: 'card_number' })), true);
assert.equal(sensitive(makeInput({ name: 'otp' })), true);
assert.equal(sensitive(makeInput({ name: 'pin' })), true);
assert.equal(sensitive(makeInput({ autocomplete: 'cc-type' })), true);
assert.equal(sensitive(makeInput({ autocomplete: 'cc-name' })), true);
assert.equal(sensitive(makeInput({ autocomplete: 'one-time-code' })), true);

assert.equal(sensitive(makeInput({ name: 'customer_name', id: 'name' })), false);
assert.equal(sensitive(makeInput({ name: 'customer_code', id: 'customer_code' })), false);
assert.equal(sensitive(makeInput({ name: 'country_code', id: 'country_code' })), false);
assert.equal(sensitive(makeInput({ name: 'zip_code', id: 'zip_code' })), false);
assert.equal(sensitive(makeInput({ name: 'session_date', id: 'session_date' })), false);
assert.equal(sensitive(makeInput({ name: 'business_card', id: 'business_card' })), false);
assert.equal(sensitive(makeInput({ name: 'author', id: 'author' })), false);

const recorder = new RecorderCore(new Set(['https://example.test']));
assert.equal(recorder.add({ kind: 'navigate', url: 'https://example.test/start?csrf_token=abc&tab=1#top', timestamp: 1, context: { navigation_source: 'existing_tab' } }), true);
assert.equal(recorder.add({ kind: 'fill', url: 'https://example.test/form', timestamp: 2, selectors: [{ kind: 'css', value: '#name' }], value: 'A' }), true);
assert.equal(recorder.add({ kind: 'fill', url: 'https://example.test/form', timestamp: 3, selectors: [{ kind: 'css', value: '#name' }], value: 'Acme' }), true);
assert.equal(recorder.add({ kind: 'click', url: 'https://example.test/form', timestamp: 4, selectors: [{ kind: 'css', value: '#csrf_token' }] }), false);
assert.equal(recorder.add({ kind: 'click', url: 'https://blocked.test/', timestamp: 5, selectors: [{ kind: 'css', value: '#btn' }] }), false);
assert.equal(recorder.add({ kind: 'navigate', url: 'https://user:pass@example.test/bad', timestamp: 6 }), false);

// Observe validation and fill coalescing preservation.
assert.equal(recorder.add({ kind: 'observe', url: 'https://example.test/form', timestamp: 7, selectors: [{ kind: 'css', value: 'span.name' }], value: 'ab' }), false);
assert.equal(recorder.add({ kind: 'observe', url: 'https://example.test/form', timestamp: 7, selectors: [{ kind: 'css', value: 'span.name' }], value: 'x'.repeat(501) }), false);
assert.equal(recorder.add({ kind: 'observe', url: 'https://example.test/form', timestamp: 7, selectors: [{ kind: 'css', value: 'span.name' }], value: 'bearer secret123' }), false);
assert.equal(recorder.add({ kind: 'observe', url: 'https://example.test/form', timestamp: 7, selectors: [{ kind: 'text', value: 'Acme' }], value: 'Acme' }), false);
assert.equal(recorder.add({ kind: 'observe', url: 'https://example.test/form', timestamp: 7, selectors: [{ kind: 'css', value: 'span.name' }], value: '  Acme   Corp ' }), true);
assert.equal(recorder.add({ kind: 'fill', url: 'https://example.test/form', timestamp: 8, selectors: [{ kind: 'css', value: '#name' }], value: 'Acme Corp' }), true);

const exported = recorder.export();
assert.equal(exported.version, '1');
assert.equal(exported.events.length, 3);
assert.equal(exported.events[0].url, 'https://example.test/start?tab=1#top');
assert.equal(exported.events[1].kind, 'fill');
assert.equal(exported.events[1].value, 'Acme Corp');
assert.deepEqual(exported.events[2], {
  kind: 'observe',
  url: 'https://example.test/form',
  timestamp: 7,
  selectors: [{ kind: 'css', value: 'span.name' }],
  value: 'Acme Corp',
});
console.log('extension core tests passed');
