import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkPackages } from '../scripts/check-packages';

/** The messages for a small web app whose packages each hold one file with this source. */
function check(files: Record<string, string>): string[] {
  const root = mkdtempSync(join(tmpdir(), 'terrax-packages-'));
  try {
    for (const [name, source] of Object.entries({ core: '', ui: '', map: '', 'tool-a': '', 'tool-b': '', ...files })) {
      const dir = name === 'app' ? root : join(root, 'packages', name);
      mkdirSync(join(dir, 'src'), { recursive: true });
      const dependencies = { '@terrax/core': '*', '@terrax/ui': '*', '@terrax/map': '*', '@terrax/tool-b': '*' };
      writeFileSync(join(dir, 'package.json'), JSON.stringify({ name: `@terrax/${name}`, dependencies }));
      writeFileSync(join(dir, 'src', 'index.tsx'), source);
    }
    return checkPackages(root);
  } finally {
    rmSync(root, { recursive: true });
  }
}

test('a tool may not import another tool, now or when it opens', () => {
  assert.match(check({ 'tool-a': "import '@terrax/tool-b';" })[0], /tool-a.*may not import.*tool-b/);
  assert.match(check({ 'tool-a': "void import('@terrax/tool-b');" })[0], /tool-b/);
  assert.match(check({ 'tool-a': "export { x } from '../../tool-b/src/index';" })[0], /leaves its package/);
});

test('packages stand on their own: no app, no package above them, no undeclared library', () => {
  assert.match(check({ 'tool-a': "import '../../../src/App';" })[0], /leaves its package/);
  assert.match(check({ 'tool-a': "new Worker(new URL('../../../src/x.ts', import.meta.url));" })[0], /leaves its package/);
  assert.match(check({ core: "import '@terrax/ui/toast.tsx';" })[0], /core.*may not import.*ui/);
  assert.match(check({ ui: "import '@terrax/map/layers.ts';" })[0], /ui.*may not import.*map/);
  assert.match(check({ core: "import 'react';" })[0], /react.*not listed/);
  assert.match(check({ app: "import '../packages/core/src/index';" })[0], /leaves its package/);
});

test('allowed imports pass, and so does TerraX', () => {
  assert.deepEqual(check({ 'tool-a': "import '@terrax/map/layers.ts';\nimport './index';", app: "import '@terrax/tool-a';" }), []);
  assert.deepEqual(checkPackages(fileURLToPath(new URL('..', import.meta.url))), []);
});
