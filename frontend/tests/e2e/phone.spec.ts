import { expect, test, type Frame, type Page } from '@playwright/test';

/** Opens TerraX on a phone, where it runs in a frame, and starts a session. */
async function startOnPhone(page: Page, path = '/') {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto(path);
  await expect(page.locator('#landscape')).toBeVisible();
  const app = (await (await page
    .locator('#landscape')
    .elementHandle())!.contentFrame())!;
  return { app, errors };
}

async function openSession(app: Frame) {
  await app.fill('#operator-name', 'Test Operator');
  await app.click('button:has-text("Start session")');
  await expect(app.locator('.tool-card').first()).toBeVisible();
}

/** A finger from one point of the screen to another. */
async function finger(
  page: Page,
  from: { x: number; y: number },
  by: { x: number; y: number },
) {
  const touch = await page.context().newCDPSession(page);
  for (let i = 0; i <= 8; i++) {
    await touch.send('Input.dispatchTouchEvent', {
      type: i ? 'touchMove' : 'touchStart',
      touchPoints: [{ x: from.x + (by.x * i) / 8, y: from.y + (by.y * i) / 8 }],
    });
    await page.waitForTimeout(20);
  }
  await touch.send('Input.dispatchTouchEvent', {
    type: 'touchEnd',
    touchPoints: [],
  });
}

const inside = (app: Frame) =>
  app.evaluate(() => ({
    width: innerWidth,
    height: innerHeight,
    over: document.documentElement.scrollWidth - innerWidth,
  }));
const turned = (page: Page) =>
  page
    .locator('#landscape')
    .evaluate(
      (e) =>
        getComputedStyle(e).transform !== 'none' &&
        new DOMMatrix(getComputedStyle(e).transform).b > 0.1,
    );
const centre = (app: Frame) =>
  app
    .evaluate(() =>
      (
        window as unknown as {
          __terraxMap: { getCenter(): { lng: number; lat: number } };
        }
      ).__terraxMap.getCenter(),
    )
    .then((c) => ({ lng: c.lng, lat: c.lat }));

test('phone: held upright, TerraX still lies in landscape and fills the screen', async ({
  page,
}) => {
  const { app, errors } = await startOnPhone(page);
  await openSession(app);
  expect(await turned(page)).toBe(true);
  const size = await inside(app);
  expect(size.width).toBeGreaterThan(1200); // as on a computer: the side panels stand beside the map
  expect(size.width).toBeGreaterThan(size.height * 1.5);
  expect(size.over).toBe(0);
  for (const panel of ['.telemetry-panel', '.map-canvas', '.right-links-panel'])
    await expect(app.locator(panel)).toBeVisible();
  const box = (await page.locator('#landscape').boundingBox())!;
  const screen = page.viewportSize()!;
  expect(
    Math.abs(box.x) +
      Math.abs(box.y) +
      Math.abs(box.width - screen.width) +
      Math.abs(box.height - screen.height),
  ).toBeLessThan(3);
  expect(
    await page.evaluate(() => [
      document.documentElement.scrollHeight - innerHeight,
      document.documentElement.scrollWidth - innerWidth,
    ]),
  ).toEqual([0, 0]); // only TerraX scrolls
  expect(errors).toEqual([]);
});

test('phone: held sideways, TerraX is not turned; turning the phone turns it', async ({
  page,
}) => {
  const upright = page.viewportSize()!;
  await page.setViewportSize({ width: upright.height, height: upright.width });
  const { app } = await startOnPhone(page);
  await openSession(app);
  expect(await turned(page)).toBe(false);
  expect((await inside(app)).width).toBeGreaterThan(1200);
  // Taps land in the scaled frame where the finger is.
  const map = (await app.locator('.map-canvas').boundingBox())!;
  await page.touchscreen.tap(map.x + map.width / 2, map.y + map.height / 2);
  await expect(app.locator('#map-view-back')).toBeVisible();
  await app.click('#map-view-back');
  // The taps filled the screen, and a window that fills the screen cannot be resized.
  await page.evaluate(
    () => document.fullscreenElement && document.exitFullscreen(),
  );
  await expect
    .poll(() => page.evaluate(() => document.fullscreenElement === null))
    .toBe(true);
  await page.setViewportSize(upright);
  await expect.poll(() => turned(page)).toBe(true);
  await expect(app.locator('.tool-card').first()).toBeVisible(); // the session goes on
});

test('phone: held upright, the page and the map follow the finger', async ({
  page,
}) => {
  const { app, errors } = await startOnPhone(page);
  await openSession(app);
  const screen = page.viewportSize()!;
  // The top of TerraX is at the right edge of the upright phone, so "up" in TerraX is to the right.
  await finger(page, { x: 60, y: screen.height / 2 }, { x: 200, y: 0 });
  await expect.poll(() => app.evaluate(() => scrollY)).toBeGreaterThan(100);

  await app.evaluate(() => scrollTo(0, 0));
  await app.locator('.map-canvas').tap({ position: { x: 200, y: 200 } });
  await expect(app.locator('#map-view-back')).toBeVisible();
  await page.waitForTimeout(600);
  const a = await centre(app);
  await finger(page, { x: screen.width / 2, y: 400 }, { x: 0, y: 160 }); // to the right in TerraX: the land comes along, the centre goes west
  await expect
    .poll(async () => (await centre(app)).lng)
    .toBeLessThan(a.lng - 0.005);
  await page.waitForTimeout(600);
  const b = await centre(app);
  expect(Math.abs(b.lat - a.lat)).toBeLessThan(0.002);
  await finger(page, { x: 120, y: screen.height / 2 }, { x: 160, y: 0 }); // up in TerraX: the centre goes south
  await expect
    .poll(async () => (await centre(app)).lat)
    .toBeLessThan(b.lat - 0.005);
  expect(errors).toEqual([]);
});

test('phone: the first tap fills the screen and holds it in landscape', async ({
  page,
}) => {
  await page.addInitScript(() => {
    const asked: string[] = [];
    Object.assign(window, { asked });
    Element.prototype.requestFullscreen = function () {
      asked.push(`full screen: ${this.tagName}`);
      Object.defineProperty(document, 'fullscreenElement', {
        value: this,
        configurable: true,
      });
      return Promise.resolve();
    };
    (
      ScreenOrientation.prototype as unknown as {
        lock: (to: string) => Promise<void>;
      }
    ).lock = (to: string) => (asked.push(`lock: ${to}`), Promise.resolve());
  });
  const { app, errors } = await startOnPhone(page);
  const asked = () =>
    page.evaluate(() => (window as unknown as { asked: string[] }).asked);
  expect(await asked()).toEqual([]); // a browser refuses this before a tap
  await openSession(app);
  await expect.poll(asked).toEqual(['full screen: HTML', 'lock: landscape']);
  await app.locator('.tool-card').first().click();
  expect(await asked()).toHaveLength(2);
  expect(errors).toEqual([]);
});

test('phone: a browser that cannot hold landscape (iPhone) shows it all the same', async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(Element.prototype, 'requestFullscreen', {
      value: undefined,
    });
    Object.defineProperty(ScreenOrientation.prototype, 'lock', {
      value: undefined,
    });
  });
  const { app, errors } = await startOnPhone(page);
  await openSession(app);
  expect(await turned(page)).toBe(true);
  expect(errors).toEqual([]);
});

test('phone: a link from an e-mail works, and its token does not stay in the address', async ({
  page,
}) => {
  const { app } = await startOnPhone(
    page,
    '/?signin_error=Refused+by+the+test',
  );
  await expect(app.locator('body')).toContainText('Refused by the test');
  expect(page.url()).not.toContain('signin_error');
  await expect.poll(() => app.url()).not.toContain('signin_error');
});

test('phone: signing in with another service leaves the frame, which such services refuse', async ({
  page,
}) => {
  await page.route('**/api/auth/me', async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), sso: { name: 'Test University' } },
    });
  });
  const { app } = await startOnPhone(page);
  await openSession(app);
  await app.click('button:has-text("Sign in")');
  await expect(app.locator('#signin-sso')).toHaveAttribute('target', '_top');
});

test.describe('a tablet', () => {
  test.use({
    viewport: { width: 800, height: 1180 },
    screen: { width: 800, height: 1280 },
  });
  test('tablet: TerraX stays as it was', async ({ page }) => {
    await page.goto('/');
    await expect(page.locator('#operator-name')).toBeVisible();
    await expect(page.locator('#landscape')).toHaveCount(0);
  });
});
