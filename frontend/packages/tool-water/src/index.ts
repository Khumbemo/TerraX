import { lazyRetry } from '@terrax/ui/chunks.ts';
import { INSIDE_ONLY, registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'water',
  name: 'Water & floods',
  group: 'Remote sensing',
  summary: 'Map open water from optical or radar images, floods between two dates, and how often water was present over many dates; list every lake and pond.',
  measures: [
    'MNDWI / NDWI or Sentinel-1 VV with an automatic threshold',
    'Water bodies: area, perimeter, shape and centre (CSV, GeoJSON)',
    'New water (floods) between two dates; water occurrence over many dates',
    'Turbidity (NDTI) and chlorophyll (NDCI) indicators per lake',
  ],
  formats: 'Sentinel-2 / Landsat GeoTIFF · Sentinel-1 VV GeoTIFF',
  mark: 'Wf',
  component: lazyRetry(() => import('./WaterTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { water: 'Water & floods' },
});
