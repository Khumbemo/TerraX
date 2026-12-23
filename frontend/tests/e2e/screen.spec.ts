import { expect, test } from "@playwright/test";
import { mapState, openLayers, openTool, pinAndCard, start } from "./helpers";

// Things on the screen that got in each other's way. Runs on the desktop size; the phone's are in mobile.spec.ts.

for (const width of [1440, 1000, 800]) {
  test(`the first place search leaves the place in view beside its card, ${width} wide`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    const errors = await start(page);
    await page.fill("#place-search", "nairobi");
    await page.press("#place-search", "Enter");
    await expect(page.locator("#place-name")).toHaveText("Nairobi");
    await expect
      .poll(
        () => mapState<number>(page, "m => Math.abs(m.getCenter().lat + 1.28)"),
        { timeout: 10_000 },
      )
      .toBeLessThan(5);
    const { pin, card, map } = await pinAndCard(page, 36.82, -1.28);
    expect(
      pin.x < card.x ||
        pin.x > card.x + card.width ||
        pin.y < card.y ||
        pin.y > card.y + card.height,
    ).toBe(true);
    expect(pin.x).toBeGreaterThan(map.x);
    expect(pin.x).toBeLessThan(map.x + map.width);
    expect(pin.y).toBeGreaterThan(map.y);
    expect(pin.y).toBeLessThan(map.y + map.height);
    expect(errors).toEqual([]);
  });
}

test("Compare waits while a boundary is being drawn, and the points stay", async ({
  page,
}) => {
  const errors = await start(page);
  await openTool(page, "Terrain");
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator(".report-card")).toContainText(
    "Hypsometric integral",
  );
  await openLayers(page);
  await expect(page.locator("#compare-start")).toBeEnabled();
  await page.click('button:has-text("← All tools")');
  await openTool(page, "Land survey");
  await page.click("#draw-start");
  await openLayers(page);
  await expect(page.locator("#compare-start")).toBeDisabled();
  await expect(page.locator("#compare-start")).toHaveAttribute(
    "title",
    /Finish or cancel the drawing/,
  );
  await expect(page.locator(".draw-bar")).toBeVisible();
  await page.locator(".draw-bar button", { hasText: "Cancel" }).click();
  await expect(page.locator("#compare-start")).toBeEnabled();
  expect(errors).toEqual([]);
});

test('the "not loading" notice can be read in the light theme', async ({
  page,
}) => {
  await page.route(/tiles\.maps\.eox\.at|maps\.eox\.at/, (r) => r.abort());
  const errors = await start(page);
  await page.click("#nav-settings");
  await page.selectOption("#pref-theme", "light");
  await page.keyboard.press("Escape");
  await page.click(".map-layers-toggle");
  await page.selectOption("#layers-map-base", "eox-2016");
  const notice = page.locator(".map-status");
  await expect(notice).toContainText("Not loading", { timeout: 15_000 });
  /** WCAG contrast of each text in the notice against its own background, taken over the white and black it can lie on. */
  const worst = await notice.evaluate((el) => {
    const rgba = (s: string) => {
      const n = s.match(/[\d.]+/g)!.map(Number);
      return [n[0], n[1], n[2], n[3] ?? 1];
    };
    const light = (c: number[]) => {
      const f = c
        .slice(0, 3)
        .map((v) =>
          v / 255 <= 0.04045
            ? v / 255 / 12.92
            : ((v / 255 + 0.055) / 1.055) ** 2.4,
        );
      return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2];
    };
    const bg = rgba(getComputedStyle(el).backgroundColor);
    const out: number[] = [];
    for (const under of [0, 255]) {
      const b = light(
        bg.slice(0, 3).map((v) => v * bg[3] + under * (1 - bg[3])),
      );
      for (const e of [el, ...el.querySelectorAll("strong, .muted, button")]) {
        const c = light(rgba(getComputedStyle(e).color));
        out.push((Math.max(b, c) + 0.05) / (Math.min(b, c) + 0.05));
      }
    }
    return Math.min(...out);
  });
  expect(worst).toBeGreaterThanOrEqual(4.5);
  expect(errors).toEqual([]);
});
