import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildProject, mergeReports, parseProject } from '../src/lib/project';

const rep = (id: string, createdAt: string, title = id) => ({ id, title, datasetName: 'd', createdAt, source: 'local' as const, content: '# x' });

test('project round trip, validation and report merging', () => {
  const boundary = { name: 'Plot', areaM2: 100, geojson: { type: 'FeatureCollection' as const, features: [{ type: 'Feature' as const, properties: {}, geometry: { type: 'Polygon' as const, coordinates: [[[0, 0], [1, 0], [1, 1], [0, 0]]] } }] } };
  const p = buildProject({ target: { lat: 25.6, lon: 94.1, name: 'Kohima' }, boundary, reports: [rep('a', '2025-01-01')], preferences: { declination: '-1.2' }, map: null });
  const back = parseProject(JSON.parse(JSON.stringify(p)));
  assert.deepEqual(back.boundary, boundary);
  assert.equal(back.reports.length, 1);
  assert.equal(back.preferences.declination, '-1.2');
  assert.ok(!JSON.stringify(p).includes('api_key'));
  assert.throws(() => parseProject({ format: 'other' }), /not a TerraX project/);
  assert.throws(() => parseProject({ format: 'terrax-project', version: 99 }), /newer TerraX/);
  const bad = parseProject({ format: 'terrax-project', version: 1, target: { lat: 200, lon: 0 }, boundary: { name: 'x', areaM2: 1, geojson: { type: 'FeatureCollection', features: [{ geometry: { type: 'Point' } }] } }, reports: [{ id: 1 }, rep('b', '2025-02-01')] });
  assert.equal(bad.target, null);
  assert.equal(bad.boundary, null);
  assert.equal(bad.reports.length, 1);
  const m = mergeReports([rep('a', '2025-01-01', 'old'), rep('c', '2024-06-01')], [rep('a', '2025-03-01', 'new'), rep('b', '2025-02-01')]);
  assert.equal(m.added, 1);
  assert.deepEqual(m.reports.map(r => r.id), ['a', 'b', 'c']);
  assert.equal(m.reports[0].title, 'new');
});

test('a project may have a map; a broken one leaves the rest', () => {
  const layer = { key: 'survey:A', name: 'A', tool: 'survey', source: 'A', createdAt: '2026-12-23T10:00:00Z', visible: true, opacity: 0.5, shapes: true, bounds: [[25, 94], [26, 95]], image: null, geojson: null };
  const file = { format: 'terrax-project', version: 1, reports: [rep('a', '2025-01-01')] };
  assert.equal(parseProject(file).map, null); // saved before projects had one
  const broken = parseProject({ ...file, map: { layers: [{ key: 1 }] } });
  assert.equal(broken.map, null);
  assert.equal(broken.reports.length, 1);
  assert.equal(parseProject({ ...file, map: { layers: [layer], compare: null, at: null } }).map?.layers[0].name, 'A');
});

test('a project carries no signed links', () => {
  const url = '/api/jobs/x/artifacts/a.png';
  const p = buildProject({ target: null, boundary: null, reports: [{ ...rep('a', '2025-01-01'), content: `![x](${url}?t=12.a-_B) ${url}?v=2&t=12.x ${url}?t=12.x&v=2 see https://example.org/?t=1.x` }], preferences: {}, map: null });
  assert.equal(p.reports[0].content, `![x](${url}) ${url}?v=2 ${url}?v=2 see https://example.org/?t=1.x`);
});
