import { useState } from 'react';
import type { RasterMeta, StoredFile } from '@terrax/core/api.ts';
import { handOffToForest, pendingForest, type ForestMode, type ForestSlot } from '@terrax/core/forestHandoff.ts';
import { lazyRetry } from '@terrax/ui/chunks.ts';
import DataWorkspace, { type Live } from '@terrax/ui/data/DataWorkspace.tsx';
import { tools, type ToolProps } from '@terrax/ui/registry.ts';
import { useToast } from '@terrax/ui/toast.tsx';

const SentinelSearchPanel = lazyRetry(() => import('@terrax/ui/SentinelSearchPanel.tsx'));
const RawProductPanel = lazyRetry(() => import('../RawProductPanel'));
const StackPanel = lazyRetry(() => import('../StackPanel'));

const SAMPLES = [
  { file: 'satellite_4band_synthetic.tif', label: 'Synthetic 4-band scene' },
  { file: 'ndvi_data.csv', label: 'NDVI / EVI series' },
];

const HANDOFF_LABEL: Record<ForestMode, Record<ForestSlot, string>> = {
  ndvi: { a: 'earlier image', b: 'later image' },
  burn: { a: 'pre-fire image', b: 'post-fire image' },
};

export default function SatelliteTool({ onOutput, boundary, target, openFetch, onOpenTool }: ToolProps) {
  const notify = useToast();
  const [handed, setHanded] = useState(() => pendingForest().length);
  const forest = tools().some(t => t.id === 'forest');

  const handOff = (file: StoredFile<RasterMeta>, live: Live, mode: ForestMode, slot: ForestSlot) => {
    handOffToForest({ mode, slot, file, bands: live.bands });
    setHanded(pendingForest().length);
    notify(`${file.name} is the ${HANDOFF_LABEL[mode][slot]} for ${mode === 'burn' ? 'burn severity' : 'Forest loss'}.`, 'success');
  };

  /** Buttons that hand a cloud-free composite to Forest loss. */
  const actions = (file: StoredFile<RasterMeta>, live: Live | undefined, busy: boolean) =>
    forest && (
      <>
        {live?.kind === 'composite' &&
          (live.mission === 'landsat' ? (['ndvi', 'burn'] as const) : (['ndvi'] as const)).flatMap(mode =>
            (['a', 'b'] as const).map(slot => (
              <button key={mode + slot} type="button" className="btn btn-small" id={`handoff-${mode}-${slot}`} disabled={busy} onClick={() => handOff(file, live, mode, slot)}>
                Use as {mode === 'burn' ? 'burn ' : 'Forest loss '}
                {HANDOFF_LABEL[mode][slot]}
              </button>
            )),
          )}
        {handed > 0 && onOpenTool && (
          <button type="button" className="btn btn-small btn-primary" id="handoff-open" onClick={() => onOpenTool('forest')}>
            Open Forest loss ({handed} image{handed === 1 ? '' : 's'} ready)
          </button>
        )}
        {live?.kind === 'scene' && (
          <p className="field-hint">
            For Forest loss, tick several scenes and make a cloud-free composite: Forest loss does not apply a single scene’s cloud mask, so clouds would count as loss.
          </p>
        )}
      </>
    );

  return (
    <DataWorkspace
      tool="satellite"
      intro="Upload a multispectral GeoTIFF (Sentinel-2, Landsat, PlanetScope…) to view composites and compute spectral indices, or a vegetation-index time series (CSV/XLSX) for trend analysis."
      label="Satellite scene or index series"
      hint="Multiband GeoTIFF · CSV · XLSX"
      accept=".tif,.tiff,.csv,.tsv,.txt,.xlsx"
      samples={SAMPLES}
      onOutput={onOutput}
      boundary={boundary}
      actions={actions}
      panels={load => (
        <>
          <SentinelSearchPanel target={target} boundary={boundary} onRaster={load.liveRaster} defaultOpen={openFetch} />
          <RawProductPanel onRaster={load.stacked} />
          <StackPanel onOutput={onOutput} boundary={boundary} />
        </>
      )}
    />
  );
}
