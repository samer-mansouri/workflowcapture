import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const output = join(root, 'dist');
await mkdir(output, { recursive: true });

const manifest = JSON.parse(await readFile(join(root, 'manifest.json'), 'utf8'));
manifest.action.default_popup = 'popup.html';
manifest.background.service_worker = 'background.js';
if (Array.isArray(manifest.content_scripts)) {
  manifest.content_scripts = manifest.content_scripts.map(script => ({
    ...script,
    js: script.js.map(path => path.replace(/^dist\//, '')),
  }));
}
await writeFile(join(output, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);

const popup = await readFile(join(root, 'popup.html'), 'utf8');
await writeFile(join(output, 'popup.html'), popup.replace('dist/popup.js', 'popup.js'));

const contentModules = ['urls.js', 'selectors.js', 'observe.js', 'content.js'];
const parts = [];
for (const moduleName of contentModules) {
  const source = await readFile(join(output, moduleName), 'utf8');
  const stripped = source
    .replace(/^import\s+[\s\S]*?from\s+['"][^'"]+['"];\r?\n?/gm, '')
    .replace(/^export\s*\{[^}]*\};\r?\n?/gm, '')
    .replace(/^export\s+/gm, '');
  parts.push(stripped);
}
await writeFile(
  join(output, 'content.js'),
  `(() => {\n'use strict';\n${parts.join('\n')}\n})();\n`,
);

console.log(`Packaged extension in ${output}`);
