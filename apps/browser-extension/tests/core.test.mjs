import assert from 'node:assert/strict';
import { RecorderCore, originOf, permitted, sanitizeUrl, sensitive } from '../dist/core.js';

assert.equal(originOf('https://example.test/a'), 'https://example.test');
assert.equal(originOf('https://user:secret@example.test/a'), null);
assert.equal(originOf('file:///tmp/x'), null);

assert.equal(sanitizeUrl('https://example.test/next?token=secret-marker&state=active#frag'), 'https://example.test/next?state=active');
assert.equal(sanitizeUrl('https://user:secret@example.test/next'), null);

assert.equal(permitted('https://example.test/a', new Set(['https://example.test'])), true);
assert.equal(permitted('https://example.test/a', new Set(['https://other.test'])), false);

const password = { type: 'password', hidden: false, name: '', id: '', autocomplete: '', getAttribute: () => null };
const hiddenInput = { type: 'hidden', hidden: false, name: 'step', id: 'step', autocomplete: '', getAttribute: () => null };
const apiKeyInput = { type: 'text', hidden: false, name: 'user_field', id: 'f1', autocomplete: '', placeholder: 'Enter API_KEY', getAttribute: () => null };
const normalInput = { type: 'text', hidden: false, name: 'customer_name', id: 'name', autocomplete: '', getAttribute: () => null };
assert.equal(sensitive(password), true);
assert.equal(sensitive(hiddenInput), true);
assert.equal(sensitive(apiKeyInput), true);
assert.equal(sensitive(normalInput), false);

const recorder = new RecorderCore(new Set(['https://example.test']));
recorder.add({ kind: 'navigate', url: 'https://example.test/start?csrf_token=abc&tab=1#top', timestamp: 1, context: { navigation_source: 'existing_tab' } });
recorder.add({ kind: 'fill', url: 'https://example.test/form', timestamp: 2, selectors: [{ kind: 'css', value: '#name' }], value: 'A' });
recorder.add({ kind: 'fill', url: 'https://example.test/form', timestamp: 3, selectors: [{ kind: 'css', value: '#name' }], value: 'Acme' });
recorder.add({ kind: 'click', url: 'https://example.test/form', timestamp: 4, selectors: [{ kind: 'css', value: '#csrf_token' }] });
recorder.add({ kind: 'click', url: 'https://blocked.test/', timestamp: 5, selectors: [{ kind: 'css', value: '#btn' }] });
recorder.add({ kind: 'navigate', url: 'https://user:pass@example.test/bad', timestamp: 6 });

const exported = recorder.export();
assert.equal(exported.version, '1');
assert.equal(exported.events.length, 2);
assert.equal(exported.events[0].url, 'https://example.test/start?tab=1');
assert.equal(exported.events[1].value, 'Acme');
console.log('extension core tests passed');
