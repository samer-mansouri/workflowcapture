import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';

const dist = fileURLToPath(new URL('../dist/', import.meta.url));
const manifest = JSON.parse(await readFile(join(dist, 'manifest.json'), 'utf8'));
assert.deepEqual(manifest.optional_host_permissions, ['http://*/*', 'https://*/*']);
assert.equal(manifest.permissions.includes('scripting'), true);
assert.equal(manifest.permissions.some(permission => permission.includes('://') || permission === 'host_permissions'), false);
assert.equal(manifest.content_scripts, undefined);

const popup = await readFile(join(dist, 'popup.js'), 'utf8');
const background = await readFile(join(dist, 'background.js'), 'utf8');
assert.match(popup, /chrome\.permissions\.request\(\{ origins: \[`\$\{origin\}\/\*`\] \}\)/);
assert.match(background, /chrome\.permissions\.contains\(\{ origins: \[`\$\{origin\}\/\*`\] \}\)/);
assert.match(background, /chrome\.permissions\.onAdded\.addListener/);
assert.match(background, /chrome\.scripting\.executeScript/);
assert.match(background, /chrome\.scripting\.registerContentScripts/);
assert.match(background, /chrome\.scripting\.unregisterContentScripts/);
assert.doesNotMatch(background, /chrome\.permissions\.request/);
assert.doesNotMatch(background, /chrome\.tabs\.update/);
console.log('extension permission tests passed');
