import { useState } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { runJob, type Download, type RasterMeta, type ResultImage, type StoredFile, type Trend } from '@terrax/core/api.ts';
import type { LatLngBounds } from '@terrax/core/geo.ts';
import { INDICES } from '@terrax/ui/data/indices.ts';
import { fmt, fmtP } from '@terrax/core/stats.ts';
import { useToast } from '@terrax/ui/toast.tsx';
import { useJob } from '@terrax/ui/useJob.ts';
import type { ToolOutput } from '@terrax/core/output.ts';
import type { SpectralIndex } from '@terrax/core/types.ts';
import type { Boundary } from '@terrax/core/zonal.ts';
import FileDrop from '@terrax/ui/FileDrop.tsx';
import JobStatus from '@terrax/ui/JobStatus.tsx';
import { S2List, S2Question, useS2Offsets } from '@terrax/ui/S2Offset.tsx';
import { Downloads, Notes, useUpload } from '@terrax/ui/ToolKit.tsx';

interface StackResult {
  label: string;
  rows: { filename: string; date: string; mean: number; median: number; validFraction: number; sparse: boolean }[];
  trend: Trend | null;
  notes: string[];
}

interface BreaksResult {
  model: 'single' | 'seasonal';
  label: string;
  dates: string[];
  minDrop: number;
  analysedPixels: number;
  disturbedPixels: number;
  disturbedHa: number | null;
  byDate: { date: string; previous: string; pixels: number; ha: number | null }[];
  legend: { id: number; label: string; color: number[] }[];
  notes: string[];
  // Seasonal model only.
  repeatedHa?: number | null;
  repeatedPixels?: number;
  recoveryMedian?: number | null;
  /** Said when a drop of this index is not a loss of vegetation. */
  caution?: string | null;
}

interface StackJob {
  name: string;
  markdown: string;
  series: StackResult;
  breaks?: BreaksResult;
  map?: { bounds: LatLngBounds | null; image: ResultImage | null };
  downloads?: Download[];
}

interface Props {
  onOutput: (out: ToolOutput | null) => void;
  boundary: Boundary | null;
}

const SERIES_SAMPLES = ['2019-03-10', '2020-03-14', '2021-03-09', '2022-03-12', '2023-03-15', '2024-03-11'].map(d => `series_ndvi_${d}_synthetic.tif`);

const AXIS = { stroke: '#4a6580', fontSize: 11, fontFamily: 'Space Mono, monospace' };

export default function StackPanel({ onOutput, boundary }: Props) {
  const notify = useToast();
  const job = useJob();
  const busy = Boolean(job.busy);
  const s2 = useS2Offsets();
  const uploads = useUpload<RasterMeta>(['raster'], 'a GeoTIFF raster');
  const [index, setIndex] = useState<SpectralIndex>('ndvi');
  const [files, setFiles] = useState<StoredFile<RasterMeta>[]>([]);
  const [result, setResult] = useState<StackResult | null>(null);
  const [mapBreaks, setMapBreaks] = useState(false);
  const [minDrop, setMinDrop] = useState('0.15');
  const [model, setModel] = useState<'single' | 'seasonal'>('single');
  const [consecutive, setConsecutive] = useState('5');
  const [breaks, setBreaks] = useState<StackJob | null>(null);
  const fail = (m: string) => notify(m, 'error');

  const run = async (list: StoredFile<RasterMeta>[], idx: SpectralIndex = index) => {
    const drop = Number(minDrop);
    if (mapBreaks && !(drop > 0 && drop <= 2)) return fail('Set the smallest drop to map between 0 and 2 (for NDVI, 0.15 is common).');
    const confirm = Number(consecutive);
    if (mapBreaks && model === 'seasonal' && !(Number.isInteger(confirm) && confirm >= 2 && confirm <= 6)) return fail('Set the observations that confirm a disturbance between 2 and 6.');
    const breakParams = model === 'seasonal' ? { breakModel: 'seasonal', consecutive: confirm } : {};
    const params = { index: idx, bands: list[0].meta.guessedBands, s2Offset: s2.params(list), boundary, ...(mapBreaks ? { mapBreaks: true, minDrop: drop, ...breakParams } : {}) };
    const r = await job.run('run', (signal, onProgress) => runJob<StackJob>('stack', { files: list.map(f => f.id) }, params, { signal, onProgress }), (m, err) => {
      fail(m);
      s2.settle(err);
    });
    if (!r) return;
    s2.settle();
    setResult(r.series);
    setBreaks(r.breaks ? r : null);
    onOutput({ tool: 'satellite', name: r.name, markdown: r.markdown, summary: r.series, ...(r.map?.image ? { map: r.map, figures: [{ title: 'Disturbance date', url: r.map.image.url }] } : {}) });
  };

  const add = async (picked: File[] | string[]) => {
    const list = await job.run('upload', async signal => {
      const out: StoredFile<RasterMeta>[] = [];
      for (const p of picked) out.push(typeof p === 'string' ? await uploads.sample(p) : await uploads.upload(p, signal));
      return out;
    }, fail);
    if (!list) return;
    if (list.length < 2) return fail('Add at least two images from different dates (select several files at once).');
    setFiles(list); // kept if the run stops with a question
    if (result) {
      setResult(null);
      setBreaks(null);
      onOutput(null);
    }
    await run(list);
  };

  const t = result?.trend;
  return (
    <section className="sub-panel" aria-label="Multi-date series">
      <div className="eyebrow">Time series from several images</div>
      <p className="field-hint">
        Upload two or more GeoTIFFs of the same area from different dates, with the date in each file name (2024-03-15, 20240315 or 2024_075). Single-band files are
        read as the index directly; multi-band files use bands in wavelength order (B2, B3, B4, B8…).
      </p>
      <div className="param-row">
        <label className="inline-select">
          <span>Index</span>
          <select id="stack-index" value={index} onChange={e => setIndex(e.target.value as SpectralIndex)}>
            {INDICES.map(i => (
              <option key={i.id} value={i.id}>
                {i.name}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="btn btn-small"
          disabled={busy || (mapBreaks && model === 'seasonal')}
          title={mapBreaks && model === 'seasonal' ? 'The seasonal model needs at least 13 dates over more than a year; the sample has 6. Use the one-drop model, or upload your own series.' : undefined}
          onClick={() => add(SERIES_SAMPLES)}
        >
          Try synthetic 6-date series
        </button>
        <label className="inline-check" title="Test every pixel for disturbances (drops below its expected value) and map when they happened. The images must be on one grid.">
          <input id="stack-breaks" type="checkbox" checked={mapBreaks} onChange={e => setMapBreaks(e.target.checked)} /> Map disturbances per pixel
        </label>
        {mapBreaks && (
          <>
            <label className="inline-select" title="One drop: one abrupt drop on a trend, for images from one season (at least 5 dates). Seasonal: a season-trend model per pixel (CCDC-style), for images from any month, with several disturbances and recovery (at least 13 dates over more than a year).">
              <span>Model</span>
              <select id="stack-break-model" value={model} onChange={e => setModel(e.target.value as 'single' | 'seasonal')}>
                <option value="single">One drop (images from one season)</option>
                <option value="seasonal">Seasonal, several (any month)</option>
              </select>
            </label>
            <label className="param">
              <span>Smallest drop</span>
              <input id="stack-min-drop" type="number" min="0.01" max="2" step="0.05" value={minDrop} onChange={e => setMinDrop(e.target.value)} />
            </label>
            {model === 'seasonal' && (
              <label className="param" title="Clear observations in a row below the model that confirm a disturbance. With fewer, a recent loss shows sooner and shorter series can be used, but there are more false alarms.">
                <span>Confirm after</span>
                <input id="stack-consecutive" type="number" min="2" max="6" step="1" value={consecutive} onChange={e => setConsecutive(e.target.value)} />
              </label>
            )}
          </>
        )}
        {files.length > 1 && (
          <button type="button" id="stack-run" className="btn btn-small" disabled={busy} onClick={() => run(files)}>
            {result ? 'Recompute' : 'Run'}
          </button>
        )}
      </div>
      <FileDrop id="stack-files" compact label="Images from several dates" accept=".tif,.tiff" hint="GeoTIFFs · date in the file name" busy={job.busy === 'upload'} loaded={files.length ? `${files.length} images` : null} onFile={f => add([f])} onFiles={add} />
      <S2List id="stack-s2" files={files} s2={s2} />
      <S2Question s2={s2} images={files.map(f => f.id)} />
      <JobStatus job={job} onCancel={job.cancel} />
      {result && (
        <>
          <div className="render-window">
            <div className="eyebrow">{result.label} · mean per image</div>
            <ResponsiveContainer width="100%" height={200}>
              <LineChart data={result.rows.filter(r => !r.sparse).map(r => ({ date: r.date, mean: r.mean }))} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#16283c" />
                <XAxis dataKey="date" {...AXIS} />
                <YAxis {...AXIS} width={56} domain={['auto', 'auto']} tickFormatter={v => fmt(v, 3)} />
                <Tooltip formatter={v => fmt(Number(v))} contentStyle={{ background: '#030814', border: '1px solid #38bdf8' }} />
                <Line dataKey="mean" stroke="#34d399" dot isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <p className="field-hint" id="stack-trend">
            {t ? `Mann–Kendall (n = ${t.n}): ${t.direction}; Theil–Sen ${fmt(t.senSlope)} per year; p ${fmtP(t.p).startsWith('<') ? fmtP(t.p) : `= ${fmtP(t.p)}`}.` : 'Four or more usable dates are needed for a trend test.'}
          </p>
          <div className="tabular-view">
            <table>
              <thead>
                <tr>
                  <th>Date</th>
                  <th>File</th>
                  <th>Mean</th>
                  <th>Median</th>
                  <th>Valid</th>
                </tr>
              </thead>
              <tbody>
                {result.rows.map(r => (
                  <tr key={r.filename} className={r.sparse ? 'muted' : ''}>
                    <td>{r.date}</td>
                    <td>{r.filename}</td>
                    <td className="num">{fmt(r.mean)}</td>
                    <td className="num">{fmt(r.median)}</td>
                    <td className="num">
                      {(r.validFraction * 100).toFixed(0)} %{r.sparse ? ' (excluded)' : ''}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Notes items={result.notes} />
          {breaks?.breaks && (
            <div className="sub-panel" aria-label="Disturbances">
              <div className="eyebrow">Disturbances per pixel</div>
              <p className="field-hint" id="stack-breaks-total">
                Disturbed (drop of at least {fmt(breaks.breaks.minDrop)}): {breaks.breaks.disturbedHa !== null ? `${fmt(breaks.breaks.disturbedHa, 4)} ha` : `${breaks.breaks.disturbedPixels.toLocaleString()} pixels`} of{' '}
                {breaks.breaks.analysedPixels.toLocaleString()} pixels with enough clear dates.
              </p>
              {breaks.breaks.caution && (
                <p className="notice" id="stack-breaks-caution">
                  {breaks.breaks.caution}
                </p>
              )}
              {breaks.breaks.model === 'seasonal' && (
                <p className="field-hint" id="stack-breaks-seasonal">
                  Disturbed more than once:{' '}
                  {breaks.breaks.repeatedHa !== null && breaks.breaks.repeatedHa !== undefined ? `${fmt(breaks.breaks.repeatedHa, 4)} ha` : `${(breaks.breaks.repeatedPixels ?? 0).toLocaleString()} pixels`}. Recovery after the last
                  disturbance: {breaks.breaks.recoveryMedian === null || breaks.breaks.recoveryMedian === undefined ? '—' : `${(breaks.breaks.recoveryMedian * 100).toFixed(0)} % of the drop regained (median)`}.
                  The table dates each pixel’s first disturbance; the downloads add the latest one, the number per pixel and recovery.
                </p>
              )}
              {breaks.breaks.byDate.length > 0 && (
                <div className="tabular-view">
                  <table id="stack-breaks-table">
                    <thead>
                      <tr>
                        <th>Drop first seen</th>
                        <th>Previous date</th>
                        <th className="num">{breaks.breaks.disturbedHa !== null ? 'Area (ha)' : 'Pixels'}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {breaks.breaks.byDate.map(x => (
                        <tr key={x.date}>
                          <td>
                            <i className="class-swatch" style={{ background: `rgb(${(breaks.breaks!.legend.find(l => l.label.endsWith(x.date))?.color ?? [200, 200, 200]).join(',')})` }} /> {x.date}
                          </td>
                          <td>{x.previous}</td>
                          <td className="num">{x.ha !== null ? fmt(x.ha, 4) : x.pixels.toLocaleString()}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {breaks.downloads && <Downloads idPrefix="stack-breaks" items={breaks.downloads} />}
              <Notes items={breaks.breaks.notes} />
            </div>
          )}
        </>
      )}
    </section>
  );
}
