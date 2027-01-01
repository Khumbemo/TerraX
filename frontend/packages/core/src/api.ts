// Client for the TerraX Python API (FastAPI). Files are uploaded once and
// referred to by id; analyses run as background jobs (Celery workers) that
// the browser polls until they finish. Result pictures, GeoJSON and CSV
// files are served from /api/jobs/{id}/artifacts/.
import { downloadBlob } from './download';
import type { LatLngBounds } from './geo';

/** Base URL of the API: empty for the same origin (the dev server and nginx proxy /api). */
const API_BASE = (import.meta.env?.VITE_API_BASE ?? '').replace(/\/$/, '');

export const apiUrl = (path: string) => (/^https?:\/\//.test(path) ? path : `${API_BASE}${path.startsWith('/') ? '' : '/'}${path}`);

/** Fired when the server needs a sign-in (HTTP 401 outside the sign-in endpoints); the account UI listens for it. */
export const SIGNIN_NEEDED = 'terrax:signin-needed';

function signInNeeded(path: string, status: number, message: string) {
  if (status === 401 && !path.startsWith('/api/auth/') && typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(SIGNIN_NEEDED, { detail: message }));
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

function detail(json: unknown, status: number): string {
  const d = (json as { detail?: unknown })?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d) && d.length) {
    const first = d[0] as { msg?: string; loc?: unknown[] };
    return `Invalid request: ${first.loc?.slice(1).join('.') ?? ''} ${first.msg ?? ''}`.trim();
  }
  return status === 404 ? 'Not found on the server (it may have expired).' : `The server returned HTTP ${status}.`;
}

let firstWrite: Promise<unknown> | null = null;
let identified = false;

/**
 * Sends a request that can create something on the server (an upload, a sample, a job, a report). A browser without
 * a guest cookie gets one from its first such request; two sent at once would get two different guests, and the
 * browser would keep only one, so whatever was made under the other would no longer be found. Until the server has
 * answered one, these requests therefore go one at a time; after that, freely. Reads never wait.
 */
export async function oneIdentity<T>(send: () => Promise<T>): Promise<T> {
  if (identified) return send();
  if (firstWrite) {
    await firstWrite.catch(() => undefined);
    return oneIdentity(send);
  }
  const p = send();
  firstWrite = p;
  try {
    const value = await p;
    identified = true;
    return value;
  } catch (err) {
    // An answer from the server, even an error, carries the cookie; a request that never arrived (offline, cancelled) does not.
    if (err instanceof ApiError && err.status !== 0) identified = true;
    throw err;
  } finally {
    firstWrite = null;
  }
}

const READS = new Set(['GET', 'HEAD', 'OPTIONS']);

export function request<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  return READS.has((init.method ?? 'GET').toUpperCase()) ? send<T>(path, init) : oneIdentity(() => send<T>(path, init));
}

async function send<T>(path: string, init: RequestInit & { json?: unknown }): Promise<T> {
  const { json, headers, ...rest } = init;
  let res: Response;
  try {
    res = await fetch(apiUrl(path), {
      credentials: 'include', // the session or guest cookie, also when the API is on another origin (VITE_API_BASE)
      ...rest,
      headers: { ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}), ...headers },
      body: json !== undefined ? JSON.stringify(json) : rest.body,
    });
  } catch (err) {
    if ((err as Error)?.name === 'AbortError') throw err;
    throw new ApiError('Could not reach the TerraX server. Check that the API is running and your connection works.', 0);
  }
  const body = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    const message = detail(body, res.status);
    signInNeeded(path, res.status, message);
    throw new ApiError(message, res.status);
  }
  return body as T;
}

// ── Files ────────────────────────────────────────────────────────────────

export type FileKind = 'raster' | 'table' | 'image' | 'vector' | 'pointcloud' | 'archive' | 'other';

export interface RasterMeta {
  filename: string;
  sizeBytes: number;
  width: number;
  height: number;
  bands: number;
  noData: number | null;
  bbox: [number, number, number, number] | null;
  epsg: number | null;
  geographic: boolean;
  latLngBounds: LatLngBounds | null;
  pixelSize: [number, number] | null;
  bandNames: string[];
  dtype: string;
  warnings: string[];
  guessedBands: Partial<Record<string, number>>;
  error?: string;
}

export interface TableMeta {
  kind: 'table';
  filename: string;
  format: string;
  sizeBytes: number;
  columns: { name: string; kind: 'number' | 'date' | 'text'; filled: number }[];
  rowCount: number;
  timeColumn: string | null;
  intervalDays: number | null;
  minIntervalDays: number | null;
  defaultMetric: string | null;
  numericColumns: string[];
  warnings: string[];
  error?: string;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export interface StoredFile<M = Record<string, any>> {
  id: string;
  name: string;
  size: number;
  kind: FileKind;
  created: number;
  meta: M & { error?: string };
  sample: boolean;
  /** Signed, expiring token that opens the file's pictures (composites) without cookies, e.g. from an API on another site. */
  token?: string;
}

/** Uploads a file (with progress) and returns what the server found in it. */
export function uploadFile(file: File, onProgress?: (fraction: number) => void, signal?: AbortSignal): Promise<StoredFile> {
  return oneIdentity(() => sendFile(file, onProgress, signal));
}

function sendFile(file: File, onProgress?: (fraction: number) => void, signal?: AbortSignal): Promise<StoredFile> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', apiUrl('/api/files'));
    xhr.withCredentials = true;
    xhr.responseType = 'json';
    xhr.upload.onprogress = e => e.lengthComputable && onProgress?.(e.loaded / e.total);
    xhr.onload = () => {
      if (xhr.status < 300) return resolve(xhr.response as StoredFile);
      const message = detail(xhr.response, xhr.status);
      signInNeeded('/api/files', xhr.status, message);
      reject(new ApiError(message, xhr.status));
    };
    xhr.onerror = () => reject(new ApiError(`Could not upload ${file.name}: the TerraX server is not reachable.`, 0));
    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));
    if (signal?.aborted) return reject(new DOMException('Upload cancelled', 'AbortError'));
    signal?.addEventListener('abort', () => xhr.abort(), { once: true });
    const form = new FormData();
    form.append('file', file, file.name);
    xhr.send(form);
  });
}

/** Copies a bundled sample into the upload store. */
export const copySample = (name: string) => request<StoredFile>('/api/samples', { method: 'POST', json: { name } });

/** Rejects files the server could not read, with its explanation. */
export function checkFile<M>(f: StoredFile, kinds: FileKind[], what: string): StoredFile<M> {
  if (f.meta?.error) throw new Error(f.meta.error);
  if (!kinds.includes(f.kind)) throw new Error(`${f.name} is not ${what}.`);
  return f as unknown as StoredFile<M>;
}

// ── Jobs ─────────────────────────────────────────────────────────────────

interface JobStatus<T> {
  id: string;
  tool: string;
  state: 'queued' | 'running' | 'done' | 'error' | 'cancelled';
  progress: number;
  message: string;
  result?: T;
  ask?: JobQuestion;
}

/** What only the person can answer before the tool can go on: a setting, for these files. */
export interface JobQuestion {
  setting: string;
  images: string[];
}

/** An analysis that ended without a result, and its question if it stopped with one. */
export class JobError extends Error {
  constructor(
    message: string,
    readonly ask?: JobQuestion,
  ) {
    super(message);
  }
}

export interface JobProgress {
  state: JobStatus<unknown>['state'];
  progress: number;
  message: string;
}

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('Cancelled', 'AbortError'));
    const onAbort = () => {
      clearTimeout(t);
      reject(new DOMException('Cancelled', 'AbortError'));
    };
    const t = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    signal?.addEventListener('abort', onAbort, { once: true });
  });

/** How often in a row a job's state is asked for without an answer: with waits of up to 3 s, for about two minutes. */
const MAX_UNANSWERED = 40;

/** Abort reason for leaving a tool while its job runs: the job goes on and its result is in the history. */
export const LEFT = new DOMException('Left the tool', 'AbortError');

/**
 * Starts a job and polls until it finishes. Rejects with the server's
 * message when the analysis fails. A lost connection or a server that restarts
 * does not end the wait, since the job goes on. Aborting the signal (Cancel, or newer
 * work in its place) also stops the job on the server, except with LEFT.
 */
export async function runJob<T>(
  tool: string,
  inputs: Record<string, unknown>,
  params: Record<string, unknown> = {},
  opts: { onProgress?: (p: JobProgress) => void; signal?: AbortSignal } = {},
): Promise<T> {
  const { signal } = opts;
  if (signal?.aborted) throw new DOMException('Cancelled', 'AbortError');
  // Not abortable: a job whose id never arrived could not be cancelled.
  let st = await request<JobStatus<T>>('/api/jobs', { method: 'POST', json: { tool, inputs, params } });
  let wait = 300;
  let unanswered = 0;
  try {
    while (st.state === 'queued' || st.state === 'running') {
      opts.onProgress?.({ state: st.state, progress: st.progress, message: unanswered ? 'No answer from the server; trying again…' : st.message });
      await sleep(wait, signal);
      wait = Math.min(unanswered ? 3000 : 1500, wait * 1.4);
      try {
        st = await request<JobStatus<T>>(`/api/jobs/${st.id}`, { signal });
        unanswered = 0;
      } catch (err) {
        // Not reached (0), or an error of the server or of what stands before it (502 while the API restarts).
        if (!(err instanceof ApiError) || (err.status !== 0 && err.status < 500)) throw err;
        if (++unanswered > MAX_UNANSWERED) throw new ApiError('The TerraX server has not answered for about two minutes. If the analysis finishes, its result will be in your history.', err.status);
      }
    }
  } catch (err) {
    if (signal?.aborted && signal.reason !== LEFT) request(`/api/jobs/${st.id}/cancel`, { method: 'POST' }).catch(() => undefined);
    throw err;
  }
  if (st.state === 'cancelled') throw new Error('This analysis was cancelled.');
  if (st.state === 'error') throw new JobError(st.message || 'The analysis failed.', st.ask);
  opts.onProgress?.({ state: 'done', progress: 1, message: 'Done' });
  return st.result as T;
}

// ── Shared result shapes ─────────────────────────────────────────────────

export interface Download {
  label: string;
  filename: string;
  url: string;
  mediaType: string;
  features?: number;
  truncated?: number;
}

interface LegendEntry {
  color: string;
  label: string;
}

/** Whether the server no longer has a result's picture. The map cannot tell: it skips missing tiles without an error. */
export async function resultGone(url: string): Promise<boolean> {
  try {
    // Past the browser's cache, which may keep the picture for a day; only the status is needed, not the picture.
    const res = await fetch(apiUrl(url), { credentials: 'include', cache: 'no-store' });
    res.body?.cancel().catch(() => undefined);
    return res.status === 404;
  } catch {
    return false; // not reached: that says nothing about the result
  }
}

export interface ResultImage {
  url: string;
  bounds: LatLngBounds | null;
  label: string;
  legend: LegendEntry[];
  width?: number;
  height?: number;
  ramp?: { min: number; max: number; palette: string };
  /** Full-resolution Web Mercator tiles of a grid larger than the picture, from `minzoom` (where they add detail) to `maxzoom` (native cells). */
  /** `cellM`: a result cell's width and height in metres (CRS units for a projected grid, measured on the ellipsoid for a geographic one). */
  tiles?: { url: string; minzoom: number; maxzoom: number; bounds: [number, number, number, number]; cellM?: [number, number] } | null;
  /** What the web map draws when it leaves some classes clear (the picture and `legend` keep them all). */
  mapLegend?: LegendEntry[];
  /** GeoJSON of patch outlines (exact cell edges) drawn as lines over the tiles. */
  outline?: string;
}

export interface Summary {
  n: number;
  mean: number;
  sd: number;
  min: number;
  max: number;
  median: number;
  q1: number;
  q3: number;
}

export interface Trend {
  n: number;
  olsSlope: number;
  senSlope: number;
  s: number;
  z: number;
  p: number;
  direction: 'increasing' | 'decreasing' | 'no trend';
}

/** Saves an artifact (GeoJSON, CSV …) under its file name. */
export async function downloadArtifact(d: Pick<Download, 'url' | 'filename'>): Promise<void> {
  const res = await fetch(apiUrl(d.url));
  if (!res.ok) throw new Error(`The download failed (HTTP ${res.status}); the result may have expired. Run the analysis again.`);
  await downloadBlob(await res.blob(), d.filename);
}
