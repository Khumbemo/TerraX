import { lazyRetry } from '@terrax/ui/chunks.ts';
import { INSIDE_ONLY, registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'radar',
  name: 'Radar (Sentinel-1)',
  group: 'Remote sensing',
  summary: 'Backscatter through cloud: speckle filtering, polarisation indices and change between two dates.',
  measures: ['Lee speckle filter, VV, VH, VH/VV and RVI', 'VH log-ratio change map with areas', 'Change classes as GeoTIFF'],
  formats: 'Sentinel-1 GeoTIFF (VV, VH; dB or linear)',
  mark: 'Sa',
  component: lazyRetry(() => import('./RadarTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { radar: 'Radar (Sentinel-1)', sentinel1: 'Sentinel-1 scene' },
});
