// The bundled places and countries, and the searches over them. Runs in geo.worker.ts, off the screen's thread.
import { geoArea, geoCentroid, geoContains } from 'd3-geo';
import type { Feature, FeatureCollection, Geometry, MultiPolygon, Polygon } from 'geojson';
import { feature } from 'topojson-client';

/** A search result: where to fly, and whether to open the place card there. */
export interface PlaceHit {
  name: string;
  detail: string;
  lat: number;
  lon: number;
  zoom: number;
  kind: 'coords' | 'place' | 'country';
}

/** Natural Earth populated place: name, lat, lon, min zoom, population, rank (served by /api/maps/vector/places). */
export type PlaceRow = [string, number, number, number, number, number];

export interface PlaceIndex {
  places: { name: string; key: string; lat: number; lon: number; pop: number }[];
  countries: { name: string; key: string; lat: number; lon: number }[];
  /** Country containing a point (Natural Earth 1:50m), or null at sea. */
  countryAt: (lat: number, lon: number) => string | null;
}

/** Builds the index from the populated places and the Natural Earth 1:50m countries (world-atlas topology). */
export function buildIndex(rows: PlaceRow[], topology: unknown): PlaceIndex {
  const t = topology as Parameters<typeof feature>[0] & { objects: { countries: never } };
  const fc = feature(t, t.objects.countries) as unknown as FeatureCollection<Geometry, { name?: string }>;
  // A country's main landmass: its largest polygon, so the view does not land between, say, Alaska and Hawaii.
  const main = (g: Geometry): Feature<Polygon> | Feature<MultiPolygon> => {
    if (g.type !== 'MultiPolygon') return { type: 'Feature', properties: {}, geometry: g as Polygon };
    const polys = g.coordinates.map(c => ({ type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: c } }) as Feature<Polygon>);
    return polys.reduce((a, b) => (geoArea(b) > geoArea(a) ? b : a));
  };
  const cache = new Map<string, string | null>();
  const countryAt = (lat: number, lon: number) => {
    const k = `${lat},${lon}`;
    if (!cache.has(k)) cache.set(k, fc.features.find(f => f.geometry && geoContains(f, [lon, lat]))?.properties?.name ?? null);
    return cache.get(k)!;
  };
  return {
    countryAt,
    places: rows.map(r => ({ name: r[0], key: fold(r[0]), lat: r[1], lon: r[2], pop: r[4] })),
    countries: fc.features
      .filter(f => f.properties?.name && f.geometry)
      .map(f => {
        const [lon, lat] = geoCentroid(main(f.geometry));
        return { name: f.properties!.name!, key: fold(f.properties!.name!), lat, lon };
      }),
  };
}

/** Lower case without accents, so "sao paulo" finds "São Paulo". */
export function fold(s: string): string {
  return s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
}

/** Up to `limit` matches: names starting with the text first (bigger places first), then names containing it. */
export function searchIndex(index: PlaceIndex, text: string, limit = 8): PlaceHit[] {
  const q = fold(text);
  if (q.length < 2) return [];
  const countries = index.countries.filter(c => c.key.startsWith(q) || (q.length >= 3 && c.key.includes(q)));
  const starts = index.places.filter(p => p.key.startsWith(q));
  const contains = q.length >= 3 ? index.places.filter(p => !p.key.startsWith(q) && p.key.includes(q)) : [];
  const byPop = (a: { pop: number }, b: { pop: number }) => b.pop - a.pop;
  const shownCountries = countries.slice(0, 3);
  return [
    ...shownCountries.map(c => ({ name: c.name, detail: 'Country', lat: c.lat, lon: c.lon, zoom: 4, kind: 'country' as const })),
    ...[...starts.sort(byPop), ...contains.sort(byPop)].slice(0, limit - shownCountries.length).map(p => ({
      name: p.name,
      detail: [index.countryAt(p.lat, p.lon), p.pop ? `${p.pop.toLocaleString('en')} people` : null].filter(Boolean).join(' · ') || 'Place',
      lat: p.lat,
      lon: p.lon,
      zoom: 10,
      kind: 'place' as const,
    })),
  ];
}
