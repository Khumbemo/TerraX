import { lazyRetry } from '@terrax/ui/chunks.ts';
import { registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'carbon',
  name: 'Carbon & biomass',
  group: 'Forestry',
  summary: 'Estimate tree biomass, carbon stock and CO₂ from a field inventory.',
  measures: ['Biomass and carbon per hectare with 95 % CI', 'Chave 2014 allometry, IPCC root:shoot', 'Basal area, stems and species shares'],
  formats: 'Forest-Capture CSV · CSV or Excel with DBH/GBH and height',
  mark: 'Cb',
  component: lazyRetry(() => import('./CarbonTool')),
  map: false,
  boundaryNote: null,
  jobs: { carbon: 'Carbon & biomass' },
});
