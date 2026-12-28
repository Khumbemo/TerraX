import { expect, test } from '@playwright/test';
import { holdJobs, openTool, start } from './helpers';

// holdJobs answers for the server; requests of a page that a service worker controls can pass it by.
test.use({ serviceWorkers: 'block' });

test('an analysis is still shown after the server was away for a moment', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Terrain');
  const release = await holdJobs(page, 'terrain');
  // As nginx answers while the API restarts, then a connection that drops.
  let away = 4;
  await page.route(/\/api\/jobs\/[0-9a-f]{32}$/, route => {
    if (away-- <= 0) return route.fallback();
    return away % 2 ? route.fulfill({ status: 502, contentType: 'text/html', body: '<html>502 Bad Gateway</html>' }) : route.abort('connectionreset');
  });
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.tool-workspace')).toContainText('No answer from the server; trying again');
  release();
  await expect(page.locator('.stat', { hasText: 'Mean slope' })).toBeVisible();
  await expect(page.locator('.toast-error')).toHaveCount(0);
  expect(errors).toEqual([]);
});
