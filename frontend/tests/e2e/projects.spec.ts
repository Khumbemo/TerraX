import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { backToTools, mapState, openLayers, openTool, resultFeatureCount, resultLayerIds, start } from './helpers';

// Projects keep the results on the map and where the map was.

const unique = (who: string) => `${who}.${Date.now()}.${Math.floor(Math.random() * 1e6)}@terrax.test`;
const rows = (page: Page) => page.locator('#result-layers > .result-layer');
const row = (page: Page, text: string) => rows(page).filter({ hasText: text });
const images = (page: Page) => resultLayerIds(page, ':image-r');
const EXPIRED = 'No longer on the server. Run it again.';
const NOT_YOURS = 'Its picture is not available: it has expired or belongs to someone else.';

/** A call to the API as the page's user. */
const api = <T = any>(page: Page, method: string, path: string, json?: unknown) =>
  page.evaluate(
    async ([m, p, j]) => {
      const res = await fetch(p as string, { method: m as string, headers: { 'Content-Type': 'application/json' }, body: j === undefined ? undefined : JSON.stringify(j) });
      return res.status === 204 ? null : res.json();
    },
    [method, path, json] as const,
  ) as Promise<T>;

async function signUp(page: Page, who: string) {
  const email = unique(who);
  await page.click('#account-button');
  await page.click('#account-tab-signup');
  await page.fill('#signup-email', email);
  await page.fill('#signup-password', 'correct horse battery');
  await page.click('#signup-submit');
  await expect(page.locator('#account-button')).toHaveText(email);
  return email;
}

/** Terrain, then Water on top of it. Leaves the tool list open. */
async function twoResults(page: Page) {
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
  await backToTools(page);
  await openTool(page, 'Water & floods');
  await page.click('button:has-text("Try synthetic lakes")');
  await expect(page.locator('.report-card')).toBeVisible();
  await openLayers(page);
  await expect(rows(page)).toHaveCount(2);
}

const projects = async (page: Page) => {
  await page.click('#account-button');
  await page.click('#account-tab-projects');
};
const closeDialog = (page: Page) => page.locator('.account-modal').getByRole('button', { name: 'Close', exact: true }).click();
const item = (page: Page, name: string) => page.locator('.projects-panel .history-item', { hasText: name });

async function save(page: Page, name: string) {
  await projects(page);
  await page.fill('#project-name', name);
  await page.click('#project-save');
  await expect(item(page, name)).toBeVisible();
  await closeDialog(page);
}
async function open(page: Page, name: string) {
  await projects(page);
  await item(page, name).locator('button:has-text("Open")').click();
}
/** A new page load has no results on the map. */
async function reload(page: Page) {
  await page.evaluate(() => sessionStorage.removeItem('terrax_tool')); // a reload would reopen the tool
  await page.reload();
  await expect(page.locator('.tool-card').first()).toBeVisible();
}
const jobOf = async (page: Page, text: string) => /jobs\/([a-f0-9]{32})/.exec((await row(page, text).getAttribute('data-key'))!)![1];

test('a project brings the results back: order, names, opacity and pictures; from the server and from a file', async ({ page }) => {
  const errors = await start(page);
  await signUp(page, 'back');
  await twoResults(page);
  const water = row(page, 'Water & floods');
  await water.getByRole('button', { name: /^More for/ }).click();
  await water.getByRole('button', { name: 'Rename' }).click();
  await water.getByRole('textbox').fill('Lakes in June');
  await water.getByRole('textbox').press('Enter');
  await water.getByRole('slider').fill('0.4');
  await water.getByRole('button', { name: 'Move down' }).click();
  await expect.poll(() => images(page)).toHaveLength(1);
  const [lakes] = await images(page);
  await save(page, 'Kohima map');
  await page.click('#nav-reports');
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#project-export')]);
  const file = readFileSync((await dl.path())!);
  expect(file.toString()).not.toMatch(/[?&]t=\d+\./);

  const check = async () => {
    await openLayers(page);
    await expect(rows(page)).toHaveCount(2);
    await expect(rows(page).nth(0)).toContainText('Terrain');
    await expect(rows(page).nth(1).getByRole('checkbox', { name: 'Lakes in June' })).toBeChecked();
    await expect(rows(page).nth(0).getByRole('checkbox').first()).not.toBeChecked();
    await expect(rows(page).nth(1).getByRole('slider')).toHaveValue('0.4');
    await expect.poll(() => images(page)).toEqual([lakes]);
    await expect(page.locator('#result-layers')).not.toContainText(EXPIRED);
    await expect(page.locator('#result-layers')).not.toContainText(NOT_YOURS);
  };
  await reload(page);
  await open(page, 'Kohima map');
  await expect(page.locator('.toast', { hasText: '“Kohima map” opened' })).toContainText('2 results on the map');
  await closeDialog(page);
  await check();

  await reload(page);
  await page.click('#nav-reports');
  await page.setInputFiles('#project-import', { name: 'p.terrax.json', mimeType: 'application/json', buffer: file });
  await expect(page.locator('.toast', { hasText: 'Project imported' })).toContainText('2 results on the map');
  await page.click('button:has-text("Tools")');
  await check();
  expect(errors).toEqual([]);
});

test('opening asks before it replaces results; Cancel opens nothing', async ({ page }) => {
  const errors = await start(page);
  await signUp(page, 'ask');
  await twoResults(page);
  await page.click('.report-card button:has-text("Save to Reports")');
  await save(page, 'Two results');
  await page.evaluate(() => localStorage.removeItem('terrax_reports'));
  await reload(page);
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await openLayers(page);
  await expect(rows(page)).toHaveCount(1);
  const said: string[] = [];
  let answer = false;
  page.on('dialog', d => {
    said.push(d.message());
    void (answer ? d.accept() : d.dismiss());
  });
  await open(page, 'Two results');
  await expect.poll(() => said).toEqual(['Replace the 1 result on the map with the 2 in this project?']);
  await closeDialog(page);
  await expect(rows(page)).toHaveCount(1);
  await expect(page.locator('.toast', { hasText: 'opened' })).toHaveCount(0);
  await expect(page.locator('#nav-reports')).toHaveText('Reports'); // none came in
  answer = true;
  await open(page, 'Two results');
  await closeDialog(page);
  await expect(rows(page)).toHaveCount(2);
  await expect(page.locator('#nav-reports')).toHaveText('Reports (1)');

  // Saving over it with an empty map says what goes.
  await reload(page);
  answer = false;
  await projects(page);
  await item(page, 'Two results').locator('button:has-text("Update with current")').click();
  await expect.poll(() => said.at(-1)).toContain('The 2 results saved in it will be removed from it.');
  expect(errors).toEqual([]);
});

test('a result the server has deleted stays in the list and says so, also when it is switched off', async ({ page }) => {
  const errors = await start(page);
  await signUp(page, 'gone');
  await twoResults(page);
  const gone = await jobOf(page, 'Terrain'); // switched off by Water
  await save(page, 'Half gone');
  await api(page, 'DELETE', `/api/jobs/${gone}`);
  await reload(page);
  const asked: string[] = [];
  page.on('request', r => r.url().includes(gone) && asked.push(r.url()));
  await open(page, 'Half gone');
  await expect(page.locator('.toast', { hasText: 'opened' })).toContainText('2 results on the map (1 without its picture)');
  await closeDialog(page);
  await openLayers(page);
  await expect(row(page, 'Terrain')).toContainText(EXPIRED);
  await expect(row(page, 'Water & floods')).not.toContainText(EXPIRED);
  await expect.poll(() => images(page)).toHaveLength(1);
  // Switched on, it draws no picture, and none is asked for; its footprint and legend stay.
  await row(page, 'Terrain').getByRole('checkbox').first().check();
  await expect(row(page, 'Terrain')).toContainText('Steep (15–30°)');
  await expect.poll(() => mapState<number>(page, `m => m.getStyle().layers.filter(l => l.id.includes('${gone}') && l.id.includes(':features')).length`)).toBeGreaterThan(0);
  expect(await images(page)).toHaveLength(1);
  expect(asked).toEqual([]);
  // Saved again, it is still there.
  await save(page, 'Again');
  const list = await api<{ projects: { id: string; name: string }[] }>(page, 'GET', '/api/projects');
  const doc = await api(page, 'GET', `/api/projects/${list.projects.find(p => p.name === 'Again')!.id}`);
  expect(doc.data.map.layers).toHaveLength(2);
  expect(JSON.stringify(doc)).not.toContain('"lost"');
  expect(errors).toEqual([]);
});

test('a shared project shows names and shapes, not pictures; saved by the other person, the owner still sees them', async ({ page, browser }) => {
  const errors = await start(page);
  const ctx = await browser.newContext();
  const friend = await ctx.newPage();
  const errors2 = await start(friend);
  const friendMail = await signUp(friend, 'friend');
  await signUp(page, 'owner');
  await twoResults(page);
  await save(page, 'Shared map');
  const id = (await api<{ projects: { id: string }[] }>(page, 'GET', '/api/projects')).projects[0].id;
  await api(page, 'POST', `/api/projects/${id}/shares`, { email: friendMail, canEdit: true });

  await open(friend, 'Shared map');
  await expect(friend.locator('.toast', { hasText: 'opened' })).toContainText('2 results on the map (2 without their pictures)');
  await closeDialog(friend);
  await openLayers(friend);
  await expect(rows(friend)).toHaveCount(2);
  for (const n of [0, 1]) await expect(rows(friend).nth(n)).toContainText(NOT_YOURS);
  await expect.poll(() => resultFeatureCount(friend)).toBeGreaterThan(0);
  expect(await images(friend)).toEqual([]);
  friend.on('dialog', d => void d.accept());
  await projects(friend);
  await item(friend, 'Shared map').locator('button:has-text("Update with current")').click();
  await expect(friend.locator('.toast', { hasText: 'updated' })).toBeVisible();
  await ctx.close();

  await reload(page);
  await open(page, 'Shared map');
  await closeDialog(page);
  await openLayers(page);
  await expect.poll(() => images(page)).toHaveLength(1);
  await expect(page.locator('#result-layers')).not.toContainText(EXPIRED);
  expect([...errors, ...errors2]).toEqual([]);
});

test('when the server cannot say, nothing is called expired; a link to another address is never followed', async ({ page }) => {
  const errors = await start(page);
  await twoResults(page);
  await page.click('#nav-reports');
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#project-export')]);
  const doc = JSON.parse(readFileSync((await dl.path())!, 'utf8'));
  doc.map.layers.push({ ...doc.map.layers[0], key: 'x', visible: true, image: { ...doc.map.layers[0].image, url: 'https://evil.example.org/x.png', tiles: null } });
  await reload(page);
  const outside: string[] = [];
  page.on('request', r => r.url().includes('evil') && outside.push(r.url()));
  await page.route('**/api/jobs/links', r => r.fulfill({ status: 500, json: { detail: 'no' } }));
  await page.click('#nav-reports');
  await page.setInputFiles('#project-import', { name: 'p.terrax.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(doc)) });
  await expect(page.locator('.toast', { hasText: 'Project imported' })).toContainText('2 results on the map');
  await page.click('button:has-text("Tools")');
  await openLayers(page);
  await expect(rows(page)).toHaveCount(2);
  await expect.poll(() => images(page)).toHaveLength(1);
  await expect(page.locator('#result-layers')).not.toContainText('Run it again');
  await expect(page.locator('#result-layers')).not.toContainText(NOT_YOURS);
  expect(outside).toEqual([]);
  expect(errors).toEqual([]);
});

test('the map opens where it was, with its comparison, and stays there after a visit to Reports', async ({ page }) => {
  const errors = await start(page);
  await signUp(page, 'place');
  await twoResults(page);
  await page.click('#compare-start');
  await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(2);
  await mapState(page, 'm => { m.stop(); m.jumpTo({ center: [94.05, 25.61], zoom: 11.3, bearing: 25, pitch: 35 }); return 1; }');
  await save(page, 'Turned');
  await reload(page);
  await open(page, 'Turned');
  await closeDialog(page);
  const where = () => mapState<number[]>(page, 'm => [m.getCenter().lng, m.getCenter().lat, m.getZoom(), m.getBearing(), m.getPitch()].map(v => Math.round(v * 1000) / 1000)');
  const there = [94.05, 25.61, 11.3, 25, 35];
  await expect.poll(where).toEqual(there);
  await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(2);
  await expect(page.locator('.compare-name.left')).toContainText('Surface water');
  await page.click('#nav-reports');
  await page.click('button:has-text("Tools")');
  await expect.poll(where).toEqual(there);
  await page.waitForTimeout(1500); // a flight would have moved it by now
  expect(await where()).toEqual(there);
  expect(errors).toEqual([]);
});

test('the map stays where it was after a visit to Reports, until the target changes', async ({ page }) => {
  const errors = await start(page);
  await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(1);
  const where = () => mapState<string>(page, 'm => [m.getCenter().lng, m.getCenter().lat, m.getZoom()].map(v => v.toFixed(3)).join()');
  await page.getByPlaceholder('Search a place, country or coordinates').fill('10.5, 20.25');
  await page.getByPlaceholder('Search a place, country or coordinates').press('Enter');
  await expect.poll(where, { timeout: 10_000 }).toMatch(/^20\.\d+,10\.\d+,11/); // beside the place card
  await expect.poll(() => mapState<boolean>(page, 'm => m.isMoving()')).toBe(false);
  const there = await where();
  await page.click('#nav-reports');
  await page.click('button:has-text("Tools")');
  await expect(page.locator('canvas.maplibregl-canvas')).toHaveCount(1);
  expect(await where()).toBe(there); // at once, without a flight
  await page.waitForTimeout(1500);
  expect(await where()).toBe(there);
  expect(errors).toEqual([]);
});
