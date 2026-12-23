import assert from "node:assert/strict";
import { test } from "node:test";
import type { LatLngBounds } from "@terrax/core/geo.ts";
import type { LayerState, ResultLayer } from "@terrax/map/layers.ts";
import {
  jobIds,
  openMap,
  parseMap,
  saveMap,
  type SavedMap,
} from "@terrax/map/savedMap.ts";

const J1 = "a".repeat(32);
const J2 = "b".repeat(32);
const at: LatLngBounds = [
  [25, 94],
  [26, 95],
];
const picture = (job: string, over: Partial<ResultLayer> = {}): ResultLayer => ({
  key: `/api/jobs/${job}/artifacts/slope.png`,
  name: "Slope classes",
  tool: "terrain",
  source: "dem.tif",
  createdAt: "2026-12-23T10:00:00.000Z",
  visible: true,
  opacity: 0.75,
  shapes: true,
  bounds: at,
  image: {
    url: `/api/jobs/${job}/artifacts/slope.png?t=1.x`,
    bounds: at,
    label: "Slope classes",
    legend: [{ color: "rgb(34, 197, 94)", label: "Flat" }],
    mapLegend: [{ color: "#22c55e", label: "Flat" }],
    outline: `/api/jobs/${job}/artifacts/p.geojson?v=2&t=1.x`,
    ramp: { min: 0, max: 1, palette: "viridis" },
    tiles: {
      url: `/api/jobs/${job}/tiles/slope/{z}/{x}/{y}.png?t=1.x`,
      minzoom: 8,
      maxzoom: 13,
      bounds: [94, 25, 95, 26],
      cellM: [30, 30],
    },
  },
  geojson: null,
  ...over,
});
const plot: ResultLayer = {
  ...picture(J1),
  key: "survey:Plot A",
  name: "Plot A",
  tool: "survey",
  image: null,
  geojson: { type: "FeatureCollection", features: [] },
};
const one = picture(J1, { name: "North", opacity: 0.4, visible: false });
const two = picture(J2, { shapes: false });
const state: LayerState = {
  layers: [two, plot, one],
  zoom: at,
  compare: { left: two.key, right: one.key },
};
const place = { lat: 25.6, lon: 94.1, zoom: 11.5, bearing: 20, pitch: 30 };
const json = (v: unknown) => JSON.parse(JSON.stringify(v));
const saved = () => json(saveMap(state, place));
const signed = (m: SavedMap) => openMap(m, { [J1]: "2.y", [J2]: "2.y" }, true);

test("a saved map brings everything back, with fresh links", () => {
  const back = signed(parseMap(saved())!);
  const fresh = json(state).layers.map((l: unknown) =>
    JSON.parse(JSON.stringify(l).replaceAll("t=1.x", "t=2.y")),
  );
  assert.deepEqual(json(back.layers), fresh);
  assert.deepEqual(back.compare, state.compare);
  assert.equal(back.zoom, null); // nothing moves the map but the saved place
  assert.deepEqual(parseMap(saved())!.at, place);
  assert.deepEqual(jobIds(parseMap(saved())!).sort(), [J1, J2]);
});

test("a saved map has no signed links and no marks of lost pictures; without results there is none", () => {
  const s = JSON.stringify(
    saveMap({ ...state, layers: [{ ...one, lost: "expired" }, two] }, place),
  );
  assert.ok(!s.includes("t=1.x") && !s.includes("lost"));
  assert.ok(s.includes("p.geojson?v=2"));
  assert.equal(saveMap({ layers: [], zoom: null, compare: null }, place), null);
});

test("links to other addresses and colours that load something are refused, the rest opens", () => {
  const bad = [
    "https://example.org/x.png",
    "//example.org/x.png",
    `/api/jobs/${J1}/../../x.png`,
    `/api/jobs/${J1}/artifacts/%2e%2e/x.png`,
    `/api/jobs/${J1}/artifacts/..\\x.png`,
    "/api/jobs/x/artifacts/x.png",
    `/api/jobs/${J1}/cancel`,
  ];
  for (const url of bad)
    for (const put of [
      (l: ResultLayer) => (l.image!.url = url),
      (l: ResultLayer) => (l.image!.tiles!.url = url),
      (l: ResultLayer) => (l.image!.outline = url),
    ]) {
      const m = saved();
      put(m.layers[0]);
      assert.deepEqual(
        parseMap(m)!.layers.map((l) => l.name),
        ["Plot A", "North"],
        url,
      );
    }
  for (const list of ["legend", "mapLegend"]) {
    const m = saved();
    m.layers[0].image[list] = [
      { color: "url(https://example.org/x)", label: "x" },
    ];
    assert.equal(parseMap(m)!.layers.length, 2);
  }
});

test("broken entries are left out or put right", () => {
  const m = saved();
  m.layers[2].opacity = 7;
  m.layers[2].tool = "no-such-tool";
  m.layers.push({ ...m.layers[2], name: "same key" });
  m.layers.push({ ...m.layers[2], key: "k", bounds: [[95, 0], [96, 1]] });
  m.layers.push(null, 3, { key: "z" });
  m.at = { lat: 95, lon: 0, zoom: 3, bearing: 0, pitch: 0 };
  const p = parseMap(m)!;
  assert.deepEqual(
    p.layers.map((l) => l.name),
    ["Slope classes", "Plot A", "North"],
  );
  assert.equal(p.layers[2].opacity, 1);
  assert.equal(p.layers[2].tool, "no-such-tool");
  assert.equal(p.at, null);
  for (const v of [undefined, null, 3, {}, { layers: [] }, { layers: [{}] }])
    assert.equal(parseMap(v), null);
});

test("a compared result that is left out empties its side, or closes Compare", () => {
  const m = saved();
  m.layers[0].image.url = "https://example.org/x.png";
  assert.deepEqual(parseMap(m)!.compare, { left: null, right: one.key });
  m.layers[2].image.url = "https://example.org/x.png";
  assert.equal(parseMap(m)!.compare, null);
});

test("pictures that cannot be opened are marked; an unreachable server marks nothing", () => {
  const m = parseMap(saved())!;
  const lost = (s: LayerState) => s.layers.map((l) => l.lost);
  const links = { [J1]: null, [J2]: "2.y" };
  assert.deepEqual(lost(openMap(m, links, true)), [undefined, undefined, "expired"]);
  assert.deepEqual(lost(openMap(m, links, false)), [undefined, undefined, "unavailable"]);
  assert.deepEqual(lost(openMap(m, {}, true)), ["expired", undefined, "expired"]);
  assert.deepEqual(lost(openMap(m, null, true)), [undefined, undefined, undefined]);
});
