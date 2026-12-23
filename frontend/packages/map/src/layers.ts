import type { FeatureCollection } from "geojson";
import type { ResultImage } from "@terrax/core/api.ts";
import type { LatLngBounds } from "@terrax/core/geo.ts";
import type { ToolId, ToolOutput } from "@terrax/core/output.ts";
import { toolInfo } from "@terrax/ui/registry.ts";

/** A result kept on the map. */
export interface ResultLayer {
  key: string;
  name: string;
  tool: ToolId;
  /** The analysed file(s). */
  source: string;
  createdAt: string;
  visible: boolean;
  opacity: number;
  /** Draw the result's shapes, or its footprint when it has none. */
  shapes: boolean;
  bounds: LatLngBounds;
  image: ResultImage | null;
  geojson: FeatureCollection | null;
}

export interface LayerState {
  /** The first is the top of the map. */
  layers: ResultLayer[];
  /** Where the map should go: a new array each time it should move. */
  zoom: LatLngBounds | null;
}

export const NO_LAYERS: LayerState = { layers: [], zoom: null };
const MAX_NAME = 80;

const boundsOf = (out: ToolOutput): LatLngBounds | null =>
  out.map?.bounds ?? out.map?.image?.bounds ?? null;
const sameBounds = (a: LatLngBounds, b: LatLngBounds) =>
  a.flat().join() === b.flat().join();

const overlap = (a: LatLngBounds, b: LatLngBounds) =>
  a[0][0] <= b[1][0] &&
  b[0][0] <= a[1][0] &&
  a[0][1] <= b[1][1] &&
  b[0][1] <= a[1][1];

/** What identifies a result: its picture's address without the signed token, or the tool and file for shapes alone.
 *  Null: the result has no place on the map. */
export function resultKey(out: ToolOutput): string | null {
  if (!boundsOf(out)) return null;
  const image = out.map?.image;
  if (!image?.bounds) return `${out.tool}:${out.name}`;
  const [path, query = ""] = image.url.split("?");
  const rest = query
    .split("&")
    .filter((p) => p && !p.startsWith("t="))
    .join("&");
  return rest ? `${path}?${rest}` : path;
}

/** Adds a result on top and switches the others off, or updates the layer it already has (or replaces) in its place. */
export function addResult(
  s: LayerState,
  out: ToolOutput,
  now: Date,
): LayerState {
  const key = resultKey(out);
  const at = boundsOf(out);
  if (!key || !at) return s;
  const bounds: LatLngBounds = [[...at[0]], [...at[1]]];
  const image = out.map?.image?.bounds ? out.map.image : null;
  const fresh = {
    source: out.name,
    bounds,
    image,
    geojson: out.map?.geojson ?? null,
  };
  // Shapes alone have only a tool and a file name to go by, and names repeat (every first drawing is "Drawn plot"):
  // they are the same result only where they overlap.
  const old = image
    ? (s.layers.find((l) => l.key === key) ??
      s.layers.find((l) => l.key === out.replaces))
    : s.layers.find(
        (l) =>
          !l.image &&
          l.tool === out.tool &&
          l.source === out.name &&
          overlap(l.bounds, bounds),
      );
  const hidden = s.layers.map((l) => ({ ...l, visible: false }));
  if (old && !image && !old.visible && s.layers[0] !== old) {
    // Switched off by a later result, not by the user: measured again, it is shown on top like a new one.
    const again = { ...old, ...fresh, key: old.key, visible: true };
    return {
      layers: [again, ...hidden.filter((l) => l.key !== old.key)],
      zoom: bounds,
    };
  }
  if (old) {
    const next = { ...old, ...fresh, key: image ? key : old.key };
    return {
      layers: s.layers.map((l) => (l === old ? next : l)),
      zoom: sameBounds(old.bounds, bounds) ? s.zoom : bounds,
    };
  }
  let unique = key;
  for (let n = 2; s.layers.some((l) => l.key === unique); n++)
    unique = `${key}#${n}`;
  const layer: ResultLayer = {
    ...fresh,
    key: unique,
    name: image?.label ?? toolInfo(out.tool).name,
    tool: out.tool,
    createdAt: now.toISOString(),
    visible: true,
    opacity: 0.75,
    shapes: true,
  };
  return {
    layers: [layer, ...hidden],
    zoom: bounds,
  };
}

export function patchLayer(
  s: LayerState,
  key: string,
  p: Partial<Pick<ResultLayer, "visible" | "opacity" | "shapes">>,
): LayerState {
  return {
    ...s,
    layers: s.layers.map((l) => (l.key === key ? { ...l, ...p } : l)),
  };
}

/** An empty name keeps the old one. */
export function renameLayer(
  s: LayerState,
  key: string,
  name: string,
): LayerState {
  const n = name.trim().slice(0, MAX_NAME);
  if (!n) return s;
  return {
    ...s,
    layers: s.layers.map((l) => (l.key === key ? { ...l, name: n } : l)),
  };
}

/** One step up (-1) or down (1) the list. */
export function moveLayer(s: LayerState, key: string, by: -1 | 1): LayerState {
  const i = s.layers.findIndex((l) => l.key === key);
  const j = i + by;
  if (i < 0 || j < 0 || j >= s.layers.length) return s;
  const layers = [...s.layers];
  [layers[i], layers[j]] = [layers[j], layers[i]];
  return { ...s, layers };
}

export function removeLayer(s: LayerState, key: string): LayerState {
  const layers = s.layers.filter((l) => l.key !== key);
  return layers.length ? { ...s, layers } : NO_LAYERS;
}

export function zoomToLayer(s: LayerState, key: string): LayerState {
  const l = s.layers.find((x) => x.key === key);
  return l ? { ...s, zoom: [[...l.bounds[0]], [...l.bounds[1]]] } : s;
}

/** Whether the list outlives a change of account: a guest's work moves into the account they sign in to. */
export const keepsLayers = (before: string | null, after: string | null) =>
  before === null || before === after;
