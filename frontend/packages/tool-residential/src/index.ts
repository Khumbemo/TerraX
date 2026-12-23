import { lazyRetry } from '@terrax/ui/chunks.ts';
import { INSIDE_ONLY, registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'residential',
  name: 'Residential plot',
  group: 'Property',
  summary: 'Compare past and current images of your plot to spot encroachment and neighbouring expansion.',
  measures: ['Past vs current swipe view on your boundary', 'Changes crossing the boundary: area and depth', 'Year-by-year timeline and GeoJSON export'],
  formats: 'GeoTIFF images + boundary · or same-view JPG/PNG',
  mark: 'Rp',
  component: lazyRetry(() => import('./ResidentialPlotTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { residential: 'Residential plot' },
});
