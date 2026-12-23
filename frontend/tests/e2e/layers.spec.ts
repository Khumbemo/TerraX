import { expect, test, type Page } from "@playwright/test";
import {
  backToTools,
  mapState,
  openTool,
  resultFeatureCount,
  resultLayerIds,
  start,
} from "./helpers";

// Results stay on the map as layers: the list in the Layers menu and what the map draws must always agree.

const rows = (page: Page) => page.locator("#result-layers .result-layer");
const row = (page: Page, tool: string) =>
  rows(page).filter({ has: page.locator(".result-source", { hasText: tool }) });
const images = (page: Page) => resultLayerIds(page, ":image-r");

async function terrain(page: Page) {
  await openTool(page, "Terrain");
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator(".report-card")).toContainText(
    "Hypsometric integral",
  );
}
async function water(page: Page) {
  await openTool(page, "Water & floods");
  await page.click('button:has-text("Try synthetic lakes")');
  await expect(page.locator(".report-card")).toBeVisible();
}
/** Terrain, then Water; the Layers menu open. */
async function both(page: Page) {
  await terrain(page);
  await backToTools(page);
  await water(page);
  await page.click(".map-layers-toggle");
  await expect(rows(page)).toHaveCount(2);
}
/** Both drawn: the ids bottom to top (Terrain, Water). */
async function bothShown(page: Page) {
  await both(page);
  await row(page, "Terrain").getByRole("checkbox").first().check();
  await expect.poll(async () => (await images(page)).length).toBe(2);
  return images(page);
}
const open = (page: Page, tool: string) =>
  row(page, tool).locator(".result-more").click();

test("results stay when another tool runs, and only the new one is shown", async ({
  page,
}) => {
  const errors = await start(page);
  await both(page);
  await expect(rows(page).first()).toContainText("Water & floods");
  await expect(row(page, "Water").getByRole("checkbox").first()).toBeChecked();
  await expect(
    row(page, "Terrain").getByRole("checkbox").first(),
  ).not.toBeChecked();
  await expect.poll(async () => (await images(page)).length).toBe(1);
  const legend = page.locator("#result-layers .map-legend");
  await expect(legend).toHaveCount(1);
  await expect(legend).toContainText("Water");
  await expect(legend).not.toContainText("Steep (15–30°)");
  await expect(page.locator("#layers-overlap")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("order, opacity, name and removal change the map", async ({ page }) => {
  const errors = await start(page);
  const [bottom, top] = await bothShown(page);
  await expect(page.locator("#layers-overlap")).toHaveText(
    "Overlapping colours mix. Switch one off to read the other.",
  );
  const w = row(page, "Water");
  await open(page, "Water");
  await expect(w.getByRole("button", { name: "Move up" })).toBeDisabled();
  await w.getByRole("button", { name: "Move down" }).click();
  await expect.poll(() => images(page)).toEqual([top, bottom]);
  await expect(w.getByRole("button", { name: "Move down" })).toBeDisabled();

  await w.getByRole("slider").fill("0.4");
  const opacity = (id: string) =>
    mapState<number>(
      page,
      `m => m.getPaintProperty(${JSON.stringify(id)}, 'raster-opacity')`,
    );
  await expect.poll(() => opacity(top)).toBe(0.4);
  expect(await opacity(bottom)).toBe(0.75);

  await w.getByRole("button", { name: "Rename" }).click();
  await w.getByRole("textbox").fill("Lakes in June");
  await w.getByRole("textbox").press("Enter");
  await expect(
    w.getByRole("checkbox", { name: "Lakes in June" }),
  ).toBeVisible();
  await w.getByRole("button", { name: "Rename" }).click();
  await w.getByRole("textbox").fill("Something else");
  await w.getByRole("textbox").press("Escape");
  await expect(
    w.getByRole("checkbox", { name: "Lakes in June" }),
  ).toBeVisible();

  await w.getByRole("button", { name: "Remove" }).click();
  await expect(rows(page)).toHaveCount(1);
  await expect.poll(() => images(page)).toEqual([bottom]);
  // The keyboard's place is not lost with the row.
  await expect(
    row(page, "Terrain").getByRole("checkbox").first(),
  ).toBeFocused();
  await open(page, "Terrain");
  await row(page, "Terrain").getByRole("button", { name: "Remove" }).click();
  await expect(page.locator("#result-layers")).toHaveCount(0);
  await expect(page.locator(".map-layers-toggle")).toBeFocused();
  expect(errors).toEqual([]);
});

test("contours join the result’s own layer and can be hidden alone", async ({
  page,
}) => {
  const errors = await start(page);
  await terrain(page);
  await page.check("#terrain-contours");
  await expect.poll(() => resultFeatureCount(page)).toBeGreaterThan(1);
  await page.click(".map-layers-toggle");
  await expect(rows(page)).toHaveCount(1);
  await rows(page).getByRole("checkbox", { name: "Shapes" }).uncheck();
  await expect
    .poll(async () => (await resultLayerIds(page, ":features-line")).length)
    .toBe(0);
  expect(await images(page)).toHaveLength(1);
  expect(errors).toEqual([]);
});

test("layers, order and opacity survive the Reports view and a new base map", async ({
  page,
}) => {
  await page.route("https://tiles.openfreemap.org/**", (r) =>
    r.fulfill({
      json: {
        version: 8,
        sources: {},
        layers: [
          {
            id: "plain",
            type: "background",
            paint: { "background-color": "#ddd" },
          },
        ],
      },
    }),
  );
  const errors = await start(page);
  const [bottom, top] = await bothShown(page);
  await open(page, "Water");
  await row(page, "Water").getByRole("button", { name: "Move down" }).click();
  await row(page, "Water").getByRole("slider").fill("0.4");
  await expect.poll(() => images(page)).toEqual([top, bottom]);

  await page.click('nav button:has-text("Reports")');
  await expect(page.locator(".map-canvas")).toHaveCount(0);
  await page.click('nav button:has-text("Tools")');
  await expect.poll(() => images(page)).toEqual([top, bottom]);
  expect(
    await mapState<number>(
      page,
      `m => m.getPaintProperty(${JSON.stringify(top)}, 'raster-opacity')`,
    ),
  ).toBe(0.4);

  // A vector base map replaces the whole style, so every layer is added again.
  await page.click(".map-layers-toggle");
  await page.selectOption("#layers-map-base", "ofm-liberty");
  await expect
    .poll(() => mapState<boolean>(page, `m => !!m.getLayer('plain')`))
    .toBe(true);
  await expect.poll(() => images(page)).toEqual([top, bottom]);
  expect(errors).toEqual([]);
});

test("zoom to brings the layer back into view", async ({ page }) => {
  const errors = await start(page);
  await terrain(page);
  await page.click(".map-layers-toggle");
  await expect.poll(async () => (await images(page)).length).toBe(1);
  await mapState(page, `m => { m.jumpTo({ center: [0, 0], zoom: 3 }); }`);
  await open(page, "Terrain");
  await rows(page).getByRole("button", { name: "Zoom to" }).click();
  await expect
    .poll(() =>
      mapState<boolean>(
        page,
        `m => {
          const s = Object.entries(m.getStyle().sources).find(([id]) => id.startsWith('tx-res:') && id.endsWith(':features'))[1];
          const ring = s.data.features[0].geometry.coordinates[0];
          return m.getZoom() > 5 && ring.every(c => m.getBounds().contains(c));
        }`,
      ),
    )
    .toBe(true);
  expect(errors).toEqual([]);
});

test("ending the session empties the list", async ({ page }) => {
  const errors = await start(page);
  await terrain(page);
  await page.click(".map-layers-toggle");
  await expect(rows(page)).toHaveCount(1);
  await page.click('button:has-text("End session")');
  await page.fill("#operator-name", "Someone Else");
  await page.click('button:has-text("Start session")');
  await expect(page.locator(".tool-card").first()).toBeVisible();
  await page.click(".map-layers-toggle");
  await expect(page.locator("#map-layers-panel")).toBeVisible();
  await expect(page.locator("#result-layers")).toHaveCount(0);
  await expect.poll(() => images(page)).toEqual([]);
  expect(errors).toEqual([]);
});

test("renaming a land-cover class keeps one layer; classifying again adds one", async ({
  page,
}) => {
  const errors = await start(page);
  await openTool(page, "Land cover");
  await page.click('button:has-text("Try synthetic scene")');
  await expect(page.locator(".tabular-view tbody tr")).toHaveCount(5);
  await page.click(".map-layers-toggle");
  await expect(rows(page)).toHaveCount(1);
  const before = await rows(page).getAttribute("data-key");
  await page.fill("#landcover-label-1", "River");
  await expect(rows(page).first().locator(".map-legend")).toContainText(
    "River",
  );
  await expect(rows(page)).toHaveCount(1);
  expect(await rows(page).getAttribute("data-key")).not.toBe(before);
  // A second rename follows on from the first one's layer.
  await page.fill("#landcover-label-2", "Bare rock");
  await expect(rows(page).first().locator(".map-legend")).toContainText(
    "Bare rock",
  );
  await expect(rows(page)).toHaveCount(1);
  await page.fill("#landcover-k", "3");
  await page.click("#landcover-run");
  await expect(page.locator(".tabular-view tbody tr")).toHaveCount(3);
  await expect(rows(page)).toHaveCount(2);
  expect(errors).toEqual([]);
});

test("a result deleted from the server says so, and can be removed", async ({
  page,
}) => {
  const errors = await start(page);
  await terrain(page);
  await page.click(".map-layers-toggle");
  await expect(rows(page)).toHaveCount(1);
  await expect(rows(page).getByRole("status")).toHaveCount(0);
  const key = (await rows(page).getAttribute("data-key"))!;
  const id = key.split("/")[3];
  const status = await page.evaluate(
    (job) =>
      fetch(`/api/jobs/${job}`, { method: "DELETE" }).then((r) => r.status),
    id,
  );
  expect(status).toBe(204);
  await rows(page).getByRole("checkbox").first().uncheck();
  await rows(page).getByRole("checkbox").first().check();
  await expect(rows(page).getByRole("status")).toHaveText(
    "No longer on the server. Run it again.",
  );
  await open(page, "Terrain");
  await rows(page).getByRole("button", { name: "Remove" }).click();
  await expect(page.locator("#result-layers")).toHaveCount(0);
  expect(errors).toEqual([]);
});
