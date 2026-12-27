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

const coreSource = await readFile(join(output, 'core.js'), 'utf8');
const contentSource = await readFile(join(output, 'content.js'), 'utf8');
const bundledCore = coreSource.replace(/^export\s+/gm, '');
const bundledContent = contentSource.replace(/^import\s+[^;]+;\r?\n?/gm, '');
await writeFile(
  join(output, 'content.js'),
  `(() => {\n'use strict';\n${bundledCore}\n${bundledContent}\n})();\n`,
);

console.log(`Packaged extension in ${output}`);
