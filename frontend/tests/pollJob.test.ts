import assert from 'node:assert/strict';
import { afterEach, beforeEach, mock, test } from 'node:test';
import { JobError, runJob, type JobProgress } from '@terrax/core/api.ts';

// A job goes on while the connection is down or the server restarts, so the app must not give up on it at the first lost answer.
type Answer = 'lost' | number | object;
let answers: Answer[] = [];
let polls = 0;
const RUNNING = { id: 'j1', state: 'running', progress: 0.4, message: 'Reading' };
const DONE = { id: 'j1', state: 'done', progress: 1, message: 'Done', result: 7 };

beforeEach(() => {
  polls = 0;
  mock.timers.enable({ apis: ['setTimeout'] });
  globalThis.fetch = (async (_url: string, init?: RequestInit) => {
    if (init?.method === 'POST') return new Response(JSON.stringify(RUNNING), { status: 202 });
    const a = answers[Math.min(polls++, answers.length - 1)];
    if (a === 'lost') throw new TypeError('Failed to fetch');
    if (typeof a === 'number') return new Response('<html>Bad gateway</html>', { status: a });
    return new Response(JSON.stringify(a), { status: 200 });
  }) as typeof fetch;
});
afterEach(() => mock.timers.reset());

/** Lets time pass until the job settles; returns how long that took, in seconds. */
async function pass(run: Promise<unknown>): Promise<number> {
  let over = false;
  run.then(() => (over = true), () => (over = true));
  let t = 0;
  for (; !over && t < 3600; t += 0.1) {
    await new Promise(r => setImmediate(r));
    mock.timers.tick(100);
  }
  return t;
}

test('a lost connection and a restarting server do not end the wait', async () => {
  answers = [RUNNING, 'lost', 502, 503, 504, 'lost', RUNNING, DONE];
  const seen: JobProgress[] = [];
  const run = runJob<number>('terrain', {}, {}, { onProgress: p => seen.push(p) });
  await pass(run);
  assert.equal(await run, 7);
  const lost = seen.filter(p => /trying again/i.test(p.message));
  assert.equal(lost.length, 5);
  assert.ok(lost.every(p => p.state === 'running' && p.progress === 0.4)); // the bar stays where it was
  assert.equal(seen.at(-2)?.message, 'Reading'); // back to normal once the server answers
});

test('a server that stays away for minutes ends the wait and says where the result will be', async () => {
  answers = ['lost'];
  const run = runJob('terrain', {});
  const seconds = await pass(run);
  await assert.rejects(run, /history/);
  assert.ok(seconds > 90 && seconds < 240, `${seconds} s`);
});

test('an answer that says the job is gone ends the wait at once', async () => {
  answers = [404];
  const run = runJob('terrain', {});
  await pass(run);
  await assert.rejects(run, /Not found/);
  assert.equal(polls, 1);
});

test('a job that stops with a question hands over the images it asks about', async () => {
  const ask = { setting: 's2Offset', images: ['f1', 'f2'] };
  answers = [{ id: 'j1', state: 'error', progress: 0.2, message: 'TerraX cannot tell', ask }];
  const run = runJob('forest', {});
  const seen = run.catch((e: unknown) => e);
  await pass(run);
  const err = await seen;
  assert.ok(err instanceof JobError);
  assert.equal(err.message, 'TerraX cannot tell');
  assert.deepEqual(err.ask, ask);
});

test('a job that fails for another reason asks nothing', async () => {
  answers = [{ id: 'j1', state: 'error', progress: 0.2, message: 'No overlap' }];
  const run = runJob('forest', {});
  const seen = run.catch((e: unknown) => e);
  await pass(run);
  const err = await seen;
  assert.ok(err instanceof JobError);
  assert.equal(err.ask, undefined);
});
