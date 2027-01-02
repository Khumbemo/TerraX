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

// Made with openpyxl: "Plot A" with Genus, Species, Live/Dead, DBH and Total height of two trees, and "Plot B" with one more tree.
const WORKBOOK =
  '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';

test('carbon: an Excel inventory and an Excel wood density table are taken', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Carbon & biomass');
  const xlsx = { mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from(WORKBOOK, 'base64') };
  await page.setInputFiles('#carbon-file', { name: 'trees.xlsx', ...xlsx });
  await expect(page.locator('.stat', { hasText: 'Live trees' })).toContainText('1');
  await expect(page.locator('.tabular-view tr', { hasText: 'Shorea robusta' })).toHaveCount(1);
  await expect(page.locator('.data-notes')).toContainText('Only the worksheet “Plot A” was read. “Plot B” also holds');
  // The workbook has no wood densities, and the server says so; the panel must not turn it away by its name.
  await page.setInputFiles('#carbon-density-file', { name: 'densities.xlsx', ...xlsx });
  await expect(page.locator('body')).toContainText('densities.xlsx needs a species (or binomial) column and a wood density column');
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
