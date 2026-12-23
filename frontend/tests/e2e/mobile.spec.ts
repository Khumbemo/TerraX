import { expect, test } from '@playwright/test';
import { openTool, start } from './helpers';

test('phone layout has no horizontal scroll', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.result-block')).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test('phone: a long layer name wraps and every layer control can be reached', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
  await page.click('.map-layers-toggle');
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
