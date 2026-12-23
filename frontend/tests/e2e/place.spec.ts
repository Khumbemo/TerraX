import { expect, test } from '@playwright/test';
import { backToTools, mapState, openTool, start } from './helpers';

// The front-page map: click anywhere for the place card, search places offline, and see saved reports as "My areas".

async function clickMapCentre(page: import('@playwright/test').Page) {
  const box = (await page.locator('.map-container').boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height * 0.6);
}

/** Clicks exactly on the app's default target, Kohima (App.tsx: 25.674° N, 94.108° E), wherever the map was left.
 *  Leaving a tool shrinks the map a moment later, so it takes its new size first: a point worked out on the tall map lies below the small one. */
async function clickKohima(page: import('@playwright/test').Page) {
  const p = await mapState<{ x: number; y: number }>(page, 'm => { m.resize(); m.jumpTo({ center: [94.108, 25.674] }); const q = m.project([94.108, 25.674]); return { x: q.x, y: q.y }; }');
  const box = (await page.locator('.map-canvas').boundingBox())!;
  await page.mouse.click(box.x + p.x, box.y + p.y);
}

test('place card: what is here, and tools opened at the clicked point', async ({ page }) => {
  const errors = await start(page);
  // The map opens on the default target, Kohima.
  await expect.poll(() => mapState<boolean>(page, 'm => m.loaded()')).toBe(true);
  await clickMapCentre(page);
  const card = page.locator('[data-testid=place-card]');
  await expect(card.locator('#place-koppen')).toContainText('Cwa');
  await expect(card.locator('#place-nearest')).toContainText('Kohima');
  await expect(card.locator('#place-biome')).toContainText('Tropical & subtropical moist broadleaf forests');
  await expect(card).toContainText('UTM 46N');
  await expect(card).toContainText('India');
  await expect(card.locator('#place-sun')).toContainText('UTC');
  await expect(page.locator('.pick-marker')).toBeVisible();

  // Weather history here: the Weather tool opens with its fetch panel at that point.
  const lat = Number((await card.locator('.place-fact .num').first().innerText()).split('°')[0]);
  await card.locator('#place-weather').click();
  await expect(page.locator('.tool-workspace h2')).toHaveText('Weather & climate');
  await expect(page.locator('.live-panel')).toHaveAttribute('open', '');
  expect(Math.abs(Number(await page.inputValue('#live-lat')) - lat)).toBeLessThan(1e-4);
  await expect(card).toHaveCount(0);

  // The same from another place starts afresh there.
  await backToTools(page);
  await clickKohima(page);
  await expect(card.locator('#place-nearest')).toContainText('Kohima');
  await card.locator('#place-weather').click();
  await expect.poll(async () => Math.abs(Number(await page.inputValue('#live-lat')) - 25.674)).toBeLessThan(0.01);
  await backToTools(page);
  await card.waitFor({ state: 'detached' });

  // Draw a boundary from here: Land survey in drawing mode with the first point placed.
  await clickMapCentre(page);
  await page.click('#place-boundary');
  await expect(page.locator('.tool-workspace h2')).toHaveText('Land survey');
  await expect(page.getByText('click the map to add points (1 so far)')).toBeVisible();
  await page.locator('.tool-workspace button', { hasText: 'Cancel' }).click();

  // Set as telemetry target, once the card has named the place (the name is looked up after the card opens). The card
  // names a point after a town within 15 km, so click on Kohima itself: the map centre depends on where it was left.
  await backToTools(page);
  await clickKohima(page);
  await expect(card.locator('#place-nearest')).toContainText('Kohima');
  await page.click('#place-target');
  await expect(page.locator('.toast')).toContainText('Telemetry target set to');
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem('terrax_target')!).name)).toBe('Kohima');
  await page.keyboard.press('Escape');
  await expect(card).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('place search: names without accents, countries, coordinates and look-alike names', async ({ page }) => {
  const errors = await start(page);
  const search = page.locator('#place-search');
  // Typing a name and pressing Enter at once, before the place list has loaded, still goes there.
  await search.fill('nairobi');
  await search.press('Enter');
  await expect(page.locator('#place-name')).toHaveText('Nairobi');
  await page.keyboard.press('Escape');
  await search.fill('sao pau');
  await expect(page.locator('#place-search-list')).toContainText('São Paulo');
  await expect(page.locator('#place-search-list')).toContainText('Brazil');
  await search.press('Enter');
  await expect(page.locator('#place-name')).toHaveText('São Paulo');
  await expect(page.locator('#place-koppen')).toContainText('Cfa');
  // The map flew there.
  await expect.poll(() => mapState<number>(page, 'm => m.getCenter().lat'), { timeout: 10_000 }).toBeLessThan(-20);

  // Two Hyderabads: the country tells them apart.
  await search.fill('hyderabad');
  await expect(page.locator('#place-search-list li')).toHaveCount(2);
  await expect(page.locator('#place-search-list')).toContainText('India');
  await expect(page.locator('#place-search-list')).toContainText('Pakistan');
  // Escape closes the list but not the card.
  await search.press('Escape');
  await expect(page.locator('#place-search-list')).toHaveCount(0);
  await expect(page.locator('[data-testid=place-card]')).toBeVisible();

  // A country flies there without a card; coordinates (decimal or DMS) open one.
  await search.fill('kenya');
  await page.locator('#place-search-list button', { hasText: 'Kenya' }).click();
  await expect.poll(() => mapState<number>(page, 'm => m.getCenter().lng'), { timeout: 10_000 }).toBeGreaterThan(33);
  await search.fill('64°08′N 21°56′W');
  await expect(page.locator('#place-search-list')).toContainText('64.13333°, -21.93333°');
  await search.press('Enter');
  await expect(page.locator('#place-nearest')).toContainText('Reykjavík');
  await search.fill('no such place xyz');
  await expect(page.locator('#place-search-list')).toContainText('No match');
  expect(errors).toEqual([]);
});

test('my areas: a saved report appears on the map and opens from it', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Land survey');
  await page.click('button:has-text("Try sample plot")');
  await page.click('.report-card button:has-text("Save to Reports")');
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('terrax_reports')!)[0]);
  expect(saved.footprint.type).toMatch(/Polygon/);
  await backToTools(page);
  await expect.poll(() => mapState<boolean>(page, `m => !!m.getLayer('tx-areas-fill')`)).toBe(true);
  await page.click('.map-layers-toggle');
  await expect(page.locator('#map-layers-panel')).toContainText('My areas (1 saved report)');
  await page.click('.map-layers-toggle');
  // Fly to the plot and click inside it: the report opens.
  const [lon, lat] = saved.footprint.type === 'Polygon' ? saved.footprint.coordinates[0][0] : saved.footprint.coordinates[0][0][0];
  const ring: number[][] = saved.footprint.type === 'Polygon' ? saved.footprint.coordinates[0] : saved.footprint.coordinates[0][0];
  const cx = ring.reduce((a, p) => a + p[0], 0) / ring.length,
    cy = ring.reduce((a, p) => a + p[1], 0) / ring.length;
  expect(Number.isFinite(lon + lat)).toBe(true);
  await page.evaluate(([x, y]) => (window as unknown as { __terraxMap: { jumpTo: (o: object) => void } }).__terraxMap.jumpTo({ center: [x, y], zoom: 17 }), [cx, cy]);
  await expect.poll(() => mapState<number>(page, `m => m.queryRenderedFeatures(m.project([${cx}, ${cy}]), { layers: ['tx-areas-fill'] }).length`)).toBeGreaterThan(0);
  const pt = await mapState<{ x: number; y: number }>(page, `m => m.project([${cx}, ${cy}])`);
  const box = (await page.locator('.map-canvas').boundingBox())!;
  await page.mouse.click(box.x + pt.x, box.y + pt.y);
  await expect(page.locator('#nav-reports')).toHaveClass(/active-link/);
  await expect(page.getByRole('heading', { name: saved.datasetName, level: 3 })).toBeVisible();
  expect(errors).toEqual([]);
});

test('map view: the map takes the workspace with a back arrow and full screen; inside a tool the map never opens the place card', async ({ page }) => {
  const errors = await start(page);
  await expect.poll(() => mapState<boolean>(page, 'm => m.loaded()')).toBe(true);
  const before = (await page.locator('.map-container').boundingBox())!;
  await clickMapCentre(page);
  // The map view: only the map and its own features, no tool list or side panels.
  await expect(page.locator('.map-view-bar h2')).toHaveText('Map');
  await expect(page.locator('[data-testid=place-card]')).toBeVisible();
  await expect(page.locator('.tool-card')).toHaveCount(0);
  await expect(page.locator('.telemetry-panel')).toBeHidden();
  await expect(page.locator('.right-links-panel')).toBeHidden();
  const big = (await page.locator('.map-container').boundingBox())!;
  expect(big.width).toBeGreaterThan(before.width * 1.3);
  expect(big.height).toBeGreaterThan(before.height * 1.3);
  // The card floats on the map.
  const card = (await page.locator('[data-testid=place-card]').boundingBox())!;
  expect(card.x).toBeGreaterThanOrEqual(big.x);
  expect(card.y).toBeGreaterThan(big.y);
  // Full screen and back.
  await page.click('#map-view-full');
  await expect.poll(() => page.evaluate(() => document.fullscreenElement?.classList.contains('center-column') ?? false)).toBe(true);
  await expect(page.locator('#map-view-full')).toHaveText('Exit full screen');
  await page.click('#map-view-full');
  await expect.poll(() => page.evaluate(() => document.fullscreenElement === null)).toBe(true);
  // Closing the card keeps the map view; the back arrow returns to the tools.
  await page.locator('[data-testid=place-card] button[aria-label="Close"]').click();
  await expect(page.locator('.map-view-bar')).toBeVisible();
  await page.click('#map-view-back');
  await expect(page.locator('.map-view-bar')).toHaveCount(0);
  await expect(page.locator('.tool-card').first()).toBeVisible();

  // Inside a tool, clicks and searches on the map do not open the place card or leave the tool.
  await openTool(page, 'Radar (Sentinel-1)');
  await clickMapCentre(page);
  await page.waitForTimeout(500);
  await expect(page.locator('[data-testid=place-card]')).toHaveCount(0);
  await expect(page.locator('.map-view-bar')).toHaveCount(0);
  await expect(page.locator('.tool-workspace h2')).toHaveText('Radar (Sentinel-1)');
  await page.locator('#place-search').fill('nairobi');
  await page.locator('#place-search').press('Enter');
  await expect.poll(() => mapState<number>(page, 'm => m.getCenter().lng'), { timeout: 10_000 }).toBeGreaterThan(30);
  await expect(page.locator('[data-testid=place-card]')).toHaveCount(0);
  await expect(page.locator('.tool-workspace h2')).toHaveText('Radar (Sentinel-1)');
  expect(errors).toEqual([]);
});
