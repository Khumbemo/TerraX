// The telemetry panel's sky models: the Earth and Moon, the Earth around the Sun, and the solar system. Positions and
// every reading come from the server (services/sky.py: IAU SOFA/ERFA); physical facts from NASA's Planetary Fact
// Sheet (services/planet_facts.py). The pictures are views from above the ecliptic (north up, longitudes increasing
// anticlockwise); sizes and distances are not to scale. "Play" steps through positions the server computed.
import { useEffect, useMemo, useRef, useState } from 'react';
import { request } from '@terrax/core/api.ts';
import { RAD, bandedSurface, drawBall, drawEarth, drawStarfield, drawSun, earthRotationAngle, fitCanvas, flatSurface, hash, label, moonSurface, subsolarLongitude, type Surface } from '../lib/sky-render';
import type { TelemetryView } from '@terrax/ui/prefs.tsx';

export const TELEMETRY_VIEWS: [TelemetryView, string][] = [
  ['earth', 'Earth: sun and time'],
  ['moon', 'Earth and Moon'],
  ['orbit', 'Earth around the Sun'],
  ['system', 'Solar system'],
];

type Facts = Record<string, Record<string, number | boolean | null>>;

interface Sky {
  at: string;
  earth: {
    rotationHours: number;
    spinSpeedKmh: number;
    axialTilt: number;
    distanceSunKm: number;
    distanceSunAu: number;
    orbitalSpeedKms: number;
    heliocentricLongitude: number;
    sunLongitude: number;
    lightMinutes: number;
    season: { north: string; south: string };
    events: { name: string; at: string }[];
    perihelion: { at: string; distanceKm: number };
    aphelion: { at: string; distanceKm: number };
    eraDegrees: number;
  };
  moon: {
    distanceKm: number;
    illuminationPct: number;
    elongation: number;
    phase: string;
    waxing: boolean;
    ageDays: number | null;
    lunationDays: number | null;
    events: { name: string; at: string }[];
    altitude: number;
    azimuth: number;
    rise: string | null;
    set: string | null;
    moonLongitude: number;
    sunLongitude: number;
  };
  planets: {
    name: string;
    distanceSunAu: number;
    orbitalSpeedKms: number;
    heliocentricLongitude: number;
    distanceEarthAu?: number;
    lightMinutes?: number;
    altitude?: number;
    azimuth?: number;
  }[];
  facts: Facts;
  factsSource: { name: string; url: string; read: string };
}

type TrackRow = Record<string, number | string>;

/** Display spin of the Earth when not in a time-lapse: one turn every 40 s, as in the Earth view. */
const SPIN_DEG_PER_S = 9;
const OCTANTS = ['New moon', 'Waxing crescent', 'First quarter', 'Waxing gibbous', 'Full moon', 'Waning gibbous', 'Last quarter', 'Waning crescent'];
const PLANET_COLOURS: Record<string, string> = {
  Mercury: '#b5b0a8',
  Venus: '#e8cf8a',
  Earth: '#4c9be8',
  Mars: '#d9603b',
  Jupiter: '#d8b48a',
  Saturn: '#e3d29c',
  Uranus: '#9fe0e8',
  Neptune: '#5b7fe8',
};

const num = (v: number, d = 0) => v.toLocaleString('en-US', { maximumFractionDigits: d, minimumFractionDigits: d });
const when = (iso: string | null | undefined) => (iso ? `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC` : '—');
const hms = (hours: number) => {
  const s = Math.round(hours * 3600);
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min ${s % 60} s`;
};
const compass = (az: number) => ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][Math.round(az / 45) % 8];
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

function Row({ label, value, title }: { label: string; value: string; title?: string }) {
  return (
    <div className="telemetry-row" title={title}>
      <span>{label}</span>
      <span>{value}</span>
    </div>
  );
}

/** Shortest-way interpolation of two longitudes (degrees). */
function lerpAngle(a: number, b: number, f: number): number {
  const d = ((((b - a) % 360) + 540) % 360) - 180;
  return a + d * f;
}

function useSky(target: { lat: number; lon: number }) {
  const [sky, setSky] = useState<Sky | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    let timer = 0;
    let failures = 0;
    // Every minute; after a failure (the server restarting, a dropped connection) again in 5, 10, 20… s, up to 60 s.
    const load = () =>
      request<Sky>(`/api/live/sky?lat=${target.lat}&lon=${target.lon}`).then(
        s => {
          if (!live) return;
          failures = 0;
          setSky(s);
          setError(null);
          timer = window.setTimeout(load, 60_000);
        },
        e => {
          if (!live) return;
          setError(e instanceof Error ? e.message : 'Unavailable');
          timer = window.setTimeout(load, Math.min(60_000, 5000 * 2 ** failures++));
        },
      );
    load();
    const online = () => {
      window.clearTimeout(timer);
      load();
    };
    window.addEventListener('online', online);
    return () => {
      live = false;
      window.clearTimeout(timer);
      window.removeEventListener('online', online);
    };
  }, [target.lat, target.lon]);
  return { sky, error };
}

function useTrack(model: 'moon' | 'orbit' | 'system') {
  const [track, setTrack] = useState<TrackRow[] | null>(null);
  useEffect(() => {
    let live = true;
    let timer = 0;
    let failures = 0;
    setTrack(null);
    // Retried until it loads (5, 10, 20… s, up to 60 s), so a failed first try does not leave "Loading…" for good.
    const load = () =>
      request<{ track: TrackRow[] }>(`/api/live/sky/track?model=${model}`).then(
        r => live && setTrack(r.track),
        () => {
          if (live) timer = window.setTimeout(load, Math.min(60_000, 5000 * 2 ** failures++));
        },
      );
    load();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [model]);
  return track;
}

/** Positions at a fractional index of the track (interpolated), or the live positions when idx is null. */
function at(track: TrackRow[] | null, idx: number | null) {
  if (!track || idx === null) return null;
  const i = Math.min(track.length - 2, Math.floor(idx));
  const f = idx - i;
  const a = track[i];
  const b = track[i + 1];
  const out: Record<string, number> = {};
  for (const k of Object.keys(a)) {
    if (k === 't') continue;
    out[k] = k === 'dist' ? Number(a[k]) + (Number(b[k]) - Number(a[k])) * f : lerpAngle(Number(a[k]), Number(b[k]), f);
  }
  return { values: out, t: String(f < 0.5 ? a.t : b.t) };
}

// Ecliptic longitude → canvas angle: longitude 0 to the right, increasing anticlockwise (canvas y points down).
const ang = (lonDeg: number) => -lonDeg * RAD;

/** Fraction of the way round from the Sun (0 = new moon), for the phase picture. */
const phaseAngle = (moonLon: number, sunLon: number) => ((((moonLon - sunLon) % 360) + 360) % 360) * RAD;

/**
 * The Moon as seen from the Earth's northern hemisphere: lit on the right while waxing, the terminator an ellipse whose
 * width follows the phase angle p (0 new, π full).
 */
function drawPhase(g: CanvasRenderingContext2D, x: number, y: number, r: number, p: number) {
  g.fillStyle = '#1f2937';
  g.beginPath();
  g.arc(x, y, r, 0, 2 * Math.PI);
  g.fill();
  const waxing = p < Math.PI;
  const k = Math.cos(p); // 1 at new moon, −1 at full
  g.fillStyle = '#e5e7eb';
  g.beginPath();
  // The lit half (right while waxing, left while waning), then back along the terminator, an ellipse of half-width
  // |k| r: it bulges towards the lit side for a crescent (k > 0) and away from it for a gibbous moon (k < 0).
  if (waxing) {
    g.arc(x, y, r, -Math.PI / 2, Math.PI / 2, false);
    g.ellipse(x, y, Math.abs(k) * r, r, 0, Math.PI / 2, -Math.PI / 2, k > 0);
  } else {
    g.arc(x, y, r, Math.PI / 2, (3 * Math.PI) / 2, false);
    g.ellipse(x, y, Math.abs(k) * r, r, 0, -Math.PI / 2, Math.PI / 2, k > 0);
  }
  g.fill();
  g.strokeStyle = 'rgba(148, 163, 184, 0.5)';
  g.lineWidth = 1;
  g.beginPath();
  g.arc(x, y, r, 0, 2 * Math.PI);
  g.stroke();
}

interface Scene {
  g: CanvasRenderingContext2D;
  size: number;
  dpr: number;
  /** Seconds since the drawing started (for the Sun's glow and the display spin). */
  t: number;
}

/** Earth (real coastlines, seen from above the North Pole) and the Moon on its orbit, lit by the Sun. */
function drawMoonScene({ g, size, dpr, t }: Scene, moonLon: number, sunLon: number, era: number, obliquity: number, phaseName: string | null, lit: number | null) {
  const c = size / 2;
  drawStarfield(g, size, dpr, 3);
  const sunA = ang(sunLon);
  // The Sun, far off in its direction (sunlight arrives in parallel).
  drawSun(g, c + Math.cos(sunA) * size * 0.6, c + Math.sin(sunA) * size * 0.6, size * 0.075, t);
  label(g, 'Sun', c + Math.cos(sunA) * size * 0.44, c + Math.sin(sunA) * size * 0.44, '#fde68a');
  // Sunlight direction: faint parallel rays across the picture.
  g.strokeStyle = 'rgba(253, 230, 138, 0.06)';
  g.lineWidth = 1;
  for (let k = -3; k <= 3; k++) {
    const ox = -Math.sin(sunA) * k * size * 0.07, oy = Math.cos(sunA) * k * size * 0.07;
    g.beginPath();
    g.moveTo(c + ox + Math.cos(sunA) * size, c + oy + Math.sin(sunA) * size);
    g.lineTo(c + ox - Math.cos(sunA) * size, c + oy - Math.sin(sunA) * size);
    g.stroke();
  }
  // The Moon's orbit, with its direction of travel (anticlockwise seen from the north).
  const ro = size * 0.36;
  g.strokeStyle = 'rgba(148, 163, 184, 0.35)';
  g.setLineDash([2, 4]);
  g.beginPath();
  g.arc(c, c, ro, 0, 2 * Math.PI);
  g.stroke();
  g.setLineDash([]);
  const mA = ang(moonLon);
  const ahead = mA - 0.35;
  g.strokeStyle = 'rgba(203, 213, 225, 0.55)';
  g.lineWidth = 1.5;
  g.beginPath();
  g.arc(c, c, ro, mA - 0.12, ahead, true);
  g.stroke();
  const hx = c + Math.cos(ahead) * ro, hy = c + Math.sin(ahead) * ro;
  const tx = Math.sin(ahead), ty = -Math.cos(ahead); // tangent, direction of motion
  g.fillStyle = 'rgba(203, 213, 225, 0.7)';
  g.beginPath();
  g.moveTo(hx + tx * 5, hy + ty * 5);
  g.lineTo(hx - tx * 1 + Math.cos(ahead) * 3.5, hy - ty * 1 + Math.sin(ahead) * 3.5);
  g.lineTo(hx - tx * 1 - Math.cos(ahead) * 3.5, hy - ty * 1 - Math.sin(ahead) * 3.5);
  g.fill();
  g.lineWidth = 1;
  // The Earth: lit from the Sun's side, turning anticlockwise.
  const sub = subsolarLongitude(sunLon, obliquity, era);
  drawEarth(g, { x: c, y: c, radius: size * 0.17, dpr, lat0: 90, lon0: sub.lon, sub, rotate: sunA - Math.PI / 2, graticule: true });
  label(g, 'N', c, c, 'rgba(226, 232, 240, 0.7)', 8);
  // The Moon.
  const mx = c + Math.cos(mA) * ro, my = c + Math.sin(mA) * ro;
  drawBall(g, mx, my, size * 0.045, dpr, sunA, moonSurface, 0.05);
  const out = 1 + (size * 0.045 + 12) / ro;
  label(g, 'Moon', c + Math.cos(mA) * ro * out, c + Math.sin(mA) * ro * out);
  // Inset: the phase as seen from the Earth.
  const ix = size - 30, iy = size - 34;
  drawPhase(g, ix, iy, 15, phaseAngle(moonLon, sunLon));
  label(g, phaseName ?? '', ix - 22, iy - 4, 'rgba(226, 232, 240, 0.85)', 9, 'right');
  if (lit != null) label(g, `${lit.toFixed(0)} % lit`, ix - 22, iy + 8, 'rgba(148, 163, 184, 0.9)', 9, 'right');
  label(g, 'from Earth', ix, iy + 24, 'rgba(148, 163, 184, 0.8)', 8);
}

/** The Earth on its orbit around the Sun, with the seasons, perihelion and aphelion, and the tilt of its axis. */
function drawOrbitScene({ g, size, dpr, t }: Scene, track: TrackRow[] | null, earthLon: number, era: number, obliquity: number) {
  const c = size / 2;
  drawStarfield(g, size, dpr, 5);
  const R = size * 0.36;
  // Eccentricity 0.017 is nearly a circle: shown five times larger so the changing distance can be seen.
  const radius = (au: number) => R * (1 + (au - 1) * 5);
  if (track && track.length > 2) {
    g.strokeStyle = 'rgba(148, 163, 184, 0.4)';
    g.beginPath();
    track.forEach((p, i) => {
      const r = radius(Number(p.dist)), a = ang(Number(p.lon));
      if (i) g.lineTo(c + Math.cos(a) * r, c + Math.sin(a) * r);
      else g.moveTo(c + Math.cos(a) * r, c + Math.sin(a) * r);
    });
    g.closePath();
    g.stroke();
    // Month marks: the Earth's place on the 1st of each month (from the computed track).
    const seen = new Set<string>();
    for (const p of track) {
      const d = String(p.t);
      const ym = d.slice(0, 7);
      if (seen.has(ym) || Number(d.slice(8, 10)) > 2) continue;
      seen.add(ym);
      const a = ang(Number(p.lon)), r = radius(Number(p.dist));
      g.strokeStyle = 'rgba(203, 213, 225, 0.6)';
      g.beginPath();
      g.moveTo(c + Math.cos(a) * (r - 3), c + Math.sin(a) * (r - 3));
      g.lineTo(c + Math.cos(a) * (r + 3), c + Math.sin(a) * (r + 3));
      g.stroke();
      label(g, ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][Number(d.slice(5, 7)) - 1], c + Math.cos(a) * (r + 13), c + Math.sin(a) * (r + 13), 'rgba(148, 163, 184, 0.9)', 8);
    }
    // Closest and farthest points.
    const near = track.reduce((a, b) => (Number(b.dist) < Number(a.dist) ? b : a));
    const far = track.reduce((a, b) => (Number(b.dist) > Number(a.dist) ? b : a));
    for (const [p, name] of [
      [near, 'perihelion'],
      [far, 'aphelion'],
    ] as [TrackRow, string][]) {
      const a = ang(Number(p.lon)), r = radius(Number(p.dist));
      g.fillStyle = '#f5b84b';
      g.beginPath();
      g.arc(c + Math.cos(a) * r, c + Math.sin(a) * r, 2.2, 0, 2 * Math.PI);
      g.fill();
      label(g, name, c + Math.cos(a) * (r - 14), c + Math.sin(a) * (r - 14), 'rgba(245, 184, 75, 0.9)', 8);
    }
    // The last two months behind the Earth, fading.
    for (const p of track) {
      const back = ((((earthLon - Number(p.lon)) % 360) + 360) % 360);
      if (back <= 0.5 || back > 60) continue;
      const a = ang(Number(p.lon)), r = radius(Number(p.dist));
      g.fillStyle = `rgba(125, 211, 252, ${0.5 * (1 - back / 60)})`;
      g.beginPath();
      g.arc(c + Math.cos(a) * r, c + Math.sin(a) * r, 1.6, 0, 2 * Math.PI);
      g.fill();
    }
  }
  // Equinoxes and solstices: the Earth's heliocentric longitude at each (the Sun's longitude + 180°).
  for (const [lon, text] of [
    [180, 'March equinox'],
    [270, 'June solstice'],
    [0, 'September equinox'],
    [90, 'December solstice'],
  ] as [number, string][]) {
    const a = ang(lon);
    g.strokeStyle = 'rgba(148, 163, 184, 0.16)';
    g.beginPath();
    g.moveTo(c, c);
    g.lineTo(c + Math.cos(a) * R * 0.9, c + Math.sin(a) * R * 0.9);
    g.stroke();
    label(g, text, c + Math.cos(a) * R * 0.5, c + Math.sin(a) * R * 0.5 + (Math.abs(Math.sin(a)) < 0.5 ? 9 : 0), 'rgba(203, 213, 225, 0.75)', 8);
  }
  drawSun(g, c, c, size * 0.06, t);
  // The Earth, lit from the Sun, turning.
  const a = ang(earthLon);
  let r = R;
  if (track && track.length) {
    const nearest = track.reduce((best, p) => (Math.abs(((((Number(p.lon) - earthLon) % 360) + 540) % 360) - 180) < Math.abs(((((Number(best.lon) - earthLon) % 360) + 540) % 360) - 180) ? p : best));
    r = radius(Number(nearest.dist));
  }
  const ex = c + Math.cos(a) * r, ey = c + Math.sin(a) * r;
  const sunDir = Math.atan2(c - ey, c - ex);
  const sunLon = (earthLon + 180) % 360;
  const sub = subsolarLongitude(sunLon, obliquity, era);
  const er = size * 0.05;
  drawEarth(g, { x: ex, y: ey, radius: er, dpr, lat0: 90, lon0: sub.lon, sub, rotate: sunDir - Math.PI / 2, graticule: false });
  // The north end of the axis leans towards ecliptic longitude 90° (towards the Sun at the June solstice), whatever
  // the season: its projection on the orbit's plane, length ∝ sin(tilt).
  const tA = ang(90);
  const len = er + 4 + 22 * Math.sin(obliquity * RAD);
  g.strokeStyle = '#e2e8f0';
  g.lineWidth = 1.5;
  g.beginPath();
  g.moveTo(ex, ey);
  g.lineTo(ex + Math.cos(tA) * len, ey + Math.sin(tA) * len);
  g.stroke();
  g.lineWidth = 1;
  label(g, 'N', ex + Math.cos(tA) * (len + 6), ey + Math.sin(tA) * (len + 6), '#e2e8f0', 9);
  label(g, 'Earth', ex, ey + er + 10);
}

/** Planet sizes in the picture (CSS px), growing with the square root of the true diameter. */
const PLANET_SIZE: Record<string, number> = { Mercury: 3, Venus: 4.2, Earth: 4.4, Mars: 3.5, Jupiter: 8.5, Saturn: 7.5, Uranus: 5.6, Neptune: 5.5 };
const PLANET_SURFACE: Record<string, Surface> = {
  Mercury: flatSurface([181, 176, 168]),
  Venus: flatSurface([232, 207, 138]),
  Earth: (u, v) => (hash(Math.floor(u * 4 + 9), Math.floor(v * 4 + 9)) > 0.6 ? [70, 160, 110] : [76, 155, 232]),
  Mars: flatSurface([217, 96, 59]),
  Jupiter: bandedSurface([216, 180, 138], [170, 120, 90], 4),
  Saturn: bandedSurface([227, 210, 156], [190, 165, 110], 3),
  Uranus: flatSurface([159, 224, 232]),
  Neptune: bandedSurface([91, 127, 232], [70, 100, 200], 2),
};

/** The eight planets around the Sun (distances on a square-root scale), with the asteroid belt. */
function drawSystemScene({ g, size, dpr, t }: Scene, lons: Record<string, number>, au: Record<string, number>, trails: Record<string, number>[]) {
  const c = size / 2;
  drawStarfield(g, size, dpr, 7);
  // Square-root scale so the inner planets are not crowded; Neptune near the edge.
  const scale = (d: number) => size * (0.07 + (0.385 * Math.sqrt(d)) / Math.sqrt(30.5));
  // The main asteroid belt, about 2.2–3.2 au from the Sun.
  for (let i = 0; i < 260; i++) {
    const d = 2.2 + hash(i, 1.3) * 1.0;
    const a = hash(i, 4.7) * 2 * Math.PI;
    g.fillStyle = `rgba(148, 163, 184, ${0.15 + 0.25 * hash(i, 8.8)})`;
    g.fillRect(c + Math.cos(a) * scale(d), c + Math.sin(a) * scale(d), 1, 1);
  }
  for (const name of Object.keys(PLANET_COLOURS)) {
    g.strokeStyle = 'rgba(148, 163, 184, 0.2)';
    g.beginPath();
    g.arc(c, c, scale(au[name] ?? 1), 0, 2 * Math.PI);
    g.stroke();
  }
  drawSun(g, c, c, size * 0.028, t);
  // Recent positions while the time-lapse runs.
  trails.forEach((pos, k) => {
    for (const name of Object.keys(PLANET_COLOURS)) {
      if (pos[name] == null) continue;
      const a = ang(pos[name]), r = scale(au[name] ?? 1);
      g.fillStyle = PLANET_COLOURS[name];
      g.globalAlpha = 0.35 * (1 - k / trails.length);
      g.beginPath();
      g.arc(c + Math.cos(a) * r, c + Math.sin(a) * r, 1.2, 0, 2 * Math.PI);
      g.fill();
    }
  });
  g.globalAlpha = 1;
  // Names go beside each planet, away from the Sun, skipping one that would overlap another or leave the picture.
  const placed: [number, number, number][] = [];
  const spots: [string, number, number, number, number][] = [];
  for (const name of Object.keys(PLANET_COLOURS)) {
    const a = ang(lons[name] ?? 0), r = scale(au[name] ?? 1);
    const x = c + Math.cos(a) * r, y = c + Math.sin(a) * r;
    const pr = PLANET_SIZE[name];
    const sunDir = Math.atan2(c - y, c - x);
    if (name === 'Saturn') {
      g.strokeStyle = 'rgba(227, 210, 156, 0.75)';
      g.lineWidth = 1.6;
      g.beginPath();
      g.ellipse(x, y, pr * 2.1, pr * 1.85, 0.4, 0, 2 * Math.PI);
      g.stroke();
      g.lineWidth = 1;
    }
    drawBall(g, x, y, pr, dpr, sunDir, PLANET_SURFACE[name], 0.12);
    spots.push([name, x, y, a, pr]);
  }
  for (const [name, x, y, a, pr] of [...spots].sort((p, q) => Number(q[0] === 'Earth') - Number(p[0] === 'Earth'))) {
    const w = name.length * 4.6;
    let lx = x + Math.cos(a) * (pr + 4 + w / 2), ly = y + Math.sin(a) * (pr + 8);
    lx = Math.min(size - w / 2 - 3, Math.max(w / 2 + 3, lx));
    ly = Math.min(size - 7, Math.max(7, ly));
    if (!placed.some(([px, py, pw]) => Math.abs(px - lx) < (pw + w) / 2 + 2 && Math.abs(py - ly) < 11)) {
      placed.push([lx, ly, w]);
      label(g, name, lx, ly, 'rgba(203, 213, 225, 0.88)', 8.5);
    }
  }
}

export default function SkyTelemetry({ view, target }: { view: Exclude<TelemetryView, 'earth'>; target: { lat: number; lon: number; name: string } }) {
  const { sky, error } = useSky(target);
  const track = useTrack(view);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [playing, setPlaying] = useState(false);
  const [shownDate, setShownDate] = useState<string | null>(null);
  const idx = useRef<number | null>(null);

  // Time-lapse: the Moon a day a second, the Earth a month a second, the planets 3 months a second.
  const stepsPerSecond = view === 'moon' ? 4 : view === 'orbit' ? 15 : 3;
  useEffect(() => {
    setPlaying(false);
    idx.current = null;
    setShownDate(null);
  }, [view]);

  const au = useMemo(() => Object.fromEntries((sky?.planets ?? []).map(p => [p.name, p.distanceSunAu])), [sky]);

  // One drawing loop: live positions, or the time-lapse through the server's track; stops when the panel is hidden.
  useEffect(() => {
    const c = canvasRef.current;
    if (!c || !sky) return;
    let raf = 0;
    let last = 0;
    let lastLabel = 0;
    let start = 0;
    const frame = (t: number) => {
      if (!start) start = t;
      const dt = last ? Math.min(0.1, (t - last) / 1000) : 0;
      last = t;
      const secs = (t - start) / 1000;
      if (playing && track) {
        const n = (idx.current ?? 0) + dt * stepsPerSecond;
        idx.current = n >= track.length - 1 ? 0 : n;
      }
      const sample = playing ? at(track, idx.current) : null;
      if (sample && t - lastLabel > 200) {
        lastLabel = t;
        setShownDate(sample.t.slice(0, 10));
      }
      const fit = fitCanvas(c);
      if (!fit) return;
      const scene = { ...fit, t: secs };
      const s = sample?.values;
      // The Earth's rotation: the true angle at the time shown in a time-lapse, else turning for display.
      const era = sample ? earthRotationAngle(Date.parse(sample.t)) : (sky.earth.eraDegrees + SPIN_DEG_PER_S * secs) % 360;
      if (view === 'moon') {
        const moonLon = s?.moon ?? sky.moon.moonLongitude, sunLon = s?.sun ?? sky.moon.sunLongitude;
        const p = ((((moonLon - sunLon) % 360) + 360) % 360);
        const name = sample ? OCTANTS[Math.round(p / 45) % 8] : sky.moon.phase;
        const lit = sample ? (100 * (1 - Math.cos(p * RAD))) / 2 : sky.moon.illuminationPct;
        drawMoonScene(scene, moonLon, sunLon, era, sky.earth.axialTilt, name, lit);
      } else if (view === 'orbit') drawOrbitScene(scene, track, s?.lon ?? sky.earth.heliocentricLongitude, era, sky.earth.axialTilt);
      else {
        const trails: Record<string, number>[] = [];
        if (playing && track && idx.current != null)
          for (let k = 1; k <= 14; k++) {
            const back = at(track, Math.max(0, idx.current - k * 0.6));
            if (back && idx.current - k * 0.6 >= 0) trails.push(back.values);
          }
        drawSystemScene(scene, s ?? Object.fromEntries(sky.planets.map(p => [p.name, p.heliocentricLongitude])), au, trails);
      }
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    // Pause while the tab is hidden.
    const vis = () => {
      cancelAnimationFrame(raf);
      if (!document.hidden) {
        last = 0;
        raf = requestAnimationFrame(frame);
      }
    };
    document.addEventListener('visibilitychange', vis);
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener('visibilitychange', vis);
    };
  }, [sky, track, playing, view, au, stepsPerSecond]);

  const dash = error ? 'Unavailable' : '…';
  const f = sky?.facts;
  const ariaLabel = view === 'moon' ? 'Earth and Moon from above the North Pole' : view === 'orbit' ? "The Earth's orbit from above" : 'The planets around the Sun from above';
  return (
    <>
      <canvas ref={canvasRef} className="globe telemetry-canvas sky-model" role="img" aria-label={ariaLabel} id={`sky-${view}`} />
      <div className="globe-status">
        <span className="globe-status-text is-online" id="sky-when">
          {playing && shownDate ? `Time-lapse: ${shownDate}` : sky ? `Now · ${sky.at.slice(0, 16).replace('T', ' ')} UTC` : 'Loading…'}
        </span>
        <button
          type="button"
          className="globe-spin-toggle"
          id="sky-play"
          disabled={!track}
          onClick={() => {
            if (playing) {
              setPlaying(false);
              idx.current = null;
              setShownDate(null);
            } else {
              idx.current = 0;
              setPlaying(true);
            }
          }}
        >
          {playing ? 'Now' : view === 'moon' ? '▶ Month' : view === 'orbit' ? '▶ Year' : '▶ 12 years'}
        </button>
      </div>
      <p className="panel-foot">
        Seen from above the North Pole of the ecliptic; sizes and distances not to scale.
        {view === 'moon' && ' The Earth turns once every 40 s here; in the time-lapse it turns at its true rate for the date shown.'}
        {view === 'orbit' && " The orbit's eccentricity (0.017, nearly a circle) is drawn five times larger so the changing distance can be seen."}
        {view === 'system' && ' Distances on a square-root scale; planet sizes follow the square root of their diameters.'}
      </p>

      {view === 'moon' && (
        <>
          <div className="telemetry-section" id="sky-readings">
            <div className="eyebrow">Moon now</div>
            <Row label="Phase" value={sky ? `${sky.moon.phase}` : dash} />
            <Row label="Lit" value={sky ? `${num(sky.moon.illuminationPct, 1)} %` : dash} title="Illuminated fraction of the disc" />
            <Row label="Age" value={sky?.moon.ageDays != null ? `${num(sky.moon.ageDays, 1)} days` : dash} title="Days since the last new moon" />
            <Row label="Distance" value={sky ? `${num(sky.moon.distanceKm)} km` : dash} title="Centre of the Earth to centre of the Moon" />
            <Row label={`Altitude at ${target.name}`} value={sky ? `${num(sky.moon.altitude, 1)}° ${sky.moon.altitude < 0 ? '(below horizon)' : ''}` : dash} />
            <Row label="Azimuth" value={sky ? `${num(sky.moon.azimuth, 1)}° (${compass(sky.moon.azimuth)})` : dash} />
            <Row label="Next moonrise" value={sky ? when(sky.moon.rise) : dash} />
            <Row label="Next moonset" value={sky ? when(sky.moon.set) : dash} />
          </div>
          <div className="telemetry-section">
            <div className="eyebrow">Coming up</div>
            {sky?.moon.events.map(e => (
              <Row key={e.name} label={e.name} value={when(e.at)} />
            ))}
          </div>
          <div className="telemetry-section">
            <div className="eyebrow">Rotation and orbit</div>
            <Row label="Earth turns once in" value={sky ? hms(sky.earth.rotationHours) : dash} title="The stellar day: one turn relative to the stars (IAU Earth rotation rate)" />
            <Row label={`Spin speed at ${target.name}`} value={sky ? `${num(sky.earth.spinSpeedKmh)} km/h` : dash} />
            <Row label="Moon orbits Earth in" value={f ? `${f.Moon.orbitalPeriod} days` : dash} title="Sidereal month (NASA)" />
            <Row
              label="This lunation"
              value={sky?.moon.lunationDays != null ? `${num(sky.moon.lunationDays, 2)} days` : dash}
              title="Last new moon to the next (varies between about 29.3 and 29.8 days)"
            />
            <Row
              label="Moon turns once in"
              value={f ? `${f.Moon.rotationPeriod} h (${num(Number(f.Moon.rotationPeriod) / 24, 1)} days)` : dash}
              title="The same as its orbit: tidally locked, so it always shows the same face"
            />
          </div>
        </>
      )}

      {view === 'orbit' && sky && (
        <>
          <div className="telemetry-section" id="sky-readings">
            <div className="eyebrow">Earth now</div>
            <Row label="Distance from Sun" value={`${num(sky.earth.distanceSunKm / 1e6, 3)} million km`} />
            <Row label="" value={`${num(sky.earth.distanceSunAu, 5)} au · light ${num(sky.earth.lightMinutes, 2)} min`} />
            <Row label="Orbital speed" value={`${num(sky.earth.orbitalSpeedKms, 2)} km/s`} />
            <Row label="Axial tilt" value={`${num(sky.earth.axialTilt, 3)}°`} title="True obliquity of the ecliptic (IAU 2006 with nutation)" />
            <Row label="Season (north)" value={cap(sky.earth.season.north)} title="Astronomical season, by the Sun's position" />
            <Row label="Season (south)" value={cap(sky.earth.season.south)} />
          </div>
          <div className="telemetry-section">
            <div className="eyebrow">Coming up</div>
            {sky.earth.events.map(e => (
              <Row key={e.name} label={e.name} value={when(e.at)} />
            ))}
            <Row label="Perihelion (closest)" value={`${when(sky.earth.perihelion.at)} · ${num(sky.earth.perihelion.distanceKm / 1e6, 3)} M km`} />
            <Row label="Aphelion (farthest)" value={`${when(sky.earth.aphelion.at)} · ${num(sky.earth.aphelion.distanceKm / 1e6, 3)} M km`} />
          </div>
          <div className="telemetry-section">
            <div className="eyebrow">Orbit (NASA)</div>
            <Row label="Orbital period" value={`${f?.Earth.orbitalPeriod} days`} />
            <Row label="Eccentricity" value={`${f?.Earth.orbitalEccentricity}`} />
            <Row label="Turns once in" value={hms(sky.earth.rotationHours)} title="The stellar day (IAU)" />
          </div>
        </>
      )}

      {view === 'system' && sky && (
        <div className="telemetry-section" id="sky-readings">
          <div className="eyebrow">Planets now</div>
          {sky.planets.map(p => {
            const pf = f?.[p.name];
            const rot = Number(pf?.rotationPeriod);
            return (
              <details key={p.name} className="planet-row">
                <summary>
                  <i className="planet-dot" style={{ background: PLANET_COLOURS[p.name] }} /> {p.name}
                  <span className="planet-sum">
                    {num(p.distanceSunAu, 2)} au{p.altitude != null ? ` · ${p.altitude > 0 ? 'up' : 'set'}` : ''}
                  </span>
                </summary>
                <Row label="From the Sun" value={`${num(p.distanceSunAu, 3)} au (${num(p.distanceSunAu * 149.5978707, 1)} M km)`} />
                {p.distanceEarthAu != null && <Row label="From Earth" value={`${num(p.distanceEarthAu, 3)} au · light ${num(p.lightMinutes ?? 0, 1)} min`} />}
                {p.altitude != null && (
                  <Row label={`In the sky at ${target.name}`} value={`${num(p.altitude, 1)}°, ${compass(p.azimuth ?? 0)}${p.altitude < 0 ? ' (below horizon)' : ''}`} />
                )}
                <Row label="Orbital speed" value={`${num(p.orbitalSpeedKms, 1)} km/s`} />
                {pf && (
                  <>
                    <Row label="Year" value={`${num(Number(pf.orbitalPeriod), Number(pf.orbitalPeriod) < 1000 ? 1 : 0)} days`} />
                    <Row label="Turns once in" value={`${num(Math.abs(rot), 1)} h${rot < 0 ? ' (backwards)' : ''}`} title="Rotation period (NASA); backwards = retrograde" />
                    <Row label="Length of day" value={`${num(Number(pf.lengthOfDay), 1)} h`} title="Noon to noon (NASA)" />
                    <Row label="Axial tilt" value={`${pf.obliquity}°`} />
                    <Row label="Moons" value={`${pf.moons}`} />
                  </>
                )}
              </details>
            );
          })}
          {f?.Pluto && (
            <details className="planet-row">
              <summary>
                <i className="planet-dot" style={{ background: '#a8a29e' }} /> Pluto <span className="planet-sum">dwarf planet</span>
              </summary>
              <Row label="Year" value={`${num(Number(f.Pluto.orbitalPeriod))} days`} />
              <Row label="Turns once in" value={`${num(Math.abs(Number(f.Pluto.rotationPeriod)), 1)} h (backwards)`} />
              <Row label="Axial tilt" value={`${f.Pluto.obliquity}°`} />
              <Row label="Moons" value={`${f.Pluto.moons}`} />
              <p className="field-hint">Facts only: its position is not computed (the IAU routines cover the eight planets).</p>
            </details>
          )}
        </div>
      )}

      {sky && (
        <p className="panel-foot" id="sky-sources">
          Positions: IAU SOFA (ERFA). Facts:{' '}
          <a href={sky.factsSource.url} target="_blank" rel="noopener noreferrer">
            NASA Planetary Fact Sheet
          </a>
          .
        </p>
      )}
      {error && <p className="panel-foot">Sky data unavailable: {error}</p>}
    </>
  );
}
