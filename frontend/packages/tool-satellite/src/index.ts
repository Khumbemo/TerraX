import { lazyRetry } from '@terrax/ui/chunks.ts';
import { INSIDE_ONLY, registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'satellite',
  name: 'Satellite imagery',
  group: 'Remote sensing',
  summary: 'Explore multispectral scenes and compute spectral indices.',
  measures: ['Composites, stretch and pixel inspector', 'NDVI, EVI, SAVI, NDWI, NDMI, NBR, NDBI with cloud masks', 'Multi-date index series and trend'],
  formats: 'Multiband GeoTIFF · index time series CSV/Excel',
  mark: 'Si',
  component: lazyRetry(() => import('./SatelliteTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  takesPlace: true,
  jobs: {
    raster: 'Satellite imagery',
    stack: 'Satellite series',
    sentinel: 'Sentinel-2 scene',
    sentinel_composite: 'Sentinel-2 composite',
    landsat: 'Landsat scene',
    landsat_composite: 'Landsat composite',
    bandstack: 'Raw product',
  },
});
