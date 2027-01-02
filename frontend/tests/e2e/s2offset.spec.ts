import { execFileSync } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { openTool, start } from "./helpers";

/**
 * 60 × 60 px of 10 m, bands blue … SWIR2, stored as Sentinel-2 numbers. Dry ground only, with nothing that shows whether 1000 was
 * added to them: NDVI (0.28 − 0.20) / 0.48 = 0.167 when they are read as they were stored.
 */
function dryScenes(scenes: Record<string, number>): string[] {
  const dir = mkdtempSync(join(tmpdir(), "terrax-s2-"));
  execFileSync("python3", [
    "-c",
    `
import json, sys, numpy as np, rasterio
from rasterio.transform import from_origin
dry = {'blue (B2)': 0.10, 'green (B3)': 0.14, 'red (B4)': 0.20, 'nir (B8)': 0.28, 'swir1 (B11)': 0.35, 'swir2 (B12)': 0.30}
for name, added in json.loads(sys.argv[2]).items():
    rng = np.random.default_rng(4)
    with rasterio.open(f'{sys.argv[1]}/{name}', 'w', driver='GTiff', width=60, height=60, count=6, dtype='uint16', crs='EPSG:32646', transform=from_origin(600000, 2850000, 10, 10)) as d:
        for i, (band, v) in enumerate(dry.items(), 1):
            d.write(np.round(v * 10000 * rng.normal(1, 0.02, (60, 60)) + added).astype('uint16'), i)
            d.set_band_description(i, band)
`,
    dir,
    JSON.stringify(scenes),
  ]);
  return Object.keys(scenes).map((n) => join(dir, n));
}

const question = (page: Page) => page.locator(".s2-question");

test("Forest loss stops and asks how the numbers are stored, then uses the answer for each image", async ({
  page,
}) => {
  const errors = await start(page);
  const [before, after] = dryScenes({
    "dry_2021.tif": 0,
    "dry_2023.tif": 1000,
  });
  await openTool(page, "Forest loss");
  await page.setInputFiles("#forest-a", before);
  await expect(page.locator("#forest-a-s2")).toHaveValue("auto");
  await page.setInputFiles("#forest-b", after);
  await expect(page.locator("#forest-b-s2")).toHaveValue("auto");
  await expect(question(page)).toHaveCount(0);
  await page.click('button:has-text("Estimate forest loss")');
  await expect(question(page)).toContainText("dry_2021.tif, dry_2023.tif");
  await expect(page.locator(".stat")).toHaveCount(0); // no result
  for (const id of ["#forest-a-s2", "#forest-b-s2"])
    await expect(page.locator(id)).toHaveAttribute("aria-invalid", "true");

  await page.selectOption("#forest-a-s2", "none");
  await expect(page.locator("#forest-a-s2")).not.toHaveAttribute(
    "aria-invalid",
    "true",
  );
  await expect(question(page)).toContainText("dry_2023.tif"); // one answer is still missing
  await page.selectOption("#forest-b-s2", "added");
  await page.click('button:has-text("Estimate forest loss")');
  await expect(
    page.locator(".stat", { hasText: "Forest at start" }),
  ).toBeVisible();
  await expect(question(page)).toHaveCount(0);
  const report = page.locator(".report-card");
  await expect(report).toContainText("1000 was not added to this image");
  await expect(report).toContainText("1000 was added to this image");

  // Another image starts again from "work it out".
  await page.setInputFiles("#forest-b", dryScenes({ "dry_2024.tif": 1000 })[0]);
  await expect(page.locator("#forest-b-s2")).toHaveValue("auto");
  expect(errors).toEqual([]);
});

test("Forest loss: an image in between is asked about by name", async ({
  page,
}) => {
  const errors = await start(page);
  const [before, mid, after] = dryScenes({
    "dry_2021-06-01.tif": 0,
    "dry_2022-06-01.tif": 1000,
    "dry_2023-06-01.tif": 1000,
  });
  await openTool(page, "Forest loss");
  await page.setInputFiles("#forest-a", before);
  await page.setInputFiles("#forest-b", after);
  await page.setInputFiles("#forest-between", [mid]);
  await page.selectOption("#forest-a-s2", "none");
  await page.selectOption("#forest-b-s2", "added");
  await page.click('button:has-text("Estimate forest loss")');
  await expect(question(page)).toContainText("dry_2022-06-01.tif");
  await expect(question(page)).not.toContainText("dry_2021-06-01.tif");
  await page
    .locator("#forest-between-s2")
    .getByLabel("dry_2022-06-01.tif")
    .selectOption("added");
  await page.click('button:has-text("Estimate forest loss")');
  await expect(
    page.locator(".stat", { hasText: "Forest at start" }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("Water & floods asks for one date and for a series, where one choice can answer for every image", async ({
  page,
}) => {
  const errors = await start(page);
  await openTool(page, "Water & floods");
  const files = dryScenes({
    "dry_2022-06-01.tif": 1000,
    "dry_2023-06-01.tif": 1000,
    "dry_2024-06-01.tif": 1000,
  });
  await page.setInputFiles("#water-a", files[0]);
  await page.click("#water-run");
  await expect(question(page)).toContainText("dry_2022-06-01.tif");
  await page.selectOption("#water-a-s2", "added");
  await page.click("#water-run");
  await expect(page.locator(".report-card")).toContainText(
    "1000 was added to this image",
  );

  await page.click("#water-dates-many");
  await expect(question(page)).toHaveCount(0);
  await page.setInputFiles("#water-series", files);
  await page.click("#water-run");
  await expect(question(page)).toContainText("dry_2024-06-01.tif");
  const list = page.locator("#water-series-s2");
  await list.getByLabel("All images").selectOption("added");
  for (const n of ["2022", "2023", "2024"])
    await expect(list.getByLabel(`dry_${n}-06-01.tif`)).toHaveValue("added");
  await list.getByLabel("dry_2023-06-01.tif").selectOption("none");
  await expect(list.getByLabel("All images")).toHaveValue("");
  await list.getByLabel("All images").selectOption("added");
  await page.click("#water-run");
  await expect(page.locator("#water-series-dates tbody tr")).toHaveCount(3);
  await expect(question(page)).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("Water & floods: radar images are not asked about", async ({ page }) => {
  await start(page);
  await openTool(page, "Water & floods");
  await page.click("#water-radar");
  await page.setInputFiles(
    "#water-a",
    dryScenes({ "dry_2022-06-01.tif": 1000 })[0],
  );
  await expect(page.locator("#water-run")).toBeEnabled();
  await expect(page.locator("#water-a-s2")).toHaveCount(0);
});

test("Satellite imagery asks when an index needs it, and keeps the answer with the view", async ({
  page,
}) => {
  const errors = await start(page);
  await openTool(page, "Satellite imagery");
  await page.setInputFiles(
    "#satellite-file",
    dryScenes({ "dry_2023.tif": 1000 })[0],
  );
  await expect(page.locator(".raster-canvas")).toBeVisible(); // a band needs no answer
  await page.selectOption("#raster-layer", "index");
  await page.click('button:has-text("Compute NDVI")');
  await expect(question(page)).toContainText("dry_2023.tif");
  await expect(page.locator("#raster-s2")).toHaveAttribute(
    "aria-invalid",
    "true",
  );
  await page.selectOption("#raster-s2", "added");
  await page.click('button:has-text("Compute NDVI")');
  const mean = page.locator('.meta-list dt:text-is("Mean ± SD") + dd');
  await expect(mean).toContainText("0.16");
  await expect(question(page)).toHaveCount(0);
  await page.selectOption("#raster-index", "ndwi");
  await page.click('button:has-text("Compute NDWI")');
  await expect(mean).toContainText("-0.33"); // (0.14 − 0.28) / 0.42, still with the answer
  expect(errors).toEqual([]);
});

test("A series keeps its images when it asks, and runs on with the answers", async ({
  page,
}) => {
  const errors = await start(page);
  await openTool(page, "Satellite imagery");
  await page.setInputFiles(
    "#stack-files",
    dryScenes({ "dry_2021-06-01.tif": 0, "dry_2023-06-01.tif": 1000 }),
  );
  await expect(question(page)).toContainText(
    "dry_2021-06-01.tif, dry_2023-06-01.tif",
  );
  const list = page.locator("#stack-s2");
  await list.getByLabel("dry_2021-06-01.tif").selectOption("none");
  await list.getByLabel("dry_2023-06-01.tif").selectOption("added");
  await page.click("#stack-run");
  const rows = page.locator('section[aria-label="Multi-date series"] tbody tr');
  await expect(rows).toHaveCount(2);
  for (const i of [0, 1]) await expect(rows.nth(i)).toContainText("0.16"); // the same ground on both dates
  await expect(question(page)).toHaveCount(0);
  expect(errors).toEqual([]);
});

/** 60 × 60 px of dark ground (reflectance 0.06 to 0.15) in Landsat Collection 2 numbers: 9,500 to 12,700, as bright cloud has in Sentinel-2's. */
function burntLandsat(names: string[]): string[] {
  const dir = mkdtempSync(join(tmpdir(), "terrax-l8-"));
  execFileSync("python3", [
    "-c",
    `
import sys, numpy as np, rasterio
from rasterio.transform import from_origin
dark = {'blue (B2)': 0.06, 'green (B3)': 0.07, 'red (B4)': 0.08, 'nir (B5)': 0.12, 'swir1 (B6)': 0.15, 'swir2 (B7)': 0.14}
for name in sys.argv[2:]:
    rng = np.random.default_rng(4)
    with rasterio.open(f'{sys.argv[1]}/{name}', 'w', driver='GTiff', width=60, height=60, count=6, dtype='uint16', crs='EPSG:32646', transform=from_origin(600000, 2850000, 30, 30)) as d:
        for i, (band, v) in enumerate(dark.items(), 1):
            d.write(np.round((v * rng.normal(1, 0.02, (60, 60)) + 0.2) / 0.0000275).astype('uint16'), i)
            d.set_band_description(i, band)
`,
    dir,
    ...names,
  ]);
  return names.map((n) => join(dir, n));
}

test("Dark ground in Landsat numbers is asked about, and can be named as Landsat", async ({
  page,
}) => {
  const errors = await start(page);
  await openTool(page, "Satellite imagery");
  await page.setInputFiles("#satellite-file", burntLandsat(["burnt.tif"])[0]);
  await expect(page.locator(".raster-canvas")).toBeVisible();
  await page.selectOption("#raster-layer", "index");
  await page.click('button:has-text("Compute NDVI")');
  await expect(question(page)).toContainText(
    "burnt.tif holds Sentinel-2 numbers of something very bright",
  );
  await page.selectOption("#raster-s2", { label: "Landsat numbers" });
  await page.click('button:has-text("Compute NDVI")');
  await expect(
    page.locator('.meta-list dt:text-is("Mean ± SD") + dd'),
  ).toContainText("0.1998"); // (0.12 − 0.08) / 0.20, with the noise
  await expect(question(page)).toHaveCount(0);
  await expect(page.locator(".report-card")).toContainText(
    "Landsat Collection 2 Level-2 numbers, set by hand",
  );
  expect(errors).toEqual([]);
});

test("A map of drops in NDBI says that the index rises where vegetation is lost", async ({
  page,
}) => {
  const errors = await start(page);
  await openTool(page, "Satellite imagery");
  await page.check("#stack-breaks");
  await page.selectOption("#stack-index", "ndbi");
  await page.setInputFiles(
    "#stack-files",
    burntLandsat(
      [2018, 2019, 2020, 2021, 2022, 2023].map((y) => `l8_${y}-06-01.tif`),
    ),
  );
  await expect(question(page)).toContainText("l8_2018-06-01.tif");
  await page
    .locator("#stack-s2")
    .getByLabel("All images")
    .selectOption("landsat");
  await page.click("#stack-run");
  const caution = page.locator("#stack-breaks-caution");
  await expect(caution).toContainText("rises where vegetation is lost");
  await expect(caution).toContainText("Use NDVI, NBR or NDMI");
  await page.selectOption("#stack-index", "ndvi");
  await page.click("#stack-run");
  await expect(page.locator("#stack-breaks-total")).toBeVisible();
  await expect(caution).toHaveCount(0);
  expect(errors).toEqual([]);
});
