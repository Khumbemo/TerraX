// The forest-loss result in detail: how the change values are spread (NDVI change, burn severity) and every loss patch.
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { fmt } from '@terrax/core/stats.ts';

export interface ChangeHistogram {
  what: string;
  edges: number[];
  counts: number[];
}

export interface PatchRow {
  patch: number;
  lat: number;
  lon: number;
  ha?: number;
  pixels?: number;
  meanDelta?: number;
  meanDnbr?: number;
  mainYear?: number;
}

interface Props {
  mode: 'ndvi' | 'burn' | 'hansen';
  histogram?: ChangeHistogram;
  /** ΔNDVI at or below this is loss (NDVI change). */
  lossThreshold?: number;
  /** Ground area of one pixel in hectares, for the tooltip; null when the CRS has no ground units. */
  pixelHa: number | null;
  patches?: PatchRow[];
  patchCount?: number;
  formatHa: (ha: number) => string;
  /** Images in between were compared too: loss can come from any step, not only the first-to-last ΔNDVI shown. */
  steps?: boolean;
}

const AXIS = { stroke: '#4a6580', fontSize: 11, fontFamily: 'Space Mono, monospace' };
const BURNED_FROM = 0.1; // dNBR, USGS FIREMON low severity (Key & Benson 2006)
const EPS = 1e-9;

export default function ForestBreakdown({ mode, histogram, lossThreshold, pixelHa, patches, patchCount, formatHa, steps }: Props) {
  const burn = mode === 'burn';
  const marked = (lo: number, hi: number) => (burn ? lo >= BURNED_FROM - EPS : hi <= (lossThreshold ?? -Infinity) + EPS);
  const bins = histogram?.counts.map((count, i) => {
    const lo = histogram.edges[i];
    const hi = histogram.edges[i + 1];
    return { lo, hi, count, marked: marked(lo, hi), label: lo.toFixed(2) };
  });
  const markedLabel = burn ? `Burned (dNBR ≥ ${BURNED_FROM})` : steps ? `ΔNDVI ≤ ${lossThreshold} first to last (loss also counts drops between images)` : `Counted as loss (ΔNDVI ≤ ${lossThreshold})`;
  const otherLabel = burn ? 'Unburned or regrowth' : 'Stable forest';
  const valueHead = mode === 'hansen' ? 'Main loss year' : burn ? 'Mean dNBR' : steps ? 'Mean largest drop' : 'Mean ΔNDVI';
  const value = (p: PatchRow) => (mode === 'hansen' ? String(p.mainYear) : fmt(burn ? p.meanDnbr! : p.meanDelta!, 3));
  const range = (b: { lo: number; hi: number }, i: number, n: number) =>
    i === 0 ? `≤ ${b.hi.toFixed(2)}` : i === n - 1 ? `≥ ${b.lo.toFixed(2)}` : `${b.lo.toFixed(2)} to ${b.hi.toFixed(2)}`;

  return (
    <>
      {bins && bins.some(b => b.count > 0) && (
        <div className="render-window" id="forest-histogram">
          <div className="eyebrow">{burn ? 'dNBR of all compared pixels' : steps ? 'ΔNDVI first to last image on forest at the start' : 'ΔNDVI on forest at the start'}: pixels per 0.05 step</div>
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={bins} margin={{ top: 8, right: 12, bottom: 4, left: 0 }} barCategoryGap={1}>
              <CartesianGrid strokeDasharray="3 3" stroke="#16283c" vertical={false} />
              <XAxis dataKey="label" {...AXIS} interval={3} />
              <YAxis {...AXIS} width={60} scale="sqrt" domain={[0, 'auto']} tickFormatter={v => fmt(v, 3)} />
              <Tooltip
                cursor={{ fill: 'rgba(56, 189, 248, 0.08)' }}
                contentStyle={{ background: '#030814', border: '1px solid #38bdf8' }}
                labelStyle={{ color: '#d4e6f5' }}
                itemStyle={{ color: '#d4e6f5' }}
                labelFormatter={(_, items) => {
                  const i = bins.findIndex(b => b === items?.[0]?.payload);
                  return i < 0 ? '' : `${histogram!.what} ${range(bins[i], i, bins.length)}`;
                }}
                formatter={v => {
                  const n = Number(v);
                  return [`${n.toLocaleString()} px${pixelHa ? ` (about ${formatHa(n * pixelHa)})` : ''}`, 'Pixels'];
                }}
              />
              <Bar dataKey="count" isAnimationActive={false} radius={[2, 2, 0, 0]}>
                {bins.map(b => (
                  <Cell key={b.lo} fill={b.marked ? 'var(--danger)' : 'var(--muted)'} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
          <div className="legend-row">
            <span>
              <i className="class-swatch" style={{ background: 'var(--danger)' }} /> {markedLabel}
            </span>
            <span>
              <i className="class-swatch" style={{ background: 'var(--muted)' }} /> {otherLabel}
            </span>
            <span>Square-root scale, so small counts stay visible. Values beyond ±1 are in the end bars.</span>
          </div>
          <details>
            <summary>Histogram as a table</summary>
            <div className="tabular-view">
              <table>
                <thead>
                  <tr>
                    <th>{histogram!.what}</th>
                    <th>Pixels</th>
                  </tr>
                </thead>
                <tbody>
                  {bins.map((b, i) =>
                    b.count ? (
                      <tr key={b.lo}>
                        <td>{range(b, i, bins.length)}</td>
                        <td>{b.count.toLocaleString()}</td>
                      </tr>
                    ) : null,
                  )}
                </tbody>
              </table>
            </div>
          </details>
        </div>
      )}

      {patches && patches.length > 0 && (
        <details className="render-window" id="forest-patch-table" open>
          <summary className="eyebrow">
            {burn ? 'Burned' : 'Loss'} patches, largest first (
            {patches.length < (patchCount ?? 0) ? `${patches.length} of ${patchCount!.toLocaleString()}; all in the CSV` : patches.length})
          </summary>
          <div className="tabular-view" style={{ maxHeight: 320 }}>
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>Area</th>
                  <th>Centre (lat, lon)</th>
                  <th>{valueHead}</th>
                </tr>
              </thead>
              <tbody>
                {patches.map((p, i) => (
                  <tr key={p.patch}>
                    <td>{i + 1}</td>
                    <td>{p.ha !== undefined ? formatHa(p.ha) : `${p.pixels!.toLocaleString()} px`}</td>
                    <td>
                      {p.lat.toFixed(5)}, {p.lon.toFixed(5)}
                    </td>
                    <td>{value(p)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="field-hint">The centre is the average position of the patch’s pixels; for a curved patch it can lie just outside it.</p>
        </details>
      )}
    </>
  );
}
