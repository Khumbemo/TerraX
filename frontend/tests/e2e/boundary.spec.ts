import { expect, test } from '@playwright/test';
import { backToTools, holdJobs, openLayers, openMap, mapState, openTool, start } from './helpers';

// holdJobs answers for the server; requests of a page that a service worker controls can pass it by.
test.use({ serviceWorkers: 'block' });

test('analysis boundary clips the forest analysis and can be cleared', async ({ page }) => {
  const errors = await start(page);

  await openTool(page, 'Forest loss');
  await page.click('button:has-text("Try synthetic sample")');
  const lossStat = page.locator('.stat', { hasText: 'Forest loss' }).locator('.stat-value');
  await expect(lossStat).toContainText('ha');
  const fullLoss = await lossStat.innerText();
  await backToTools(page);

  await openTool(page, 'Land survey');
  await page.click('button:has-text("Try sample plot")');
  await page.click('#use-boundary');
  await expect(page.locator('.boundary-banner')).toContainText('Sample plot A');
  await expect(page.locator('#use-boundary')).toHaveText('Is the analysis boundary');
  await backToTools(page);

  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.report-card')).toContainText('Limited to the analysis boundary');
  await backToTools(page);
  await openTool(page, 'Satellite imagery');
  await page.click('button.chip:has-text("Synthetic 4-band scene")');
  await expect(page.locator('.report-card')).toContainText('Limited to the analysis boundary');
  await backToTools(page);

  await openTool(page, 'Forest loss');
  await expect(page.locator('.boundary-banner')).toContainText('Only pixels inside it are analysed');
  await page.click('button:has-text("Try synthetic sample")');
  await expect(page.locator('.report-card')).toContainText('Limited to the analysis boundary');
  const clippedLoss = await lossStat.innerText();
  expect(clippedLoss).not.toEqual(fullLoss);
  const ha = (s: string) => Number(s.replace(/,/g, '').match(/([\d.]+) ha/)![1]);
  expect(ha(clippedLoss)).toBeGreaterThan(0);
  expect(ha(clippedLoss)).toBeLessThan(ha(fullLoss));

  // Clearing the boundary re-runs the analysis over the whole image.
  await page.click('#boundary-clear');
  await expect(page.locator('.boundary-banner')).toHaveCount(0);
  await expect(lossStat).toHaveText(fullLoss);
  await expect(page.locator('.report-card')).not.toContainText('Limited to the analysis boundary');
  expect(errors).toEqual([]);
});

test('a boundary left on from another tool is named when it leaves too little to analyse', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Residential plot');
  await page.click('button:has-text("Try synthetic plot")');
  await expect(page.locator('.boundary-banner')).toContainText('plot_boundary_synthetic.geojson');
  await backToTools(page);

  // Terrain runs as soon as it has a file: the reason stays in the panel after the short notice has gone.
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  const problem = page.locator('.tool-workspace .form-error');
  await expect(problem).toContainText('“plot_boundary_synthetic.geojson” covers 1 pixel of terrain_dem_synthetic.tif');
  await expect(problem).toContainText('Clear the boundary');
  await expect(page.locator('.toast-error')).toHaveCount(0);
  await expect(problem).toBeVisible();
  await expect(page.locator('.report-card')).toHaveCount(0);

  // Clearing the boundary runs the same file again.
  await page.click('#boundary-clear');
  await expect(page.locator('.stat', { hasText: 'Mean slope' })).toBeVisible();
  await expect(problem).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('a boundary elsewhere is named, and clearing it opens the image', async ({ page }) => {
  const errors = await start(page);
  const ring = [[10, 10], [10.1, 10], [10.1, 10.1], [10, 10.1], [10, 10]];
  const far = { type: 'FeatureCollection', features: [{ type: 'Feature', properties: { name: 'Far plot' }, geometry: { type: 'Polygon', coordinates: [ring] } }] };
  await openTool(page, 'Land survey');
  await page.setInputFiles('#survey-file', { name: 'far.geojson', mimeType: 'application/geo+json', buffer: Buffer.from(JSON.stringify(far)) });
  await page.click('#use-boundary');
  await expect(page.locator('.boundary-banner')).toContainText('Far plot');
  await backToTools(page);

  await openTool(page, 'Satellite imagery');
  await page.click('button.chip:has-text("Synthetic 4-band scene")');
  const problem = page.locator('.tool-workspace .form-error');
  await expect(problem).toContainText('“Far plot” does not overlap satellite_4band_synthetic.tif');
  await page.click('#boundary-clear');
  await expect(page.locator('.report-card')).toContainText('satellite_4band_synthetic.tif');
  await expect(problem).toHaveCount(0);
  expect(errors).toEqual([]);
});

for (const [name, tool, sample] of [
  ['Terrain', 'terrain', 'button:has-text("Try synthetic DEM")'],
  ['Satellite imagery', 'raster', 'button.chip:has-text("Synthetic 4-band scene")'],
  ['Land cover', 'landcover', 'button:has-text("Try synthetic")'],
  ['Forest loss', 'forest', 'button:has-text("Try synthetic sample")'],
] as const) {
  test(`${name}: clearing the boundary while the analysis runs gives the whole image`, async ({ page }) => {
    const errors = await start(page);
    await openTool(page, 'Land survey');
    await page.click('button:has-text("Try sample plot")');
    await page.click('#use-boundary');
    await backToTools(page);

    await openTool(page, name);
    const release = await holdJobs(page, tool);
    await page.locator(sample).first().click();
    await expect(page.locator('.tool-workspace')).toContainText('Held by the test');
    await page.click('#boundary-clear');
    await expect(page.locator('.boundary-banner')).toHaveCount(0);
    release();
    await expect(page.locator('.report-card')).toBeVisible();
    await expect(page.locator('.report-card')).not.toContainText('Limited to the analysis boundary');
    // The job for the old boundary was stopped or left behind, and one more was run for the whole image.
    const { jobs } = await (await page.request.get('/api/jobs')).json();
    expect(jobs.filter((j: { tool: string }) => j.tool === tool)).toHaveLength(2);
    expect(errors).toEqual([]);
  });
}

test('Residential plot: clearing the property boundary while the comparison runs asks for it again', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Residential plot');
  const release = await holdJobs(page, 'residential');
  await page.click('button:has-text("Try synthetic plot")');
  await expect(page.locator('.boundary-banner')).toBeVisible();
  await page.locator('#plot-run').click();
  await expect(page.locator('.tool-workspace')).toContainText('Held by the test');
  await page.click('#boundary-clear');
  release();
  await expect(page.locator('.toast-error', { hasText: 'Set the property boundary first' })).toBeVisible();
  await expect(page.locator('.report-card')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('draw, edit and export a plot on the map', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Land survey');
  await page.click('#draw-start');
  const map = page.locator('.maplibregl-canvas');
  await expect(map).toHaveCSS('cursor', 'crosshair');
  // The tool lies over the left of the map, so the clicks are measured from the part it leaves open.
  const open = await openMap(page);
  const add = (x: number, y: number) => page.mouse.click(open.x + x, open.y + y);
  await add(80, 120);
  await add(220, 110);
  await add(300, 300);
  await expect(page.locator('.draw-bar')).toContainText('3 so far');
  await page.click('.draw-bar button:has-text("Undo")');
  await expect(page.locator('.draw-bar')).toContainText('2 so far');
  await expect(page.locator('#draw-finish')).toBeDisabled();
  await add(200, 300);
  await page.click('#draw-finish');
  await expect(page.locator('.draw-bar')).toHaveCount(0);
  const card = page.locator('.feature-card').first();
  await expect(card.locator('h3')).toHaveText('Drawn plot');
  const areaBefore = await card.locator('.stat', { hasText: 'Area' }).innerText();

  // Edit: drag a vertex and finish again; the area changes.
  await page.click('#edit-vertices');
  const handles = page.locator('.vertex-handle');
  await expect(handles).toHaveCount(3);
  const box = (await handles.nth(2).boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + 60, box.y + 20, { steps: 8 });
  await page.mouse.up();
  await page.click('#draw-finish');
  await expect(card.locator('h3')).toHaveText('Drawn plot');
  await expect(card.locator('.stat', { hasText: 'Area' })).not.toHaveText(areaBefore);

  const [geo] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("GeoJSON")')]);
  expect(geo.suggestedFilename()).toBe('Drawn_plot.geojson');
  const fc = JSON.parse(await (await geo.createReadStream()).toArray().then(c => Buffer.concat(c).toString('utf8')));
  expect(fc.features[0].geometry.type).toBe('Polygon');
  expect(fc.features[0].geometry.coordinates[0]).toHaveLength(4);
  const [kml] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("KML")')]);
  expect(kml.suggestedFilename()).toBe('Drawn_plot.kml');
  const [gpx] = await Promise.all([page.waitForEvent('download'), page.click('button:has-text("GPX")')]);
  expect(gpx.suggestedFilename()).toBe('Drawn_plot.gpx');
  expect(errors).toEqual([]);
});

test('map layers panel: result overlay, opacity and legend', async ({ page }) => {
  const errors = await start(page);
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
  const overlay = () => mapState<{ shown: boolean; opacity: number } | null>(page, `m => { const l = (m.getStyle()?.layers ?? []).find(x => x.id.startsWith('tx-res:') && x.id.endsWith(':image-r')); return l ? { shown: true, opacity: m.getPaintProperty(l.id, 'raster-opacity') } : { shown: false, opacity: 0 }; }`);
  await expect.poll(async () => (await overlay())?.shown).toBe(true);
  await openLayers(page);
  const panel = page.locator('#map-layers-panel');
  await expect(panel).toContainText('Slope classes');
  await expect(panel.locator('.map-legend')).toContainText('Steep (15–30°)');
  await panel.getByRole('slider', { name: 'Opacity of Slope classes' }).fill('0.4');
  await expect.poll(async () => (await overlay())?.opacity).toBe(0.4);
  await panel.getByRole('checkbox', { name: 'Slope classes' }).uncheck();
  await expect.poll(async () => (await overlay())?.shown).toBe(false);
  await panel.getByRole('checkbox', { name: 'Slope classes' }).check();
  await expect.poll(async () => (await overlay())?.shown).toBe(true);
  expect(errors).toEqual([]);
});
