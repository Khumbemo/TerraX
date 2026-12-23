import { lazyRetry } from '@terrax/ui/chunks.ts';
import { INSIDE_ONLY, registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'forest',
  name: 'Forest loss',
  group: 'Forestry',
  summary: 'Estimate where and how much forest was lost between two dates.',
  measures: ['Forest area, loss and regrowth in hectares', 'Hansen loss by year · dNBR burn severity', 'Minimum mapping unit and loss polygons'],
  formats: 'Two NDVI or Red/NIR GeoTIFFs · Hansen lossyear GeoTIFF',
  mark: 'Fo',
  component: lazyRetry(() => import('./ForestLossTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { forest: 'Forest loss' },
});
