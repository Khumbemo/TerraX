import type { GeoAnswer, GeoAsk } from './geoWorker';
import { buildIndex, searchIndex, type PlaceIndex } from './placeIndex';

const scope = self as unknown as { onmessage: ((e: MessageEvent<GeoAsk>) => void) | null; postMessage: (m: GeoAnswer) => void };
let index: PlaceIndex | null = null;

scope.onmessage = ({ data: m }) => {
  try {
    if (m.op === 'load') index = buildIndex(m.rows, m.topology);
    if (!index) throw new Error('The place list is not loaded.');
    const value = m.op === 'country' ? index.countryAt(m.lat, m.lon) : m.op === 'search' ? searchIndex(index, m.text) : null;
    scope.postMessage({ id: m.id, value });
  } catch (err) {
    scope.postMessage({ id: m.id, error: err instanceof Error ? err.message : String(err) });
  }
};
