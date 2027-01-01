import { Suspense, useEffect, useState, type ReactNode } from 'react';
import { lazyRetry } from '../chunks';
import { apiUrl, runJob, type JobProgress, type RasterMeta, type ResultImage, type StoredFile, type TableMeta } from '@terrax/core/api.ts';
import type { LatLngBounds } from '@terrax/core/geo.ts';
import { formatBytes } from '@terrax/core/report.ts';
import { useToast } from '../toast';
import { useArea } from '../useArea';
import { useJob } from '../useJob';
import { useS2Offsets } from '../S2Offset';
import type { ToolId, ToolOutput } from '@terrax/core/output.ts';
import type { BandMap, QaMaskRef, RasterMode } from '@terrax/core/types.ts';
import type { Boundary } from '@terrax/core/zonal.ts';
import type { MetricAnalysis } from './CoreAnalysisDashboard';
import FileDrop from '../FileDrop';
import JobStatus from '../JobStatus';
import type { RasterDataset } from './RasterPanel';
import { useUpload } from '../ToolKit';
import type { Mission } from '../SentinelSearchPanel';

const CoreAnalysisDashboard = lazyRetry(() => import('./CoreAnalysisDashboard'));
const RasterPanel = lazyRetry(() => import('./RasterPanel'));

/** Shows a stored file in the workspace; tools' own panels (searches, downloads) call these with what they fetched. */
export interface Loaders {
  table: (f: StoredFile, note: string) => Promise<void>;
  liveRaster: (f: StoredFile<RasterMeta>, notes: string[], kind: 'scene' | 'composite', mission: Mission) => Promise<void>;
  stacked: (f: StoredFile<RasterMeta>, notes: string[], bands: BandMap, qa: QaMaskRef | null) => Promise<void>;
}

interface Props {
  /** The tool's id, also the start of its element ids. */
  tool: ToolId;
  intro: string;
  label: string;
  hint: string;
  accept: string;
  samples: { file: string; label: string }[];
  onOutput: (out: ToolOutput | null) => void;
  boundary: Boundary | null;
  /** Buttons for the open raster, beside its download. */
  actions?: (file: StoredFile<RasterMeta>, live: Live | undefined, busy: boolean) => ReactNode;
  /** The tool's own panels, below the result. */
  panels?: (load: Loaders) => ReactNode;
}

interface TableJob {
  name: string;
  markdown: string;
  extraContext: string;
  dataset: TableMeta;
  focus: string | null;
  analyses: Record<string, MetricAnalysis>;
}

interface RasterJob {
  name: string;
  markdown: string;
  dataset: RasterDataset;
  map: { bounds: LatLngBounds | null; image: ResultImage | null };
}

/** Where a fetched raster came from: a single scene or a cloud-free composite, and its band roles. */
export interface Live {
  kind: 'scene' | 'composite';
  mission: Mission;
  bands: BandMap;
}

type Loaded =
  | { kind: 'table'; file: StoredFile<TableMeta>; job: TableJob; note?: string }
  | { kind: 'raster'; file: StoredFile<RasterMeta>; job: RasterJob; notes?: string[]; live?: Live };

const MAX_MB = 500;

/** Upload a table or a raster and look at it: statistics and charts, or bands, indices and pixels. */
export default function DataWorkspace({ tool, intro, label, hint, accept, samples, onOutput, boundary, actions, panels }: Props) {
  const notify = useToast();
  const job = useJob();
  const files = useUpload(['table', 'raster'], 'a table (CSV, TSV, Excel) or GeoTIFF');
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [metric, setMetric] = useState<string | null>(null);
  // An image that could not be opened, kept so that changing or clearing the boundary tries it again.
  const [failed, setFailed] = useState<{ file: StoredFile<RasterMeta>; view: RasterMode; notes?: string[]; message: string } | null>(null);
  const s2 = useS2Offsets();
  const busy = Boolean(job.busy);
  const fail = (m: string) => notify(m, 'error');

  const openTable = async (f: StoredFile<TableMeta>, focus: string | null, note?: string) => {
    setFailed(null);
    const r = await job.run('run', (signal, onProgress) => runJob<TableJob>('table', { file: f.id }, { focus }, { signal, onProgress }), fail);
    if (!r) return false;
    setLoaded({ kind: 'table', file: f, job: r, note });
    setMetric(r.focus);
    return true;
  };

  const openRaster = async (f: StoredFile<RasterMeta>, view: RasterMode, notes?: string[], clearOnError = false) => {
    setFailed(null);
    const analyse = (signal: AbortSignal, onProgress: (p: JobProgress) => void) =>
      inArea(signal, (area, stop) => {
        if (area !== boundary) clearOnError = true; // what is on show was for an earlier boundary
        return runJob<RasterJob>('raster', { file: f.id }, { view, boundary: area }, { signal: stop, onProgress });
      });
    const r = await job.run('run', analyse, (msg, err) => {
      fail(msg);
      s2.settle(err);
      if (clearOnError || loaded?.file.id !== f.id) setFailed({ file: f, view, notes, message: msg });
      if (clearOnError) setLoaded(null);
    });
    if (!r) return false;
    s2.settle();
    if (notes) r.dataset.hints.unshift(...notes);
    setLoaded({ kind: 'raster', file: f, job: r, notes });
    setMetric(null);
    return true;
  };

  const open = async (f: StoredFile) => {
    if (f.kind === 'raster') return openRaster(f as StoredFile<RasterMeta>, { mode: 'band', band: 0 });
    return openTable(f as StoredFile<TableMeta>, (f.meta as TableMeta).defaultMetric);
  };

  const load = async (picked: File | string) => {
    if (typeof picked !== 'string' && picked.size > MAX_MB * 1024 * 1024) return fail(`${picked.name} is larger than ${MAX_MB} MB.`);
    const f = await job.run('upload', signal => (typeof picked === 'string' ? files.sample(picked) : files.upload(picked, signal)), fail);
    if (f && (await open(f))) notify(`Loaded ${f.name}.`, 'success');
  };

  const loadTable = async (f: StoredFile, note: string) => {
    if (await openTable(f as StoredFile<TableMeta>, (f.meta as TableMeta).defaultMetric, note)) notify(`Loaded ${((f.meta as TableMeta).rowCount ?? 0).toLocaleString()} days of data.`, 'success');
  };

  const loadLiveRaster = async (f: StoredFile<RasterMeta>, notes: string[], kind: 'scene' | 'composite', mission: Mission) => {
    // A scene's last band is its cloud flags (Sentinel-2 SCL in band 5, Landsat QA_PIXEL in band 7), applied as a mask; a composite is
    // already cloud-free and its last band counts clear observations.
    const landsat = mission === 'landsat';
    const qa = kind === 'scene' ? (landsat ? ({ band: 6, kind: 'landsat' } as const) : ({ band: 4, kind: 'scl' } as const)) : undefined;
    const bands = landsat ? { blue: 0, green: 1, red: 2, nir: 3, swir1: 4, swir2: 5 } : { blue: 0, green: 1, red: 2, nir: 3 };
    if (await openRaster(f, { mode: 'index', index: 'ndvi', bands, ...(qa ? { qa } : {}) }, notes)) {
      setLoaded(l => (l?.kind === 'raster' && l.file.id === f.id ? { ...l, live: { kind, mission, bands } } : l));
      notify(`Loaded ${f.name}.`, 'success');
    }
  };

  const loadStacked = async (f: StoredFile<RasterMeta>, notes: string[], bands: BandMap, qa: QaMaskRef | null) => {
    if (await openRaster(f, { mode: 'index', index: 'ndvi', bands, ...(qa ? { qa } : {}) }, notes)) notify(`Loaded ${f.name}.`, 'success');
  };

  const changeView = (mode: RasterMode, clearOnError = false) => {
    if (loaded?.kind === 'raster') openRaster(loaded.file, mode, loaded.notes, clearOnError);
  };

  const changeMetric = (m: string) => {
    setMetric(m);
    // The report leads with the chosen variable.
    if (loaded?.kind === 'table') openTable(loaded.file, m, loaded.note);
  };

  // Keep the report and assistant context in step with what is shown.
  useEffect(() => {
    if (!loaded) {
      onOutput(null);
      return;
    }
    if (loaded.kind === 'table') {
      const j = loaded.job;
      const note = loaded.note ? `## Source\n\n- ${loaded.note}\n\n` : '';
      onOutput({ tool, name: j.name, markdown: note + j.markdown, extraContext: note + j.extraContext, fileId: loaded.file.id, focus: metric, summary: { dataset: j.dataset, analyses: Object.fromEntries(Object.entries(j.analyses).map(([k, a]) => [k, { summary: a.summary, trend: a.trend, headline: a.headline, start: a.start, end: a.end, classes: a.classification.basis }])) }, map: { bounds: null } });
    } else {
      const j = loaded.job;
      const { preview: _p, ...summary } = j.dataset;
      onOutput({ tool, name: j.name, markdown: j.markdown, summary, map: j.map, figures: j.map.image ? [{ title: j.map.image.label, url: j.map.image.url }] : [] });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded]);

  // Re-read the current layer when the analysis boundary changes.
  const reread = () => {
    if (failed) openRaster(failed.file, failed.view, failed.notes, true);
    else if (loaded?.kind === 'raster') changeView(loaded.job.dataset.view, true);
  };
  const inArea = useArea(boundary, job.active.includes('run') ? null : reread);

  const ds = loaded?.kind === 'table' ? loaded.job.dataset : loaded?.job.dataset;
  const typeLabel = !loaded
    ? ''
    : loaded.kind === 'raster'
      ? `GeoTIFF · ${loaded.job.dataset.width}×${loaded.job.dataset.height} px · ${loaded.job.dataset.bands} band${loaded.job.dataset.bands === 1 ? '' : 's'}`
      : `${loaded.job.dataset.format} · ${loaded.job.dataset.rowCount.toLocaleString()} rows · ${loaded.job.dataset.columns.length} columns`;
  const warnings = loaded ? [...(loaded.kind === 'table' && loaded.note ? [`Source: ${loaded.note}`] : []), ...(ds?.warnings ?? [])] : [];

  return (
    <div className="tool-body">
      <p className="tool-intro">{intro}</p>
      <FileDrop id={`${tool}-file`} label={label} accept={accept} hint={hint} busy={job.busy === 'upload'} loaded={loaded?.file.name} onFile={f => load(f)} />
      <div className="sample-row">
        <div className="eyebrow">Sample data</div>
        <div className="chip-row">
          {samples.map(s => (
            <button key={s.file} type="button" className="chip" disabled={busy} onClick={() => load(s.file)}>
              {s.label}
            </button>
          ))}
        </div>
      </div>
      <JobStatus job={job} onCancel={job.cancel} />
      {failed && <p className="form-error">{failed.message}</p>}

      {loaded && ds && (
        <>
          <div className="dataset-strip">
            <span className="status-dot" aria-hidden="true" />
            <span className="report-title">{loaded.file.name}</span>
            <span className="muted">
              {typeLabel} · {formatBytes(loaded.file.size)}
            </span>
            <button type="button" className="btn btn-small push-right" onClick={() => setLoaded(null)}>
              Close
            </button>
          </div>
          {loaded.kind === 'raster' && (
            <div className="chip-row" id="satellite-handoff">
              <a className="btn btn-small" id="satellite-download" style={{ textDecoration: 'none' }} href={apiUrl(`/api/files/${loaded.file.id}/content`)} download={loaded.file.name}>
                Download GeoTIFF
              </a>
              {actions?.(loaded.file, loaded.live, busy)}
            </div>
          )}
          {warnings.length > 0 && (
            <ul className="data-notes" aria-label="Data notes">
              {warnings.map(w => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          <Suspense fallback={<div className="loading-block">Loading…</div>}>
            {loaded.kind === 'table' ? (
              metric && loaded.job.analyses[metric] ? (
                <CoreAnalysisDashboard key={loaded.file.id} dataset={loaded.job.dataset} analyses={loaded.job.analyses} metric={metric} onMetricChange={changeMetric} />
              ) : (
                <p className="notice">This table has no numeric columns to analyse.</p>
              )
            ) : (
              <RasterPanel key={loaded.file.id} dataset={loaded.job.dataset} fileId={loaded.file.id} fileToken={loaded.file.token} guessedBands={(loaded.file.meta.guessedBands ?? {}) as BandMap} busy={busy} s2={s2} onChangeView={changeView} />
            )}
          </Suspense>
        </>
      )}
      {panels && <Suspense fallback={<div className="loading-block">Loading…</div>}>{panels({ table: loadTable, liveRaster: loadLiveRaster, stacked: loadStacked })}</Suspense>}
    </div>
  );
}
