import { lazyRetry } from '@terrax/ui/chunks.ts';
import { registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'canopy',
  name: 'Canopy height',
  group: 'Elevation',
  summary: 'Canopy height, cover and tree tops from LiDAR or surface and terrain models.',
  measures: ['Canopy height model from LAS/LAZ', 'Canopy cover (2 m and FAO 5 m) and height classes', 'Tree tops with heights (GeoJSON)'],
  formats: 'LAS · LAZ · DSM + DTM or CHM GeoTIFF',
  mark: 'Ch',
  component: lazyRetry(() => import('./CanopyTool')),
  map: true,
  boundaryNote: null,
  jobs: { canopy: 'Canopy height' },
});
