import { expect, test, type Page } from '@playwright/test';
import { chat, openTool, start } from './helpers';

// The optional offline AI (Settings → AI and the chat). The AI server is stood in for; the backend's own tests cover it
// (tests/test_offline_ai.py).

const GB = 1e9;
const model = (over: object) => ({
  id: 'qwen3.5-4b',
  label: 'Qwen3.5 4B',
  about: 'An open model.',
  bytes: 2.74 * GB,
  needsMb: 4300,
  done: 0,
  state: 'missing',
  ...over,
});

async function withOfflineAi(page: Page, answer: object, delay = 0) {
  const asked: { question: string; agent: string; results?: { markdown: string } }[] = [];
  await page.route('**/api/agents/chat', async route => {
    const r = await route.fetch();
    await route.fulfill({ response: r, json: { ...(await r.json()), followUp: true } });
  });
  await page.route('**/api/agents/offline/answer', async route => {
    asked.push(route.request().postDataJSON());
    if (delay) await new Promise(r => setTimeout(r, delay));
    await route.fulfill({ json: answer }).catch(() => {});
  });
  return asked;
}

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
  await expect(page.locator('#offline-ai')).toContainText('needs no key');
  await expect(page.locator('#api-key')).toBeHidden();
  await page.click('#ai-online summary');
  await expect(page.locator('#api-key')).toBeVisible();
  expect(errors).toEqual([]);
});

test('Settings: how to start the AI server, then download, watch and remove a model', async ({ page }) => {
  let state = { server: 'stopped', models: [model({})], freeMemoryMb: 5120 as number | null };
  const calls: string[] = [];
  await page.route(/\/api\/agents\/offline(\/models\/.*)?$/, async route => {
    const method = route.request().method();
    if (method !== 'GET') calls.push(`${method} ${route.request().url().split('/').pop()}`);
    if (method === 'POST') state = { ...state, models: [model({ state: 'downloading', done: 0.685 * GB })] };
    if (method === 'DELETE') state = { ...state, models: [model({})] };
    await route.fulfill({ json: state });
  });
  const errors = await start(page);
  await page.click('#nav-settings');
  await expect(page.locator('#offline-ai-howto')).toContainText('docker compose --profile ai up -d');
  await page.keyboard.press('Escape');

  state = { ...state, server: 'running' };
  await page.click('#nav-settings');
  await expect(page.locator('#offline-ai-howto')).toHaveCount(0);
  const row = page.locator('#offline-ai-models li');
  await expect(row).toContainText('Not downloaded');
  await expect(row).toContainText('4.2 GB of free memory');
  await page.click('button[aria-label="Download Qwen3.5 4B"]');
  await expect(row).toContainText('(25 %)');
  state = { ...state, models: [model({ state: 'incomplete', done: 0.5 * GB, error: 'The download stopped: no connection.' })] };
  await expect(row).toContainText('The download stopped: no connection.');
  await expect(page.locator('button[aria-label="Download Qwen3.5 4B"]')).toHaveText('Continue the download');
  await page.click('button[aria-label="Download Qwen3.5 4B"]');
  state = { ...state, models: [model({ state: 'ready', done: 2.74 * GB })] };
  await expect(row).toContainText('Downloaded');
  await page.click('button[aria-label="Remove Qwen3.5 4B"]');
  await expect(row).toContainText('Not downloaded');
  expect(calls).toEqual(['POST qwen3.5-4b', 'POST qwen3.5-4b', 'DELETE qwen3.5-4b']);
  expect(errors).toEqual([]);
});

test('the chat shows the built-in answer at once and the offline AI’s below it, named as such', async ({ page }) => {
  const asked = await withOfflineAi(page, { text: 'Use Tools → Land survey.', model: 'Qwen3.5 4B', reason: '' }, 700);
  const errors = await start(page);
  expect(await chat(page, 'guide-chat', 'how big is my field')).toContain('Land survey');
  const guide = page.locator('#guide-chat-full');
  await expect(guide).toContainText('The offline AI is reading…');
  await expect(guide.locator('.bot-style').last()).toContainText('Offline AI (Qwen3.5 4B)');
  await expect(guide.locator('.bot-style').last()).toContainText('it can be wrong');
  await expect(guide).not.toContainText('is reading…');
  await expect(guide.locator('.chat-chip').first()).toBeVisible(); // the suggestions stay
  expect(asked).toEqual([{ agent: 'guide', question: 'how big is my field' }]);
  expect(errors).toEqual([]);
});

test('a new question does not wait for the offline AI, and its late answer to the old one is dropped', async ({ page }) => {
  await withOfflineAi(page, { text: 'LATE ANSWER', model: 'Qwen3.5 4B', reason: '' }, 1500);
  await start(page);
  await chat(page, 'guide-chat', 'how big is my field');
  await chat(page, 'guide-chat', 'convert 3 acres to hectares');
  const guide = page.locator('#guide-chat-full');
  await expect(guide).toContainText('1.21406 ha');
  await expect(guide.locator('.chat-bubble', { hasText: 'LATE ANSWER' })).toHaveCount(1); // the second question's own
  await page.waitForTimeout(800);
  await expect(guide.locator('.chat-bubble', { hasText: 'LATE ANSWER' })).toHaveCount(1);
});

test('nothing is added when the offline AI has no answer; beside results it gets the report', async ({ page }) => {
  const asked = await withOfflineAi(page, { text: null, model: null, reason: 'An analysis is running.' });
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.result-block')).toBeVisible();
  await chat(page, 'dataset-chat', 'should i be worried');
  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0].results?.markdown).toContain('Forest loss');
  await expect(page.locator('#dataset-chat-full')).not.toContainText('Offline AI');
  await expect(page.locator('#dataset-chat-full')).not.toContainText('is reading…');
  expect(errors).toEqual([]);
});
