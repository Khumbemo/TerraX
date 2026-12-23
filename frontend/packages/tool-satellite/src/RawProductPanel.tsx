import { runJob, type RasterMeta, type StoredFile } from '@terrax/core/api.ts';
import { useToast } from '@terrax/ui/toast.tsx';
import type { BandMap, QaMaskRef } from '@terrax/core/types.ts';
import { useJob } from '@terrax/ui/useJob.ts';
import FileDrop from '@terrax/ui/FileDrop.tsx';
import JobStatus from '@terrax/ui/JobStatus.tsx';
import { useUpload } from '@terrax/ui/ToolKit.tsx';

interface StackJob {
  file: StoredFile<RasterMeta>;
  notes: string[];
  bands: BandMap;
  qa: QaMaskRef | null;
}

interface Props {
  /** Opens the stacked image in the satellite tool, as an NDVI view with the scene's cloud mask. */
  onRaster: (f: StoredFile<RasterMeta>, notes: string[], bands: BandMap, qa: QaMaskRef | null) => void;
}

/** Hint added to errors about size: the built-in search reads only the area needed. */
export const SEARCH_HINT = 'To skip the large download, use “Search Sentinel-2 or Landsat scenes”: the server reads only your area, already as reflectance.';

export default function RawProductPanel({ onRaster }: Props) {
  const notify = useToast();
  const job = useJob();
  const uploads = useUpload(['raster', 'archive', 'other'], 'a satellite product file');
  const fail = (m: string) => notify(/upload limit|storage/i.test(m) ? `${m} ${SEARCH_HINT}` : m, 'error');

  const add = async (picked: File[]) => {
    const ids = await job.run(
      'upload',
      async signal => {
        const out: string[] = [];
        for (const p of picked) out.push((await uploads.upload(p, signal)).id);
        return out;
      },
      fail,
    );
    if (!ids) return;
    const r = await job.run('run', (signal, onProgress) => runJob<StackJob>('bandstack', { files: ids }, {}, { signal, onProgress }), fail);
    if (r) onRaster(r.file, r.notes, r.bands, r.qa);
  };

  return (
    <details className="sub-panel live-panel">
      <summary className="eyebrow">Open a raw Sentinel-2 or Landsat download</summary>
      <p className="field-hint">
        Add a Sentinel-2 L2A product (the .SAFE .zip) or a Landsat Collection 2 Level-2 product (the .tar), or their band files with the original names
        (Sentinel-2: B02, B03, B04, B08, optionally B11, B12 and SCL, with MTD_MSIL2A.xml; Landsat: the SR_B bands and QA_PIXEL). TerraX converts them to
        surface reflectance with the agency's own scale and offset and stacks them into one image.
      </p>
      <p className="field-hint">{SEARCH_HINT}</p>
      <FileDrop
        id="raw-product-file"
        label="Satellite product or band files"
        accept=".zip,.tar,.gz,.tgz,.jp2,.tif,.tiff,.xml"
        hint=".zip · .tar · .jp2 · .TIF · MTD_MSIL2A.xml"
        busy={job.busy === 'upload'}
        onFile={f => add([f])}
        onFiles={add}
      />
      <JobStatus job={job} onCancel={job.cancel} />
    </details>
  );
}
