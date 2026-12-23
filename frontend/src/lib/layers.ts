import type { FeatureCollection } from "geojson";
import type { ResultImage } from "./api";
import type { LatLngBounds } from "./geo";
import { toolInfo, type ToolId, type ToolOutput } from "./tools/registry";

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
    key,
    source: out.name,
    bounds,
    image,
    geojson: out.map?.geojson ?? null,
  };
  const old =
    s.layers.find((l) => l.key === key) ??
    s.layers.find((l) => l.key === out.replaces);
  if (old)
    return {
      layers: s.layers.map((l) => (l === old ? { ...l, ...fresh } : l)),
      zoom: sameBounds(old.bounds, bounds) ? s.zoom : bounds,
    };
  const layer: ResultLayer = {
    ...fresh,
    name: image?.label ?? toolInfo(out.tool).name,
    tool: out.tool,
    createdAt: now.toISOString(),
    visible: true,
    opacity: 0.75,
    shapes: true,
  };
  return {
    layers: [layer, ...s.layers.map((l) => ({ ...l, visible: false }))],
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
