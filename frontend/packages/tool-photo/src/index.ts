import { lazyRetry } from '@terrax/ui/chunks.ts';
import { registerTool } from '@terrax/ui/registry.ts';

registerTool({
  id: 'photo',
  name: 'Space & aerial photos',
  group: 'Imagery',
  summary: 'Estimate green cover in images from satellites, drones or the ISS.',
  measures: ['Vegetation cover (ExG + Otsu) and VARI', 'EXIF GPS location on the map', 'Compare two photos'],
  formats: 'JPG · PNG · WebP · HEIC',
  mark: 'Ph',
  component: lazyRetry(() => import('./PhotoTool')),
  map: true,
  boundaryNote: null,
  jobs: { photo: 'Photos' },
});
