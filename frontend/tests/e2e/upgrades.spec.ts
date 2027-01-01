import { execFileSync } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { exifTiff, withExif } from '../fixtures/exif-builder';
import { openTool, resultFeatureCount, resultLayerIds, start } from './helpers';

test('forest: burn severity, minimum mapping unit and polygon export', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.fill('#forest-mmu', '0.5');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.report-card')).toContainText('Minimum mapping unit 0.5 ha');
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#forest-export-polygons')]);
  expect(dl.suggestedFilename()).toMatch(/_loss_patches\.geojson$/);
  const fc = JSON.parse(Buffer.concat(await (await dl.createReadStream()).toArray()).toString('utf8'));
  expect(fc.features.length).toBeGreaterThan(0);
  expect(fc.features.every((f: { properties: { area_ha: number } }) => f.properties.area_ha >= 0.5)).toBe(true);
  // The detail: the ΔNDVI histogram, the largest patches, and every patch in a CSV.
  await expect(page.locator('#forest-histogram')).toContainText('Counted as loss (ΔNDVI ≤ -0.2)');
  const rows = page.locator('#forest-patch-table tbody tr');
  expect(await rows.count()).toBe(Math.min(50, fc.features.length));
  await expect(rows.first().locator('td').nth(3)).toHaveText(/^-0\.\d+$/);
  const [csv] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("Export loss patches (CSV)")')]);
  const lines = Buffer.concat(await (await csv.createReadStream()).toArray()).toString('utf8').trim().split('\n');
  expect(lines[0]).toBe('patch,lat,lon,ha,meanDelta');
  expect(lines.length - 1).toBe(fc.features.length);

  await page.click('button[role=radio]:has-text("Burn severity")');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.stat', { hasText: 'Burned area' })).toContainText('ha');
  await expect(page.locator('#forest-burn-hint')).toContainText('Clear-cuts');
  await expect(page.locator('.report-card')).toContainText('Key & Benson 2006');
  await expect(page.locator('.result-block .stat', { hasText: 'Area with data on both dates' })).toContainText(/\d+\.\d % of /);
  await expect(page.locator('.report-card')).toContainText('With data on the pre-fire / post-fire image');
  await expect(page.locator('#forest-histogram')).toContainText('Burned (dNBR ≥ 0.1)');
  await expect(page.locator('#forest-patch-table')).toContainText('Mean dNBR');
  await expect(page.locator('.raster-figure .legend-row')).toContainText('High severity');
  expect(errors).toEqual([]);
});

test('terrain: streams, watershed boundary and contours', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await page.click('#terrain-flow');
  await expect(page.locator('.stat', { hasText: 'Highest stream order' })).toBeVisible();
  const order = Number(await page.locator('.stat', { hasText: 'Highest stream order' }).locator('.stat-value').innerText());
  expect(order).toBeGreaterThanOrEqual(2);
  await expect(page.locator('.report-card')).toContainText('Strahler');
  // Pick outlets along the bottom edge until one drains a sizeable basin.
  const canvas = page.locator('img.raster-canvas.pickable');
  const box = (await canvas.boundingBox())!;
  const area = page.locator('.stat', { hasText: 'Watershed area' }).locator('.stat-value');
  let km2 = 0;
  for (const fx of [0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7]) {
    await canvas.click({ position: { x: box.width * fx, y: box.height - 2 } });
    await expect(area).toContainText('km²');
    km2 = Number((await area.innerText()).replace(/[^\d.]/g, ''));
    if (km2 > 2) break;
  }
  expect(km2).toBeGreaterThan(2);
  await page.click('#watershed-boundary');
  await expect(page.locator('.boundary-banner')).toContainText('Watershed of');
  await expect(page.locator('.report-card')).toContainText('Limited to the analysis boundary');

  await page.check('#terrain-contours');
  await expect.poll(() => resultFeatureCount(page)).toBeGreaterThan(0);
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#terrain-export-contours')]);
  expect(dl.suggestedFilename()).toMatch(/_contours_\d+m\.geojson$/);
  expect(errors).toEqual([]);
});

test('terrain: D∞ flow adds a wetness index layer', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await page.selectOption('#terrain-flow-method', 'dinf');
  await page.click('#terrain-flow');
  await expect(page.locator('.stat', { hasText: 'Median wetness index' })).toBeVisible();
  await page.click('[role="tab"]:has-text("Wetness (TWI)")');
  await expect(page.locator('figcaption .legend-labels')).toContainText('ln(a / tan β)');
  await expect(page.locator('img.raster-canvas')).toHaveAttribute('src', /wetness\.png/);
  await expect(page.locator('.report-card')).toContainText('Topographic wetness index');
  expect(errors).toEqual([]);
});

test('photos: EXIF location on the map and comparing two photos', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Space & aerial photos');
  // Draw a green-and-brown test image in the browser and encode it as JPEG.
  const b64 = await page.evaluate(() => {
    const c = document.createElement('canvas');
    c.width = 120;
    c.height = 80;
    const g = c.getContext('2d')!;
    g.fillStyle = '#3f8f3a';
    g.fillRect(0, 0, 120, 80);
    g.fillStyle = '#8a6d4b';
    g.fillRect(70, 0, 50, 80);
    return c.toDataURL('image/jpeg', 0.9).split(',')[1];
  });
  const jpeg = withExif(Buffer.from(b64, 'base64'), exifTiff({ make: 'TestCam', model: 'X1', dateTime: '2025:03:14 10:22:05', lat: 25.6742, lon: 94.1086, alt: 1490 }));
  await page.setInputFiles('#photo-file', { name: 'plot.jpg', mimeType: 'image/jpeg', buffer: jpeg });
  await expect(page.locator('#photo-exif')).toContainText('Location from EXIF');
  await expect(page.locator('#photo-exif')).toContainText('2025-03-14');
  await expect(page.locator('.report-card')).toContainText('GPS 25.674200, 94.108600');
  await expect.poll(() => resultFeatureCount(page)).toBe(1);
  const cover = await page.locator('.stat', { hasText: 'Vegetation cover' }).locator('.stat-value').innerText();
  expect(Number(cover.replace('%', ''))).toBeGreaterThan(40);

  await page.setInputFiles('#photo-compare', { name: 'later.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(b64, 'base64') });
  await expect(page.locator('#photo-compare-stats')).toContainText('0.0 pp');
  await expect(page.locator('.report-card')).toContainText('Compared with later.jpg');
  expect(errors).toEqual([]);
});

test('satellite: pixel inspector, stretch and a multi-date series', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Satellite imagery');
  await page.click('button.chip:has-text("Synthetic 4-band scene")');
  const preview = page.locator('.raster-grid img.raster-canvas');
  await expect(preview).toBeVisible();
  await preview.click({ position: { x: 20, y: 20 } });
  await expect(page.locator('#pixel-inspector')).toContainText('B4');
  await expect(page.locator('#pixel-inspector')).toContainText('25.');
  await page.locator('summary', { hasText: 'Band roles' }).click();
  await page.click('button:has-text("True colour")');
  await expect(page.locator('figcaption', { hasText: 'True colour' })).toContainText('2–98 %');
  await page.fill('#stretch-lo', '5');
  await page.fill('#stretch-hi', '95');
  await page.click('button:has-text("Apply stretch")');
  await expect(page.locator('figcaption', { hasText: 'True colour' })).toContainText('5–95 %');
  await expect(page.locator('#qa-band')).toBeVisible();

  await page.click('button:has-text("Try synthetic 6-date series")');
  await expect(page.locator('#stack-trend')).toContainText('decreasing');
  await expect(page.locator('.report-card')).toContainText('6 images, 2019-03-10 to 2024-03-11');
  expect(errors).toEqual([]);
});

test('series: per-pixel disturbance dates for a clearing front', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Satellite imagery');
  // The synthetic series clears 4 columns × 50 rows (200 px of 30 m) a year from the east edge. With two clear dates
  // needed on each side of a drop, the 2021, 2022 and 2023 fronts can be dated: 18 ha of grid each (54.03 ha of ground in all).
  await page.check('#stack-breaks');
  await page.click('button:has-text("Try synthetic 6-date series")');
  await expect(page.locator('#stack-breaks-table tbody tr')).toHaveCount(3);
  await expect(page.locator('#stack-breaks-table')).toContainText('2021-03-09');
  await expect(page.locator('#stack-breaks-total')).toContainText('54.03 ha');
  await expect(page.locator('.report-card')).toContainText('Disturbances (per pixel)');
  expect(errors).toEqual([]);
});

test('series: the seasonal model maps a clearing in monthly images from every season', async ({ page }) => {
  const errors = await start(page);
  // 36 monthly NDVI images (2019–2021), 20 × 20 px of 30 m, with an annual cycle of ± 0.15. The left half (200 px, 18 ha)
  // is cleared in July 2020; the right half stays forest, whose dry-season lows must not read as disturbances.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-seasonal-'));
  const out = execFileSync('python3', ['-c', `
import numpy as np, rasterio, os
from rasterio.transform import from_origin
rng = np.random.default_rng(3)
for m in range(36):
    year, month = 2019 + m // 12, m % 12 + 1
    t = year + (month - 0.5) / 12
    a = np.full((20, 20), 0.6 + 0.15 * np.cos(2 * np.pi * (t - 0.6)))
    if t >= 2020.5:
        a[:, :10] -= 0.3
    a = (a + rng.normal(0, 0.02, a.shape)).astype(np.float32)
    p = os.path.join(${JSON.stringify(dir)}, f"ndvi_{year}-{month:02d}-15.tif")
    with rasterio.open(p, 'w', driver='GTiff', width=20, height=20, count=1, dtype='float32', crs='EPSG:32646', transform=from_origin(600000, 2850000, 30, 30), nodata=float('nan')) as d:
        d.write(a, 1)
    print(p)
`]).toString().trim().split('\n');
  await openTool(page, 'Satellite imagery');
  await page.check('#stack-breaks');
  await page.selectOption('#stack-break-model', 'seasonal');
  await expect(page.locator('#stack-consecutive')).toHaveValue('3');
  await page.setInputFiles('#stack-files', out);
  await expect(page.locator('#stack-breaks-total')).toContainText('18.01 ha'); // 18 ha of UTM grid, as ground area
  await expect(page.locator('#stack-breaks-table')).toContainText('2020-07-15');
  await expect(page.locator('#stack-breaks-seasonal')).toContainText('Disturbed more than once: 0 ha');
  await expect(page.locator('.report-card')).toContainText('CCDC');
  await expect(page.locator('a, button', { hasText: 'number of disturbances' }).first()).toBeVisible();
  expect(errors).toEqual([]);
});

test('land cover: radar separates classes the optical bands cannot', async ({ page }) => {
  const errors = await start(page);
  // Forest and plantation with the same optical spectra but VH 6 dB apart (the API test checks the accuracies in detail).
  const dir = mkdtempSync(join(tmpdir(), 'terrax-fuse-'));
  const [opt, s1, train] = ['optical.tif', 's1.tif', 'train.geojson'].map(n => join(dir, n));
  execFileSync('python3', ['-c', `
import json, numpy as np, rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
rng = np.random.default_rng(12); E0, N0, n = 600000.0, 2850000.0, 120
pl = np.arange(n)[None, :].repeat(n, 0) >= n // 2
o = np.stack([v + rng.normal(0, s, (n, n)) for v, s in ((0.03, 0.004), (0.06, 0.006), (0.04, 0.005), (0.32, 0.02))]).astype(np.float32)
vh = np.where(pl, -20.0, -14.0) + rng.normal(0, 1, (n, n)); vv = vh + 7 + rng.normal(0, 0.8, (n, n))
for path, data in ((${JSON.stringify(opt)}, o), (${JSON.stringify(s1)}, np.stack([vv, vh]).astype(np.float32))):
    with rasterio.open(path, 'w', driver='GTiff', width=n, height=n, count=data.shape[0], dtype='float32', crs='EPSG:32646', transform=from_origin(E0, N0, 10, 10), nodata=float('nan')) as d:
        d.write(data)
t = Transformer.from_crs(32646, 4326, always_xy=True); feats = []
for k, (r0, c0) in enumerate([(10, 10), (60, 15), (95, 30), (10, 70), (55, 85), (95, 100)]):
    x0, y1 = E0 + c0 * 10, N0 - r0 * 10
    ring = [list(t.transform(x, y)) for x, y in [(x0, y1), (x0 + 150, y1), (x0 + 150, y1 - 150), (x0, y1 - 150), (x0, y1)]]
    feats.append({'type': 'Feature', 'properties': {'class': 'Forest' if k < 3 else 'Plantation'}, 'geometry': {'type': 'Polygon', 'coordinates': [ring]}})
json.dump({'type': 'FeatureCollection', 'features': feats}, open(${JSON.stringify(train)}, 'w'))
`]);
  await openTool(page, 'Land cover');
  await page.selectOption('#landcover-method', 'rf');
  // Dropped one after another without waiting: none of the uploads may cancel another.
  await page.setInputFiles('#landcover-file', opt);
  await page.setInputFiles('#landcover-radar', s1);
  await page.setInputFiles('#landcover-training', train);
  await expect(page.locator('#landcover-run')).toBeEnabled();
  await page.click('#landcover-run');
  await expect(page.locator('.stat', { hasText: 'Cross-validated by shape' })).toContainText('100.0 %');
  await expect(page.locator('.report-card')).toContainText('Radar features from s1.tif');
  expect(errors).toEqual([]);
});

test('land cover: random forest from training shapes, validation sample and accuracy', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Land cover');
  await page.selectOption('#landcover-method', 'rf');
  await page.click('button:has-text("Try synthetic scene")');
  await expect(page.locator('.stat', { hasText: 'Cross-validated by shape' })).toBeVisible();
  await expect(page.locator('#landcover-label-1')).toHaveValue('Built-up');
  await page.fill('#landcover-sample-total', '90');
  await page.fill('#landcover-sample-min', '20');
  await page.click('#landcover-sample');
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("Validation sample (CSV)")')]);
  const csv = await (await import('node:fs/promises')).readFile((await dl.path())!, 'utf8');
  // Label every point from the scene's true geometry (scripts/make_samples.py): river, town, forest.
  const [head, ...lines] = csv.trim().split(/\r?\n/); // RFC 4180 CSV ends lines with CRLF
  const cols = head.split(',');
  const at = (name: string) => cols.indexOf(name);
  const labelled = [head, ...lines.map(l => {
    const v = l.split(',');
    const x = Number(v[at('col')]) + 0.5, y = Number(v[at('row')]) + 0.5;
    v[at('reference')] = Math.abs(x - 60 - y * 0.2) < 4 ? 'Water' : (x - 200) ** 2 + (y - 40) ** 2 < 22 ** 2 ? 'Built-up' : 'Forest';
    return v.join(',');
  })].join('\n');
  expect(lines).toHaveLength(90);
  await page.setInputFiles('#landcover-reference', { name: 'labelled.csv', mimeType: 'text/csv', buffer: Buffer.from(labelled) });
  await expect(page.locator('#landcover-accuracy tbody tr')).toHaveCount(3);
  await expect(page.locator('.stat', { hasText: 'Overall accuracy' })).toContainText('%');
  await expect(page.locator('.report-card')).toContainText('Accuracy and area (stratified sample)');
  expect(errors).toEqual([]);
});

test('land cover: Classify stays clickable while the refresh after a rename runs', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Land cover');
  await page.click('button:has-text("Try synthetic scene")');
  await expect(page.locator('.tabular-view tbody tr')).toHaveCount(5);
  // Hold the refresh that a rename starts (its request carries the new name), so the click lands while it runs.
  let refreshing = false;
  await page.route('**/api/jobs', async route => {
    if (route.request().method() === 'POST' && (route.request().postData() ?? '').includes('River')) {
      refreshing = true;
      await new Promise(r => setTimeout(r, 2000));
    }
    await route.continue();
  });
  await page.fill('#landcover-label-1', 'River');
  await expect.poll(() => refreshing).toBe(true);
  // Before, the refresh disabled Classify, and a click at that moment was lost (the flaky test below).
  await page.fill('#landcover-k', '3');
  await expect(page.locator('#landcover-run')).toBeEnabled({ timeout: 300 });
  await page.click('#landcover-run');
  await expect(page.locator('.tabular-view tbody tr')).toHaveCount(3);
  await page.waitForTimeout(2500); // past the held refresh: it was replaced and does not bring back 5 classes
  await expect(page.locator('.tabular-view tbody tr')).toHaveCount(3);
  expect(errors).toEqual([]);
});

test('land cover: a run right after renaming a class is not replaced by the rename refresh', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Land cover');
  await page.click('button:has-text("Try synthetic scene")');
  await expect(page.locator('.tabular-view tbody tr')).toHaveCount(5);
  // Hold the 3-class job for 1.5 s, past the 800 ms refresh that a rename schedules: that refresh must not cancel it
  // and bring back 5 classes (it did, whenever the run fell inside its window: the flaky failure of the test below).
  await page.route('**/api/jobs', async route => {
    const body = route.request().postData() ?? '';
    if (route.request().method() === 'POST' && body.includes('"k":3')) await new Promise(r => setTimeout(r, 1500));
    await route.continue();
  });
  await page.fill('#landcover-label-1', 'River');
  await page.fill('#landcover-k', '3');
  await page.click('#landcover-run');
  await page.waitForTimeout(2500);
  await expect(page.locator('.tabular-view tbody tr')).toHaveCount(3);
  expect(errors).toEqual([]);
});

test('land cover: classify, rename a class and export', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Land cover');
  await page.click('button:has-text("Try synthetic scene")');
  await expect(page.locator('.tabular-view tbody tr')).toHaveCount(5);
  await expect(page.locator('#landcover-label-1')).toHaveValue('Water (suggested)');
  // Two clusters share the "Dense vegetation" suggestion: the class number keeps their names apart for validation.
  await expect(page.locator('#landcover-label-3')).toHaveValue('Dense vegetation (suggested, class 3)');
  await expect(page.locator('#landcover-label-4')).toHaveValue('Dense vegetation (suggested, class 4)');
  await expect(page.locator('#landcover-duplicate-names')).toHaveCount(0);
  await page.fill('#landcover-label-1', 'River');
  await expect(page.locator('.report-card table')).toContainText('River');
  await page.fill('#landcover-label-2', ' river ');
  await expect(page.locator('#landcover-duplicate-names')).toContainText('Classes 1 and 2 have the same name');
  await page.fill('#landcover-label-2', 'Bare');
  await expect(page.locator('#landcover-duplicate-names')).toHaveCount(0);
  await page.fill('#landcover-k', '3');
  await page.click('#landcover-run');
  await expect(page.locator('.tabular-view tbody tr')).toHaveCount(3);
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("Export class table")')]);
  expect(dl.suggestedFilename()).toBe('satellite_4band_synthetic_landcover_classes.csv');
  const [tif] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("Export class map (GeoTIFF)")')]);
  expect(tif.suggestedFilename()).toBe('satellite_4band_synthetic_landcover.tif');
  await expect.poll(() => resultLayerIds(page, ':image-r').then(ids => ids.length > 0)).toBe(true);
  expect(errors).toEqual([]);
});

test('radar: speckle-filtered Sentinel-1 pair maps the clearing', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Radar (Sentinel-1)');
  await page.click('button:has-text("Try synthetic pair")');
  await expect(page.locator('.stat', { hasText: 'VH decrease' })).toContainText('ha');
  const ha = Number((await page.locator('.stat', { hasText: 'VH decrease' }).locator('.stat-value').innerText()).split(' ')[0]);
  expect(ha).toBeGreaterThan(25);
  expect(ha).toBeLessThan(35); // the 600 m × 500 m clearing is 30 ha
  await expect(page.locator('#radar-vh')).toHaveValue('1');
  await expect(page.locator('.report-card')).toContainText('Lee (1980)');
  // Units: auto tells dB from linear power by the values (ASF file names would give the scale, amplitude included).
  await expect(page.locator('#radar-scale')).toHaveValue('auto');
  await expect(page.locator('.report-card')).toContainText('(from the values)');
  await page.click('[role="tab"]:has-text("False colour")');
  await expect(page.locator('img.raster-canvas')).toHaveAttribute('src', /composite\.png/);
  expect(errors).toEqual([]);
});

test('canopy: LiDAR point cloud gives height, cover and tree tops', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Canopy height');
  await page.click('button:has-text("Try synthetic LiDAR")');
  await expect(page.locator('.stat', { hasText: 'Tree tops' })).toContainText('25');
  await expect(page.locator('.stat', { hasText: 'Canopy cover' })).toContainText('%');
  await expect(page.locator('.report-card')).toContainText('Popescu & Wynne');
  await expect.poll(() => resultFeatureCount(page)).toBe(25);
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("Export canopy height model")')]);
  expect(dl.suggestedFilename()).toBe('chm.tif');
  expect(errors).toEqual([]);
});

test('canopy: field plots with biomass give a biomass and carbon estimate with an interval', async ({ page }) => {
  const errors = await start(page);
  // A 1 m CHM of 25 m stands and 30 plots of 25 m whose biomass follows AGB = 4.5 · TCH^1.3 (the API test checks the fit).
  const dir = mkdtempSync(join(tmpdir(), 'terrax-agb-'));
  const chm = join(dir, 'chm.tif');
  const plots = join(dir, 'plots.geojson');
  execFileSync('python3', ['-c', `
import json, numpy as np, rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
rng = np.random.default_rng(8); E0, N0, s, n = 600000.0, 2850000.0, 25, 12
h = rng.uniform(4, 30, (n, n)); c = np.maximum(np.kron(h, np.ones((s, s))) + rng.normal(0, 1, (n * s, n * s)), 0).astype(np.float32)
with rasterio.open(${JSON.stringify(chm)}, 'w', driver='GTiff', width=n * s, height=n * s, count=1, dtype='float32', crs='EPSG:32646', transform=from_origin(E0, N0, 1, 1), nodata=float('nan')) as d:
    d.write(c, 1)
t = Transformer.from_crs(32646, 4326, always_xy=True); feats = []
for k in rng.choice(n * n, 30, replace=False):
    i, j = divmod(int(k), n); x0, y1 = E0 + j * s, N0 - i * s
    ring = [list(t.transform(x, y)) for x, y in [(x0, y1), (x0 + s, y1), (x0 + s, y1 - s), (x0, y1 - s), (x0, y1)]]
    tch = float(c[i * s:(i + 1) * s, j * s:(j + 1) * s].mean())
    feats.append({'type': 'Feature', 'properties': {'agb': 4.5 * tch ** 1.3 * float(np.exp(rng.normal(0, 0.15)))}, 'geometry': {'type': 'Polygon', 'coordinates': [ring]}})
json.dump({'type': 'FeatureCollection', 'features': feats}, open(${JSON.stringify(plots)}, 'w'))
`]);
  await openTool(page, 'Canopy height');
  await page.selectOption('#canopy-source', 'chm');
  await expect(page.locator('#canopy-height-units')).toHaveValue('auto'); // the CRS's unit unless set
  await page.setInputFiles('#canopy-chm', chm);
  await page.setInputFiles('#canopy-plots', plots);
  await expect(page.locator('#canopy-agb-field')).toBeVisible();
  await page.click('#canopy-run');
  await expect(page.locator('.stat', { hasText: 'Above-ground biomass (30 plots)' })).toContainText('95 % CI');
  await expect(page.locator('.stat', { hasText: 'Carbon' })).toContainText('Mg CO₂e');
  await expect(page.locator('.report-card')).toContainText('Asner & Mascaro');
  await expect(page.locator('.report-card')).toContainText('Heights read as metres (the CRS is in metres)');
  expect(errors).toEqual([]);
});

test('forest loss: stratified sample gives the loss area with a confidence interval', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.result-block .stat-grid').first()).toContainText('Forest loss');
  await page.fill('#forest-sample-total', '120');
  await page.fill('#forest-sample-min', '25');
  await page.click('#forest-sample');
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("Validation sample (CSV)")')]);
  const csv = await (await import('node:fs/promises')).readFile((await dl.path())!, 'utf8');
  const [head, ...lines] = csv.trim().split(/\r?\n/);
  const cols = head.split(',');
  // The map is right except that two stable-forest points were in fact cleared.
  let missed = 0;
  const labelled = [head, ...lines.map(l => {
    const v = l.split(',');
    const map = v[cols.indexOf('map_class')];
    const ref = map === 'Stable forest' && missed < 2 ? (missed++, 'Forest loss') : map;
    v[cols.indexOf('reference')] = ref;
    return v.join(',');
  })].join('\n');
  expect(lines).toHaveLength(120);
  await page.setInputFiles('#forest-reference', { name: 'labelled.csv', mimeType: 'text/csv', buffer: Buffer.from(labelled) });
  const loss = page.locator('#forest-accuracy tbody tr', { hasText: 'Forest loss' });
  await expect(loss).toContainText('±');
  await expect(page.locator('.report-card')).toContainText('Accuracy and area (stratified sample)');
  expect(errors).toEqual([]);
});

test('forest loss: choosing the later image while the earlier one uploads keeps both uploads', async ({ page }) => {
  // The earlier sample with its western 40 % masked, so the result shows which earlier image was used.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-slots-'));
  const masked = join(dir, 'forest_ndvi_2016_masked.tif');
  execFileSync('python3', ['-c', `
import numpy as np, rasterio
with rasterio.open('../backend/data/samples/forest_ndvi_2016_synthetic.tif') as s:
    v = s.read(1).astype('float32'); prof = s.profile
v[:, : v.shape[1] * 2 // 5] = np.nan
prof.update(dtype='float32', count=1, nodata=float('nan'))
with rasterio.open(${JSON.stringify(masked)}, 'w', **prof) as d:
    d.write(v, 1)
`]);
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  const covered = page.locator('.result-block .stat', { hasText: 'Area with data on both dates' });
  await expect(covered).toContainText('100.0 % of');
  // Hold the first upload back, so the second starts while it is still going.
  let first = true;
  await page.route('**/api/files', async route => {
    if (first && route.request().method() === 'POST') {
      first = false;
      await new Promise(r => setTimeout(r, 1500));
    }
    await route.continue();
  });
  await page.setInputFiles('#forest-a', masked);
  await page.setInputFiles('#forest-b', '../backend/data/samples/forest_ndvi_2024_synthetic.tif');
  const go = page.locator('button.btn-primary:has-text("Estimate forest loss")');
  await expect(go).toBeEnabled();
  await go.click();
  // Before, the second upload cancelled the first without a word and the run used the old earlier image (100 %).
  await expect(covered).toContainText('60.0 % of');
  expect(errors).toEqual([]);
});

test('forest loss: images in between count a clearing that regrew before the later image', async ({ page }) => {
  // Forest everywhere; a 1 ha plot cut in 2019 and grown back by 2021, as in shifting cultivation.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-yearly-'));
  execFileSync('python3', ['-c', `
import numpy as np, rasterio
from rasterio.transform import from_origin
def write(name, v):
    with rasterio.open(${JSON.stringify(dir)} + '/' + name, 'w', driver='GTiff', width=60, height=60, count=1, dtype='float32',
                       crs='EPSG:32646', transform=from_origin(600000, 2850000, 10, 10)) as d:
        d.write(v.astype('float32'), 1)
base = np.full((60, 60), 0.8)
cut, regrowing, end = base.copy(), base.copy(), base.copy()
cut[10:20, 10:20] = 0.2
regrowing[10:20, 10:20] = 0.5
end[59, 59] = 0.79
regrowing[40:50, 10:20] = np.nan
end[40:50, 10:20] = 0.3
write('ndvi_2018-01-04.tif', base); write('ndvi_2019-01-24.tif', cut); write('ndvi_2020-01-14.tif', regrowing); write('ndvi_2021-01-03.tif', end)
`]);
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.setInputFiles('#forest-a', join(dir, 'ndvi_2018-01-04.tif'));
  await page.setInputFiles('#forest-b', join(dir, 'ndvi_2021-01-03.tif'));
  const go = page.locator('button.btn-primary:has-text("Estimate forest loss")');
  await expect(go).toBeEnabled();
  await go.click();
  const loss = page.locator('.result-block .stat', { hasText: 'Forest loss' });
  await expect(loss).toBeVisible();
  const twoDate = await loss.innerText();
  await expect(page.locator('#forest-loss-steps')).toHaveCount(0);
  // Given out of date order: TerraX orders them by the dates in their names.
  await page.setInputFiles('#forest-between', [join(dir, 'ndvi_2020-01-14.tif'), join(dir, 'ndvi_2019-01-24.tif')]);
  await expect(page.locator('#forest-between').locator('..')).toContainText('2 images in between');
  await go.click();
  const steps = page.locator('#forest-loss-steps tbody tr');
  await expect(steps).toHaveCount(3);
  await expect(steps.nth(0)).toContainText('ndvi_2018-01-04.tif');
  await expect(steps.nth(0)).toContainText('ndvi_2019-01-24.tif');
  // Cloud hid another plot in 2020, so its loss, first seen in 2021, may be from the step before.
  await expect(steps.nth(0).locator('td').nth(3)).toHaveText('—');
  await expect(steps.nth(1).locator('td').nth(4)).toHaveText('97.2 %');
  await expect(steps.nth(2).locator('td').nth(3)).toContainText('1 ha');
  await expect(loss).not.toHaveText(twoDate);
  await expect(page.locator('.result-block')).toContainText('from any image to the next one with data');
  // On by default: the cut is still 0.3 below the start a year later, so it lasted.
  await expect(page.locator('#forest-lasting')).toBeChecked();
  await expect(page.locator('.result-block')).toContainText('A drop counts only if it lasts');
  await page.uncheck('#forest-lasting');
  await go.click();
  await expect(page.locator('.result-block')).toContainText('Every drop counts');
  await page.click('#forest-between-clear');
  await expect(page.locator('#forest-between-clear')).toHaveCount(0);
  expect(errors).toEqual([]);
});
