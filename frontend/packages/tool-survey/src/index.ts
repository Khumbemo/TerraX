import { lazyRetry } from '@terrax/ui/chunks.ts';
import { registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'survey',
  name: 'Land survey',
  group: 'Survey',
  summary: 'Measure a plot boundary, walked traverse or set of points.',
  measures: ['Area (m², ha, acres) and perimeter', 'Leg distances and bearings', 'UTM and DMS coordinates'],
  formats: 'GeoJSON · KML/KMZ · GPX · GeoPackage · CSV or Excel (lat/lon) · zipped Shapefile',
  mark: 'Ls',
  component: lazyRetry(() => import('./SurveyTool')),
  map: true,
  boundaryNote: 'Raster tools count only the pixels inside it.',
  jobs: { survey: 'Land survey' },
});
