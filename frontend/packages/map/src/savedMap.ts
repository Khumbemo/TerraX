// The results on the map as a project keeps them. A project may come from someone else, so everything read from one is
// checked: only links to TerraX's own results and plain colours pass, and an entry that does not is left out.
import type { FeatureCollection } from "geojson";
import type { ResultImage } from "@terrax/core/api.ts";
import type { LatLngBounds } from "@terrax/core/geo.ts";
import type { ToolId } from "@terrax/core/output.ts";
import type { ComparePair, LayerState, ResultLayer } from "./layers";

/** Where the map is. */
export interface MapPlace {
  lat: number;
  lon: number;
  zoom: number;
  bearing: number;
  pitch: number;
}

export interface SavedMap {
  layers: ResultLayer[];
  compare: ComparePair | null;
  at: MapPlace | null;
}

const LINK =
  /^\/api\/jobs\/([a-f0-9]{32})\/(?:artifacts|tiles)\/[^\\%\s#]+$/;
const COLOUR =
  /^(#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})|rgba?\([\d\s.,]+\))$/i;

const isNum = (v: unknown): v is number =>
  typeof v === "number" && Number.isFinite(v);
const isText = (v: unknown): v is string => typeof v === "string";
const isLink = (v: unknown): v is string =>
  isText(v) && LINK.test(v) && !v.includes("..");
const obj = (v: unknown) =>
  (v && typeof v === "object" ? v : {}) as Record<string, unknown>;

/** A link without its signed part, or with a new one. */
function sign(url: string, token?: string): string {
  const [path, query = ""] = url.split("?");
  const rest = query.split("&").filter((p) => p && !p.startsWith("t="));
  if (token) rest.push(`t=${token}`);
  return rest.length ? `${path}?${rest.join("&")}` : path;
}

const signImage = (i: ResultImage, token?: string): ResultImage => ({
  ...i,
  url: sign(i.url, token),
  ...(i.outline && { outline: sign(i.outline, token) }),
  ...(i.tiles && { tiles: { ...i.tiles, url: sign(i.tiles.url, token) } }),
});

/** Null when no result is on the map. */
export function saveMap(s: LayerState, at: MapPlace | null): SavedMap | null {
  if (!s.layers.length) return null;
  const layers = s.layers.map(({ lost: _, ...l }) => ({
    ...l,
    image: l.image && signImage(l.image),
  }));
  return { layers, compare: s.compare, at };
}

function parseBounds(v: unknown): LatLngBounds | null {
  const corner = (c: unknown): c is [number, number] =>
    Array.isArray(c) &&
    c.length === 2 &&
    c.every(isNum) &&
    Math.abs(c[0]) <= 90 &&
    Math.abs(c[1]) <= 360;
  if (!Array.isArray(v) || v.length !== 2 || !v.every(corner)) return null;
  const [[s, w], [n, e]] = v as LatLngBounds;
  return s <= n && w <= e ? [[s, w], [n, e]] : null;
}

/** Undefined: not a legend. */
function parseLegend(v: unknown): ResultImage["legend"] | undefined {
  if (!Array.isArray(v)) return undefined;
  const items = v.map(obj);
  if (!items.every((e) => isText(e.color) && COLOUR.test(e.color) && isText(e.label)))
    return undefined;
  return items.map((e) => ({ color: String(e.color), label: String(e.label) }));
}

function parseTiles(v: unknown): ResultImage["tiles"] {
  const t = obj(v);
  const { url, minzoom, maxzoom, bounds, cellM } = t;
  if (!isLink(url) || !isNum(minzoom) || !isNum(maxzoom)) return null;
  if (!Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(isNum))
    return null;
  const cell = Array.isArray(cellM) && cellM.length === 2 && cellM.every(isNum);
  return {
    url,
    minzoom,
    maxzoom,
    bounds: bounds as [number, number, number, number],
    ...(cell && { cellM: cellM as [number, number] }),
  };
}

/** Null: not a picture of a TerraX result. */
function parseImage(v: unknown): ResultImage | null {
  const i = obj(v);
  const bounds = parseBounds(i.bounds);
  const legend = parseLegend(i.legend);
  const mapLegend = parseLegend(i.mapLegend);
  const tiles = i.tiles ? parseTiles(i.tiles) : null;
  const ramp = obj(i.ramp);
  if (!isLink(i.url) || !bounds || !legend || !isText(i.label)) return null;
  if ((i.mapLegend && !mapLegend) || (i.tiles && !tiles)) return null;
  if (i.outline && !isLink(i.outline)) return null;
  return {
    url: i.url,
    bounds,
    label: i.label,
    legend,
    ...(mapLegend && { mapLegend }),
    ...(isLink(i.outline) && { outline: i.outline }),
    ...(isNum(i.width) && { width: i.width }),
    ...(isNum(i.height) && { height: i.height }),
    ...(isNum(ramp.min) &&
      isNum(ramp.max) && {
        ramp: { min: ramp.min, max: ramp.max, palette: String(ramp.palette) },
      }),
    ...("tiles" in i && { tiles }),
  };
}

function parseLayer(v: unknown): ResultLayer | null {
  const l = obj(v);
  const bounds = parseBounds(l.bounds);
  const image = l.image ? parseImage(l.image) : null;
  const geo = obj(l.geojson);
  if (!bounds || (l.image && !image)) return null;
  if (!isText(l.key) || !l.key || !isText(l.name) || !isText(l.tool)) return null;
  if (!isText(l.source) || !isText(l.createdAt)) return null;
  if (Number.isNaN(Date.parse(l.createdAt))) return null;
  return {
    key: l.key,
    name: l.name,
    tool: l.tool as ToolId,
    source: l.source,
    createdAt: l.createdAt,
    visible: l.visible === true,
    opacity: isNum(l.opacity) ? Math.min(1, Math.max(0, l.opacity)) : 0.75,
    shapes: l.shapes !== false,
    bounds,
    image,
    geojson:
      geo.type === "FeatureCollection" && Array.isArray(geo.features)
        ? (l.geojson as FeatureCollection)
        : null,
  };
}

function parsePlace(v: unknown): MapPlace | null {
  const { lat, lon, zoom, bearing, pitch } = obj(v);
  if (![lat, lon, zoom, bearing, pitch].every(isNum)) return null;
  const p = { lat, lon, zoom, bearing, pitch } as MapPlace;
  const inside =
    Math.abs(p.lat) <= 90 && Math.abs(p.lon) <= 360 && p.zoom >= 0 && p.zoom <= 24;
  return inside && p.pitch >= 0 && p.pitch <= 60 ? p : null;
}

/** The map part of a project; null when it has none or none of its results can be read. */
export function parseMap(json: unknown): SavedMap | null {
  const m = obj(json);
  const layers: ResultLayer[] = [];
  for (const v of Array.isArray(m.layers) ? m.layers : []) {
    const l = parseLayer(v);
    if (l && !layers.some((x) => x.key === l.key)) layers.push(l);
  }
  if (!layers.length) return null;
  const known = (k: unknown) =>
    layers.find((l) => l.image && l.key === k)?.key ?? null;
  const left = known(obj(m.compare).left);
  const right = known(obj(m.compare).right);
  const pair = (left || right) && left !== right;
  return { layers, compare: pair ? { left, right } : null, at: parsePlace(m.at) };
}

const jobOf = (l: ResultLayer) => l.image?.url.match(LINK)?.[1];

/** The jobs whose pictures the results show. */
export const jobIds = (m: SavedMap): string[] => [
  ...new Set(m.layers.flatMap((l) => jobOf(l) ?? [])),
];

/** The results ready for the map: `links` holds a signed link part for each job the user can open. Null: the server was
 *  not reached, so nothing is known about the pictures. `own`: the project is the user's, so a missing picture is gone. */
export function openMap(
  m: SavedMap,
  links: Record<string, string | null> | null,
  own: boolean,
): LayerState {
  const layers = m.layers.map((l): ResultLayer => {
    const job = jobOf(l);
    if (!l.image || !job || !links) return l;
    const token = links[job];
    return token
      ? { ...l, image: signImage(l.image, token) }
      : { ...l, lost: own ? "expired" : "unavailable" };
  });
  return { layers, zoom: null, compare: m.compare };
}
