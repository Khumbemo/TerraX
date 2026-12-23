// The tools of the web app, in the order of the start page.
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
  component: lazyRetry(() => import('./components/tools/ForestLossTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { forest: 'Forest loss' },
});

registerTool({
  id: 'carbon',
  name: 'Carbon & biomass',
  group: 'Forestry',
  summary: 'Estimate tree biomass, carbon stock and CO₂ from a field inventory.',
  measures: ['Biomass and carbon per hectare with 95 % CI', 'Chave 2014 allometry, IPCC root:shoot', 'Basal area, stems and species shares'],
  formats: 'Forest-Capture CSV · CSV with DBH/GBH and height',
  mark: 'Cb',
  component: lazyRetry(() => import('./components/tools/CarbonTool')),
  map: false,
  boundaryNote: null,
  jobs: { carbon: 'Carbon & biomass' },
});

registerTool({
  id: 'survey',
  name: 'Land survey',
  group: 'Survey',
  summary: 'Measure a plot boundary, walked traverse or set of points.',
  measures: ['Area (m², ha, acres) and perimeter', 'Leg distances and bearings', 'UTM and DMS coordinates'],
  formats: 'GeoJSON · KML · GPX · CSV (lat/lon) · zipped Shapefile',
  mark: 'Ls',
  component: lazyRetry(() => import('./components/tools/SurveyTool')),
  map: true,
  boundaryNote: 'Raster tools count only the pixels inside it.',
  jobs: { survey: 'Land survey' },
});

registerTool({
  id: 'residential',
  name: 'Residential plot',
  group: 'Property',
  summary: 'Compare past and current images of your plot to spot encroachment and neighbouring expansion.',
  measures: ['Past vs current swipe view on your boundary', 'Changes crossing the boundary: area and depth', 'Year-by-year timeline and GeoJSON export'],
  formats: 'GeoTIFF images + boundary · or same-view JPG/PNG',
  mark: 'Rp',
  component: lazyRetry(() => import('./components/tools/ResidentialPlotTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { residential: 'Residential plot' },
});

registerTool({
  id: 'weather',
  name: 'Weather & climate',
  group: 'Climate',
  summary: 'Analyse rainfall, temperature, humidity, soil moisture, ET and radiation series.',
  measures: ['Trend test and seasonal cycle', 'IMD rainfall categories and rainy days', 'Soil-moisture and humidity classes'],
  formats: 'CSV · TSV · XLSX · climate GeoTIFF',
  mark: 'Wc',
  component: lazyRetry(() => import('./components/tools/WeatherTool')),
  map: false,
  boundaryNote: 'Applies to GeoTIFF grids, not to tables.',
  takesPlace: true,
  jobs: { table: 'Weather & climate' },
});

registerTool({
  id: 'satellite',
  name: 'Satellite imagery',
  group: 'Remote sensing',
  summary: 'Explore multispectral scenes and compute spectral indices.',
  measures: ['Composites, stretch and pixel inspector', 'NDVI, EVI, SAVI, NDWI, NDMI, NBR, NDBI with cloud masks', 'Multi-date index series and trend'],
  formats: 'Multiband GeoTIFF · index time series CSV/XLSX',
  mark: 'Si',
  component: lazyRetry(() => import('./components/tools/SatelliteTool')),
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

registerTool({
  id: 'landcover',
  name: 'Land cover',
  group: 'Remote sensing',
  summary: 'Group pixels into spectral classes, name them and measure their areas.',
  measures: ['k-means clusters or a random forest from training shapes', 'Area and share per class', 'Validation sample, accuracy and area estimates with 95 % CIs'],
  formats: 'Multiband GeoTIFF',
  mark: 'Lc',
  component: lazyRetry(() => import('./components/tools/LandCoverTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { landcover: 'Land cover' },
});

registerTool({
  id: 'radar',
  name: 'Radar (Sentinel-1)',
  group: 'Remote sensing',
  summary: 'Backscatter through cloud: speckle filtering, polarisation indices and change between two dates.',
  measures: ['Lee speckle filter, VV, VH, VH/VV and RVI', 'VH log-ratio change map with areas', 'Change classes as GeoTIFF'],
  formats: 'Sentinel-1 GeoTIFF (VV, VH; dB or linear)',
  mark: 'Sa',
  component: lazyRetry(() => import('./components/tools/RadarTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { radar: 'Radar (Sentinel-1)', sentinel1: 'Sentinel-1 scene' },
});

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
  component: lazyRetry(() => import('./components/tools/WaterTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { water: 'Water & floods' },
});

registerTool({
  id: 'canopy',
  name: 'Canopy height',
  group: 'Elevation',
  summary: 'Canopy height, cover and tree tops from LiDAR or surface and terrain models.',
  measures: ['Canopy height model from LAS/LAZ', 'Canopy cover (2 m and FAO 5 m) and height classes', 'Tree tops with heights (GeoJSON)'],
  formats: 'LAS · LAZ · DSM + DTM or CHM GeoTIFF',
  mark: 'Ch',
  component: lazyRetry(() => import('./components/tools/CanopyTool')),
  map: true,
  boundaryNote: null,
  jobs: { canopy: 'Canopy height' },
});

registerTool({
  id: 'terrain',
  name: 'Terrain',
  group: 'Elevation',
  summary: 'Derive slope, aspect, relief, streams and watersheds from an elevation model.',
  measures: ['Slope, aspect, hillshade and relief', 'Streams, Strahler order and watersheds', 'Contours (GeoJSON)'],
  formats: 'DEM GeoTIFF (SRTM, ASTER, Copernicus)',
  mark: 'Te',
  component: lazyRetry(() => import('./components/tools/TerrainTool')),
  map: true,
  boundaryNote: INSIDE_ONLY,
  jobs: { terrain: 'Terrain', hydrology: 'Hydrology', contours: 'Contours' },
});

registerTool({
  id: 'photo',
  name: 'Space & aerial photos',
  group: 'Imagery',
  summary: 'Estimate green cover in images from satellites, drones or the ISS.',
  measures: ['Vegetation cover (ExG + Otsu) and VARI', 'EXIF GPS location on the map', 'Compare two photos'],
  formats: 'JPG · PNG · WebP',
  mark: 'Ph',
  component: lazyRetry(() => import('./components/tools/PhotoTool')),
  map: true,
  boundaryNote: null,
  jobs: { photo: 'Photos' },
});
