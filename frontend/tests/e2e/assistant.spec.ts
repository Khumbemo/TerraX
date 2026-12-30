import { expect, test } from '@playwright/test';
import { chat, openTool, start } from './helpers';

test('without any key: nothing asks for one, the assistant answers, and an online key is an option at the side', async ({ page }) => {
  const errors = await start(page);
  await expect(page.locator('.ai-pill')).toHaveAttribute('title', /no key, no internet/);
  await expect(page.locator('#guide-chat')).not.toContainText(/key/i);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.result-block')).toBeVisible();
  await expect(page.locator('.report-card')).not.toContainText(/set up ai/i);
  expect(await chat(page, 'dataset-chat', 'is a slope of 18 degrees steep?')).toContain('steep');
  await page.keyboard.press('Escape');
  await page.click('#nav-settings');
  await expect(page.locator('section[aria-label="Assistant"]')).toContainText('without internet, account or key');
  await expect(page.locator('#api-key')).toBeHidden();
  await page.click('#ai-online summary');
  await expect(page.locator('#api-key')).toBeVisible();
  expect(errors).toEqual([]);
});

test('a question in everyday words finds the right help page, and a likely page says so', async ({ page }) => {
  await start(page);
  expect(await chat(page, 'guide-chat', 'did someone build over my property line')).toContain('Residential plot');
  expect(await chat(page, 'guide-chat', 'is my neighbour taking some of my garden')).toContain('Closest help page');
});
