import { lazyRetry } from '@terrax/ui/chunks.ts';
import { INSIDE_ONLY, registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'landcover',
  name: 'Land cover',
  group: 'Remote sensing',
  summary: 'Group pixels into spectral classes, name them and measure their areas.',
  measures: ['k-means clusters or a random forest from training shapes', 'Area and share per class', 'Validation sample, accuracy and area estimates with 95 % CIs'],
  formats: 'Multiband GeoTIFF',
  mark: 'Lc',
  component: lazyRetry(() => import('./LandCoverTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { landcover: 'Land cover' },
});
