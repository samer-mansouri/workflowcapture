import assert from 'node:assert/strict';
import { access, readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import vm from 'node:vm';

const root = new URL('../dist/', import.meta.url);
const rootPath = fileURLToPath(root);
const manifest = JSON.parse(await readFile(new URL('manifest.json', root), 'utf8'));
assert.equal(manifest.background.service_worker, 'background.js');
assert.equal(manifest.action.default_popup, 'popup.html');
assert.deepEqual(manifest.content_scripts[0].js, ['content.js']);
for (const file of ['manifest.json', 'background.js', 'content.js', 'popup.js', 'core.js', 'popup.html']) {
  await access(join(rootPath, file));
}

const contentScript = await readFile(join(rootPath, 'content.js'), 'utf8');
assert.doesNotMatch(contentScript, /^\s*(?:import\s+|export\s+(?:function|class|const|let|var|default|\{))/m);
new vm.Script(contentScript, { filename: 'content.js' });
console.log('extension package tests passed');
