import { execFileSync } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { openTool, start } from './helpers';

// 1×1 PNG for the imagery tiles: tests must not depend on the internet.
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64');

test('forest loss: label the sample over imagery in the app, then the accuracy and the emissions summary', async ({ page }) => {
  const tiles: string[] = [];
  await page.route(/arcgisonline\.com|tiles\.maps\.eox\.at/, route => {
    tiles.push(route.request().url());
    return route.fulfill({ contentType: 'image/png', headers: { 'Access-Control-Allow-Origin': '*' }, body: PNG });
  });
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('summary:has-text("CO₂ emissions")');
  await page.check('#emissions-on');
  await page.fill('#emissions-agb', '250');
  await page.fill('#emissions-agb-ci', '50');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('#forest-emissions')).toBeVisible();
  await page.fill('#forest-sample-total', '40');
  await page.fill('#forest-sample-min', '8');
  await page.click('#forest-sample');
  await page.click('#forest-label-open');
  const progress = page.locator('#forest-label-progress');
  await expect(progress).toContainText('Point 1 of 40 · 0 labelled');
  await expect.poll(() => tiles.some(u => u.includes('World_Imagery'))).toBe(true);
  // The classes are offered as buttons, and the map's own class is not shown.
  const buttons = page.locator('.labeller-classes button');
  await expect(buttons.first()).toContainText('1 · ');
  await expect(page.locator('#forest-labeller')).not.toContainText('map class');
  // Label 10 points by keyboard (1 = the first class), skip one, and come back to the labels after closing the panel.
  for (let k = 0; k < 10; k++) await page.keyboard.press('1');
  await expect(progress).toContainText('10 labelled');
  await page.keyboard.press('0');
  await page.selectOption('#forest-label-imagery', 'eox-2016');
  await expect.poll(() => tiles.some(u => u.includes('s2cloudless-2016'))).toBe(true);
  await page.click('#forest-label-open');
  await page.click('#forest-label-open');
  await expect(progress).toContainText('10 labelled');
  await page.fill('#forest-period', '8');
  await page.click('#forest-label-assess');
  await expect(page.locator('.stat', { hasText: 'Reference points' })).toContainText('10 (30 unlabelled)');
  await expect(page.locator('#forest-accuracy')).toBeVisible();
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("Emissions summary (Markdown)")')]);
  const md = await (await import('node:fs/promises')).readFile((await dl.path())!, 'utf8');
  expect(md).toContain('## 1. Activity data');
  expect(md).toContain('t CO₂/yr');
  expect(errors).toEqual([]);
});

test('forest loss: forest at the start from a class map instead of NDVI', async ({ page }) => {
  // A class map on the sample's grid: forest (10) where the earlier NDVI is ≥ 0.5, but only in the western half.
  const out = join(mkdtempSync(join(tmpdir(), 'terrax-classes-')), 'classes.tif');
  execFileSync('python3', ['-c', `
import numpy as np, rasterio
with rasterio.open('../backend/data/samples/forest_ndvi_2016_synthetic.tif') as s:
    ndvi = s.read(1); prof = s.profile
c = np.where(ndvi >= 0.5, 10, 40).astype('uint8')
c[:, c.shape[1] // 2:] = 40
prof.update(dtype='uint8', count=1, nodata=0)
with rasterio.open(${JSON.stringify(out)}, 'w', **prof) as d:
    d.write(c, 1)
`]);
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  const lossStat = page.locator('.result-block .stat', { hasText: 'Forest loss' }).first();
  await expect(lossStat).toContainText('184.15 ha'); // 184.05 ha of UTM grid, as ground area
  await page.click('summary:has-text("Forest at the start")');
  await page.selectOption('#forest-map-kind', 'classes');
  await expect(page.locator('#forest-thr')).toBeDisabled();
  await page.setInputFiles('#forest-map', out);
  await page.fill('#forest-map-classes', '10');
  await page.click('button.btn-primary:has-text("Estimate forest loss")');
  await expect(page.locator('.report-card')).toContainText('class 10 in the class map');
  const after = Number(/([\d,.]+) ha/.exec(await lossStat.innerText())![1].replace(/,/g, ''));
  expect(after).toBeGreaterThan(0);
  expect(after).toBeLessThan(184.15);
  expect(errors).toEqual([]);
});

test('forest loss: says how much of the area had data on both dates, and warns when clouds left gaps', async ({ page }) => {
  // The earlier sample with its western 40 % cloud-masked (NaN), as an Earth Engine export of a cloudy period would be.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-cloudy-'));
  const cloudy = join(dir, 'forest_ndvi_2016_cloudy.tif');
  execFileSync('python3', ['-c', `
import numpy as np, rasterio
with rasterio.open('../backend/data/samples/forest_ndvi_2016_synthetic.tif') as s:
    v = s.read(1).astype('float32'); prof = s.profile
v[:, : v.shape[1] * 2 // 5] = np.nan
prof.update(dtype='float32', count=1, nodata=float('nan'))
with rasterio.open(${JSON.stringify(cloudy)}, 'w', **prof) as d:
    d.write(v, 1)
`]);
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  const covered = page.locator('.result-block .stat', { hasText: 'Area with data on both dates' });
  await expect(covered).toContainText('100.0 % of');
  await expect(page.locator('#forest-coverage-warning')).toHaveCount(0);
  await page.setInputFiles('#forest-a', cloudy);
  await page.setInputFiles('#forest-b', '../backend/data/samples/forest_ndvi_2024_synthetic.tif');
  await page.click('button.btn-primary:has-text("Estimate forest loss")');
  await expect(covered).toContainText('60.0 % of');
  await expect(page.locator('#forest-coverage-warning')).toContainText('Only 60.0 % of the image had data on both dates (earlier image 60.0 %, later image 100.0 %)');
  await expect(page.locator('.report-card')).toContainText('With data on both dates');
  expect(errors).toEqual([]);
});

test('forest loss: warns when the loss depends on the forest threshold (pasture counted as forest)', async ({ page }) => {
  // The sample pair, with its southern half turned into green pasture (NDVI 0.55) that dries out (0.25) by the later date.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-pasture-'));
  const [a, b] = ['forest_ndvi_2016_pasture.tif', 'forest_ndvi_2024_pasture.tif'].map(n => join(dir, n));
  execFileSync('python3', ['-c', `
import numpy as np, rasterio, sys
for src, dst, v in (('forest_ndvi_2016_synthetic.tif', sys.argv[1], 0.55), ('forest_ndvi_2024_synthetic.tif', sys.argv[2], 0.25)):
    with rasterio.open('../backend/data/samples/' + src) as s:
        x = s.read(1).astype('float32'); prof = s.profile
    x[x.shape[0] // 2 :, :] = v
    prof.update(dtype='float32', count=1, nodata=float('nan'))
    with rasterio.open(dst, 'w', **prof) as d:
        d.write(x, 1)
`, a, b]);
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.report-card')).toContainText('Loss at nearby forest thresholds');
  await expect(page.locator('#forest-sensitivity-warning')).toHaveCount(0);
  await page.setInputFiles('#forest-a', a);
  await page.setInputFiles('#forest-b', b);
  await page.click('button.btn-primary:has-text("Estimate forest loss")');
  await expect(page.locator('#forest-sensitivity-warning')).toContainText('The loss depends strongly on the forest threshold');
  await expect(page.locator('#forest-sensitivity-warning')).toContainText('forest NDVI ≥ 0.6');
  expect(errors).toEqual([]);
});
