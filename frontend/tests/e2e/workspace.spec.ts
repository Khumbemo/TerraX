import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { closeLayers, mapState, openLayers, openMap, openTool, start } from './helpers';

const fx = JSON.parse(readFileSync(new URL('./earth-fixtures.json', import.meta.url), 'utf8'));

// With a tool open the map fills the workspace; the tool lies over its left side and the layers over its right side.

/** The corners of the result on screen, and the edges of the map that the panels cover. */
const framed = (page: Page) =>
  mapState<{ x0: number; y0: number; x1: number; y1: number; w: number; h: number; pad: { left: number; right: number; bottom: number }; moving: boolean } | null>(
    page,
    `m => {
      const src = Object.entries(m.getStyle()?.sources ?? {}).find(([id, s]) => id.startsWith('tx-res:') && s.bounds)?.[1];
      if (!src) return null;
      const [w, s, e, n] = src.bounds, a = m.project([w, n]), b = m.project([e, s]), box = m.getContainer();
      return { x0: a.x, y0: a.y, x1: b.x, y1: b.y, w: box.clientWidth, h: box.clientHeight, pad: m.getPadding(), moving: m.isMoving() };
    }`,
  );

const runTerrain = async (page: Page) => {
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
};

test('a result is framed in the part of the map that no panel covers', async ({ page }) => {
  const errors = await start(page);
  await runTerrain(page);
  await expect.poll(async () => (await framed(page))?.moving).toBe(false);
  const f = (await framed(page))!;
  expect(f.pad.left).toBeGreaterThan(400);
  expect(f.pad.right).toBeGreaterThan(290);
  expect(f.x0).toBeGreaterThan(f.pad.left);
  expect(f.x1).toBeLessThan(f.w - f.pad.right);
  expect(f.y0).toBeGreaterThan(0);
  expect(f.y1).toBeLessThan(f.h);
  expect(errors).toEqual([]);
});

test('a tool lies over a map that fills the workspace', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Terrain');
  await expect(page.locator('.map-canvas')).toBeVisible();
  const map = (await page.locator('.map-container').boundingBox())!;
  expect(map.x).toBe(0);
  expect(map.width).toBe(1440);
  expect(Math.round(map.y + map.height)).toBe(1000);
  const tool = (await page.locator('.tool-panel').boundingBox())!;
  expect(tool.x).toBeLessThan(20);
  expect(Math.round(tool.width)).toBe(576);
  expect(tool.y).toBeGreaterThanOrEqual(map.y);
  expect(await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight)).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test('hiding the tool keeps its work', async ({ page }) => {
  let jobs = 0;
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname === '/api/jobs') jobs++;
  });
  const errors = await start(page);
  await runTerrain(page);
  await page.click('#tool-panel-hide');
  await expect(page.locator('.tool-panel')).toBeHidden();
  await expect(page.locator('#tool-panel-show')).toBeFocused();
  await expect.poll(() => mapState<number>(page, 'm => m.getPadding().left')).toBe(0);
  await page.click('#tool-panel-show');
  await expect(page.locator('#tool-panel-hide')).toBeFocused();
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
  await expect.poll(() => mapState<number>(page, 'm => m.getPadding().left')).toBeGreaterThan(400);
  expect(jobs).toBe(1);
  expect(errors).toEqual([]);
});

test('the layers panel is beside the map, and whether it is open is remembered', async ({ page }) => {
  const errors = await start(page);
  await expect(page.locator('#map-layers-panel')).toHaveCount(0); // the front page keeps its drop-down, closed
  await openTool(page, 'Terrain');
  const panel = page.locator('#map-layers-panel');
  await expect(panel).toBeVisible();
  expect((await panel.boundingBox())!.height).toBeGreaterThan(600);
  await closeLayers(page);
  await expect.poll(() => mapState<number>(page, 'm => m.getPadding().right')).toBe(0);
  await page.reload();
  await expect(page.locator('.tool-workspace h2')).toHaveText('Terrain');
  await expect(page.locator('.map-layers-toggle')).toHaveAttribute('aria-expanded', 'false');
  await expect(panel).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('map credits and pop-ups stay in the open part', async ({ page }) => {
  await page.route('**/api/live/earth/weather?**', route => route.fulfill({ json: fx.weather }));
  const errors = await start(page);
  await runTerrain(page); // the satellite map under a result has credits to show
  await openLayers(page);
  const layers = (await page.locator('#map-layers-panel').boundingBox())!;
  const credits = (await page.locator('.maplibregl-ctrl-attrib-button').boundingBox())!;
  expect(credits.x + credits.width).toBeLessThanOrEqual(layers.x);
  // A weather point just beside the tool panel: its pop-up opens towards the open side.
  await page.check('#layer-weather');
  await expect(page.locator('.wx-marker').first()).toBeAttached();
  const open = await openMap(page);
  const at = fx.weather.points[0] as { lat: number; lon: number };
  await mapState(page, `m => { m.jumpTo({ center: [${at.lon}, ${at.lat}], zoom: 5 }); m.panBy([${open.width / 2 - 30}, 0], { duration: 0 }); }`);
  await expect.poll(async () => Math.round((await page.locator('.wx-marker').first().boundingBox())?.x ?? 0)).toBeGreaterThan(open.x);
  await page.locator('.wx-marker').first().click();
  const pop = (await page.locator('.class-popup').boundingBox())!;
  expect(pop.x).toBeGreaterThanOrEqual(open.x);
  expect(errors).toEqual([]);
});

test('the assistant still covers the whole screen from a tool', async ({ page }) => {
  const errors = await start(page);
  await runTerrain(page);
  await page.locator('#dataset-chat .chat-history').click();
  await expect(page.locator('#dataset-chat-full')).toBeVisible();
  expect(await page.evaluate(() => Boolean(document.elementFromPoint(window.innerWidth / 2, 28)?.closest('.chat-overlay')))).toBe(true);
  expect(errors).toEqual([]);
});

test('turning a tablet keeps the work', async ({ page }) => {
  let jobs = 0;
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname === '/api/jobs') jobs++;
  });
  await page.setViewportSize({ width: 1180, height: 820 });
  const errors = await start(page);
  await runTerrain(page);
  await expect(page.locator('#sheet-handle')).toHaveCount(0);
  await page.setViewportSize({ width: 820, height: 1180 });
  await expect(page.locator('#sheet-handle')).toBeVisible();
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
  await page.setViewportSize({ width: 1180, height: 820 });
  await expect(page.locator('#sheet-handle')).toHaveCount(0);
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
  expect(jobs).toBe(1);
  expect(errors).toEqual([]);
});

test('another tool opens at its top', async ({ page }) => {
  await page.setViewportSize({ width: 1201, height: 600 });
  const errors = await start(page);
  await runTerrain(page);
  const panel = page.locator('.tool-panel');
  await panel.evaluate(e => e.scrollTo({ top: 400 }));
  expect(await panel.evaluate(e => e.scrollTop)).toBeGreaterThan(200);
  await page.locator('button:has-text("← All tools")').click();
  await openTool(page, 'Land survey');
  expect(await panel.evaluate(e => e.scrollTop)).toBe(0);
  expect(errors).toEqual([]);
});
