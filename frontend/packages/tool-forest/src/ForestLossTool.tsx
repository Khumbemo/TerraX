import { useEffect, useState } from 'react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { runJob, type Download, type RasterMeta, type ResultImage, type StoredFile } from '@terrax/core/api.ts';
import type { LatLngBounds } from '@terrax/core/geo.ts';
import { fmt } from '@terrax/core/stats.ts';
import { takeForestHandoffs } from '@terrax/core/forestHandoff.ts';
import { useToast } from '@terrax/ui/toast.tsx';
import { usePrefs } from '@terrax/ui/prefs.tsx';
import { areaHa } from '@terrax/core/units.ts';
import { useArea } from '@terrax/ui/useArea.ts';
import { useJob } from '@terrax/ui/useJob.ts';
import type { ToolOutput } from '@terrax/core/output.ts';
import type { BandMap } from '@terrax/core/types.ts';
import type { Boundary } from '@terrax/core/zonal.ts';
import FileDrop from '@terrax/ui/FileDrop.tsx';
import JobStatus from '@terrax/ui/JobStatus.tsx';
import { S2List, S2Question, S2Select, useS2Offsets, type S2Offsets } from '@terrax/ui/S2Offset.tsx';
import { ArtifactImage, Downloads, Notes, Stat, useUpload } from '@terrax/ui/ToolKit.tsx';
import { ForestMapSettings, NDVI_FOREST, forestMapRequest, type ForestMapInputs } from './ForestMapPanel';
import { EmissionSettings, EmissionsResult, NO_EMISSIONS, emissionRequest, type Emissions, type EmissionInputs } from './EmissionsPanel';
import MapValidation, { type AccuracyResult } from '@terrax/map/validation/MapValidation.tsx';
import MonitorPanel from './MonitorPanel';
import ForestBreakdown, { type ChangeHistogram, type PatchRow } from './ForestBreakdown';

interface Props {
  onOutput: (out: ToolOutput | null) => void;
  boundary: Boundary | null;
}

type Mode = 'ndvi' | 'hansen' | 'burn';
interface Slot {
  file: StoredFile<RasterMeta>;
  bands: BandMap;
}

interface AreaUnit {
  ha: number | null;
  pixels: number;
}

interface ForestResult {
  mode: Mode;
  width: number;
  height: number;
  forestBefore: AreaUnit;
  loss: AreaUnit;
  gain: AreaUnit;
  meanDelta: number;
  burned: AreaUnit;
  classAreas: AreaUnit[];
  meanDnbr: number;
  baseline: AreaUnit | null;
  totalLoss: AreaUnit;
  byYear: { year: number; area: AreaUnit }[];
  patches: { count: number; largest: AreaUnit; mmuHa: number; removedPatches: number } | null;
  /** How much of the area (the boundary, or the whole image) had data on each date and on both (NDVI change). */
  coverage?: { area: AreaUnit; both: AreaUnit; share: { before: number; after: number; both: number }; warning?: string };
  lossThreshold?: number;
  /** Loss at the forest threshold and 0.1 either side (NDVI change without a forest map). */
  sensitivity?: { rows: { forestThreshold: number; pixels: number; ha: number | null }[]; swing: number; warning?: string } | null;
  histogram?: ChangeHistogram;
  /** The largest loss or burned patches (all of them are in the CSV download). */
  patchTable?: PatchRow[];
  /** Loss per step from one image to the next, when images in between were given (NDVI change). */
  lossBySteps?: ({ from: string; to: string; maybeEarlier?: AreaUnit; forestSeen?: number } & AreaUnit)[] | null;
  notes: string[];
}

const perPixelHa = (a?: AreaUnit | null) => (a && a.ha !== null && a.pixels ? a.ha / a.pixels : null);
/** `part` of `whole` in percent of the land, or of the cells where the area is not known: cells of a grid in degrees differ in size. */
const share = (part: AreaUnit, whole?: AreaUnit | null) => {
  const ratio = !whole ? NaN : part.ha === null || whole.ha === null ? part.pixels / whole.pixels : part.ha / whole.ha;
  return Number.isFinite(ratio) ? `${(ratio * 100).toFixed(2)} %` : '—';
};
const pct = (v: number) => `${(v * 100).toFixed(1)} %`;

function CoverageStat({ c, area }: { c: NonNullable<ForestResult['coverage']>; area: string }) {
  return <Stat label="Area with data on both dates" value={`${pct(c.share.both)} of ${area}`} tone={c.warning ? 'bad' : undefined} />;
}

interface ForestJob {
  name: string;
  markdown: string;
  map: { bounds: LatLngBounds | null; image: ResultImage };
  result: ForestResult;
  legend: { id: number; label: string; color: number[] }[];
  downloads: Download[];
  emissions?: Emissions | null;
}

const AXIS = { stroke: '#4a6580', fontSize: 11, fontFamily: 'Space Mono, monospace' };
const TIF = '.tif,.tiff';

const ROLE_LABEL = { red: 'Red', nir: 'NIR', swir2: 'SWIR2' } as const;

function BandPicker({ slot, onChange, prefix, burn, s2 }: { slot: Slot; onChange: (b: BandMap) => void; prefix: string; burn?: boolean; s2: S2Offsets }) {
  if (slot.file.meta.bands < 2) return <p className="field-hint">Single band: read as {burn ? 'NBR' : 'NDVI'}.</p>;
  const opts = Array.from({ length: slot.file.meta.bands }, (_, i) => i);
  const roles = burn ? (['nir', 'swir2'] as const) : (['red', 'nir'] as const);
  return (
    <div className="ndvi-controls">
      {roles.map(role => (
        <label key={role} className="inline-select">
          <span>{ROLE_LABEL[role]}</span>
          <select id={`${prefix}-${role}`} value={slot.bands[role] ?? ''} onChange={e => onChange({ ...slot.bands, [role]: Number(e.target.value) })}>
            <option value="" disabled>
              —
            </option>
            {opts.map(i => (
              <option key={i} value={i}>
                Band {i + 1}
              </option>
            ))}
          </select>
        </label>
      ))}
      <S2Select id={`${prefix}-s2`} image={slot.file.id} s2={s2} />
    </div>
  );
}

const MODE_TEXT: Record<Mode, { intro: string; a: string; b: string; run: string; busy: string }> = {
  ndvi: {
    intro:
      'Upload an earlier and a later image of the same area, exported on the same grid (region, scale and CRS). Each can be a single-band NDVI GeoTIFF or a multi-band scene with red and NIR bands.',
    a: 'Earlier image',
    b: 'Later image',
    run: 'Estimate forest loss',
    busy: 'Estimating…',
  },
  hansen: {
    intro:
      'Upload a Hansen/UMD “lossyear” tile from Global Forest Watch or Earth Engine (UMD/hansen/global_forest_change). Add the matching “treecover2000” tile to define the baseline forest.',
    a: 'Loss year (lossyear)',
    b: 'Tree cover 2000 (optional)',
    run: 'Estimate forest loss',
    busy: 'Estimating…',
  },
  burn: {
    intro:
      'Upload a pre-fire and a post-fire image on the same grid: single-band NBR GeoTIFFs, or multi-band scenes with NIR and SWIR2 bands (Sentinel-2 B8/B8A and B12; Landsat 8–9 B5 and B7). TerraX maps burn severity from dNBR.',
    a: 'Pre-fire image',
    b: 'Post-fire image',
    run: 'Map burn severity',
    busy: 'Mapping…',
  },
};

export default function ForestLossTool({ onOutput, boundary }: Props) {
  const notify = useToast();
  const { units } = usePrefs();
  const formatArea = (a: AreaUnit | null) => (!a ? '—' : a.ha === null ? `${a.pixels.toLocaleString()} px` : areaHa(a.ha, units));
  const [mode, setMode] = useState<Mode>('ndvi');
  const [a, setA] = useState<Slot | null>(null);
  const [b, setB] = useState<Slot | null>(null);
  // Images between the earlier and later one (yearly loss); read with the later image's bands.
  const [mids, setMids] = useState<StoredFile<RasterMeta>[]>([]);
  // With images in between: a drop counts only if the next image is still that far below (not a one-image dip).
  const [lasting, setLasting] = useState(true);
  const job = useJob();
  const busy = job.busy;
  const s2 = useS2Offsets();
  const files = useUpload<RasterMeta>(['raster'], 'a GeoTIFF raster TerraX can read');
  const [forestThr, setForestThr] = useState('0.5');
  const [lossThr, setLossThr] = useState('-0.2');
  const [canopyThr, setCanopyThr] = useState('30');
  const [mmu, setMmu] = useState('0');
  const [out, setOut] = useState<ForestJob | null>(null);
  const [emis, setEmis] = useState<EmissionInputs>(NO_EMISSIONS);
  const [forestMap, setForestMap] = useState<ForestMapInputs>(NDVI_FOREST);
  const [validated, setValidated] = useState<(AccuracyResult & { emissions?: Emissions }) | null>(null);
  const report = (r: ForestJob, accuracyMarkdown: string | null) =>
    onOutput({ tool: 'forest', name: r.name, markdown: r.markdown + (accuracyMarkdown ?? ''), map: r.map, figures: r.map.image ? [{ title: r.map.image.label, url: r.map.image.url }] : [] });
  const result = out?.result ?? null;
  const fail = (m: string) => notify(m, 'error');

  const reset = (m: Mode) => {
    job.cancel();
    setMode(m);
    setA(null);
    setB(null);
    setMids([]);
    setOut(null);
    onOutput(null);
  };

  const loadMids = async (picked: File[]) => {
    const list = await job.run(
      'mids',
      async signal => {
        const got: StoredFile<RasterMeta>[] = [];
        for (const p of picked) got.push(await files.upload(p, signal));
        return got;
      },
      fail,
      { lane: 'mids' },
    );
    if (!list) return;
    setMids(list);
    setOut(null);
    onOutput(null);
  };

  const loadForestMap = async (file: File) => {
    const f = await job.run('forestmap', signal => files.upload(file, signal), fail, { lane: 'forestmap' });
    if (f) setForestMap(v => ({ ...v, map: f }));
  };

  const loadBiomass = async (file: File) => {
    const f = await job.run('biomass', signal => files.upload(file, signal), fail, { lane: 'biomass' });
    if (f) setEmis(e => ({ ...e, map: f }));
  };

  // Composites handed over from Satellite imagery: take them once, on opening.
  useEffect(() => {
    const handed = takeForestHandoffs();
    if (!handed.length) return;
    setMode(handed[0].mode);
    for (const h of handed) (h.slot === 'a' ? setA : setB)({ file: h.file, bands: h.bands });
    notify(`From Satellite imagery: ${handed.map(h => h.file.name).join(' and ')}.`, 'success');
  }, []);

  const load = async (file: File, which: 'a' | 'b') => {
    const f = await job.run(which, signal => files.upload(file, signal), fail, { lane: which });
    if (!f) return;
    const slot = { file: f, bands: (f.meta.guessedBands ?? {}) as BandMap };
    (which === 'a' ? setA : setB)(slot);
    setOut(null);
    onOutput(null);
  };

  const run = async (sa = a, sb = b, m: Mode = mode, between = mids) => {
    if (!sa || (m !== 'hansen' && !sb)) return;
    const fThr = Number(forestThr), lThr = Number(lossThr), cThr = Number(canopyThr), mmuHa = Number(mmu);
    if (!Number.isFinite(mmuHa) || mmuHa < 0 || mmuHa > 1000) return fail('Set the minimum mapping unit between 0 (off) and 1,000 ha.');
    if (m === 'ndvi' && (!Number.isFinite(fThr) || !Number.isFinite(lThr) || fThr < -1 || fThr > 1 || lThr >= 0 || lThr < -2)) return fail('Set the forest threshold between −1 and 1, and the loss threshold below 0 (for example −0.2).');
    if (m === 'hansen' && (!Number.isFinite(cThr) || cThr < 0 || cThr > 100)) return fail('Set the canopy threshold between 0 and 100 %.');
    const em = m === 'burn' ? null : emissionRequest(emis);
    if (typeof em === 'string') return fail(em);
    const fm = m === 'ndvi' ? forestMapRequest(forestMap) : null;
    if (typeof fm === 'string') return fail(fm);
    const r = await job.run(
      'run',
      (signal, onProgress) =>
        inArea(signal, (area, stop) =>
          runJob<ForestJob>(
            'forest',
            { a: sa.file.id, b: sb?.file.id, between: m === 'ndvi' && between.length ? between.map(f => f.id) : undefined, biomass: em?.biomass, forestMap: fm?.file },
            { mode: m, bandsA: sa.bands, bandsB: sb?.bands ?? {}, bandsBetween: sb?.bands ?? {}, s2Offset: m === 'hansen' ? undefined : s2.params([sa.file, sb?.file, ...(m === 'ndvi' ? between : [])]), lastingDrops: lasting, forestThreshold: fThr, lossThreshold: lThr, canopyThreshold: cThr, mmuHa, boundary: area, emissions: em?.params, forestMap: fm?.params },
            { signal: stop, onProgress },
          ),
        ),
      (msg, err) => {
        fail(msg);
        s2.settle(err);
        setOut(null);
        onOutput(null);
      },
    );
    if (!r) return;
    s2.settle();
    setOut(r);
    setValidated(null);
    report(r, null);
  };

  const loadSample = async () => {
    const m: Mode = mode === 'burn' ? 'burn' : 'ndvi';
    const names = m === 'burn' ? ['burn_nbr_pre_synthetic.tif', 'burn_nbr_post_synthetic.tif'] : ['forest_ndvi_2016_synthetic.tif', 'forest_ndvi_2024_synthetic.tif'];
    const got = await job.run('sample', () => Promise.all(names.map(n => files.sample(n))), fail);
    if (!got) return;
    const [s1, s2] = got.map(f => ({ file: f, bands: {} }));
    setMode(m);
    setA(s1);
    setB(s2);
    setMids([]);
    await run(s1, s2, m, []);
  };

  // Re-run with the new boundary when it changes after an analysis.
  const inArea = useArea(boundary, result && !job.active.includes('run') ? () => run() : null);

  const ready = mode === 'hansen' ? Boolean(a) : Boolean(a && b);

  return (
    <div className="tool-body">
      <div className="mode-switch" role="radiogroup" aria-label="Method">
        <button type="button" role="radio" aria-checked={mode === 'ndvi'} className={mode === 'ndvi' ? 'active' : ''} onClick={() => reset('ndvi')}>
          Two-date NDVI change
        </button>
        <button type="button" role="radio" aria-checked={mode === 'hansen'} className={mode === 'hansen' ? 'active' : ''} onClick={() => reset('hansen')}>
          Hansen Global Forest Change
        </button>
        <button type="button" role="radio" aria-checked={mode === 'burn'} className={mode === 'burn' ? 'active' : ''} onClick={() => reset('burn')}>
          Burn severity (dNBR)
        </button>
      </div>

      <p className="tool-intro">{MODE_TEXT[mode].intro}</p>

      <div className="drop-pair">
        <div>
          <FileDrop id="forest-a" compact label={MODE_TEXT[mode].a} accept={TIF} hint="GeoTIFF" busy={job.active.includes('a')} loaded={a?.file.name} onFile={f => load(f, 'a')} />
          {a && mode !== 'hansen' && <BandPicker prefix="forest-a" burn={mode === 'burn'} s2={s2} slot={a} onChange={bands => setA({ ...a, bands })} />}
        </div>
        <div>
          <FileDrop
            id="forest-b"
            compact
            label={MODE_TEXT[mode].b}
            accept={TIF}
            hint="GeoTIFF"
            busy={job.active.includes('b')}
            loaded={b?.file.name}
            onFile={f => load(f, 'b')}
          />
          {b && mode !== 'hansen' && <BandPicker prefix="forest-b" burn={mode === 'burn'} s2={s2} slot={b} onChange={bands => setB({ ...b, bands })} />}
        </div>
      </div>

      {mode === 'ndvi' && (
        <div className="drop-pair">
          <div>
            <FileDrop
              id="forest-between"
              compact
              label="Images in between (optional, for example one per year)"
              accept={TIF}
              hint="GeoTIFFs · date in each file name · read with the later image’s bands"
              busy={job.active.includes('mids')}
              loaded={mids.length ? `${mids.length} image${mids.length > 1 ? 's' : ''} in between` : null}
              onFile={f => loadMids([f])}
              onFiles={loadMids}
            />
            {mids.length > 0 && (
              <>
                <S2List id="forest-between-s2" files={mids} s2={s2} />
                <p className="field-hint">
                  Loss is then a drop from any image to the next, so clearings that regrew before the later image still count.{' '}
                  <button type="button" className="btn btn-small" id="forest-between-clear" onClick={() => { setMids([]); setOut(null); onOutput(null); }}>
                    Remove them
                  </button>
                </p>
                <label className="check" title="A drop counts only if the next image is still that far below the value before it. A dip in one image, such as a cloud the mask missed, is then not loss, but neither is a clearing that regrew that much within one step. A drop into the later image always counts.">
                  <input id="forest-lasting" type="checkbox" checked={lasting} onChange={e => setLasting(e.target.checked)} /> A drop must last to the next image
                </label>
              </>
            )}
          </div>
        </div>
      )}

      <div className="param-row">
        {mode === 'ndvi' ? (
          <>
            <label className="param">
              <span>Forest if NDVI ≥</span>
              <input id="forest-thr" type="number" step="0.05" min="0" max="1" value={forestThr} disabled={forestMap.kind !== 'ndvi'} title={forestMap.kind !== 'ndvi' ? 'The forest map decides forest at the start' : undefined} onChange={e => setForestThr(e.target.value)} />
            </label>
            <label className="param">
              <span>Loss if ΔNDVI ≤</span>
              <input id="loss-thr" type="number" step="0.05" min="-1" max="-0.01" value={lossThr} onChange={e => setLossThr(e.target.value)} />
            </label>
          </>
        ) : mode === 'hansen' ? (
          <label className="param">
            <span>Forest if canopy ≥ (%)</span>
            <input id="canopy-thr" type="number" step="5" min="1" max="100" value={canopyThr} onChange={e => setCanopyThr(e.target.value)} />
          </label>
        ) : null}
        <label className="param" title="Patches smaller than this are ignored. FAO’s forest definition uses 0.5 ha; 0 keeps every pixel.">
          <span>Min. patch (ha)</span>
          <input id="forest-mmu" type="number" step="0.1" min="0" value={mmu} onChange={e => setMmu(e.target.value)} />
        </label>
        <div className="button-row push-right">
          <button type="button" className="btn" onClick={loadSample} disabled={Boolean(busy)}>
            Try synthetic sample
          </button>
          <button type="button" className="btn btn-primary" onClick={() => run()} disabled={!ready || Boolean(busy)}>
            {busy === 'run' ? MODE_TEXT[mode].busy : MODE_TEXT[mode].run}
          </button>
        </div>
      </div>
      {mode !== 'hansen' && <S2Question s2={s2} images={[a?.file.id, b?.file.id, ...(mode === 'ndvi' ? mids.map(f => f.id) : [])]} />}
      {mode === 'ndvi' && <ForestMapSettings value={forestMap} onChange={setForestMap} onMapFile={loadForestMap} busy={job.active.includes('forestmap')} />}
      {mode !== 'burn' && <EmissionSettings value={emis} onChange={setEmis} onMapFile={loadBiomass} busy={job.active.includes('biomass')} />}
      {mode !== 'burn' && <MonitorPanel boundary={boundary} />}
      <JobStatus job={job} onCancel={job.cancel} />

      {result && out && (
        <div className="result-block">
          {result.coverage?.warning && (
            <p className="notice" id="forest-coverage-warning" role="status">
              {result.coverage.warning}
            </p>
          )}
          {result.sensitivity?.warning && (
            <p className="notice" id="forest-sensitivity-warning" role="status">
              {result.sensitivity.warning}
            </p>
          )}
          <div className="stat-grid">
            {result.mode === 'ndvi' ? (
              <>
                <Stat label="Forest at start" value={formatArea(result.forestBefore)} />
                <Stat label="Forest loss" value={formatArea(result.loss)} tone="bad" />
                <Stat label="Share of forest lost" value={share(result.loss, result.forestBefore)} tone="bad" />
                <Stat label="Vegetation gain" value={formatArea(result.gain)} tone="good" />
                {result.coverage && <CoverageStat c={result.coverage} area={formatArea(result.coverage.area)} />}
              </>
            ) : result.mode === 'burn' ? (
              <>
                <Stat label="Burned area" value={formatArea(result.burned)} tone="bad" />
                <Stat label="High severity" value={formatArea(result.classAreas[6])} tone="bad" />
                <Stat label="Moderate severity" value={formatArea({ ha: result.classAreas[4].ha === null ? null : result.classAreas[4].ha! + result.classAreas[5].ha!, pixels: result.classAreas[4].pixels + result.classAreas[5].pixels })} />
                <Stat label="Mean dNBR" value={fmt(result.meanDnbr, 3)} />
                {result.coverage && <CoverageStat c={result.coverage} area={formatArea(result.coverage.area)} />}
              </>
            ) : (
              <>
                <Stat label="Forest in 2000" value={formatArea(result.baseline)} />
                <Stat label="Total loss" value={formatArea(result.totalLoss)} tone="bad" />
                <Stat label="Share lost" value={share(result.totalLoss, result.baseline)} tone="bad" />
                <Stat label="Years with loss" value={String(result.byYear.length)} />
              </>
            )}
          </div>

          <figure className="raster-figure">
            <ArtifactImage url={out.map.image.url} width={result.width} height={result.height} label={result.mode === 'burn' ? 'Burn severity map' : 'Forest change map'} />
            <figcaption className="legend-row">
              {out.legend.map(c => (
                <span key={c.id}>
                  <i className="class-swatch" style={{ background: `rgb(${c.color.join(',')})` }} /> {c.label}
                </span>
              ))}
            </figcaption>
          </figure>

          {result.mode === 'burn' && (
            <p className="field-hint" id="forest-burn-hint">
              Clear-cuts, storms and insects lower NBR too and count as burned here. Make sure that there was a fire, and use a boundary around it.
            </p>
          )}
          {result.mode === 'ndvi' && <p className="field-hint">Mean ΔNDVI across all compared pixels: {fmt(result.meanDelta)}.</p>}

          <div className="button-row">
            {result.patches && (
              <span className="muted">
                {result.patches.count.toLocaleString()} {result.mode === 'burn' ? 'burned' : 'loss'} patches · largest {formatArea(result.patches.largest)}
                {result.patches.mmuHa > 0 ? ` · ${result.patches.removedPatches.toLocaleString()} below ${result.patches.mmuHa} ha removed` : ''}
              </span>
            )}
            <span className="push-right">
              <Downloads idPrefix="forest" items={out.downloads} ids={['forest-export-polygons']} />
            </span>
          </div>

          {result.mode === 'ndvi' && result.lossBySteps && result.lossBySteps.length > 0 && (
            <div className="render-window" id="forest-loss-steps">
              <div className="eyebrow">Loss by step (first drop of each cell)</div>
              <table>
                <thead>
                  <tr>
                    <th>From</th>
                    <th>To</th>
                    <th>Loss first seen</th>
                    <th title="No data (cloud) on the image before, so the loss may belong to an earlier step">Maybe earlier</th>
                    <th title="Share of the starting forest with data on the “To” image">Forest in view</th>
                  </tr>
                </thead>
                <tbody>
                  {result.lossBySteps.map(s => (
                    <tr key={`${s.from}-${s.to}`}>
                      <td>{s.from}</td>
                      <td>{s.to}</td>
                      <td>{formatArea(s)}</td>
                      <td>{s.maybeEarlier?.pixels ? formatArea(s.maybeEarlier) : '—'}</td>
                      <td>{s.forestSeen === undefined ? '—' : pct(s.forestSeen)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {result.mode === 'hansen' && result.byYear.length > 0 && (
            <div className="render-window">
              <div className="eyebrow">Loss by year {result.byYear[0].area.ha === null ? '(pixels)' : '(hectares)'}</div>
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={result.byYear.map(y => ({ year: y.year, value: y.area.ha ?? y.area.pixels }))} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#16283c" />
                  <XAxis dataKey="year" {...AXIS} />
                  <YAxis {...AXIS} width={60} tickFormatter={v => fmt(v, 3)} />
                  <Tooltip formatter={v => fmt(Number(v))} contentStyle={{ background: '#030814', border: '1px solid #38bdf8' }} />
                  <Bar dataKey="value" name="Loss" fill="#e5484d" isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}

          <ForestBreakdown
            mode={result.mode}
            histogram={result.histogram}
            lossThreshold={result.lossThreshold}
            pixelHa={perPixelHa(result.mode === 'burn' ? result.coverage?.both : result.forestBefore)}
            patches={result.patchTable}
            patchCount={result.patches?.count}
            formatHa={ha => areaHa(ha, units)}
            steps={Boolean(result.lossBySteps?.length)}
          />

          <Notes items={result.notes} />

          {out.emissions && <EmissionsResult id="forest-emissions" e={out.emissions} title="CO₂ emissions from the mapped loss" />}

          {out.map.image && (
            <MapValidation
              key={out.map.image.url}
              jobId={out.map.image.url.split('/')[3]}
              idPrefix="forest"
              classes={out.legend.length}
              askPeriod={Boolean(out.emissions)}
              intro={
                result.mode === 'burn'
                  ? 'Mapped burned areas include the map’s errors. Draw a stratified random sample, label each point’s true severity class from field plots (e.g. CBI) or finer imagery without looking at the map, then upload it for accuracy and area estimates with 95 % confidence intervals (Olofsson et al. 2014).'
                  : 'Mapped loss includes the map’s errors, and loss the map missed hides in the large stable classes. Draw a stratified random sample, label each point’s true change from field visits or finer imagery of both dates without looking at the map, then label it here over imagery or upload it, for loss area with a 95 % confidence interval (Olofsson et al. 2014), as IPCC and REDD+ reporting expect.'
              }
              onAccuracy={a => {
                setValidated(a);
                report(out, a ? a.markdown : null);
              }}
            />
          )}
          {validated?.emissions && <EmissionsResult id="forest-emissions-validated" e={validated.emissions} title="CO₂ emissions from the estimated loss area" />}
        </div>
      )}
    </div>
  );
}

