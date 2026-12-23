// Country lookups and place search in a browser worker, so clicking the map and typing never wait for them.
import { request } from '@terrax/core/api.ts';
import type { PlaceHit, PlaceRow } from './placeIndex';

type Work = { op: 'load'; rows: PlaceRow[]; topology: unknown } | { op: 'country'; lat: number; lon: number } | { op: 'search'; text: string };
export type GeoAsk = Work & { id: number };
export type GeoAnswer = { id: number; value?: unknown; error?: string };

export type WorkerLike = Pick<Worker, 'postMessage' | 'terminate' | 'onmessage' | 'onerror'>;

/** Questions to one worker, started and loaded on first use; after a failure the next question starts a new one. */
export function geoClient(start: () => WorkerLike, data: () => Promise<{ rows: PlaceRow[]; topology: unknown }>) {
  let ready: Promise<WorkerLike> | null = null;
  let nextId = 0;
  const waiting = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void }>();

  const send = (w: WorkerLike, work: Work) =>
    new Promise<unknown>((resolve, reject) => {
      const id = ++nextId;
      waiting.set(id, { resolve, reject });
      w.postMessage({ ...work, id });
    });

  const open = async () => {
    const d = await data();
    const w = start();
    w.onmessage = ({ data: a }: MessageEvent<GeoAnswer>) => {
      const q = waiting.get(a.id);
      waiting.delete(a.id);
      if (a.error !== undefined) q?.reject(new Error(a.error));
      else q?.resolve(a.value);
    };
    w.onerror = () => {
      ready = null;
      w.terminate();
      const lost = [...waiting.values()];
      waiting.clear();
      lost.forEach(q => q.reject(new Error('Place search stopped working.')));
    };
    await send(w, { op: 'load', ...d });
    return w;
  };

  return async (work: Exclude<Work, { op: 'load' }>): Promise<unknown> => {
    ready ??= open().catch(err => {
      ready = null;
      throw err;
    });
    return send(await ready, work);
  };
}

const ask = geoClient(
  () => new Worker(new URL('./geo.worker.ts', import.meta.url), { type: 'module' }),
  async () => {
    const [rows, topology] = await Promise.all([
      request<PlaceRow[]>('/api/maps/vector/places').catch(() => [] as PlaceRow[]), // countries still work without them
      import('world-atlas/countries-50m.json').then(m => m.default), // the file the map itself uses
    ]);
    return { rows, topology };
  },
);

/** Name of the country at a point (Natural Earth 1:50m), or null at sea. */
export const countryAt = (lat: number, lon: number) => ask({ op: 'country', lat, lon }) as Promise<string | null>;

/** Places and countries matching a typed name, best first. */
export const searchPlaces = (text: string) => ask({ op: 'search', text }) as Promise<PlaceHit[]>;
