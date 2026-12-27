import { lazyRetry } from '@terrax/ui/chunks.ts';
import { registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'weather',
  name: 'Weather & climate',
  group: 'Climate',
  summary: 'Analyse rainfall, temperature, humidity, soil moisture, ET and radiation series.',
  measures: ['Trend test and seasonal cycle', 'IMD rainfall categories and rainy days', 'Soil-moisture and humidity classes'],
  formats: 'CSV · TSV · Excel · climate GeoTIFF',
  mark: 'Wc',
  component: lazyRetry(() => import('./WeatherTool')),
  map: false,
  boundaryNote: 'Applies to GeoTIFF grids, not to tables.',
  takesPlace: true,
  jobs: { table: 'Weather & climate' },
});
