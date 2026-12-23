import { expect, test, type Page } from '@playwright/test';
import { backToTools, mapState, openLayers, openMap, openTool, resultLayerIds, start } from './helpers';

// Compare: the first map draws the left side, a second one (window.__terraxCompareMap) the right side.

async function terrain(page: Page) {
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
}
async function water(page: Page) {
  await openTool(page, 'Water & floods');
  await page.click('button:has-text("Try synthetic lakes")');
  await expect(page.locator('.report-card')).toBeVisible();
}

const sideState = <T>(page: Page, fn: string) =>
  page.evaluate(`(() => { const map = window.__terraxCompareMap; if (!map) return null; return (${fn})(map); })()`) as Promise<T | null>;
const IMAGES = `m => (m.getStyle()?.layers ?? []).map(l => l.id).filter(id => id.startsWith('tx-res:') && id.endsWith(':image-r'))`;
const VIEW = `m => [m.getCenter().lng, m.getCenter().lat, m.getZoom()].map(v => v.toFixed(9)).join()`;
const canvases = (page: Page) => page.locator('canvas.maplibregl-canvas');
const divider = (page: Page) => page.getByRole('slider', { name: 'Divider between left and right' });

/** Terrain, then Water (on top): Compare shows Water on the left and Terrain on the right. Returns their picture layers. */
async function compare(page: Page) {
  await terrain(page);
  const [slope] = await resultLayerIds(page, ':image-r');
  await backToTools(page);
  await water(page);
  await expect.poll(async () => (await resultLayerIds(page, ':image-r')).filter(id => id !== slope).length).toBe(1);
  const lakes = (await resultLayerIds(page, ':image-r')).find(id => id !== slope)!;
  await openLayers(page);
  await page.click('#compare-start');
  await expect(canvases(page)).toHaveCount(2);
  await expect.poll(() => sideState(page, IMAGES)).toEqual([slope]);
  return { slope, lakes };
}
/** Where the divider is, in page coordinates, and where the right side is cut. */
const cuts = (page: Page) =>
  page.evaluate(() => {
    const handle = document.querySelector('[role=slider][aria-label^=Divider]')!.getBoundingClientRect();
    const side = document.querySelector<HTMLElement>('.compare-side')!;
    const cut = Number(/([\d.]+)px\)$/.exec(getComputedStyle(side).clipPath)![1]);
    return { handle: handle.x + handle.width / 2, cut: side.getBoundingClientRect().x + cut };
  });

test('each side shows only its own result', async ({ page }) => {
  const errors = await start(page);
  const { slope, lakes } = await compare(page);
  await expect.poll(() => mapState<string[]>(page, IMAGES)).toEqual([lakes]);
  expect(await sideState(page, IMAGES)).toEqual([slope]);
  for (const outlines of [mapState<boolean>(page, `m => Boolean(m.getLayer('tx-countries-fill'))`), sideState<boolean>(page, `m => Boolean(m.getLayer('tx-countries-fill'))`)])
    expect(await outlines).toBe(true);
  expect(errors).toEqual([]);
});

test('both maps move as one', async ({ page }) => {
  const errors = await start(page);
  await compare(page);
  const same = async () => expect(await sideState(page, VIEW)).toBe(await mapState<string>(page, VIEW));
  const still = () => expect.poll(() => mapState<boolean>(page, 'm => m.isMoving()')).toBe(false);
  await same();
  const open = await openMap(page);
  const x = open.x + open.width * 0.8;
  const y = open.y + open.height * 0.5;
  const before = await mapState<string>(page, VIEW);
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 60, y - 40, { steps: 6 });
  await page.mouse.up();
  await still();
  expect(await mapState<string>(page, VIEW)).not.toBe(before);
  await same();
  await page.mouse.wheel(0, -200);
  await page.waitForTimeout(500);
  await still();
  await same();
  await page.click('.maplibregl-ctrl-zoom-in');
  await page.waitForTimeout(500);
  await still();
  await same();
  expect(errors).toEqual([]);
});

test('closing removes the second map and keeps the first', async ({ page }) => {
  const errors = await start(page);
  const { lakes } = await compare(page);
  await page.evaluate(() => ((window as any).__first = (window as any).__terraxMap));
  await page.click('#compare-close');
  await expect(canvases(page)).toHaveCount(1);
  expect(await page.evaluate(() => [(window as any).__terraxCompareMap === undefined, (window as any).__first === (window as any).__terraxMap])).toEqual([true, true]);
  await expect.poll(() => resultLayerIds(page, ':image-r')).toEqual([lakes]);
  await expect(page.locator('.map-layers-toggle')).toBeFocused();
  expect(errors).toEqual([]);
});

test('the first map still reports a base map that fails after Compare was closed', async ({ page }) => {
  await page.route(u => u.hostname === 'tile.openstreetmap.org', r => r.fulfill({ status: 404, body: '' }));
  const errors = await start(page);
  await compare(page);
  await page.selectOption('#layers-map-base', 'osm');
  await expect(page.locator('.map-status')).toContainText('OpenStreetMap', { timeout: 15_000 });
  await page.getByRole('button', { name: 'Dismiss' }).click();
  await page.click('#compare-close');
  await expect(canvases(page)).toHaveCount(1);
  await page.route(u => u.hostname === 'services.arcgisonline.com' || u.hostname === 'server.arcgisonline.com', r => r.fulfill({ status: 404, body: '' }));
  await page.selectOption('#layers-map-base', 'esri-imagery');
  await expect(page.locator('.map-status')).toContainText('Esri', { timeout: 15_000 });
  expect(errors).toEqual([]);
});

test('the right side is covered until its map is drawn', async ({ page }) => {
  const errors = await start(page);
  await compare(page);
  const seen = await page.evaluate(() => {
    const side = document.querySelector('.compare-side')!;
    const first = (window as any).__terraxMap.getCanvas() as HTMLElement;
    return { background: getComputedStyle(side).backgroundColor, above: Boolean(first.compareDocumentPosition(side) & Node.DOCUMENT_POSITION_FOLLOWING), hidden: side.getAttribute('aria-hidden') };
  });
  expect(seen.background).toMatch(/^rgb\(/); // no transparency: rgba(…) would let the left result through
  expect(seen).toMatchObject({ above: true, hidden: 'true' });
  expect(errors).toEqual([]);
});

test('the slider is dragged or moved with the arrow keys', async ({ page }) => {
  const errors = await start(page);
  await compare(page);
  const handle = divider(page);
  await expect(handle).toBeFocused();
  await expect(handle).toHaveAttribute('aria-valuenow', '50');
  for (const [key, value] of [['ArrowRight', '52'], ['ArrowLeft', '50'], ['Home', '2'], ['ArrowLeft', '2'], ['End', '98']]) {
    await handle.press(key);
    await expect(handle).toHaveAttribute('aria-valuenow', value);
  }
  await handle.press('Home');
  const open = await openMap(page);
  const box = (await handle.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(open.x + open.width * 0.25, box.y + box.height / 2, { steps: 5 });
  await page.mouse.up();
  await expect(handle).toHaveAttribute('aria-valuenow', '25');
  const at = await cuts(page);
  expect(Math.abs(at.handle - at.cut)).toBeLessThanOrEqual(1);
  expect(Math.abs(at.cut - (open.x + open.width * 0.25))).toBeLessThanOrEqual(3);
  expect(errors).toEqual([]);
});

test('the slider stays in the open part when a panel opens or closes', async ({ page }) => {
  const errors = await start(page);
  await compare(page);
  const middle = async () => {
    const open = await openMap(page);
    const at = await cuts(page);
    return Math.abs(at.cut - (open.x + open.width / 2)) <= 1 && Math.abs(at.handle - at.cut) <= 1;
  };
  await expect.poll(middle).toBe(true);
  const before = (await cuts(page)).cut;
  await page.click('#tool-panel-hide');
  await expect.poll(async () => (await cuts(page)).cut).toBeLessThan(before - 200);
  await expect.poll(middle).toBe(true);
  expect(await sideState(page, VIEW)).toBe(await mapState<string>(page, VIEW));
  expect(errors).toEqual([]);
});

test('the bar changes, swaps and names the sides', async ({ page }) => {
  const errors = await start(page);
  const { slope, lakes } = await compare(page);
  const left = page.getByLabel('Left side');
  const right = page.getByLabel('Right side');
  const chosen = async () => [await left.inputValue(), await right.inputValue()].map(v => (v ? `tx-res:${v}:image-r` : 'base'));
  expect(await chosen()).toEqual([lakes, slope]);
  await expect(left.locator('option')).toHaveCount(3);
  await expect(left.locator('option').last()).toHaveText('Base map only');
  await expect(page.locator('.compare-name.right')).toContainText('Slope classes');
  await expect(page.locator('.compare-name.right')).toContainText('30 m cells');
  await page.click('#compare-swap');
  expect(await chosen()).toEqual([slope, lakes]);
  await expect(page.locator('.compare-name.left')).toContainText('Slope classes');
  await expect.poll(() => mapState<string[]>(page, IMAGES)).toEqual([slope]);
  await expect.poll(() => sideState(page, IMAGES)).toEqual([lakes]);
  // What the other side already shows swaps the two.
  await left.selectOption({ index: (await left.locator('option').evaluateAll((o, v) => o.findIndex(x => (x as HTMLOptionElement).value === v), await right.inputValue())) });
  expect(await chosen()).toEqual([lakes, slope]);
  await right.selectOption('');
  await expect(page.locator('.compare-name.right')).toHaveText('Base map only');
  await expect.poll(() => sideState(page, IMAGES)).toEqual([]);
  expect(await mapState<string[]>(page, IMAGES)).toEqual([lakes]);
  expect(errors).toEqual([]);
});
