import { expect, test, type Page, type Route } from '@playwright/test';
import { rasterPmtiles } from '../fixtures/pmtiles-builder';
import { mapState, openTool, start } from './helpers';

// 1×1 PNG: tile servers are simulated, since tests must not depend on the internet.
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64');
const TILE_HOSTS = /basemaps\.cartocdn\.com|tile\.openstreetmap\.org|opentopomap\.org|stadiamaps\.com|maptiler\.com|earthdata\.nasa\.gov|maps\.eox\.at|arcgisonline\.com|tiles\.openfreemap\.org|example\.(org|test)/;

async function mockTiles(page: Page, opts: { fail?: RegExp } = {}) {
  const requested: string[] = [];
  await page.route(url => TILE_HOSTS.test(url.hostname), async (route: Route) => {
    const url = route.request().url();
    requested.push(url);
    if (opts.fail?.test(url)) return route.fulfill({ status: 404, body: 'not found' });
    if (url.includes('/styles/')) {
      return route.fulfill({ contentType: 'application/json', headers: { 'Access-Control-Allow-Origin': '*' }, body: JSON.stringify({
          version: 8,
          // A GeoJSON source is parsed in MapLibre's web worker, so a broken worker shows up as an error.
          sources: { plot: { type: 'geojson', data: { type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [[[94, 25], [95, 25], [95, 26], [94, 25]]] } } } },
          layers: [
            { id: 'bg', type: 'background', paint: { 'background-color': '#1d3b5a' } },
            { id: 'plot', type: 'fill', source: 'plot', paint: { 'fill-color': '#f5b83d' } },
          ],
        }) });
    }
    return route.fulfill({ contentType: 'image/png', headers: { 'Access-Control-Allow-Origin': '*' }, body: PNG });
  });
  return requested;
}

test('choose base maps and stack overlays from Settings and the Layers panel', async ({ page }) => {
  const requested = await mockTiles(page);
  const errors = await start(page);
  await page.click('#nav-settings');
  await page.click('[role=tab]:has-text("Map")');
  // Every recommended map is offered.
  const options = await page.locator('#settings-map-base option').allInnerTexts();
  for (const name of ['OpenStreetMap standard', 'OpenTopoMap', 'OpenFreeMap Positron', 'OpenFreeMap Liberty', 'Protomaps', 'Stadia Alidade Smooth Dark', 'Stamen Toner', 'MapTiler Streets', 'Esri World Imagery', 'Sentinel-2 cloudless 2016', 'NASA MODIS Terra', 'NASA Black Marble', 'Custom WMS']) {
    expect(options.some(o => o.includes(name)), name).toBe(true);
  }
  expect(options.some(o => /CARTO/.test(o))).toBe(false); // removed: its tiles now need a key
  await page.selectOption('#settings-map-base', 'osm');
  await page.selectOption('#settings-map-add-overlay', 'gibs-blackmarble');
  await page.selectOption('#settings-map-add-overlay', 'ne-places');
  await expect(page.locator('.overlay-row')).toHaveCount(2);
  await page.locator('.overlay-row input[type=range]').first().fill('0.3');
  await page.keyboard.press('Escape');
  await expect.poll(() => requested.some(u => u.startsWith('https://tile.openstreetmap.org/'))).toBe(true);
  await expect.poll(() => requested.some(u => /gibs\.earthdata\.nasa\.gov\/wmts\/epsg3857\/best\/VIIRS_Black_Marble\/default\/2016-01-01\/GoogleMapsCompatible_Level8\/\d+\/\d+\/\d+\.png$/.test(u))).toBe(true);
  // Overlay opacity is applied to its layer without rebuilding.
  await expect.poll(() => mapState<number>(page, `m => m.getLayer('tx-ov:gibs-blackmarble-r') && m.getPaintProperty('tx-ov:gibs-blackmarble-r', 'raster-opacity')`)).toBe(0.3);
  // Same choices from the map's Layers panel.
  await page.click('.map-layers-toggle');
  await expect(page.locator('#layers-map-base')).toHaveValue('osm');
  await page.selectOption('#layers-map-base', 'opentopomap');
  await expect.poll(() => requested.some(u => /tile\.opentopomap\.org\/\d+\/\d+\/\d+\.png$/.test(u))).toBe(true);
  await page.reload();
  await page.click('.map-layers-toggle');
  await expect(page.locator('#layers-map-base')).toHaveValue('opentopomap');
  await expect(page.locator('.map-layers-panel .overlay-row')).toHaveCount(2);
  expect(errors).toEqual([]);
});

test('NASA daily date, keys, fallback URL and a clear notice when a map cannot load', async ({ page }) => {
  // The first GIBS host fails, so the second URL form must be tried; EOX fails completely.
  const requested = await mockTiles(page, { fail: /gibs\.earthdata\.nasa\.gov|maps\.eox\.at/ });
  const errors = await start(page);
  await page.click('#nav-settings');
  await page.click('[role=tab]:has-text("Map")');
  await page.fill('#map-gibs-date', '2024-03-15');
  await page.selectOption('#settings-map-base', 'gibs-modis');
  await page.keyboard.press('Escape');
  await expect.poll(() => requested.some(u => /map1\.vis\.earthdata\.nasa\.gov\/wmts-webmerc\/MODIS_Terra_CorrectedReflectance_TrueColor\/default\/2024-03-15\//.test(u)), { timeout: 15_000 }).toBe(true);
  await expect(page.locator('.map-status')).toHaveCount(0);

  await page.click('.map-layers-toggle');
  await page.selectOption('#layers-map-base', 'eox-2016');
  await expect(page.locator('.map-status')).toContainText('Not loading: Sentinel-2 cloudless 2016 (EOX)', { timeout: 15_000 });
  expect(requested.some(u => u.includes('/wmts/1.0.0/s2cloudless-2016_3857/default/g/'))).toBe(true); // backup form was tried

  await page.selectOption('#layers-map-base', 'maptiler-streets');
  await expect(page.locator('.map-status')).toContainText('needs more settings');
  await page.click('#nav-settings');
  await page.click('[role=tab]:has-text("Map")');
  await page.fill('#map-key-maptiler', 'test-key');
  await page.keyboard.press('Escape');
  await expect.poll(() => requested.some(u => u.startsWith('https://api.maptiler.com/maps/streets-v2/') && u.endsWith('?key=test-key'))).toBe(true);
  expect(errors).toEqual([]);
});

test('vector maps (OpenFreeMap), custom WMS and a local Protomaps file', async ({ page }) => {
  const requested = await mockTiles(page);
  const errors = await start(page);
  await page.click('.map-layers-toggle');
  await page.selectOption('#layers-map-base', 'ofm-liberty');
  await expect.poll(() => requested.includes('https://tiles.openfreemap.org/styles/liberty')).toBe(true);
  await expect.poll(() => mapState<boolean>(page, `m => m.isStyleLoaded() && !!m.getLayer('plot')`), { timeout: 15_000 }).toBe(true);
  await expect(page.locator('.map-status')).toHaveCount(0);

  await page.click('#nav-settings');
  await page.click('[role=tab]:has-text("Map")');
  await page.fill('#map-custom-wms', 'https://wms.example.org/wms');
  await page.fill('#map-custom-wms-layers', 'india_lulc');
  await page.selectOption('#settings-map-add-overlay', 'custom-wms');
  await page.setInputFiles('#map-pmtiles-file', { name: 'world.pmtiles', mimeType: 'application/octet-stream', buffer: rasterPmtiles(PNG) });
  await expect(page.locator('.map-settings')).toContainText('Local file: world.pmtiles');
  await page.selectOption('#settings-map-base', 'protomaps');
  await page.keyboard.press('Escape');
  await expect.poll(() => requested.some(u => u.startsWith('https://wms.example.org/wms?') && /layers=india_lulc/i.test(u) && /request=GetMap/i.test(u))).toBe(true);
  // The PMTiles raster extract is drawn as the base layer, read through the pmtiles:// protocol.
  await expect.poll(() => mapState<string>(page, `m => m.getSource('tx-base')?.url ?? ''`), { timeout: 15_000 }).toBe('pmtiles://world.pmtiles');
  await expect(page.locator('.map-status')).toHaveCount(0);

  // A file that is not PMTiles gives a clear message.
  await page.click('#nav-settings');
  await page.click('[role=tab]:has-text("Map")');
  await page.setInputFiles('#map-pmtiles-file', { name: 'bad.pmtiles', mimeType: 'application/octet-stream', buffer: Buffer.from('not a pmtiles archive at all, sorry') });
  await page.keyboard.press('Escape');
  await expect(page.locator('.map-status')).toContainText('bad.pmtiles is not a readable PMTiles file');
  expect(errors).toEqual([]);
});

test('a stalled network never blanks the app: tools, telemetry and the offline map still show', async ({ page }) => {
  // Every outside server (fonts, map styles and tiles) and the server's NOAA Kp request hang without answering, as on a
  // slow connection. The page must not wait for any of them.
  const app = new URL(test.info().project.use.baseURL!).origin;
  await page.route(u => u.origin !== app || u.pathname === '/api/live/kp', () => undefined);
  const errors = await start(page);
  await expect(page.locator('.telemetry-row', { hasText: 'UTC' }).first()).toBeVisible();
  await expect(page.locator('.telemetry-row', { hasText: 'Kp' })).toContainText('Loading…');
  // The base map gives up after 6 s and the bundled outlines are drawn instead.
  await expect(page.locator('.map-status')).toContainText('did not answer within 6 s', { timeout: 15_000 });
  await expect.poll(() => mapState<boolean>(page, 'm => m.isStyleLoaded()')).toBe(true);
  expect(errors).toEqual([]);
});

test('a map whose graphics context the browser takes and never returns is made anew', async ({ page }) => {
  const errors = await start(page);
  await expect.poll(() => mapState<boolean>(page, 'm => m.isStyleLoaded()')).toBe(true);
  const loseForGood = () => page.evaluate(() => {
    const w = window as unknown as { __terraxMap: { getCanvas(): HTMLCanvasElement }; __lost?: unknown };
    w.__lost = w.__terraxMap;
    w.__terraxMap.getCanvas().getContext('webgl2')!.getExtension('WEBGL_lose_context')!.loseContext();
  });
  const fresh = () => page.evaluate(() => {
    const w = window as unknown as { __terraxMap: { getCanvas(): HTMLCanvasElement; isStyleLoaded(): boolean }; __lost?: unknown };
    return w.__terraxMap !== w.__lost && !w.__terraxMap.getCanvas().getContext('webgl2')!.isContextLost() && w.__terraxMap.isStyleLoaded();
  });
  // Twice the map is made anew by itself; the third time the user is asked.
  for (let i = 0; i < 2; i++) {
    await loseForGood();
    await expect.poll(fresh, { timeout: 15_000 }).toBe(true);
  }
  await loseForGood();
  await expect(page.locator('#map-reload')).toBeVisible({ timeout: 15_000 });
  await page.click('#map-reload');
  await expect.poll(fresh, { timeout: 15_000 }).toBe(true);
  expect(errors).toEqual([]);
});

test('a result opens on Sentinel-2 satellite when the base map is automatic; a chosen base map is kept', async ({ page }) => {
  const requested = await mockTiles(page);
  const errors = await start(page);
  const eox = () => requested.filter(u => u.includes('s2cloudless-2016_3857')).length;
  await openTool(page, 'Forest loss');
  expect(eox()).toBe(0); // the automatic street map until a result is shown
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.report-card')).toContainText('Method and limits');
  await expect.poll(eox, { timeout: 15_000 }).toBeGreaterThan(0);
  await expect(page.locator('.maplibregl-ctrl-attrib')).toContainText('EOX');

  // A base map the user picked stays under the result.
  await page.click('.map-layers-toggle');
  await page.selectOption('#layers-map-base', 'osm');
  await page.click('.map-layers-toggle');
  const before = eox();
  await expect.poll(() => requested.some(u => u.includes('tile.openstreetmap.org')), { timeout: 15_000 }).toBe(true);
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.report-card')).toContainText('Method and limits');
  await page.waitForTimeout(1000);
  expect(eox()).toBe(before);
  expect(errors).toEqual([]);
});
