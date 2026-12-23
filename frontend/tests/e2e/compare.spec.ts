import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { backToTools, mapState, openLayers, openMap, openTool, resultLayerIds, start } from './helpers';

const fx = JSON.parse(readFileSync(new URL('./earth-fixtures.json', import.meta.url), 'utf8'));

const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');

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
  await expect.poll(() => resultLayerIds(page, ':image-r')).toHaveLength(1); // a slow computer draws it after the report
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
    return { handle: handle.x + handle.width / 2, cut: document.querySelector('.compare-side')!.getBoundingClientRect().x };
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

test('both maps switch to a base map’s second address when its first fails, also after Compare', async ({ page }) => {
  // EOX lists two address forms; the first gives nothing here.
  await page.route(u => u.hostname === 'tiles.maps.eox.at', r =>
    r.request().url().includes('wmts?layer') ? r.fulfill({ status: 404, body: '' }) : r.fulfill({ contentType: 'image/png', headers: { 'Access-Control-Allow-Origin': '*' }, body: PNG }),
  );
  const errors = await start(page);
  await compare(page);
  const second = `m => m.getSource('tx-base')?.tiles?.[0]?.includes('/wmts/1.0.0/') ?? false`;
  await expect.poll(() => mapState<boolean>(page, second), { timeout: 15_000 }).toBe(true);
  await expect.poll(() => sideState<boolean>(page, second), { timeout: 15_000 }).toBe(true);
  await page.selectOption('#layers-map-base', 'osm');
  await page.selectOption('#layers-map-base', 'auto');
  await expect.poll(() => mapState<boolean>(page, second), { timeout: 15_000 }).toBe(true);
  await expect.poll(() => sideState<boolean>(page, second), { timeout: 15_000 }).toBe(true);
  await page.click('#compare-close');
  await expect(canvases(page)).toHaveCount(1);
  await expect(page.locator('.map-status')).toHaveCount(0);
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

test('the right side is painted right up to the Layers panel', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 800 }); // so that the panel scrolls
  const errors = await start(page);
  await compare(page);
  await page.waitForTimeout(1000); // its tiles are drawn
  // Where the map is painted, the colour of the cover behind it makes no difference. (The whole page: a clipped picture is
  // put together differently and did not show the gap.)
  const before = await page.screenshot();
  await page.addStyleTag({ content: '.compare-side { background: magenta !important; }' });
  expect((await page.screenshot()).equals(before)).toBe(true);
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

test('the picture’s edge moves together with the handle, not after it', async ({ page }) => {
  const errors = await start(page);
  await compare(page);
  await page.evaluate(() => {
    const handle = document.querySelector('[role=slider][aria-label^=Divider]')!;
    const gaps: number[] = ((window as any).__gaps = []);
    new MutationObserver(() => {
      const at = handle.getBoundingClientRect();
      gaps.push(Math.abs(at.x + at.width / 2 - document.querySelector('.compare-side')!.getBoundingClientRect().x));
    }).observe(handle, { attributes: true, attributeFilter: ['aria-valuenow'] });
  });
  const open = await openMap(page);
  const box = (await divider(page).boundingBox())!;
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + box.width / 2, y);
  await page.mouse.down();
  await page.mouse.move(open.x + open.width * 0.25, y, { steps: 10 });
  await page.mouse.up();
  await expect(divider(page)).toHaveAttribute('aria-valuenow', '25');
  const gaps = await page.evaluate(() => (window as any).__gaps as number[]);
  expect(gaps.length).toBeGreaterThan(3);
  expect(Math.max(...gaps)).toBeLessThanOrEqual(1);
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

const row = (page: Page, tool: string) => page.locator('#result-layers .result-layer').filter({ has: page.locator('.result-source', { hasText: tool }) });

test('the Layers panel follows Compare', async ({ page }) => {
  const errors = await start(page);
  const { slope, lakes } = await compare(page);
  await expect(row(page, 'Water')).toContainText('Left side');
  await expect(row(page, 'Terrain')).toContainText('Right side');
  await expect(row(page, 'Terrain').locator('.map-legend')).toContainText('Steep (15–30°)');
  await expect(row(page, 'Water').locator('.map-legend')).toBeVisible();
  for (const tool of ['Water', 'Terrain']) await expect(row(page, tool).getByRole('checkbox').first()).toBeDisabled();
  await expect(page.locator('#result-layers-compare')).toHaveText('Close Compare to switch results on and off.');
  await row(page, 'Terrain').locator('input[type=range]').fill('0.3');
  await expect.poll(() => sideState<number>(page, `m => m.getPaintProperty(${JSON.stringify(slope)}, 'raster-opacity')`)).toBe(0.3);
  expect(await mapState<number>(page, `m => m.getPaintProperty(${JSON.stringify(lakes)}, 'raster-opacity')`)).toBe(0.75);
  await page.click('#compare-close');
  await expect(row(page, 'Water').getByRole('checkbox').first()).toBeChecked();
  await expect(row(page, 'Terrain').getByRole('checkbox').first()).not.toBeChecked();
  await expect(row(page, 'Terrain').getByRole('checkbox').first()).toBeEnabled();
  expect(errors).toEqual([]);
});

test('a new result closes Compare, and drawing does too', async ({ page }) => {
  const errors = await start(page);
  await compare(page);
  await backToTools(page);
  await openTool(page, 'Forest loss');
  await expect(canvases(page)).toHaveCount(2); // opening a tool leaves it open
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.report-card')).toContainText('Method and limits');
  await expect(canvases(page)).toHaveCount(1);
  await expect.poll(async () => (await resultLayerIds(page, ':image-r')).length).toBe(1);
  await openLayers(page);
  await page.click('#compare-start');
  await expect(canvases(page)).toHaveCount(2);
  await backToTools(page);
  await openTool(page, 'Land survey');
  await page.click('#draw-start');
  await expect(canvases(page)).toHaveCount(1);
  expect(errors).toEqual([]);
});

test('while comparing, a click opens no place card, and pop-ups show above both sides', async ({ page }) => {
  await page.route('**/api/live/earth/weather?**', route => route.fulfill({ json: fx.weather }));
  const at = fx.weather.points[0] as { lat: number; lon: number };
  const errors = await start(page);
  await terrain(page);
  await backToTools(page);
  await page.locator('.map-canvas').click({ position: { x: 300, y: 200 } });
  await expect(page.getByTestId('place-card')).toBeVisible();
  await openLayers(page);
  await page.click('#compare-start');
  await expect(canvases(page)).toHaveCount(2);
  await expect(page.getByTestId('place-card')).toHaveCount(0);
  await page.check('#layer-weather');
  await expect(page.locator('.wx-marker').first()).toBeAttached();
  const open = await openMap(page);
  await mapState(page, `m => { m.jumpTo({ center: [${at.lon}, ${at.lat}], zoom: 5 }); m.panBy([${-open.width / 4}, 0], { duration: 0 }); }`);
  await page.locator('.wx-marker').first().click();
  const pop = page.locator('.class-popup .maplibregl-popup-content');
  await expect(pop).toBeVisible();
  const box = (await pop.boundingBox())!;
  expect(await page.evaluate(([x, y]) => Boolean(document.elementFromPoint(x, y)?.closest('.class-popup')), [box.x + box.width / 2, box.y + box.height / 2])).toBe(true);
  await page.mouse.click(open.x + open.width * 0.3, open.y + open.height * 0.25);
  await page.waitForTimeout(500);
  await expect(page.getByTestId('place-card')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('a compared result that is gone says so', async ({ page }) => {
  const errors = await start(page);
  const { slope } = await compare(page);
  await page.click('#compare-close');
  const path = slope.slice('tx-res:'.length, -':image-r'.length);
  await page.route(u => u.pathname === path, r => r.fulfill({ status: 404, json: { detail: 'gone' } }));
  await page.click('#compare-start');
  await expect(row(page, 'Terrain')).toContainText('No longer on the server. Run it again.');
  expect(errors).toEqual([]);
});

test('Compare closes when the browser gives no second map', async ({ page }) => {
  await page.addInitScript(() => {
    const get = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...rest: unknown[]) {
      if ((window as any).__noNewMaps && /webgl/.test(kind) && !(window as any).__terraxMap.getContainer().querySelector('.maplibregl-canvas').isSameNode(this)) return null;
      return (get as any).call(this, kind, ...rest);
    } as typeof get;
  });
  await start(page);
  await terrain(page);
  await openLayers(page);
  await page.evaluate(() => ((window as any).__noNewMaps = true));
  await page.click('#compare-start');
  await expect(page.locator('.toast-stack')).toContainText('Compare closed: this browser could not draw a second map.');
  await expect(canvases(page)).toHaveCount(1);
  await expect(page.locator('#compare-bar')).toHaveCount(0);
  await expect.poll(async () => (await resultLayerIds(page, ':image-r')).length).toBe(1);
});

test('results in different places are explained', async ({ page }) => {
  const errors = await start(page);
  await terrain(page);
  // The second result is reported five degrees further north.
  const north = (v: unknown, key = ''): unknown =>
    key === 'bounds' && Array.isArray(v) && Array.isArray(v[0])
      ? v.map(([lat, lon]) => [lat + 5, lon])
      : Array.isArray(v)
        ? v.map(x => north(x))
        : v && typeof v === 'object'
          ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, north(x, k)]))
          : v;
  await page.route(/\/api\/jobs\/[^/]+$/, async route => {
    const res = await route.fetch();
    await route.fulfill({ response: res, json: north(await res.json()) });
  });
  await backToTools(page);
  await water(page);
  await openLayers(page);
  await page.click('#compare-start');
  await expect(page.locator('#compare-bar')).toContainText('These two results are in different places. Use Zoom to in Layers to see each one.');
  await page.getByLabel('Right side').selectOption('');
  await expect(page.locator('#compare-bar')).not.toContainText('different places');
  expect(errors).toEqual([]);
});

const loseGraphics = (page: Page, map: '__terraxMap' | '__terraxCompareMap') =>
  page.evaluate(m => (window as any)[m].getCanvas().getContext('webgl2').getExtension('WEBGL_lose_context').loseContext(), map);

test('Compare closes when the browser takes the second map’s graphics', async ({ page }) => {
  const errors = await start(page);
  await compare(page);
  await loseGraphics(page, '__terraxCompareMap');
  await expect(page.locator('.toast-stack')).toContainText('Compare closed: this browser could not draw a second map.', { timeout: 10_000 });
  await expect(canvases(page)).toHaveCount(1);
  await expect.poll(() => mapState<boolean>(page, 'm => m.isStyleLoaded()')).toBe(true); // false while tiles are loading
  expect(errors).toEqual([]);
});

test('Compare goes on when the first map is made anew', async ({ page }) => {
  const errors = await start(page);
  const { slope, lakes } = await compare(page);
  await page.evaluate(() => ((window as any).__first = (window as any).__terraxMap));
  await loseGraphics(page, '__terraxMap');
  await expect.poll(() => page.evaluate(() => (window as any).__terraxMap !== (window as any).__first), { timeout: 10_000 }).toBe(true);
  await expect(canvases(page)).toHaveCount(2);
  await expect.poll(() => mapState<string[]>(page, IMAGES)).toEqual([lakes]);
  await expect.poll(() => sideState(page, IMAGES)).toEqual([slope]);
  expect(await sideState(page, VIEW)).toBe(await mapState<string>(page, VIEW));
  expect(errors).toEqual([]);
});
