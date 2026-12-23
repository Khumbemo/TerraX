import test from 'node:test';
import assert from 'node:assert/strict';
import { hasTool, jobName, registerTool, toolInfo, tools } from '@terrax/ui/registry.ts';
import '../src/tools';

test('the twelve tools are registered in the order of the start page', () => {
  assert.deepEqual(
    tools().map(t => t.id),
    ['forest', 'carbon', 'survey', 'residential', 'weather', 'satellite', 'landcover', 'radar', 'water', 'canopy', 'terrain', 'photo'],
  );
  const jobs = tools().flatMap(t => Object.keys(t.jobs));
  assert.equal(new Set(jobs).size, jobs.length, 'a server job belongs to two tools');
  assert.equal(jobName('water'), 'Water & floods');
  assert.throws(() => registerTool(tools()[0]), /forest/);
  assert.equal(tools().length, 12);
});

test('a report, layer or history entry of a tool that is gone shows its id', () => {
  assert.deepEqual(toolInfo('gone'), { id: 'gone', name: 'gone', group: '' });
  assert.equal(jobName('gone'), 'gone');
  assert.equal(hasTool('gone'), false);
});
