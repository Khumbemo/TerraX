import assert from "node:assert/strict";
import { test } from "node:test";
import type { FeatureCollection } from "geojson";
import type { LatLngBounds } from "@terrax/core/geo.ts";
import {
  NO_LAYERS,
  addResult,
  apart,
  closeCompare,
  comparedLayers,
  keepsLayers,
  moveLayer,
  patchLayer,
  removeLayer,
  renameLayer,
  resultKey,
  setSide,
  startCompare,
  swapSides,
  zoomToLayer,
  type LayerState,
} from "@terrax/map/layers.ts";
import "../src/tools";
import type { ToolOutput } from "@terrax/core/output.ts";

const at: LatLngBounds = [
  [25, 94],
  [26, 95],
];
const A = "/api/jobs/a/artifacts/slope.png?t=1.x";
const B = "/api/jobs/b/artifacts/slope.png?t=1.x";
const contours: FeatureCollection = { type: "FeatureCollection", features: [] };

const out = (
  url: string,
  extra: { geojson?: FeatureCollection } = {},
): ToolOutput => ({
  tool: "terrain",
  name: "dem.tif",
  markdown: "",
  // New arrays each time, as a tool sending its result again may do.
  map: {
    bounds: [
      [25, 94],
      [26, 95],
    ],
    image: { url, bounds: at, label: "Slope classes", legend: [] },
    ...extra,
  },
});
const shapes = (name: string, bounds: LatLngBounds): ToolOutput => ({
  tool: "survey",
  name,
  markdown: "",
  map: { bounds, geojson: { type: "FeatureCollection", features: [] } },
});
const add = (s: LayerState, o: ToolOutput) =>
  addResult(s, o, new Date("2026-12-22T14:32:00Z"));

test("a new result goes on top, is shown, and switches the others off", () => {
  const s = add(add(NO_LAYERS, out(A)), out(B));
  assert.deepEqual(
    s.layers.map((l) => [l.key, l.visible]),
    [
      ["/api/jobs/b/artifacts/slope.png", true],
      ["/api/jobs/a/artifacts/slope.png", false],
    ],
  );
});

test("the same result with a new link keeps the user's choices and does not move the map", () => {
  let s = add(NO_LAYERS, out(A));
  const k = s.layers[0].key;
  s = renameLayer(
    patchLayer(s, k, { opacity: 0.4, visible: false }),
    k,
    "Mine",
  );
  const again = add(s, out(A.replace("1.x", "2.y"), { geojson: contours }));
  assert.equal(again.layers.length, 1);
  assert.deepEqual(
    [again.layers[0].name, again.layers[0].opacity, again.layers[0].visible],
    ["Mine", 0.4, false],
  );
  assert.equal(again.layers[0].geojson, contours);
  assert.equal(again.zoom, s.zoom);
});

test("only the token is taken out of the key", () => {
  assert.equal(
    resultKey(out("/api/x/p.png?bands=1&t=1.x")),
    "/api/x/p.png?bands=1",
  );
});

test("replaces keeps the place and the choices; an unknown one adds a layer", () => {
  let s = add(add(NO_LAYERS, out(A)), out(B));
  const a = resultKey(out(A))!;
  s = add(patchLayer(s, a, { opacity: 0.3 }), {
    ...out("/api/jobs/c/artifacts/slope.png"),
    replaces: a,
  });
  assert.deepEqual(
    s.layers.map((l) => l.key),
    ["/api/jobs/b/artifacts/slope.png", "/api/jobs/c/artifacts/slope.png"],
  );
  assert.equal(s.layers[1].opacity, 0.3);
  assert.equal(add(s, { ...out(A), replaces: "gone" }).layers.length, 3);
});

test("a result without a position adds nothing", () => {
  assert.equal(
    add(NO_LAYERS, { tool: "carbon", name: "t", markdown: "" }),
    NO_LAYERS,
  );
});

test("a plot with the same name in another place is a new layer, and the first keeps its name", () => {
  const far: LatLngBounds = [
    [10, 70],
    [11, 71],
  ];
  let s = add(NO_LAYERS, shapes("Drawn plot", at));
  s = renameLayer(s, s.layers[0].key, "North plot");
  s = add(add(s, out(A)), shapes("Drawn plot", far));
  assert.deepEqual(
    s.layers.map((l) => [l.name, l.visible]),
    [
      ["Land survey", true],
      ["Slope classes", false],
      ["North plot", false],
    ],
  );
  assert.equal(new Set(s.layers.map((l) => l.key)).size, 3);
  assert.deepEqual(s.zoom, far);
  // Each is still updated on its own.
  const again = add(s, shapes("Drawn plot", far));
  assert.equal(again.layers.length, 3);
  assert.equal(again.zoom, s.zoom);
});

test("shapes measured again after another result are shown on top, with their name", () => {
  let s = add(NO_LAYERS, shapes("plot.kml", at));
  s = renameLayer(s, s.layers[0].key, "North plot");
  s = add(add(s, out(A)), shapes("plot.kml", at));
  assert.deepEqual(
    s.layers.map((l) => [l.name, l.visible]),
    [
      ["North plot", true],
      ["Slope classes", false],
    ],
  );
});

test("shapes the user switched off stay off when their settings change", () => {
  let s = add(NO_LAYERS, shapes("plot.kml", at));
  s = patchLayer(s, s.layers[0].key, { visible: false });
  s = add(
    s,
    shapes("plot.kml", [
      [25, 94],
      [26, 95.1],
    ]),
  );
  assert.equal(s.layers.length, 1);
  assert.equal(s.layers[0].visible, false);
});

test("names: trimmed, cut at 80 characters, and never empty", () => {
  const s = add(NO_LAYERS, out(A));
  const k = s.layers[0].key;
  assert.equal(renameLayer(s, k, "  ").layers[0].name, "Slope classes");
  assert.equal(
    renameLayer(s, k, ` ${"x".repeat(90)}`).layers[0].name,
    "x".repeat(80),
  );
});

test("moving past either end changes nothing; removing the last layer clears the zoom", () => {
  const s = add(add(NO_LAYERS, out(A)), out(B));
  const [top, bottom] = s.layers.map((l) => l.key);
  assert.deepEqual(moveLayer(s, top, -1).layers, s.layers);
  assert.deepEqual(moveLayer(s, bottom, 1).layers, s.layers);
  assert.deepEqual(
    moveLayer(s, bottom, -1).layers.map((l) => l.key),
    [bottom, top],
  );
  assert.deepEqual(removeLayer(removeLayer(s, top), bottom), NO_LAYERS);
});

test("zoom to asks again even when the map was already sent there", () => {
  const s = add(NO_LAYERS, out(A));
  const z = zoomToLayer(s, s.layers[0].key);
  assert.deepEqual(z.zoom, at);
  assert.notEqual(z.zoom, s.zoom);
});

test("signing in keeps the layers; signing out or changing account does not", () => {
  assert.equal(keepsLayers(null, "u1"), true);
  assert.equal(keepsLayers("u1", "u1"), true);
  assert.equal(keepsLayers("u1", null), false);
  assert.equal(keepsLayers("u1", "u2"), false);
});

const C = "/api/jobs/c/artifacts/slope.png?t=1.x";
/** The pair as names of files' job letters, for short: "a", "b", or null for the base map. */
const pair = (s: LayerState) =>
  s.compare &&
  [s.compare.left, s.compare.right].map((k) => k && k.split("/")[3]);
/** Results a (on top and shown), b and c, with shapes between them. */
const three = () =>
  add(
    add(add(add(NO_LAYERS, out(C)), out(B)), shapes("plot.kml", at)),
    out(A),
  );
const keyOf = (s: LayerState, job: string) =>
  s.layers.find((l) => l.key.includes(`/${job}/`))!.key;

test("Compare starts with the top visible result and the next in the list", () => {
  const s = three();
  assert.equal(s.compare, null);
  assert.deepEqual(pair(startCompare(s)), ["a", "b"]);
  const hidden = patchLayer(s, keyOf(s, "a"), { visible: false });
  assert.deepEqual(pair(startCompare(hidden)), ["a", "b"]);
  const last = patchLayer(hidden, keyOf(s, "c"), { visible: true });
  assert.deepEqual(pair(startCompare(last)), ["c", "a"]);
  assert.deepEqual(pair(startCompare(add(NO_LAYERS, out(A)))), ["a", null]);
  assert.equal(
    startCompare(add(NO_LAYERS, shapes("plot.kml", at))).compare,
    null,
  );
  const { left, right } = comparedLayers(startCompare(s));
  assert.deepEqual([left?.key, right?.key], [keyOf(s, "a"), keyOf(s, "b")]);
  assert.deepEqual(comparedLayers(s), {});
});

test("choosing the other side's result swaps the two", () => {
  const s = startCompare(three());
  assert.deepEqual(pair(setSide(s, "left", keyOf(s, "b"))), ["b", "a"]);
  assert.deepEqual(pair(setSide(s, "right", keyOf(s, "c"))), ["a", "c"]);
  assert.deepEqual(pair(swapSides(s)), ["b", "a"]);
  const base = setSide(s, "right", null);
  assert.deepEqual(pair(base), ["a", null]);
  assert.deepEqual(pair(setSide(base, "left", null)), [null, "a"]);
});

test("a new result closes Compare; an update keeps it", () => {
  const s = startCompare(add(add(NO_LAYERS, out(B)), out(A)));
  assert.equal(add(s, out(C)).compare, null);
  assert.deepEqual(pair(add(s, out(A.replace("1.x", "2.y")))), ["a", "b"]);
  const rerun = add(s, { ...out(C), replaces: keyOf(s, "b") });
  assert.deepEqual(pair(rerun), ["a", "c"]);
  assert.equal(comparedLayers(rerun).right?.key, keyOf(rerun, "c"));
  assert.equal(closeCompare(s).compare, null);
  const closed = closeCompare(s);
  assert.equal(closeCompare(closed), closed);
});

test("removing a compared result leaves the base map on its side, or closes", () => {
  const s = startCompare(three());
  const one = removeLayer(s, keyOf(s, "b"));
  assert.deepEqual(pair(one), ["a", null]);
  assert.equal(removeLayer(one, keyOf(s, "a")).compare, null);
  assert.deepEqual(pair(removeLayer(s, keyOf(s, "c"))), ["a", "b"]);
});

test("results in different places are apart", () => {
  const s = startCompare(add(add(NO_LAYERS, out(B)), out(A)));
  assert.equal(apart(s), false);
  const far = {
    ...s,
    layers: s.layers.map((l, i) =>
      i ? { ...l, bounds: [[10, 10], [11, 11]] as LatLngBounds } : l,
    ),
  };
  assert.equal(apart(far), true);
  assert.equal(apart(setSide(far, "right", null)), false);
});

test("a result that is there again is no longer marked as lost", () => {
  const s = add(NO_LAYERS, out(A));
  const lost = { ...s, layers: [{ ...s.layers[0], lost: "expired" as const }] };
  assert.equal(add(lost, out(A)).layers[0].lost, undefined);
});
