import assert from 'node:assert/strict';
import { test } from 'node:test';
import { areaRuns } from '@terrax/core/area.ts';
import { LEFT } from '@terrax/core/api.ts';

const settle = () => new Promise(r => setTimeout(r, 5));

/** Work that ends when told to, and notes the areas it was started for and why it was stopped. */
function slow() {
  const started: (string | null)[] = [];
  const stopped: unknown[] = [];
  let finish: (v: string) => void = () => undefined;
  const work = (area: string | null, signal: AbortSignal) =>
    new Promise<string>((resolve, reject) => {
      started.push(area);
      finish = resolve;
      signal.addEventListener('abort', () => {
        stopped.push(signal.reason);
        reject(signal.reason);
      });
    });
  return { started, stopped, work, finish: (v: string) => finish(v) };
}

test('an analysis starts again when the boundary changes or is cleared before it ends', async () => {
  const area = areaRuns<string | null>('north');
  const w = slow();
  const run = area.run(new AbortController().signal, w.work);
  area.change('south');
  await settle();
  area.change(null);
  await settle();
  w.finish('whole image');
  assert.equal(await run, 'whole image');
  assert.deepEqual(w.started, ['north', 'south', null]);
  assert.ok(w.stopped.every(r => (r as DOMException).name === 'AbortError' && r !== LEFT)); // so the server stops them too
});

test('a result that arrives for an earlier boundary is not used', async () => {
  const area = areaRuns('north');
  const started: string[] = [];
  const run = area.run(new AbortController().signal, async a => {
    started.push(a);
    if (started.length === 1) area.change('south'); // too late to stop it
    return `result for ${a}`;
  });
  assert.equal(await run, 'result for south');
});

test('cancelling and leaving stop it for good, for their own reason', async () => {
  for (const reason of [undefined, LEFT]) {
    const area = areaRuns('north');
    const w = slow();
    const c = new AbortController();
    const run = area.run(c.signal, w.work);
    c.abort(reason);
    await assert.rejects(run, { name: 'AbortError' });
    area.change('south');
    await settle();
    assert.deepEqual(w.started, ['north']);
    assert.equal(w.stopped[0] === LEFT, reason === LEFT);
  }
});

test('a failed analysis reports its error, and the same boundary again changes nothing', async () => {
  const area = areaRuns('north');
  let n = 0;
  await assert.rejects(area.run(new AbortController().signal, async () => { n++; area.change('north'); throw new Error('No overlap'); }), /No overlap/);
  assert.equal(n, 1);
});
