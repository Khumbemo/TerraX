import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { geoClient, type GeoAsk, type WorkerLike } from '@terrax/map/geoWorker.ts';
import { buildIndex, searchIndex } from '@terrax/map/placeIndex.ts';

const topology = createRequire(import.meta.url)('world-atlas/countries-50m.json');

function fakeWorker(answer: (m: GeoAsk) => unknown) {
  const w = {
    onmessage: null as unknown as (e: unknown) => void,
    onerror: null as unknown as (e: unknown) => void,
    ended: false,
    postMessage(m: GeoAsk) {
      const value = answer(m);
      if (value !== undefined) queueMicrotask(() => w.onmessage({ data: { id: m.id, value } }));
    },
    terminate() {
      w.ended = true;
    },
  };
  return w;
}

test('the worker is loaded once and answers go to the right question', async () => {
  let loads = 0;
  const w = fakeWorker(m => (m.op === 'load' ? (loads++, null) : m.op === 'country' ? `at ${m.lat}` : null));
  const ask = geoClient(
    () => w as unknown as WorkerLike,
    async () => ({ rows: [], topology: null }),
  );
  assert.deepEqual(await Promise.all([1, 2, 3].map(lat => ask({ op: 'country', lat, lon: 0 }))), ['at 1', 'at 2', 'at 3']);
  assert.equal(loads, 1);
});

test('when the worker dies, waiting questions fail and the next one starts a new worker', async () => {
  const made: ReturnType<typeof fakeWorker>[] = [];
  const ask = geoClient(
    () => {
      const first = made.length === 0;
      const w = fakeWorker(m => (m.op === 'load' ? null : first ? undefined : 'India'));
      made.push(w);
      return w as unknown as WorkerLike;
    },
    async () => ({ rows: [], topology: null }),
  );
  const lost = ask({ op: 'country', lat: 1, lon: 1 });
  await new Promise(r => setTimeout(r, 10));
  made[0].onerror({});
  await assert.rejects(lost, /stopped working/);
  assert.ok(made[0].ended);
  assert.equal(await ask({ op: 'country', lat: 1, lon: 1 }), 'India');
});

test('a failed load is tried again', async () => {
  let tries = 0;
  const ask = geoClient(
    () => fakeWorker(m => (m.op === 'load' ? null : 'India')) as unknown as WorkerLike,
    async () => {
      if (tries++ === 0) throw new Error('offline');
      return { rows: [], topology: null };
    },
  );
  await assert.rejects(ask({ op: 'country', lat: 1, lon: 1 }), /offline/);
  assert.equal(await ask({ op: 'country', lat: 1, lon: 1 }), 'India');
});

test('countries and places are found as before', () => {
  const index = buildIndex(
    [
      ['São Paulo', -23.56, -46.63, 0, 100, 0],
      ['Paola', 38.6, -94.9, 0, 5, 0],
    ],
    topology,
  );
  assert.equal(index.countryAt(25.674, 94.108), 'India');
  assert.equal(index.countryAt(0, -30), null);
  assert.deepEqual(
    searchIndex(index, 'sao pau').map(h => [h.name, h.detail]),
    [['São Paulo', 'Brazil · 100 people']],
  );
  assert.equal(searchIndex(index, 'brazil')[0].kind, 'country');
});
