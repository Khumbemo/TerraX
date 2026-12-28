import { expect, test, type Page } from '@playwright/test';
import { mapState, openLayers, openMap, openTool, pinAndCard, start } from './helpers';

test('narrow layout has no horizontal scroll', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.result-block')).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test('narrow window: a long layer name wraps and every layer control can be reached', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
  await openLayers(page);
  const row = page.locator('.result-layer');
  await expect(row).toHaveCount(1);
  await row.locator('.result-more').click();
  await row.getByRole('button', { name: 'Rename' }).click();
  await row.getByRole('textbox').fill('W'.repeat(80));
  await row.getByRole('textbox').press('Enter');
  await expect(row.getByRole('checkbox', { name: 'W'.repeat(80) })).toBeVisible();
  const sideways = (sel: string) => page.locator(sel).evaluate(e => e.scrollWidth - e.clientWidth);
  expect(await sideways('html')).toBeLessThanOrEqual(0);
  expect(await sideways('#map-layers-panel')).toBeLessThanOrEqual(0);
  await row.getByRole('slider').fill('0.4');
  await row.getByRole('button', { name: 'Zoom to' }).click();
  for (const name of ['Move up', 'Move down']) {
    await row.getByRole('button', { name }).scrollIntoViewIfNeeded();
    await expect(row.getByRole('button', { name })).toBeInViewport();
  }
  await row.getByRole('button', { name: 'Remove' }).click();
  await expect(row).toHaveCount(0);
  expect(errors).toEqual([]);
});

test.describe('sheets', () => {
  test.skip(({ isMobile }) => !isMobile, 'in a narrow window');

  /** The sheet's height as a share of the map behind it, once it has stopped moving. */
  async function sheetShare(page: Page) {
    let last = -1;
    await expect
      .poll(async () => {
        const h = (await page.locator('.tool-panel').boundingBox())!.height;
        const still = h === last;
        last = h;
        return still;
      })
      .toBe(true);
    return last / (await page.locator('.map-container').boundingBox())!.height;
  }

  test('narrow window: the tool is a sheet over the map', async ({ page }) => {
    const errors = await start(page);
    await openTool(page, 'Terrain');
    const handle = page.locator('#sheet-handle');
    await expect(handle).toHaveAccessibleName('Tool panel height: half');
    expect(await sheetShare(page)).toBeCloseTo(0.5, 1);
    const map = (await page.locator('.map-container').boundingBox())!;
    expect(Math.round(map.width)).toBe(await page.evaluate(() => window.innerWidth));
    await handle.click();
    await expect(handle).toHaveAccessibleName('Tool panel height: full');
    expect(await sheetShare(page)).toBeCloseTo(1, 1);
    await handle.click();
    await expect(handle).toHaveAccessibleName('Tool panel height: low');
    expect(await sheetShare(page)).toBeLessThan(0.2);
    await handle.click();
    await expect(handle).toHaveAccessibleName('Tool panel height: half');
    // The arrow keys move one height.
    await handle.press('ArrowUp');
    await expect(handle).toHaveAccessibleName('Tool panel height: full');
    await handle.press('ArrowDown');
    await handle.press('ArrowDown');
    await expect(handle).toHaveAccessibleName('Tool panel height: low');
    await handle.press('ArrowUp');
    await sheetShare(page);
    // Dragging settles at the nearest height.
    const from = (await handle.boundingBox())!;
    await page.mouse.move(from.x + from.width / 2, from.y + 20);
    await page.mouse.down();
    await page.mouse.move(from.x + from.width / 2, map.y + map.height * 0.9, { steps: 6 });
    await page.mouse.up();
    await expect(handle).toHaveAccessibleName('Tool panel height: low');
    expect(await sheetShare(page)).toBeLessThan(0.2);
    expect(await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight)).toBeLessThanOrEqual(0);
    expect(errors).toEqual([]);
  });

  for (const height of ['half', 'full'])
    test(`narrow window: a result shows above the sheet, run at ${height} height`, async ({ page }) => {
      const errors = await start(page);
      await openTool(page, 'Terrain');
      if (height === 'full') await page.click('#sheet-handle');
      await page.click('button:has-text("Try synthetic DEM")');
      await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
      const bottom = () =>
        mapState<number | null>(
          page,
          `m => { const s = Object.entries(m.getStyle()?.sources ?? {}).find(([id, x]) => id.startsWith('tx-res:') && x.bounds)?.[1]; return s && !m.isMoving() ? m.project([s.bounds[0], s.bounds[1]]).y / m.getContainer().clientHeight : null; }`,
        );
      await expect.poll(bottom).not.toBeNull();
      expect(await bottom()).toBeLessThan(0.5);
      expect(errors).toEqual([]);
    });

  test('narrow window: layers open in the sheet’s place', async ({ page }) => {
    const errors = await start(page);
    await openTool(page, 'Terrain');
    await expect(page.locator('#map-layers-panel')).toHaveCount(0);
    await openLayers(page);
    await expect(page.locator('.tool-panel')).toBeHidden();
    const map = (await page.locator('.map-container').boundingBox())!;
    const layers = (await page.locator('#map-layers-panel').boundingBox())!;
    expect(Math.round(layers.width)).toBe(Math.round(map.width));
    expect(Math.round(layers.y + layers.height)).toBe(Math.round(map.y + map.height));
    await page.keyboard.press('Escape');
    await expect(page.locator('#map-layers-panel')).toHaveCount(0);
    await expect(page.locator('.map-layers-toggle')).toBeFocused();
    expect(await sheetShare(page)).toBeCloseTo(0.5, 1);
    expect(errors).toEqual([]);
  });

  test('narrow window: drawing keeps the map and the Finish button in reach', async ({ page }) => {
    const errors = await start(page);
    await openTool(page, 'Land survey');
    await page.click('#sheet-handle');
    await page.click('#draw-start');
    await expect(page.locator('#sheet-handle')).toHaveAccessibleName('Tool panel height: half');
    await sheetShare(page);
    const open = await openMap(page);
    for (const [fx, fy] of [[0.25, 0.45], [0.75, 0.45], [0.5, 0.85]]) await page.mouse.click(open.x + open.width * fx, open.y + open.height * fy);
    await expect(page.locator('.draw-bar')).toContainText('3 so far');
    await expect(page.locator('#draw-finish')).toBeInViewport();
    await page.click('#draw-finish');
    await expect(page.locator('.feature-card h3').first()).toHaveText('Drawn plot');
    expect(errors).toEqual([]);
  });

  test('narrow window: the keyboard never lands on a control the low sheet hides', async ({ page }) => {
    const errors = await start(page);
    await openTool(page, 'Terrain');
    const handle = page.locator('#sheet-handle');
    await handle.press('ArrowDown');
    await expect(handle).toHaveAccessibleName('Tool panel height: low');
    await page.keyboard.press('Tab');
    await expect(handle).toHaveAccessibleName('Tool panel height: half');
    await expect(page.locator('.tool-panel button:has-text("← All tools")')).toBeFocused();
    expect(errors).toEqual([]);
  });

  test('narrow window: Compare lowers the sheets and keeps its controls in reach', async ({ page }) => {
    const errors = await start(page);
    await openTool(page, 'Terrain');
    await page.click('button:has-text("Try synthetic DEM")');
    await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
    await openLayers(page);
    await page.click('#compare-start');
    await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(2);
    await expect(page.locator('#map-layers-panel')).toHaveCount(0);
    await expect(page.locator('#sheet-handle')).toHaveAccessibleName('Tool panel height: low');
    await sheetShare(page);
    const open = await openMap(page);
    for (const part of [page.locator('#compare-bar'), page.getByRole('slider', { name: 'Divider between left and right' })]) {
      const box = (await part.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(open.x + open.width);
      expect(box.y).toBeGreaterThanOrEqual(open.y);
      expect(box.y + box.height).toBeLessThanOrEqual(open.y + open.height);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    await page.click('#compare-close');
    await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(1);
    expect(errors).toEqual([]);
  });
});

for (const width of [412, 360])
  test.describe(`${width} wide`, () => {
    test.use({ viewport: { width, height: 800 }, screen: { width: 800, height: 1280 } });
    test(`narrow window: the top bar is at most two short rows with every button in reach, ${width} wide`, async ({ page, isMobile }) => {
      test.skip(!isMobile, 'in a narrow window');
      const errors = await start(page, 'Khriesinuo Angami');
      await openTool(page, 'Terrain'); // the Assistant button is in the bar too
      expect((await page.locator('.top-navbar').boundingBox())!.height).toBeLessThanOrEqual(100);
      for (const b of await page.locator('.top-navbar button:visible').all()) {
        const box = (await b.boundingBox())!;
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width).toBeLessThanOrEqual(width);
        expect(box.height).toBeGreaterThanOrEqual(24); // WCAG 2.5.8 target size
      }
      // No text lies over other text.
      expect(await page.locator('.brand').evaluate(e => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(0);
      const boxes = (await Promise.all((await page.locator('.brand, .nav-links button:visible, .nav-right > :visible').all()).map(e => e.boundingBox()))).map(b => b!);
      for (const [i, a] of boxes.entries())
        for (const b of boxes.slice(i + 1)) expect(a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y).toBe(true);
      await page.screenshot({ path: test.info().outputPath('bar.png') });
      expect(errors).toEqual([]);
    });
  });

test('narrow window: the first place search leaves the place in view above its card', async ({ page, isMobile }) => {
  test.skip(!isMobile, 'in a narrow window');
  const errors = await start(page);
  await page.fill('#place-search', 'nairobi');
  await page.press('#place-search', 'Enter');
  await expect(page.locator('#place-name')).toHaveText('Nairobi');
  await expect.poll(() => mapState<number>(page, 'm => Math.abs(m.getCenter().lat + 1.28)'), { timeout: 10_000 }).toBeLessThan(5);
  const { pin, card, map } = await pinAndCard(page, 36.82, -1.28);
  expect(pin.y).toBeGreaterThan(map.y + 50); // below the search box
  expect(pin.y).toBeLessThan(card.y);
  expect(errors).toEqual([]);
});

test('narrow window: a finger on the front-page map scrolls the page, and on the open map moves the map', async ({ page, isMobile }) => {
  test.skip(!isMobile, 'in a narrow window');
  const errors = await start(page);
  const centre = () => mapState<string>(page, 'm => m.getCenter().toArray().map(v => v.toFixed(3)).join()');
  await expect.poll(centre).not.toBeNull();
  const finger = await page.context().newCDPSession(page);
  const swipeUp = async (y: number) => {
    for (let i = 0; i <= 8; i++) {
      await finger.send('Input.dispatchTouchEvent', { type: i ? 'touchMove' : 'touchStart', touchPoints: [{ x: 200, y: y - i * 18 }] });
      await page.waitForTimeout(20);
    }
    await finger.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  };
  const scrolled = () => page.evaluate(() => window.scrollY);
  const box = (await page.locator('.map-canvas').boundingBox())!;
  const before = await centre();
  await swipeUp(box.y + box.height - 30);
  await expect.poll(scrolled).toBeGreaterThan(60);
  expect(await centre()).toBe(before);

  await page.evaluate(() => window.scrollTo(0, 0));
  await page.locator('.map-canvas').tap({ position: { x: 200, y: 200 } });
  await expect(page.locator('#map-view-back')).toBeVisible();
  await expect.poll(() => mapState(page, 'm => m.isMoving()')).toBe(false);
  const opened = await centre();
  await swipeUp(320);
  await expect.poll(centre).not.toBe(opened);
  expect(await scrolled()).toBe(0);
  expect(errors).toEqual([]);
});
