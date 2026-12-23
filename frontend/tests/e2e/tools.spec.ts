import { execFileSync } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { geotiffU16 } from '../fixtures/geotiff-builder';
import { backToTools, chat, closeLayers, mapState, openLayers, openTool, resultLayerIds, shapefileZip, start } from './helpers';

test('tool hub lists every tool', async ({ page }) => {
  const errors = await start(page);
  await expect(page.locator('.tool-card')).toHaveCount(await page.locator('.tool-card').count());
  for (const name of ['Forest loss', 'Carbon & biomass', 'Land survey', 'Residential plot', 'Weather & climate', 'Satellite imagery', 'Land cover', 'Radar (Sentinel-1)', 'Canopy height', 'Terrain', 'Space & aerial photos']) {
    await expect(page.locator(`.tool-card[data-name="${name}"]`)).toBeVisible();
  }
  expect(errors).toEqual([]);
});

test('forest loss: synthetic sample gives areas and a report', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  // Signed (?t=…), so tiles also load where cookies are not sent. Tiles load from the first view, so listen from the start.
  const tilesLoaded: string[] = [];
  page.on('response', r => {
    if (/\/tiles\/change\/\d+\/\d+\/\d+\.png\?t=\d+\.[\w-]+$/.test(r.url()) && r.status() === 200) tilesLoaded.push(r.url());
  });
  await page.click('button:has-text("Try synthetic sample")');
  const stats = page.locator('.result-block .stat-grid').first();
  await expect(stats).toContainText('Forest loss');
  await expect(stats).toContainText('ha');
  await expect(page.locator('.report-card')).toContainText('Method and limits');
  // The map draws the class grid as tiles reprojected on the server (from zoom 0), showing only change, with the loss
  // patches outlined. The map adds the source on its next render, after the report appears, so wait for it.
  const readTiles = () => mapState<{ type: string; min: number; max: number } | null>(page, `m => { const id = Object.keys(m.getStyle()?.sources ?? {}).find(k => k.startsWith('tx-res:') && k.endsWith(':image')); const s = id && m.getSource(id); return s ? { type: s.type, min: s.minzoom, max: s.maxzoom } : null; }`);
  if (process.env.TERRAX_URL) {
    await page.waitForTimeout(2000);
    test.skip((await readTiles())?.type !== 'raster', 'the deployment under test makes tiles only for large grids');
  }
  await expect.poll(readTiles).toMatchObject({ type: 'raster', min: 0 });
  await expect.poll(() => resultLayerIds(page, ':image-outline-line').then(ids => ids.length > 0)).toBe(true);
  await expect(page.locator('#map-cell-size')).toHaveText('Result cells: 30 m');
  await openLayers(page);
  const legend = page.locator('#map-layers-panel .map-legend');
  await expect(legend).toContainText('Forest loss');
  await expect(legend).toContainText('Patch outline');
  await expect(legend).not.toContainText('Stable forest');
  await closeLayers(page);
  await expect.poll(() => tilesLoaded.length).toBeGreaterThan(0);
  expect(errors).toEqual([]);
});

test('forest loss: CO₂ emissions from a biomass value', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Forest loss');
  await page.click('summary:has-text("CO₂ emissions")');
  await page.check('#emissions-on');
  // Without biomass the run is refused with the reason.
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.toast')).toContainText('above-ground biomass');
  await page.fill('#emissions-agb', '250');
  await page.fill('#emissions-agb-ci', '50');
  await page.selectOption('#emissions-zone', 'trop-moist');
  await page.click('button:has-text("Try synthetic sample")');
  // 184.15 ha (184.05 ha of UTM grid on the ground) × 250 t/ha × (1 + 0.24) × 0.47 × 44/12 = 98,376.7 t CO₂, ± about 20 % from the biomass.
  const panel = page.locator('#forest-emissions');
  await expect(panel.locator('.stat', { hasText: 'CO₂ emitted' })).toContainText('98,376.7 t');
  await expect(panel.locator('.stat', { hasText: '95 % interval' })).toContainText('–');
  await expect(panel).toContainText('root-to-shoot 0.240');
  await expect(page.locator('.report-card')).toContainText('CO₂ emissions from forest loss');
  // Burn severity has no emissions settings: fire emissions need combustion factors.
  await page.click('button[role="radio"]:has-text("Burn severity")');
  await expect(page.locator('summary:has-text("CO₂ emissions")')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('carbon: inventory sample, settings and a generic CSV', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Carbon & biomass');
  await page.click('button:has-text("Try synthetic inventory")');
  const agb = page.locator('.stat', { hasText: 'Above-ground biomass' }).locator('.stat-value');
  await expect(agb).toContainText('t/ha');
  const before = await agb.innerText();
  await expect(page.locator('.report-card')).toContainText('Chave et al. (2014)');
  await expect(page.locator('.data-notes')).toContainText('dead stems');
  // Denser wood → more biomass.
  await page.fill('#carbon-density', '0.8');
  await expect(agb).not.toHaveText(before);
  const n = (s: string) => Number(s.replace(/,/g, '').match(/[\d.]+/)![0]);
  expect(n(await agb.innerText())).toBeGreaterThan(n(before));
  // The interval with the biomass equation's own error, and a wood density table: species, then genus mean.
  await expect(page.locator('#carbon-total-ci')).toContainText('With the biomass equation’s own error as well');
  const table = 'Binomial,Wood density (g/cm^3)\nMacaranga denticulata,0.3\nQuercus griffithii,0.8\n';
  await page.setInputFiles('#carbon-density-file', { name: 'densities.csv', mimeType: 'text/csv', buffer: Buffer.from(table) });
  const row = (sp: string) => page.locator('tr', { hasText: sp }).first();
  await expect(row('Macaranga denticulata')).toContainText('0.3');
  await expect(row('Quercus serrata')).toContainText('0.8†');
  await expect(page.locator('.report-card')).toContainText('Wood density from densities.csv (2 species)');
  // An invalid value is flagged and ignored.
  await page.fill('#carbon-density', '9');
  await expect(page.locator('#carbon-density')).toHaveAttribute('aria-invalid', 'true');
  const csv = 'Species,GBH\nSchima wallichii,94.2478\nSchima wallichii,62.83\n';
  await page.setInputFiles('#carbon-file', { name: 'girths.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) });
  await expect(page.locator('.stat', { hasText: 'Live trees' })).toContainText('2');
  await page.fill('#carbon-area', '100');
  await expect(agb).toContainText('t/ha');
  // A semicolon file with decimal commas, in inches: read, and the conversion is named in the report.
  const inches = 'Species;DBH (in)\nSchima wallichii;11,8\n';
  await page.setInputFiles('#carbon-file', { name: 'inches.csv', mimeType: 'text/csv', buffer: Buffer.from(inches) });
  await expect(page.locator('.report-card')).toContainText('was read as inches and converted to cm');
  expect(errors).toEqual([]);
});

test('land survey: sample, KML, KMZ, GPX, shapefile and a broken zip', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Land survey');
  await page.click('button:has-text("Try sample plot")');
  await expect(page.locator('.feature-card').first()).toContainText('ha');
  const kml = '<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>KML field</name><Polygon><outerBoundaryIs><LinearRing><coordinates>94.10,25.67,0 94.11,25.67,0 94.11,25.68,0 94.10,25.68,0 94.10,25.67,0</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark></Document></kml>';
  await page.setInputFiles('#survey-file', { name: 'field.kml', mimeType: 'application/vnd.google-earth.kml+xml', buffer: Buffer.from(kml) });
  await expect(page.locator('.feature-card h3').first()).toHaveText('KML field');
  await expect(page.locator('.feature-card').first()).toContainText('111.2');
  // The same kind of plot as Google Earth saves it: doc.kml inside a zip.
  const kmz = 'UEsDBBQAAAAIAAAAIQBRerQblgAAAPwAAAAHAAAAZG9jLmttbGWPzwqCQBCHX0U8xw5JZcU0h25BB+kNFl1M3J2R3RXz7SsPsuDtO3z8/mDvbPZxlsMtf8c4XAGmaVIyGG67oNhE+BlQqCInrKyujdO+J2TtDFVWIsKCWImdW2FCGaPxdxm50X5+BMJnx0b7V8ctYS3im451NIEuB7XfFUd1KrMVzwtuOVFKhDQFIc2HTTuswyCZ/z9FX1BLAQIUAxQAAAAIAAAAIQBRerQblgAAAPwAAAAHAAAAAAAAAAAAAACAAQAAAABkb2Mua21sUEsFBgAAAAABAAEANQAAALsAAAAAAA==';
  await page.setInputFiles('#survey-file', { name: 'plot.kmz', mimeType: 'application/vnd.google-earth.kmz', buffer: Buffer.from(kmz, 'base64') });
  await expect(page.locator('.feature-card h3').first()).toHaveText('Plot');
  await expect(page.locator('.feature-card').first()).toContainText('111.2');
  const gpx = '<?xml version="1.0"?><gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>Walk</name><trkseg><trkpt lat="25.670" lon="94.100"><ele>1400</ele></trkpt><trkpt lat="25.671" lon="94.101"><ele>1410</ele></trkpt><trkpt lat="25.672" lon="94.101"><ele>1425</ele></trkpt></trkseg></trk></gpx>';
  await page.setInputFiles('#survey-file', { name: 'walk.gpx', mimeType: 'application/gpx+xml', buffer: Buffer.from(gpx) });
  await expect(page.locator('.feature-card').first()).toContainText('1,400 m – 1,425 m');
  await page.setInputFiles('#survey-file', { name: 'plot.zip', mimeType: 'application/zip', buffer: shapefileZip() });
  await expect(page.locator('.feature-card h3').first()).toHaveText('Shapefile plot');
  await expect(page.locator('.feature-card').first()).toContainText('111.22 ha');
  await page.setInputFiles('#survey-file', { name: 'broken.zip', mimeType: 'application/zip', buffer: Buffer.from('PK not a zip') });
  await expect(page.locator('.toast-error')).toContainText('not a valid zip');
  // Eastings/northings need their coordinate system; with it, the boundary is measured and its location named.
  const en = 'Easting;Northing\n410000,0;2840000,0\n410100,0;2840000,0\n410100,0;2840100,0\n410000,0;2840100,0\n';
  await page.setInputFiles('#survey-file', { name: 'total-station.csv', mimeType: 'text/csv', buffer: Buffer.from(en) });
  await expect(page.locator('.toast-error').last()).toContainText('UTM zone such as 46N');
  await page.fill('#survey-crs', '46N');
  await page.setInputFiles('#survey-file', { name: 'total-station.csv', mimeType: 'text/csv', buffer: Buffer.from(en) });
  await expect(page.locator('.feature-card h3').first()).toHaveText('total-station');
  await expect(page.locator('.feature-card').first()).toContainText('1.0006 ha');
  await expect(page.locator('.feature-near').first()).toContainText('Location:');
  // A bearing–distance traverse (quadrant bearings), the last leg 0.1 m short: refused without a start point, then its closure.
  const trav = 'Leg,Bearing,Distance\n1,N 0 E,100\n2,S 90 E,100\n3,S 0 W,100\n4,N 90 W,99.9\n';
  await page.setInputFiles('#survey-file', { name: 'traverse.csv', mimeType: 'text/csv', buffer: Buffer.from(trav) });
  await expect(page.locator('.toast-error').last()).toContainText('start point as latitude, longitude');
  await page.fill('#survey-start', '25.67, 94.1');
  await page.setInputFiles('#survey-file', { name: 'traverse.csv', mimeType: 'text/csv', buffer: Buffer.from(trav) });
  await expect(page.locator('#survey-traverse')).toContainText('0.1 m towards 90.0°');
  await expect(page.locator('#survey-traverse')).toContainText('1 : 3,999');
  await expect(page.locator('.report-card')).toContainText('Bowditch');
  expect(errors).toEqual([]);
});

test('weather: rainfall sample shows IMD indices and trend', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Weather & climate');
  await page.click('button.chip:has-text("Rainfall")');
  await expect(page.locator('.core-analysis-module')).toContainText('Analysis · precipitation_data.csv');
  await expect(page.locator('.report-card')).toContainText('Rainy days');
  await page.click('button[role=tab]:has-text("Classes")');
  await expect(page.locator('.classes-view')).toContainText('India Meteorological Department');
  expect(errors).toEqual([]);
});

test('satellite: indices and composites', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Satellite imagery');
  await page.click('button.chip:has-text("Synthetic 4-band")');
  await expect(page.locator('.core-analysis-module')).toContainText('satellite_4band_synthetic.tif');
  await page.locator('.band-setup summary').click();
  await page.selectOption('#raster-index', 'ndwi');
  await page.click('button:has-text("Compute NDWI")');
  await expect(page.locator('.legend-labels').first()).toContainText('NDWI');
  await page.click('button:has-text("False colour")');
  await expect(page.locator('figcaption', { hasText: 'False colour' })).toBeVisible();
  await page.selectOption('#raster-index', 'evi');
  await page.click('button:has-text("Compute EVI")');
  await expect(page.locator('.hint-list').last()).toContainText('10,000');
  expect(errors).toEqual([]);
});

test('satellite: raw Landsat band files are converted to reflectance and stacked', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Satellite imagery');
  await page.click('summary:has-text("Open a raw Sentinel-2 or Landsat download")');
  await expect(page.locator('.live-panel').last()).toContainText('Search Sentinel-2 or Landsat scenes');
  // Landsat 9 Collection 2 Level-2: DN = (reflectance + 0.2) / 0.0000275; the first row is fill (DN 0, QA_PIXEL 1).
  // Red 0.05 and NIR 0.30 give NDVI 0.25 / 0.35 = 0.7143; on the raw numbers it would be 0.333.
  const pid = 'LC09_L2SP_137042_20240110_20240111_02_T1';
  const grid = (v: number, fill = 0) => Array.from({ length: 20 }, (_, r) => Array.from({ length: 20 }, () => (r === 0 ? fill : v)));
  const dn = (rho: number) => Math.round((rho + 0.2) / 0.0000275);
  const at = { epsg: 32646, left: 600000, top: 2850000, res: 30 };
  const files = [
    ...Object.entries({ B2: 0.03, B3: 0.06, B4: 0.05, B5: 0.3 }).map(([b, rho]) => ({ name: `${pid}_SR_${b}.TIF`, mimeType: 'image/tiff', buffer: geotiffU16(grid(dn(rho)), at) })),
    { name: `${pid}_QA_PIXEL.TIF`, mimeType: 'image/tiff', buffer: geotiffU16(grid(21824, 1), at) },
  ];
  await page.setInputFiles('#raw-product-file', files);
  await expect(page.locator('.toast')).toContainText(`Loaded ${pid}.tif`);
  const stats = page.locator('.core-analysis-module');
  await expect(stats.locator('dt:has-text("Mean ± SD") + dd')).toHaveText('0.7143 ± 0');
  await expect(stats).toContainText('380 of 400');
  await expect(stats.locator('.hint-list')).toContainText('USGS Landsat Collection 2 Level-2 scale factor');
  // Files that are not a product are refused with what to upload.
  await page.setInputFiles('#raw-product-file', { name: 'notes.tif', mimeType: 'image/tiff', buffer: geotiffU16(grid(5), at) });
  await expect(page.locator('.toast').last()).toContainText('No Sentinel-2 L2A or Landsat');
  expect(errors).toEqual([]);
});

test('terrain and photo samples', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.result-block .stat-grid').first()).toContainText('Relief');
  await page.click('button[role=tab]:has-text("Slope classes")');
  // Slope and hillshade as GeoTIFFs for QGIS or ArcGIS.
  const [slope] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("Export slope (GeoTIFF, degrees)")')]);
  expect(slope.suggestedFilename()).toBe('slope_deg.tif');
  await backToTools(page);
  await openTool(page, 'Space & aerial photos');
  await page.click('button:has-text("Try synthetic photo")');
  await expect(page.locator('.result-block .stat-grid').first()).toContainText('Vegetation cover');
  await page.check('#photo-mask');
  await expect(page.locator('#photo-other-warning')).toHaveCount(0);
  // A photo that is all leaves: Otsu still splits it in two, so the app must say the cover may be near 100 %.
  const leaves = join(mkdtempSync(join(tmpdir(), 'terrax-photo-')), 'leaves.png');
  execFileSync('python3', ['-c', `
import numpy as np
from PIL import Image
a = np.zeros((120, 120, 3)) + (60, 120, 40) + np.random.default_rng(1).normal(0, 8, (120, 120, 3))
Image.fromarray(np.clip(a, 0, 255).astype('uint8')).save(${JSON.stringify(leaves)})
`]);
  await page.setInputFiles('#photo-compare', leaves);
  await expect(page.locator('#photo-other-warning')).toContainText('leaves.png: Warning: the pixels below the threshold');
  await expect(page.locator('#photo-other-warning')).toContainText('near 100 %');
  expect(errors).toEqual([]);
});

test('reports: save and reopen', async ({ page }) => {
  await start(page);
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await page.click('button:has-text("Save to Reports")');
  await page.click('nav button:has-text("Reports")');
  await expect(page.getByText('Saved reports (1)')).toBeVisible();
});

test('offline assistant holds a conversation', async ({ page }) => {
  await start(page, 'Asha');
  expect(await chat(page, 'guide-chat', 'hi')).toMatch(/Asha/);
  expect(await chat(page, 'guide-chat', 'how do i calcualte forest los')).toContain('Forest loss');
  expect(await chat(page, 'guide-chat', 'yes')).toContain('same season');
  expect(await chat(page, 'guide-chat', 'convert 3 acres to hectares')).toContain('1.21406 ha');
  // The guide opened full screen when typed into; Esc closes it and keeps the conversation.
  await expect(page.locator('#guide-chat-full')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('#guide-chat-full')).toHaveCount(0);
  await expect(page.locator('#guide-chat')).toContainText('1.21406 ha');
  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.result-block')).toBeVisible();
  expect(await chat(page, 'dataset-chat', 'how much forest was lost?')).toMatch(/Forest loss.*ha/);
});

test('the Assistant button shows only when the OS Guide box is out of sight; portals say they are external', async ({ page }) => {
  const errors = await start(page);
  // Wide home page: the OS Guide box is on the right, so no duplicate button.
  await expect(page.locator('#guide-chat')).toBeVisible();
  await expect(page.locator('#nav-assistant')).toBeHidden();
  await expect(page.locator('.link-dock')).toContainText('not affiliated with or endorsed by them');
  // Inside a tool the side panels step aside, and the button opens the guide.
  await openTool(page, 'Terrain');
  await expect(page.locator('#guide-chat')).toBeHidden();
  await page.click('#nav-assistant');
  await expect(page.locator('#guide-chat-full')).toBeVisible();
  await page.keyboard.press('Escape');
  await page.click('button:has-text("← All tools")');
  await expect(page.locator('#nav-assistant')).toBeHidden();
  // On a narrower screen the guide sits at the bottom of the page, so the button is offered again.
  await page.setViewportSize({ width: 1000, height: 800 });
  await expect(page.locator('#nav-assistant')).toBeVisible();
  expect(errors).toEqual([]);
});

test('planetary telemetry: Earth and Moon, Earth around the Sun and the solar system, with a time-lapse', async ({ page }) => {
  const errors = await start(page);
  await page.selectOption('#telemetry-view', 'moon');
  await expect(page.locator('#sky-readings')).toContainText('Phase');
  await expect(page.locator('#sky-readings')).toContainText('Next moonrise');
  await expect(page.locator('.telemetry-panel')).toContainText('Moon turns once in');
  await page.click('#sky-play');
  await expect(page.locator('#sky-when')).toContainText('Time-lapse');
  await page.click('#sky-play');
  await expect(page.locator('#sky-when')).toContainText('Now');
  await page.selectOption('#telemetry-view', 'orbit');
  await expect(page.locator('.telemetry-panel')).toContainText('Perihelion (closest)');
  await expect(page.locator('.telemetry-panel')).toContainText('solstice');
  await page.selectOption('#telemetry-view', 'system');
  await expect(page.locator('.planet-row')).toHaveCount(9); // eight planets and Pluto
  await page.locator('.planet-row summary', { hasText: 'Venus' }).click();
  await expect(page.locator('.planet-row', { hasText: 'Venus' })).toContainText('(backwards)'); // retrograde (NASA)
  await expect(page.locator('#sky-sources a')).toHaveAttribute('href', 'https://nssdc.gsfc.nasa.gov/planetary/factsheet/');
  // The choice is kept, and also offered in Settings.
  await page.reload();
  await expect(page.locator('#telemetry-view')).toHaveValue('system');
  await page.click('#nav-settings');
  await expect(page.locator('#pref-telemetry')).toHaveValue('system');
  await page.selectOption('#pref-telemetry', 'earth');
  await page.keyboard.press('Escape');
  await expect(page.locator('canvas.globe').first()).toBeVisible();
  expect(errors).toEqual([]);
});

test('a clean home page: no hub heading, a chat without title or full-screen button that opens when pressed; table tools have no map', async ({ page }) => {
  const errors = await start(page);
  await expect(page.locator('.tool-card').first()).toBeVisible();
  await expect(page.locator('.tool-hub')).not.toContainText('Choose an analysis');
  await expect(page.locator('.tool-hub h2')).toHaveCount(0);
  const guide = page.locator('#guide-chat');
  await expect(guide).toBeVisible();
  await expect(guide).not.toContainText('OS Guide');
  await expect(guide).not.toContainText('Full screen');
  await expect(guide.locator('.pulse-dot')).toHaveCount(0);
  // Pressing the chat opens it over the screen; the ✕ closes it.
  await guide.locator('.chat-history').click();
  await expect(page.locator('#guide-chat-full')).toBeVisible();
  await page.click('#guide-chat-close');
  await expect(page.locator('#guide-chat-full')).toHaveCount(0);

  for (const [name, sample] of [['Carbon & biomass', 'Try synthetic inventory'], ['Weather & climate', 'Monthly climate 1990–2024']] as const) {
    await openTool(page, name);
    await expect(page.locator('.map-container')).toHaveCount(0);
    const ws = (await page.locator('.tool-workspace').boundingBox())!;
    expect(ws.width).toBeGreaterThan(1100);
    await page.locator('button', { hasText: sample }).first().click();
    await expect(page.locator('.report-card')).toBeVisible();
    await expect(page.locator('.map-container')).toHaveCount(0);
    await backToTools(page);
  }
  // Tools that work on places keep their map.
  await openTool(page, 'Terrain');
  await expect(page.locator('.map-container')).toHaveCount(1);
  expect(errors).toEqual([]);
});

test('start screen: short, with privacy details on request and an accurate AI note', async ({ page }) => {
  await page.goto('/');
  const gate = page.locator('.login-panel');
  await expect(gate.locator('.brand-title')).toHaveText('TerraX');
  await expect(gate).toContainText('Your files are analysed on this server, and only you can see them.');
  await expect(page.locator('#gate-privacy-text')).toHaveCount(0);
  await page.click('#gate-privacy');
  const details = page.locator('#gate-privacy-text');
  await expect(details).toContainText('72 hours by default');
  await expect(details).toContainText('the AI provider of the key in use: yours from Settings, or the server’s own');
  await expect(gate).not.toContainText('Gemini');
  // German: the same details, translated, with the German name of Settings filled in.
  await page.selectOption('#gate-lang', 'de');
  await expect(details).toContainText('Ihres Schlüssels aus „Einstellungen“');
  await page.selectOption('#gate-lang', 'en');
  await page.click('button:has-text("Start session")');
  await expect(page.locator('.tool-card').first()).toBeVisible();
});

test('a tool that cannot load leaves the rest of TerraX working', async ({ browser }) => {
  // Without the service worker, which would serve its own copy of the file.
  const page = await (await browser.newContext({ serviceWorkers: 'block' })).newPage();
  await start(page);
  await page.route(/assets\/TerrainTool-[\w-]+\.js/, r => r.abort());
  await page.locator('.tool-card[data-name="Terrain"]').click();
  // The page reloads once by itself, in case it was from an older release; then the tool says that it failed.
  await expect(page.locator('.error-panel h2')).toHaveText('Terrain could not load');
  await page.locator('nav button', { hasText: 'Tools' }).first().click();
  await openTool(page, 'Land survey');
  await expect(page.locator('#survey-file')).toBeAttached();
});
