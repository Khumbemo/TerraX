import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { LEFT, runJob } from '@terrax/core/api.ts';

// Cancel must stop the work on the server, not only the waiting; leaving a tool must not.
let calls: string[] = [];
let state = 'running';
let onCreate: () => void = () => undefined;

beforeEach(() => {
  calls = [];
  state = 'running';
  onCreate = () => undefined;
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${String(url).replace(/^.*\/api/, '/api')}`);
    if (init?.signal?.aborted) throw init.signal.reason;
    if (init?.method === 'POST' && String(url).endsWith('/api/jobs')) onCreate();
    if (String(url).endsWith('/cancel')) return new Response(null, { status: 204 });
    return new Response(JSON.stringify({ id: 'j1', state, progress: 0, message: '', result: 7 }), { status: 200 });
  }) as typeof fetch;
});

const settle = () => new Promise(r => setTimeout(r, 20));

test('Cancel stops the job on the server', async () => {
  const c = new AbortController();
  const run = runJob('terrain', {}, {}, { signal: c.signal });
  await settle();
  c.abort();
  await assert.rejects(run, { name: 'AbortError' });
  await settle();
  assert.deepEqual(calls, ['POST /api/jobs', 'POST /api/jobs/j1/cancel']);
});

test('Cancel while the job is being created still stops it', async () => {
  const c = new AbortController();
  onCreate = () => c.abort();
  await assert.rejects(runJob('terrain', {}, {}, { signal: c.signal }), { name: 'AbortError' });
  await settle();
  assert.ok(calls.includes('POST /api/jobs/j1/cancel'));
});

test('leaving the tool lets the job finish', async () => {
  const c = new AbortController();
  const run = runJob('terrain', {}, {}, { signal: c.signal });
  await settle();
  c.abort(LEFT);
  await assert.rejects(run, { name: 'AbortError' });
  await settle();
  assert.deepEqual(calls, ['POST /api/jobs']);
});

test('nothing is started once cancelled, and a job cancelled elsewhere says so', async () => {
  const c = new AbortController();
  c.abort();
  await assert.rejects(runJob('terrain', {}, {}, { signal: c.signal }), { name: 'AbortError' });
  assert.deepEqual(calls, []);
  state = 'cancelled';
  await assert.rejects(runJob('terrain', {}), /was cancelled/);
});
