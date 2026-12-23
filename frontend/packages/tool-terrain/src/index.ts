import { lazyRetry } from '@terrax/ui/chunks.ts';
import { INSIDE_ONLY, registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'terrain',
  name: 'Terrain',
  group: 'Elevation',
  summary: 'Derive slope, aspect, relief, streams and watersheds from an elevation model.',
  measures: ['Slope, aspect, hillshade and relief', 'Streams, Strahler order and watersheds', 'Contours (GeoJSON)'],
  formats: 'DEM GeoTIFF (SRTM, ASTER, Copernicus)',
  mark: 'Te',
  component: lazyRetry(() => import('./TerrainTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { terrain: 'Terrain', hydrology: 'Hydrology', contours: 'Contours' },
});
