import { expect, test, type Page } from '@playwright/test';
import { mapState, start } from './helpers';

const openLayers = (page: Page) => page.click('.map-layers-toggle');

test('offline NASA Blue Marble is served by TerraX itself; the low-detail built-in pictures are gone', async ({ page }) => {
  const errors = await start(page);
  await openLayers(page);
  const ids = await page.locator('#layers-map-base option').evaluateAll(os => os.map(o => (o as HTMLOptionElement).value));
  for (const gone of ['offline', 'ne-detailed', 'relief', 'etopo', 'bluemarble', 'blackmarble-local']) expect(ids, gone).not.toContain(gone);
  expect(ids).toContain('bluemarble-offline');
  // Before the download its tiles come from this server and are not there yet: the map says so, and where to get them.
  const tile = page.waitForResponse(r => /\/api\/maps\/offline\/bluemarble\/\d+\/\d+\/\d+$/.test(r.url()));
  await page.selectOption('#layers-map-base', 'bluemarble-offline');
  expect((await tile).status()).toBe(404);
  await expect(page.locator('#offline-imagery-missing')).toContainText('not downloaded yet');
  await expect(page.locator('.map-status', { hasText: 'Not loading' })).toHaveCount(0);
  await openLayers(page); // close the panel
  await page.click('#nav-settings');
  await page.click('[role=tab]:has-text("Map")');
  await expect(page.locator('#offline-imagery-state')).toHaveText('Not downloaded yet.');
  await expect(page.locator('#offline-imagery-download')).toHaveText('Download (a few GB)');
  expect(errors).toEqual([]);
});

test('Natural Earth places, grid and plates', async ({ page }) => {
  const errors = await start(page);
  await openLayers(page);
  await page.selectOption('#layers-map-add-overlay', 'ne-places');
  await expect(page.locator('.place-label', { hasText: 'Kohima' })).toHaveCount(1);
  await page.selectOption('#layers-map-add-overlay', 'ne-borders');
  await expect(page.locator('.maplibregl-ctrl-attrib-inner')).toContainText('Natural Earth');

  await page.selectOption('#layers-map-add-overlay', 'graticule');
  await expect(page.locator('.grid-label', { hasText: /Tropic of Cancer 23\.4\d° N/ }).first()).toBeAttached();
  await expect(page.locator('.grid-label', { hasText: /Arctic Circle 66\.5\d° N/ }).first()).toBeAttached();

  await page.selectOption('#layers-map-add-overlay', 'plates');
  await expect(page.locator('.class-legend', { hasText: 'Plate boundaries' })).toContainText('Subduction zone');
  await expect(page.locator('.maplibregl-ctrl-attrib-inner')).toContainText('Bird (2003)');

  // Opacity of a vector overlay fades all its layers.
  const slider = page.locator('input[aria-label="Opacity of Tectonic plate boundaries (Bird 2003)"]');
  await slider.fill('0.3');
  await expect.poll(() => mapState<number>(page, `m => m.getLayer('tx-ov:plates-solid') && m.getPaintProperty('tx-ov:plates-solid', 'line-opacity')`)).toBe(0.3);
  expect(errors).toEqual([]);
});

test('climate zone and biome under a click', async ({ page }) => {
  const errors = await start(page);
  await openLayers(page);
  await page.selectOption('#layers-map-add-overlay', 'koppen');
  await page.selectOption('#layers-map-add-overlay', 'biomes');
  await expect(page.locator('.class-legend', { hasText: 'Köppen' })).toContainText('Cwa');
  await openLayers(page); // close the panel
  // The map opens on the target (Kohima, 25.67° N 94.11° E).
  const box = (await page.locator('.map-container').boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  // The place card reads the same maps (and more) wherever the map is clicked.
  await expect(page.locator('#place-koppen')).toContainText('Cwa · Temperate, dry winter, hot summer');
  await expect(page.locator('#place-biome')).toContainText('Tropical & subtropical moist broadleaf forests');
  expect(errors).toEqual([]);
});

test('Natural Earth 1:10m cells load for the view when zoomed in', async ({ page }) => {
  const errors = await start(page);
  // Kohima (94.1° E, 25.7° N) is in the 90–135° E, 0–45° N cell (6-1).
  const detail = page.waitForResponse(r => r.url().includes('/api/maps/detail?') && r.status() === 200);
  await openLayers(page);
  await page.selectOption('#layers-map-add-overlay', 'ne-borders');
  const body = await (await detail).json();
  expect(body.cells).toContain('6-1');
  await expect.poll(() => mapState<number>(page, `m => m.getSource('tx-ov:ne-borders-fine-borders') ? m.querySourceFeatures('tx-ov:ne-borders-fine-borders').length : 0`)).toBeGreaterThan(0);
  expect(errors).toEqual([]);
});
