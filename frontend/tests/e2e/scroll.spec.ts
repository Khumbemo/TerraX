import { expect, test, type Page } from '@playwright/test';
import { mapState, start } from './helpers';

// Moving around the app: the wheel scrolls the page wherever the pointer is, and pages open where one expects them.

test.use({ viewport: { width: 1366, height: 768 } });

const scrolled = (page: Page) =>
  page.evaluate(() => Math.round(window.scrollY));

/** Turns the wheel over the middle of an element, as far as it is in the window. */
async function wheelOver(page: Page, selector: string, by: number) {
  const box = (await page.locator(selector).first().boundingBox())!;
  const top = Math.max(box.y, 70);
  const bottom = Math.min(box.y + box.height, 760);
  await page.mouse.move(box.x + box.width / 2, (top + bottom) / 2);
  await page.mouse.wheel(0, by);
}

for (const [name, selector] of [
  ['the telemetry', '.telemetry-panel'],
  ['the map', '.map-canvas'],
  ['the tools', '.tool-card'],
  ['the assistant', '#guide-chat'],
  ['the data portals', '.link-dock'],
]) {
  test(`the wheel scrolls the page over ${name}, down and up again`, async ({
    page,
  }) => {
    const errors = await start(page);
    const zoom = () => mapState<number>(page, 'm => m.getZoom()');
    await expect.poll(zoom).not.toBeNull();
    const first = await zoom();
    await wheelOver(page, selector, 150);
    await expect.poll(() => scrolled(page)).toBe(150);
    await wheelOver(page, selector, -150);
    await expect.poll(() => scrolled(page)).toBe(0);
    expect(await zoom()).toBe(first);
    expect(errors).toEqual([]);
  });
}

test('the wheel zooms the front-page map with Ctrl, and the open map without', async ({
  page,
}) => {
  const errors = await start(page);
  const zoom = () => mapState<number>(page, 'm => m.getZoom()');
  await expect.poll(zoom).not.toBeNull();
  const first = (await zoom())!;
  await page.keyboard.down('Control');
  await wheelOver(page, '.map-canvas', -200);
  await page.keyboard.up('Control');
  await expect.poll(zoom).toBeGreaterThan(first + 0.1);
  expect(await scrolled(page)).toBe(0);

  await page.locator('.map-canvas').click({ position: { x: 350, y: 250 } });
  await expect(page.locator('#map-view-back')).toBeVisible();
  await expect.poll(() => mapState(page, 'm => m.isMoving()')).toBe(false);
  const open = (await zoom())!;
  await page.mouse.move(1000, 600);
  await page.mouse.wheel(0, -200);
  await expect.poll(zoom).toBeGreaterThan(open + 0.1);

  await page.click('#map-view-back');
  await expect(page.locator('.tool-card').first()).toBeVisible();
  await wheelOver(page, '.map-canvas', 150);
  await expect.poll(() => scrolled(page)).toBe(150);
  expect(errors).toEqual([]);
});

test('a page opens at its top, and the list of tools where it was left', async ({
  page,
}) => {
  const errors = await start(page);
  for (const [open, there, back] of [
    [
      '.tool-card[data-name="Terrain"]',
      '.tool-workspace',
      '.tool-workspace-head .link-btn',
    ],
    [
      '.tool-card[data-name="Carbon & biomass"]',
      '.tool-workspace',
      '.tool-workspace-head .link-btn',
    ],
    ['#nav-reports', '.project-bar', '.nav-links button'],
  ]) {
    await page.evaluate(() => window.scrollTo(0, 700));
    // Pressed by script: Playwright's own click would first scroll the button into view.
    // The browser may have moved the page a little by then, to keep the cards in place while the fonts load.
    const left = await page.locator(open).evaluate((e: HTMLElement) => {
      const at = Math.round(window.scrollY);
      e.click();
      return at;
    });
    expect(left).toBeGreaterThan(600);
    await expect(page.locator(there)).toBeVisible();
    await expect.poll(() => scrolled(page), { message: open }).toBe(0);
    await page.locator(back).first().click();
    await expect(page.locator('.tool-card').first()).toBeVisible();
    await expect.poll(() => scrolled(page), { message: back }).toBe(left);
  }
  await page.getByRole('button', { name: 'End session' }).click();
  await page.fill('#operator-name', 'Someone else');
  await page.click('button:has-text("Start session")');
  await expect(page.locator('.tool-card').first()).toBeVisible();
  expect(await scrolled(page)).toBe(0);
  expect(errors).toEqual([]);
});

test('Reports scrolls over its middle column', async ({ page }) => {
  const errors = await start(page);
  await page.click('#nav-reports');
  await expect(page.locator('.project-bar')).toBeVisible();
  await wheelOver(page, '.center-column', 150);
  await expect.poll(() => scrolled(page)).toBe(150);
  expect(errors).toEqual([]);
});

test('the page behind Settings stays where it is', async ({ page }) => {
  const errors = await start(page);
  await page.evaluate(() => window.scrollTo(0, 100));
  await page.click('#nav-settings');
  const content = page.locator('.modal-content');
  await expect(content).toBeVisible();
  await wheelOver(page, '.modal-content', 5000);
  await expect
    .poll(() =>
      content.evaluate(
        (e) => e.scrollHeight - e.clientHeight - Math.round(e.scrollTop),
      ),
    )
    .toBeLessThanOrEqual(1);
  await wheelOver(page, '.modal-content', 400);
  await page.mouse.move(40, 400);
  await page.mouse.wheel(0, 400);
  await page.waitForTimeout(400);
  expect(await scrolled(page)).toBe(100);
  expect(errors).toEqual([]);
});

test('nothing on the front page has to be blurred again at each step of a scroll', async ({
  page,
}) => {
  const errors = await start(page);
  const blurred = () =>
    page.evaluate(() =>
      [...document.querySelectorAll('body *')]
        .filter((e) => getComputedStyle(e).backdropFilter !== 'none')
        .map((e) => e.className),
    );
  await expect(page.locator('html')).toHaveAttribute('data-bg', 'on');
  expect(await blurred()).toEqual([]);
  await page.click('#nav-settings');
  await expect(page.locator('.modal-content')).toBeVisible();
  expect(await blurred()).toEqual([]);
  expect(errors).toEqual([]);
});

test('a tool can be opened, and left, right after the wheel turned over the front-page map', async ({
  page,
}) => {
  const errors = await start(page);
  const byPage = () =>
    mapState<boolean>(page, 'm => m.cooperativeGestures.isEnabled()');
  await expect.poll(byPage).toBe(true);
  // MapLibre takes its hint away 100 ms after the wheel; the tool opens before that.
  const wheelAnd = (then: string) =>
    page.evaluate((sel) => {
      document
        .querySelector('.map-canvas canvas')!
        .dispatchEvent(
          new WheelEvent('wheel', {
            deltaY: 100,
            bubbles: true,
            cancelable: true,
          }),
        );
      document.querySelector<HTMLElement>(sel)!.click();
    }, then);
  await wheelAnd('.tool-card');
  await expect(page.locator('.tool-workspace')).toBeVisible();
  await expect.poll(byPage).toBe(false);
  await page.click('.tool-workspace-head .link-btn');
  await expect.poll(byPage).toBe(true);
  // In and out again at once: the front page keeps the wheel.
  await wheelAnd('.tool-card');
  await page.click('.tool-workspace-head .link-btn');
  await page.waitForTimeout(400);
  expect(await byPage()).toBe(true);
  expect(errors).toEqual([]);
});
