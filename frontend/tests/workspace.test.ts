import assert from 'node:assert/strict';
import { test } from 'node:test';
import { NO_INSETS } from '@terrax/core/insets.ts';
import { nearestStop, stageInsets, stepStop } from '../src/lib/workspace';

test('a sheet settles at the nearest height', () => {
  assert.deepEqual([0.05, 0.29, 0.31, 0.74, 0.76, 1].map(nearestStop), ['low', 'low', 'half', 'half', 'full', 'full']);
  assert.equal(stepStop('low', -1), 'low');
  assert.equal(stepStop('half', 1), 'full');
});

test('the covered part of the map on a wide screen', () => {
  const o = { narrow: false, width: 1440, height: 842, stop: 'half' as const };
  assert.deepEqual(stageInsets({ ...o, tool: 592, layers: 312 }), { top: 0, right: 312, bottom: 0, left: 592 });
  assert.deepEqual(stageInsets({ ...o, tool: 0, layers: 0 }), NO_INSETS);
});

test('a full sheet counts as a half one, so the map can still frame a result', () => {
  const o = { narrow: true, width: 412, height: 700, tool: 412, layers: 0 };
  assert.equal(stageInsets({ ...o, stop: 'half' }).bottom, 350);
  assert.equal(stageInsets({ ...o, stop: 'full' }).bottom, 350);
  assert.equal(stageInsets({ ...o, stop: 'low' }).bottom, 88);
});

test('at least 160 px each way stay open, whatever the window', () => {
  const i = stageInsets({ narrow: false, width: 901, height: 300, tool: 600, layers: 312, stop: 'half' });
  assert.ok(901 - i.left - i.right >= 160);
  const s = stageInsets({ narrow: true, width: 700, height: 200, tool: 700, layers: 0, stop: 'half' });
  assert.ok(200 - s.bottom >= 160);
});
