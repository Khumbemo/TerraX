import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test, type APIRequestContext } from '@playwright/test';
import { openTool, start } from './helpers';

// The TerraX server fetches Open-Meteo, NASA POWER and Earth Search itself (tested with
// pytest on recorded responses). Here the browser-facing /api/live endpoints and the
// Sentinel-2 job are mocked, and everything after them runs on the real API.
// Files are uploaded with page.request, which shares the page's cookies: uploads
// belong to the browser (guest or account) that made them.

// Requests from a page that a service worker controls bypass page.route, so the mocks above could be missed once the
// offline worker takes over; these tests do not need it (phase6.spec tests offline use).
test.use({ serviceWorkers: 'block' });

async function upload(request: APIRequestContext, name: string, body: Buffer, mimeType: string) {
  const r = await request.post('/api/files', { multipart: { file: { name, mimeType, buffer: body } } });
  expect(r.ok()).toBeTruthy();
  return r.json();
}

test('weather: fetched ERA5 daily data is analysed', async ({ page }) => {
  const errors = await start(page);
  const rows = ['date,precipitation_sum (mm),temperature_2m_mean (°C)'];
  for (let d = 0; d < 800; d++) {
    const t = new Date(Date.UTC(2022, 0, 1) + d * 86_400_000).toISOString().slice(0, 10);
    rows.push(`${t},${d % 3 ? 0 : 6.5},${(15 + 8 * Math.sin((d / 365) * 2 * Math.PI)).toFixed(2)}`);
  }
  const file = await upload(page.request, 'open-meteo_era5_25.674_94.108_2022-01-01_2024-03-10.csv', Buffer.from(rows.join('\n')), 'text/csv');
  let sent: Record<string, unknown> = {};
  await page.route('**/api/live/weather', async route => {
    sent = JSON.parse(route.request().postData() ?? '{}');
    await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ file, note: 'Open-Meteo Historical Weather API (ERA5/ERA5-Land reanalysis), grid cell centred near 25.680°, 94.100°.' }) });
  });
  await openTool(page, 'Weather & climate');
  await page.locator('summary', { hasText: 'Fetch data for a location' }).click();
  await page.click('#live-fetch');
  await expect(page.locator('.core-analysis-module')).toContainText('open-meteo_era5_25.674_94.108');
  expect(sent.vars).toEqual(['precipitation_sum', 'temperature_2m_mean']);
  expect(sent.source).toBe('open-meteo');
  await expect(page.locator('.data-notes')).toContainText('Open-Meteo Historical Weather API');
  await expect(page.locator('.report-card')).toContainText('Rainy days');
  await page.click('button[role=tab]:has-text("Anomalies")');
  await expect(page.locator('#seasonal-kendall')).toContainText('Seasonal Kendall');
  await page.click('button[role=tab]:has-text("Drought (SPI)")');
  await expect(page.locator('.notice')).toContainText('at least 10 years');
  expect(errors).toEqual([]);
});

test('weather: long monthly sample gives SPI and a seasonal trend', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Weather & climate');
  await page.click('button.chip:has-text("Monthly climate 1990–2024")');
  await expect(page.locator('#metric-select')).toBeVisible();
  await page.selectOption('#metric-select', 'temperature_c');
  // Monthly values over 35 years have a seasonal cycle: the headline trend is the Seasonal Kendall test.
  await expect(page.locator('#trend-method')).toHaveText('Trend (Seasonal Kendall)');
  await page.click('button[role=tab]:has-text("Anomalies")');
  await expect(page.locator('#seasonal-kendall')).toContainText('increasing trend');
  await page.selectOption('#metric-select', 'precipitation_mm');
  await page.click('button[role=tab]:has-text("Drought (SPI)")');
  await page.selectOption('#spi-scale', '6');
  await expect(page.locator('#spi-latest')).toContainText('SPI-6 =');
  await expect(page.locator('.report-card')).toContainText('SPI-12');
  expect(errors).toEqual([]);
});

test('satellite: a Sentinel-2 window loads as a masked NDVI layer', async ({ page }) => {
  const errors = await start(page);
  // A 5-band reflectance window as the server writes it (blue, green, red, NIR, SCL with clouds on the west half).
  const dir = mkdtempSync(join(tmpdir(), 'terrax-s2-'));
  const path = join(dir, 'S2B_46RFQ_20240301_0_L2A.tif');
  execFileSync('python3', ['-c', `
import numpy as np, rasterio
from rasterio.transform import from_origin
w = 300
b = [np.full((w, w), v, np.float32) for v in (0.03, 0.06, 0.04, 0.34)]
scl = np.where(np.arange(w)[None, :].repeat(w, 0) < w // 2, 9, 4).astype(np.float32)
with rasterio.open(${JSON.stringify(path)}, 'w', driver='GTiff', width=w, height=w, count=5, dtype='float32', crs='EPSG:32646', transform=from_origin(609000, 2842000, 10, 10), nodata=float('nan')) as d:
    for i, a in enumerate(b + [scl], 1):
        d.write(a, i)
`]);
  const file = await upload(page.request, 'S2B_46RFQ_20240301_0_L2A.tif', readFileSync(path), 'image/tiff');
  const item = { id: 'S2B_46RFQ_20240301_0_L2A', datetime: '2024-03-01T04:25:00Z', cloud: 4.1, epsg: 32646, assets: {}, processingBaseline: '05.10' };
  await page.route('**/api/live/sentinel/search', async route => {
    expect(JSON.parse(route.request().postData() ?? '{}').bbox).toHaveLength(4);
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [item] }) });
  });
  await page.route('**/api/jobs', async route => {
    const body = JSON.parse(route.request().postData() ?? '{}');
    if (route.request().method() !== 'POST' || body.tool !== 'sentinel') return route.fallback();
    await route.fulfill({
      status: 202,
      contentType: 'application/json',
      body: JSON.stringify({ id: '0'.repeat(32), tool: 'sentinel', state: 'done', progress: 1, message: 'Done', result: { file, notes: ['Reflectance = DN × scale + offset from the STAC raster:bands metadata.'] } }),
    });
  });
  await openTool(page, 'Satellite imagery');
  await page.locator('summary', { hasText: 'Search Sentinel-2 or Landsat scenes' }).click();
  await page.click('#s2-search');
  await expect(page.locator('td', { hasText: 'S2B_46RFQ_20240301_0_L2A' })).toBeVisible();
  await page.click('button:has-text("Load")');
  await expect(page.locator('.core-analysis-module')).toContainText('S2B_46RFQ_20240301_0_L2A.tif');
  // NDVI = (0.34 − 0.04) / (0.34 + 0.04) = 0.7895 on the clear half.
  await expect(page.locator('.report-card')).toContainText('0.7895');
  await expect(page.locator('.report-card')).toContainText('Quality mask from band 5');
  expect(errors).toEqual([]);
});

test('satellite: ticked Sentinel-2 scenes make a cloud-free composite, loaded without the SCL mask', async ({ page }) => {
  const errors = await start(page);
  // A composite as the server writes it: reflectance medians and, in band 5, 3 clear observations everywhere.
  // 3 is also SCL's "cloud shadow" code, so applying the scene mask to it would blank the whole image.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-s2c-'));
  const path = join(dir, 'S2_median_2024-01-05_2024-03-01.tif');
  execFileSync('python3', ['-c', `
import numpy as np, rasterio
from rasterio.transform import from_origin
w = 200
b = [np.full((w, w), v, np.float32) for v in (0.03, 0.06, 0.04, 0.34, 3)]
with rasterio.open(${JSON.stringify(path)}, 'w', driver='GTiff', width=w, height=w, count=5, dtype='float32', crs='EPSG:32646', transform=from_origin(609000, 2842000, 10, 10), nodata=float('nan')) as d:
    for i, a in enumerate(b, 1):
        d.write(a, i)
`]);
  const file = await upload(page.request, 'S2_median_2024-01-05_2024-03-01.tif', readFileSync(path), 'image/tiff');
  const items = ['2024-03-01', '2024-02-04', '2024-01-05'].map(d => ({ id: `S2B_46RFQ_${d.replace(/-/g, '')}_0_L2A`, datetime: `${d}T04:25:00Z`, cloud: 30, epsg: 32646, assets: {}, processingBaseline: '05.10' }));
  await page.route('**/api/live/sentinel/search', route => route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items }) }));
  const sent: { params: { items: { id: string }[] } }[] = [];
  await page.route('**/api/jobs', async route => {
    const body = JSON.parse(route.request().postData() ?? '{}');
    if (route.request().method() !== 'POST' || body.tool !== 'sentinel_composite') return route.fallback();
    sent.push(body);
    await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ id: '0'.repeat(32), tool: 'sentinel_composite', state: 'done', progress: 1, message: 'Done', result: { file, notes: ['Median composite of 2 Sentinel-2 L2A scenes.'] } }) });
  });
  await openTool(page, 'Satellite imagery');
  await page.locator('summary', { hasText: 'Search Sentinel-2 or Landsat scenes' }).click();
  await page.click('#s2-search');
  await expect(page.locator('#s2-composite')).toBeDisabled();
  await page.check(`input[aria-label="Combine ${items[0].id}"]`);
  await page.check(`input[aria-label="Combine ${items[2].id}"]`);
  await page.click('#s2-composite');
  await expect(page.locator('.core-analysis-module')).toContainText('S2_median_2024-01-05_2024-03-01.tif');
  expect(sent[0].params.items.map(i => i.id)).toEqual([items[0].id, items[2].id]);
  // Every pixel kept: NDVI = (0.34 − 0.04) / (0.34 + 0.04) = 0.7895, and no quality mask.
  await expect(page.locator('.report-card')).toContainText('0.7895');
  await expect(page.locator('.report-card')).not.toContainText('Quality mask from band 5');
  expect(errors).toEqual([]);
});

test('satellite: a Landsat scene loads with its SWIR bands and QA_PIXEL cloud mask', async ({ page }) => {
  const errors = await start(page);
  // A window as the server writes it: six reflectance bands and QA_PIXEL in band 7, cloud (bit 3) on the left half.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-ls-'));
  const path = join(dir, 'LC08_L2SP_135042_20240301_02_T1.tif');
  execFileSync('python3', ['-c', `
import numpy as np, rasterio
from rasterio.transform import from_origin
w = 100
b = [np.full((w, w), v, np.float32) for v in (0.02, 0.05, 0.04, 0.34, 0.15, 0.07)]
qa = np.where(np.arange(w)[None, :].repeat(w, 0) < w // 2, 8, 64).astype(np.float32)
with rasterio.open(${JSON.stringify(path)}, 'w', driver='GTiff', width=w, height=w, count=7, dtype='float32', crs='EPSG:32646', transform=from_origin(609000, 2842000, 30, 30), nodata=float('nan')) as d:
    for i, a in enumerate(b + [qa], 1):
        d.write(a, i)
`]);
  const file = await upload(page.request, 'LC08_L2SP_135042_20240301_02_T1.tif', readFileSync(path), 'image/tiff');
  const item = { id: 'LC08_L2SP_135042_20240301_02_T1', datetime: '2024-03-01T04:10:00Z', cloud: 8.2, epsg: 32646, assets: {}, processingBaseline: null, platform: 'landsat-8' };
  let searched = '';
  await page.route('**/api/live/landsat/search', async route => {
    searched = route.request().url();
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [item] }) });
  });
  await page.route('**/api/jobs', async route => {
    const body = JSON.parse(route.request().postData() ?? '{}');
    if (route.request().method() !== 'POST' || body.tool !== 'landsat') return route.fallback();
    await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ id: '0'.repeat(32), tool: 'landsat', state: 'done', progress: 1, message: 'Done', result: { file, notes: ['Landsat 8 Collection 2 Level-2 scene.'] } }) });
  });
  await openTool(page, 'Satellite imagery');
  await page.locator('summary', { hasText: 'Search Sentinel-2 or Landsat scenes' }).click();
  await page.click('#mission-landsat');
  await expect(page.locator('#s2-start')).toHaveAttribute('min', '1982-07-16');
  await page.click('#s2-search');
  expect(searched).toContain('/api/live/landsat/search');
  await expect(page.locator('td', { hasText: 'Landsat 8' })).toBeVisible();
  await page.click('button:has-text("Load")');
  await expect(page.locator('.core-analysis-module')).toContainText('LC08_L2SP_135042_20240301_02_T1.tif');
  // NDVI = (0.34 − 0.04) / (0.34 + 0.04) = 0.7895 on the clear half; the cloudy half is masked by QA_PIXEL.
  await expect(page.locator('.report-card')).toContainText('0.7895');
  await expect(page.locator('.report-card')).toContainText('Quality mask from band 7');
  expect(errors).toEqual([]);
});

test('radar: two searched Sentinel-1 dates give a change map', async ({ page }) => {
  const errors = await start(page);
  // Two VV/VH windows as the server writes them (γ⁰, linear power), the second with a 7 dB VH drop over 50 × 50 px.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-s1-'));
  const paths = ['a', 'b'].map(n => join(dir, `S1A_${n}.tif`));
  execFileSync('python3', ['-c', `
import numpy as np, rasterio
from rasterio.transform import from_origin
rng = np.random.default_rng(3)
for k, path in enumerate(${JSON.stringify(paths)}):
    vh = rng.gamma(4.4, 0.03 / 4.4, (200, 200)).astype(np.float32)
    if k:
        vh[50:100, 50:100] *= 0.2
    with rasterio.open(path, 'w', driver='GTiff', width=200, height=200, count=2, dtype='float32', crs='EPSG:32646', transform=from_origin(609000, 2842000, 10, 10), nodata=float('nan')) as d:
        d.write(vh * 5, 1); d.write(vh, 2); d.set_band_description(1, 'VV'); d.set_band_description(2, 'VH')
`]);
  const files = [await upload(page.request, 'S1A_a.tif', readFileSync(paths[0]), 'image/tiff'), await upload(page.request, 'S1A_b.tif', readFileSync(paths[1]), 'image/tiff')];
  const items = ['2024-03-03', '2024-01-03'].map(d => ({ id: `S1A_IW_${d}`, datetime: `${d}T23:41:00Z`, orbitState: 'descending', relativeOrbit: 77, platform: 'SENTINEL-1A', epsg: 32646, assets: {} }));
  await page.route('**/api/live/sentinel1/search', async route => {
    expect(JSON.parse(route.request().postData() ?? '{}').orbit).toBe('descending');
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items }) });
  });
  const loads: { inputs: Record<string, string> }[] = [];
  await page.route('**/api/jobs', async route => {
    const body = JSON.parse(route.request().postData() ?? '{}');
    if (route.request().method() !== 'POST' || body.tool !== 'sentinel1') return route.fallback();
    loads.push(body);
    const file = body.inputs.match ? files[1] : files[0];
    await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ id: '0'.repeat(32), tool: 'sentinel1', state: 'done', progress: 1, message: 'Done', result: { file, notes: ['Sentinel-1 RTC scene from the Microsoft Planetary Computer.'] } }) });
  });
  await openTool(page, 'Radar (Sentinel-1)');
  await page.locator('summary', { hasText: 'Search Sentinel-1 scenes' }).click();
  await page.selectOption('#s1-orbit', 'descending');
  await page.click('#s1-search');
  await page.locator('tr', { hasText: 'S1A_IW_2024-01-03' }).locator('button').click();
  await expect(page.locator('tr', { hasText: 'S1A_IW_2024-03-03' }).locator('button')).toHaveText('Load as second date');
  await page.locator('tr', { hasText: 'S1A_IW_2024-03-03' }).locator('button').click();
  await expect(page.locator('#radar-run')).toHaveText('Analyse change');
  expect(loads[0].inputs.match).toBeUndefined();
  expect(loads[1].inputs.match).toBe(files[0].id);
  await page.click('#radar-run');
  // 50 × 50 px at 10 m = 25 ha decrease.
  await expect(page.locator('.stat', { hasText: 'VH decrease' })).toContainText(/2[3-7]\.\d+ ha/);
  expect(errors).toEqual([]);
});

test('satellite → forest loss: two composites go straight into Forest loss, and each can be downloaded', async ({ page }) => {
  const errors = await start(page);
  // Two composites as the server writes them (blue, green, red, NIR, clear count): the later one has a 20 × 20 px clearing.
  const dir = mkdtempSync(join(tmpdir(), 'terrax-handoff-'));
  const names = ['S2_median_2021-01-05_2021-03-01.tif', 'S2_median_2024-01-05_2024-03-01.tif'];
  execFileSync('python3', ['-c', `
import numpy as np, rasterio, sys
from rasterio.transform import from_origin
w = 100
for k, path in enumerate(sys.argv[1:]):
    red, nir = np.full((w, w), 0.04, np.float32), np.full((w, w), 0.34, np.float32)
    if k == 1:
        red[40:60, 40:60], nir[40:60, 40:60] = 0.1, 0.15
    b = [np.full((w, w), 0.03, np.float32), np.full((w, w), 0.06, np.float32), red, nir, np.full((w, w), 3, np.float32)]
    with rasterio.open(path, 'w', driver='GTiff', width=w, height=w, count=5, dtype='float32', crs='EPSG:32646', transform=from_origin(609000, 2842000, 10, 10), nodata=float('nan')) as d:
        for i, a in enumerate(b, 1):
            d.write(a, i)
`, ...names.map(n => join(dir, n))]);
  const files: unknown[] = [];
  for (const n of names) files.push(await upload(page.request, n, readFileSync(join(dir, n)), 'image/tiff'));
  const items = ['2024-03-01', '2024-01-05'].map(d => ({ id: `S2B_46RFQ_${d.replace(/-/g, '')}_0_L2A`, datetime: `${d}T04:25:00Z`, cloud: 30, epsg: 32646, assets: {}, processingBaseline: '05.10' }));
  await page.route('**/api/live/sentinel/search', route => route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items }) }));
  let made = 0;
  await page.route('**/api/jobs', async route => {
    const body = JSON.parse(route.request().postData() ?? '{}');
    if (route.request().method() !== 'POST' || body.tool !== 'sentinel_composite') return route.fallback();
    const file = files[made++];
    await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ id: '0'.repeat(32), tool: 'sentinel_composite', state: 'done', progress: 1, message: 'Done', result: { file, notes: [] } }) });
  });
  await openTool(page, 'Satellite imagery');
  await page.locator('summary', { hasText: 'Search Sentinel-2 or Landsat scenes' }).click();
  await page.click('#s2-search');
  // One search: the list and its ticks stay after a composite. (Searching again clears the ticks when its answer arrives, which
  // could untick a box this test had just ticked.)
  for (const [i, slot] of (['a', 'b'] as const).entries()) {
    await page.check(`input[aria-label="Combine ${items[0].id}"]`);
    await page.check(`input[aria-label="Combine ${items[1].id}"]`);
    await expect(page.locator('#s2-composite')).toBeEnabled();
    await page.click('#s2-composite');
    await expect(page.locator('.dataset-strip')).toContainText(names[i]);
    // Sentinel-2 composites have no SWIR2, so only Forest loss (NDVI change) is offered, not burn severity.
    await expect(page.locator('#handoff-burn-a')).toHaveCount(0);
    await page.click(`#handoff-ndvi-${slot}`);
  }
  const href = (await page.locator('#satellite-download').getAttribute('href'))!;
  const tif = await page.request.get(href);
  expect(tif.status()).toBe(200);
  expect((await tif.body()).length).toBe(readFileSync(join(dir, names[1])).length);
  await page.click('#handoff-open');
  await expect(page.locator('.tool-title, h2', { hasText: 'Forest loss' }).first()).toBeVisible();
  await expect(page.locator('#forest-a').locator('..')).toContainText(names[0]);
  await page.click('button.btn-primary:has-text("Estimate forest loss")');
  // 400 px of 10 m: 4 ha of UTM grid lost (NDVI 0.79 → 0.2), 4.002 ha of ground there.
  await expect(page.locator('.result-block .stat', { hasText: 'Forest loss' }).first()).toContainText('4.002 ha');
  await expect(page.locator('.report-card')).toContainText('NDVI from band 4 (NIR) and band 3 (red)');
  expect(errors).toEqual([]);
});
