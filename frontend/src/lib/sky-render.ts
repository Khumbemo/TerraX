// Drawing for the telemetry panel's pictures: the Earth globe (any viewpoint, real coastlines, day and night from the
// sun's position), lit spheres for the Moon and planets, a starfield and a glowing Sun. Positions are not computed
// here: they come from the server (services/sky.py, IAU SOFA/ERFA). Only the pictures' scale is chosen for clarity.
import { feature } from 'topojson-client';
import land from 'world-atlas/land-110m.json';
import type { MultiPolygon, Polygon } from 'geojson';

export const RAD = Math.PI / 180;

const LAND = feature(land as never, (land as unknown as { objects: { land: never } }).objects.land) as unknown as
  | { features: { geometry: Polygon | MultiPolygon }[] }
  | { geometry: Polygon | MultiPolygon };

/** Natural Earth 1:110m land outlines (world-atlas, public domain) as rings of [lon, lat]. */
export const LAND_RINGS: number[][][] = (() => {
  const geoms = 'features' in LAND ? LAND.features.map(f => f.geometry) : [LAND.geometry];
  const rings: number[][][] = [];
  for (const g of geoms) {
    if (g.type === 'Polygon') rings.push(...g.coordinates);
    else for (const poly of g.coordinates) rings.push(...poly);
  }
  return rings;
})();

/** Canvas pixels per CSS pixel (sharp on high-density screens, capped for speed). */
export const pixelRatio = () => Math.min(typeof window === 'undefined' ? 1 : window.devicePixelRatio || 1, 2);

/** Sizes a square canvas to its CSS width; returns the context, scaled so drawing uses CSS pixels, and that width. */
export function fitCanvas(c: HTMLCanvasElement): { g: CanvasRenderingContext2D; size: number; dpr: number } | null {
  const size = Math.max(120, Math.round(c.clientWidth || 280));
  const dpr = pixelRatio();
  const px = Math.round(size * dpr);
  if (c.width !== px) {
    c.width = px;
    c.height = px;
  }
  const g = c.getContext('2d');
  if (!g) return null;
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { g, size, dpr };
}

// ── Globe ────────────────────────────────────────────────────────────────

/** Per-pixel geometry of an orthographic globe of radius r pixels seen from latitude lat0 (independent of longitude). */
interface GlobeGeometry {
  r: number;
  lat0: number;
  idx: Int32Array;
  sinPhi: Float32Array;
  cosPhi: Float32Array;
  dLam: Float32Array;
}

const geomCache = new Map<string, GlobeGeometry>();

function globeGeometry(r: number, lat0: number): GlobeGeometry {
  const key = `${r}:${lat0}`;
  const hit = geomCache.get(key);
  if (hit) return hit;
  const px = 2 * r;
  const sinP0 = Math.sin(lat0 * RAD),
    cosP0 = Math.cos(lat0 * RAD);
  const idx: number[] = [],
    sp: number[] = [],
    cp: number[] = [],
    dl: number[] = [];
  for (let y = 0; y < px; y++)
    for (let x = 0; x < px; x++) {
      const dx = (x + 0.5 - r) / r,
        dy = (r - y - 0.5) / r;
      const rho = Math.hypot(dx, dy);
      if (rho > 1) continue;
      const c = Math.asin(rho),
        sinc = Math.sin(c),
        cosc = Math.cos(c);
      const phi = rho === 0 ? lat0 * RAD : Math.asin(cosc * sinP0 + (dy * sinc * cosP0) / rho);
      idx.push(y * px + x);
      sp.push(Math.sin(phi));
      cp.push(Math.cos(phi));
      dl.push(rho === 0 ? 0 : Math.atan2(dx * sinc, rho * cosc * cosP0 - dy * sinc * sinP0));
    }
  const g = { r, lat0, idx: Int32Array.from(idx), sinPhi: Float32Array.from(sp), cosPhi: Float32Array.from(cp), dLam: Float32Array.from(dl) };
  if (geomCache.size > 8) geomCache.clear();
  geomCache.set(key, g);
  return g;
}

const scratch = new Map<number, HTMLCanvasElement>();
function scratchCanvas(px: number): HTMLCanvasElement {
  let c = scratch.get(px);
  if (!c) {
    c = document.createElement('canvas');
    c.width = c.height = px;
    scratch.set(px, c);
  }
  return c;
}

const shades = new Map<number, HTMLCanvasElement>();
function shadeScratch(px: number): HTMLCanvasElement {
  let c = shades.get(px);
  if (!c) {
    c = document.createElement('canvas');
    c.width = c.height = px;
    shades.set(px, c);
  }
  return c;
}

export interface GlobeOptions {
  /** Centre and radius in CSS pixels. */
  x: number;
  y: number;
  radius: number;
  dpr: number;
  /** Latitude and longitude at the centre of the view (90 = above the North Pole). */
  lat0: number;
  lon0: number;
  /** Where the sun is overhead. */
  sub: { lat: number; lon: number };
  /** Screen rotation of the picture (radians, clockwise), so the sunlit side can face the drawn Sun. */
  rotate?: number;
  graticule?: boolean;
  /** A point to mark (the target). */
  mark?: { lat: number; lon: number } | null;
  /** The subsolar point as a dot. */
  showSub?: boolean;
}

/**
 * The Earth as an orthographic globe: ocean and land shaded by the sun (with a soft twilight band), coastlines,
 * optional graticule, the subsolar point and a marked place. Drawn through a scratch canvas so it can sit in a scene.
 */
export function drawEarth(g: CanvasRenderingContext2D, o: GlobeOptions) {
  const rPx = Math.max(4, Math.round(o.radius * o.dpr));
  const geo = globeGeometry(rPx, o.lat0);
  const px = 2 * rPx;
  const sc = scratchCanvas(px);
  const ctx = sc.getContext('2d')!;
  const img = ctx.createImageData(px, px);
  const sinD = Math.sin(o.sub.lat * RAD),
    cosD = Math.cos(o.sub.lat * RAD);
  const off = o.lon0 * RAD - o.sub.lon * RAD;
  for (let i = 0; i < geo.idx.length; i++) {
    const sunCos = geo.sinPhi[i] * sinD + geo.cosPhi[i] * cosD * Math.cos(geo.dLam[i] + off);
    const light = Math.max(0, Math.min(1, (sunCos + 0.1) / 0.2));
    const k = geo.idx[i] * 4;
    img.data[k] = 6 + 16 * light;
    img.data[k + 1] = 18 + 52 * light;
    img.data[k + 2] = 38 + 86 * light;
    img.data[k + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);

  const sinP0 = Math.sin(o.lat0 * RAD),
    cosP0 = Math.cos(o.lat0 * RAD),
    lam0 = o.lon0 * RAD;
  const project = (lon: number, lat: number): [number, number] | null => {
    const phi = lat * RAD,
      dl = lon * RAD - lam0;
    const cosc = sinP0 * Math.sin(phi) + cosP0 * Math.cos(phi) * Math.cos(dl);
    if (cosc < 0) return null;
    return [rPx + rPx * Math.cos(phi) * Math.sin(dl), rPx - rPx * (cosP0 * Math.sin(phi) - sinP0 * Math.cos(phi) * Math.cos(dl))];
  };
  const line = (pts: number[][]) => {
    ctx.beginPath();
    let pen = false;
    for (const [lon, lat] of pts) {
      const p = project(lon, lat);
      if (!p) {
        pen = false;
        continue;
      }
      if (pen) ctx.lineTo(p[0], p[1]);
      else ctx.moveTo(p[0], p[1]);
      pen = true;
    }
    ctx.stroke();
  };
  if (o.graticule !== false && o.radius >= 30) {
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.14)';
    ctx.lineWidth = o.dpr * 0.8;
    for (let lon = -180; lon < 180; lon += 30) line(Array.from({ length: 61 }, (_, i) => [lon, -90 + i * 3]));
    for (let lat = -60; lat <= 60; lat += 30) line(Array.from({ length: 121 }, (_, i) => [-180 + i * 3, lat]));
  }
  // Coastlines.
  ctx.strokeStyle = o.radius >= 30 ? 'rgba(148, 197, 230, 0.8)' : 'rgba(148, 210, 180, 0.7)';
  ctx.lineWidth = o.dpr * (o.radius >= 30 ? 1 : 0.7);
  for (const ring of LAND_RINGS) line(ring);
  // Night side darkened over the land lines too.
  const shade = ctx.createImageData(px, px);
  for (let i = 0; i < geo.idx.length; i++) {
    const sunCos = geo.sinPhi[i] * sinD + geo.cosPhi[i] * cosD * Math.cos(geo.dLam[i] + off);
    const dark = 1 - Math.max(0, Math.min(1, (sunCos + 0.1) / 0.2));
    const k = geo.idx[i] * 4;
    shade.data[k + 2] = 8;
    shade.data[k + 3] = Math.round(150 * dark);
  }
  const shadeCanvas = shadeScratch(px);
  shadeCanvas.getContext('2d')!.putImageData(shade, 0, 0);
  ctx.drawImage(shadeCanvas, 0, 0);
  if (o.showSub) {
    const s = project(o.sub.lon, o.sub.lat);
    if (s) {
      ctx.fillStyle = '#f5b84b';
      ctx.beginPath();
      ctx.arc(s[0], s[1], 3.5 * o.dpr, 0, 2 * Math.PI);
      ctx.fill();
    }
  }
  if (o.mark) {
    const t = project(o.mark.lon, o.mark.lat);
    if (t) {
      ctx.strokeStyle = '#34d399';
      ctx.lineWidth = 1.5 * o.dpr;
      ctx.beginPath();
      ctx.arc(t[0], t[1], 5 * o.dpr, 0, 2 * Math.PI);
      ctx.stroke();
      ctx.fillStyle = '#34d399';
      ctx.beginPath();
      ctx.arc(t[0], t[1], 1.8 * o.dpr, 0, 2 * Math.PI);
      ctx.fill();
    }
  }
  // Atmosphere rim.
  ctx.strokeStyle = 'rgba(56, 189, 248, 0.55)';
  ctx.lineWidth = o.dpr;
  ctx.beginPath();
  ctx.arc(rPx, rPx, rPx - o.dpr / 2, 0, 2 * Math.PI);
  ctx.stroke();

  g.save();
  g.translate(o.x, o.y);
  if (o.rotate) g.rotate(o.rotate);
  g.drawImage(sc, -o.radius, -o.radius, 2 * o.radius, 2 * o.radius);
  g.restore();
  // A thin glow of atmosphere outside the disc.
  const halo = g.createRadialGradient(o.x, o.y, o.radius, o.x, o.y, o.radius * 1.18);
  halo.addColorStop(0, 'rgba(56, 189, 248, 0.28)');
  halo.addColorStop(1, 'rgba(56, 189, 248, 0)');
  g.fillStyle = halo;
  g.beginPath();
  g.arc(o.x, o.y, o.radius * 1.18, 0, 2 * Math.PI);
  g.fill();
}

// ── Lit spheres (Moon and planets) ──────────────────────────────────────

export type Surface = (u: number, v: number, w: number) => [number, number, number];

/**
 * A sphere lit by the Sun lying in the picture plane at screen angle `sunAngle` (radians, canvas convention): seen from
 * above the ecliptic, half of each body is lit and the terminator is a diameter. Lambert shading with a little ambient
 * light; `surface` colours a point (u, v right/down on the disc, w towards the viewer).
 */
export function drawBall(g: CanvasRenderingContext2D, x: number, y: number, radius: number, dpr: number, sunAngle: number, surface: Surface, ambient = 0.06) {
  const rPx = Math.max(2, Math.round(radius * dpr));
  const px = 2 * rPx;
  const sc = scratchCanvas(px);
  const ctx = sc.getContext('2d')!;
  const img = ctx.createImageData(px, px);
  const lx = Math.cos(sunAngle),
    ly = Math.sin(sunAngle);
  for (let j = 0; j < px; j++)
    for (let i = 0; i < px; i++) {
      const u = (i + 0.5 - rPx) / rPx,
        v = (j + 0.5 - rPx) / rPx;
      const rr = u * u + v * v;
      if (rr > 1) continue;
      const w = Math.sqrt(1 - rr);
      const lit = Math.max(0, u * lx + v * ly);
      // Soft edge, and limb darkening on the lit side.
      const edge = Math.min(1, (1 - Math.sqrt(rr)) * rPx + 0.5);
      const b = ambient + (1 - ambient) * lit * (0.75 + 0.25 * w);
      const [r, gr, bl] = surface(u, v, w);
      const k = (j * px + i) * 4;
      img.data[k] = r * b;
      img.data[k + 1] = gr * b;
      img.data[k + 2] = bl * b;
      img.data[k + 3] = 255 * edge;
    }
  ctx.putImageData(img, 0, 0);
  g.drawImage(sc, x - radius, y - radius, 2 * radius, 2 * radius);
}

/** A small deterministic noise in [0, 1) for surface texture. */
export function hash(a: number, b: number): number {
  const s = Math.sin(a * 127.1 + b * 311.7) * 43758.5453;
  return s - Math.floor(s);
}

/** Lunar grey with darker maria-like patches (a texture, not a map of the Moon). */
export const moonSurface: Surface = (u, v) => {
  const n = 0.5 * hash(Math.floor(u * 6), Math.floor(v * 6)) + 0.5 * hash(Math.floor(u * 13 + 3), Math.floor(v * 13 + 7));
  const g = 200 - 55 * Math.max(0, n - 0.45);
  return [g, g, g * 0.97];
};

/** Flat colour with soft concentric bands (gas giants seen from above a pole show their bands as rings). */
export function bandedSurface(base: [number, number, number], band: [number, number, number], count: number): Surface {
  return (u, v) => {
    const s = 0.5 + 0.5 * Math.cos(Math.hypot(u, v) * count * Math.PI);
    return [base[0] + (band[0] - base[0]) * s, base[1] + (band[1] - base[1]) * s, base[2] + (band[2] - base[2]) * s];
  };
}

export const flatSurface =
  (c: [number, number, number]): Surface =>
  () =>
    c;

// ── Scenery ──────────────────────────────────────────────────────────────

const starCache = new Map<string, HTMLCanvasElement>();

/** A dark sky with fixed stars (and a faint glow of the galaxy), cached per size. */
export function drawStarfield(g: CanvasRenderingContext2D, size: number, dpr: number, seed = 1) {
  const key = `${size}:${dpr}:${seed}`;
  let c = starCache.get(key);
  if (!c) {
    c = document.createElement('canvas');
    c.width = c.height = Math.round(size * dpr);
    const s = c.getContext('2d')!;
    s.scale(dpr, dpr);
    const bg = s.createRadialGradient(size * 0.5, size * 0.5, size * 0.1, size * 0.5, size * 0.5, size * 0.75);
    bg.addColorStop(0, '#071027');
    bg.addColorStop(1, '#02050d');
    s.fillStyle = bg;
    s.fillRect(0, 0, size, size);
    const glow = s.createLinearGradient(0, size, size, 0);
    glow.addColorStop(0.35, 'rgba(120, 140, 220, 0)');
    glow.addColorStop(0.5, 'rgba(120, 140, 220, 0.07)');
    glow.addColorStop(0.65, 'rgba(120, 140, 220, 0)');
    s.fillStyle = glow;
    s.fillRect(0, 0, size, size);
    const n = Math.round((size * size) / 260);
    for (let i = 0; i < n; i++) {
      const x = hash(i, seed) * size,
        y = hash(seed, i * 1.7) * size;
      const m = hash(i * 3.3, seed * 2.1);
      const r = m > 0.97 ? 1.2 : m > 0.85 ? 0.8 : 0.5;
      const tint = hash(i, 9.1);
      s.fillStyle = tint > 0.8 ? `rgba(255, 220, 180, ${0.4 + 0.5 * m})` : tint < 0.2 ? `rgba(180, 200, 255, ${0.4 + 0.5 * m})` : `rgba(255, 255, 255, ${0.3 + 0.6 * m})`;
      s.beginPath();
      s.arc(x, y, r, 0, 2 * Math.PI);
      s.fill();
    }
    if (starCache.size > 6) starCache.clear();
    starCache.set(key, c);
  }
  g.drawImage(c, 0, 0, size, size);
}

/** The Sun: a bright disc with a soft corona (pulsing very slightly with `t`, seconds). */
export function drawSun(g: CanvasRenderingContext2D, x: number, y: number, radius: number, t: number) {
  const pulse = 1 + 0.04 * Math.sin(t * 1.3);
  const corona = g.createRadialGradient(x, y, radius * 0.6, x, y, radius * 3.2 * pulse);
  corona.addColorStop(0, 'rgba(255, 210, 90, 0.55)');
  corona.addColorStop(0.35, 'rgba(255, 170, 40, 0.18)');
  corona.addColorStop(1, 'rgba(255, 150, 30, 0)');
  g.fillStyle = corona;
  g.beginPath();
  g.arc(x, y, radius * 3.2 * pulse, 0, 2 * Math.PI);
  g.fill();
  const disc = g.createRadialGradient(x - radius * 0.3, y - radius * 0.3, radius * 0.1, x, y, radius);
  disc.addColorStop(0, '#fffbe6');
  disc.addColorStop(0.6, '#ffd54a');
  disc.addColorStop(1, '#f59e0b');
  g.fillStyle = disc;
  g.beginPath();
  g.arc(x, y, radius, 0, 2 * Math.PI);
  g.fill();
}

/** Text with a dark outline, readable over stars and orbits. */
export function label(g: CanvasRenderingContext2D, text: string, x: number, y: number, colour = 'rgba(226, 232, 240, 0.92)', size = 10, align: CanvasTextAlign = 'center') {
  g.font = `${size}px Inter, system-ui, sans-serif`;
  g.textAlign = align;
  g.textBaseline = 'middle';
  g.lineWidth = 3;
  g.strokeStyle = 'rgba(2, 5, 13, 0.85)';
  g.strokeText(text, x, y);
  g.fillStyle = colour;
  g.fillText(text, x, y);
}

/**
 * The Earth's rotation angle (IAU 2000, UT1 ≈ UTC) at a time, in degrees: the angle between the Celestial and
 * Terrestrial Intermediate Origins, ERA = 2π (0.7790572732640 + 1.00273781191135448 (JD − 2451545.0)).
 */
export function earthRotationAngle(ms: number): number {
  const d = ms / 86_400_000 + 2440587.5 - 2451545.0;
  const turns = 0.779057273264 + 0.00273781191135448 * d + (d % 1);
  return (((turns % 1) + 1) % 1) * 360;
}

/** The sun's longitude where it is overhead, from its ecliptic longitude and the Earth's rotation angle (degrees). */
export function subsolarLongitude(sunEclLonDeg: number, obliquityDeg: number, eraDeg: number): { lat: number; lon: number } {
  const l = sunEclLonDeg * RAD,
    e = obliquityDeg * RAD;
  // Right ascension and declination of the Sun (ecliptic latitude ≈ 0); the CIO-based ERA differs from GMST by
  // the equation of the origins (about 0.3° today), which is far below what the picture can show.
  const ra = Math.atan2(Math.sin(l) * Math.cos(e), Math.cos(l)) / RAD;
  const dec = Math.asin(Math.sin(e) * Math.sin(l)) / RAD;
  return { lat: dec, lon: ((((ra - eraDeg + 180) % 360) + 360) % 360) - 180 };
}
