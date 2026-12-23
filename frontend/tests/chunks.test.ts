import assert from 'node:assert/strict';
import { test } from 'node:test';
import { isChunkError, retryImport } from '@terrax/ui/chunks.ts';

test('failed loads of app files are recognised in each browser’s wording', () => {
  assert.ok(isChunkError(new TypeError('Failed to fetch dynamically imported module: http://localhost:7860/assets/SurveyTool-DkZwKE8i.js')));
  assert.ok(isChunkError(new TypeError('Importing a module script failed.'))); // Safari
  assert.ok(isChunkError(new TypeError('error loading dynamically imported module: https://x/assets/a.js'))); // Firefox
  assert.ok(!isChunkError(new Error('Cannot read properties of undefined')));
});

test('a failed load is retried, and other errors are not', async () => {
  let calls = 0;
  const flaky = () => (++calls < 3 ? Promise.reject(new TypeError('Failed to fetch dynamically imported module: x')) : Promise.resolve('ok'));
  assert.equal(await retryImport(flaky, [1, 1]), 'ok');
  assert.equal(calls, 3);
  let other = 0;
  await assert.rejects(
    retryImport(() => {
      other++;
      return Promise.reject(new Error('real bug'));
    }, [1, 1]),
    /real bug/,
  );
  assert.equal(other, 1); // not retried
  // Still failing after the retries, and no page to reload (no sessionStorage here): the error reaches the screen.
  await assert.rejects(
    retryImport(() => Promise.reject(new TypeError('Importing a module script failed.')), [1]),
    /Importing a module script failed/,
  );
});
