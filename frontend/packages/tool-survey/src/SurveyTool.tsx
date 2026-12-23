import { useEffect, useRef, useState } from 'react';
import type { FeatureCollection } from 'geojson';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { runJob, type StoredFile } from '@terrax/core/api.ts';
import { downloadText, safeFilename } from '@terrax/core/download.ts';
import { toDms, type LatLngBounds } from '@terrax/core/geo.ts';
import { fmt } from '@terrax/core/stats.ts';
import { useToast } from '@terrax/ui/toast.tsx';
import { usePrefs } from '@terrax/ui/prefs.tsx';
import { areaHa, elevationM, lengthM } from '@terrax/core/units.ts';
import { useJob } from '@terrax/ui/useJob.ts';
import type { ToolOutput } from '@terrax/core/output.ts';
import { getJSON, setJSON } from '@terrax/core/storage.ts';
import { drawnPolygon, editableVertices, formatAreaM2, formatLength, magneticBearing, toGpx, toKml } from './vector';
import type { Boundary } from '@terrax/core/zonal.ts';
import FileDrop from '@terrax/ui/FileDrop.tsx';
import JobStatus from '@terrax/ui/JobStatus.tsx';
import { Stat, useUpload } from '@terrax/ui/ToolKit.tsx';

interface Feature {
  name: string;
  kind: 'Polygon' | 'Line' | 'Points';
  area: number | null;
  length: number | null;
  vertices: { index: number; lat: number; lon: number; elevation: number | null; utm: string }[];
  legs: { from: number; to: number; distance: number; bearing: number }[];
  centroid: [number, number];
  method: string;
  elevation: { min: number; max: number } | null;
  profile: { points: { distance: number; elevation: number }[]; gain: number; loss: number; threshold: number } | null;
  /** The nearest bundled place to the centroid, so a boundary in the wrong place shows. */
  near?: { name: string; distanceKm: number; direction: string | null } | null;
}

const nearText = (p: NonNullable<Feature['near']>) => (p.distanceKm < 0.5 || !p.direction ? `at ${p.name}` : `${fmt(p.distanceKm, 3)} km ${p.direction} of ${p.name}`);
interface SurveyResult {
  filename: string;
  format: string;
  features: Feature[];
  geojson: FeatureCollection;
  bounds: LatLngBounds | null;
  warnings: string[];
  /** A bearing–distance traverse: its closure, before the Bowditch adjustment. */
  /** The World Magnetic Model declination used when none was entered. */
  declination?: { declination: number; model: string; date: string; source: string };
  traverse?: { legs: number; length: number; closed: boolean; misclosure?: number; misclosureBearing?: number; precision?: number | null };
}
interface SurveyJob {
  name: string;
  markdown: string;
  survey: SurveyResult;
  boundary: Boundary | null;
  map: { bounds: LatLngBounds | null; geojson: FeatureCollection };
}

interface Props {
  onOutput: (out: ToolOutput | null) => void;
  boundary: Boundary | null;
  onBoundary: (b: Boundary | null) => void;
  /** Vertices being drawn on the map ([lat, lon]), or null when not drawing. */
  drawPoints: [number, number][] | null;
  onDraw: (pts: [number, number][] | null) => void;
}

const ACCEPT = '.geojson,.json,.kml,.kmz,.gpx,.gpkg,.csv,.tsv,.txt,.xlsx,.xls,.zip';

export default function SurveyTool({ onOutput, boundary, onBoundary, drawPoints, onDraw }: Props) {
  const notify = useToast();
  const { units } = usePrefs();
  const job = useJob();
  const busy = Boolean(job.busy);
  const files = useUpload(['vector', 'table', 'archive', 'other'], 'a GeoJSON, KML, KMZ, GPX, GeoPackage, CSV, Excel or zipped shapefile');
  const [closeRing, setCloseRing] = useState(true);
  const [crs, setCrs] = useState<string>(() => getJSON<string>('survey-crs', ''));
  const [start, setStart] = useState<string>(() => getJSON<string>('survey-start', ''));
  const [magnetic, setMagnetic] = useState(false);
  const [surveyDate, setSurveyDate] = useState<string>('');
  const [out, setOut] = useState<SurveyJob | null>(null);
  const result = out?.survey ?? null;
  const [source, setSource] = useState<{ file: StoredFile } | { geojson: FeatureCollection; name: string } | null>(null);
  const [declText, setDeclText] = useState<string>(() => getJSON<string>('declination', ''));
  const declNum = Number(declText);
  const declination = declText.trim() !== '' && Number.isFinite(declNum) && Math.abs(declNum) <= 90 ? declNum : null;
  // The declination entered, or the World Magnetic Model's for the place and survey date.
  const usedDecl = declination ?? result?.declination?.declination ?? null;
  const fail = (m: string) => notify(m, 'error');

  const measure = async (src: NonNullable<typeof source>, close = closeRing, decl = declination, cs = crs, st = start, mag = magnetic, day = surveyDate) => {
    const inputs = 'file' in src ? { file: src.file.id } : {};
    const when = day ? { surveyDate: day } : {};
    const params =
      'file' in src
        ? { closeRing: close, declination: decl, crs: cs.trim() || null, start: st.trim() || null, magneticBearings: mag, ...when }
        : { geojson: src.geojson, name: src.name, declination: decl, ...when };
    const r = await job.run('run', (signal, onProgress) => runJob<SurveyJob>('survey', inputs, params, { signal, onProgress }), fail);
    if (!r) return;
    setSource(src);
    setOut(r);
    onOutput({ tool: 'survey', name: r.name, markdown: r.markdown, map: r.map, summary: r.survey.features.map(({ vertices: _v, ...f }) => f) });
  };

  const analyse = async (picked: File | string) => {
    const f = await job.run('upload', signal => (typeof picked === 'string' ? files.sample(picked) : files.upload(picked, signal)), fail);
    if (f) await measure({ file: f });
  };

  // The declination only changes the report's magnetic bearings.
  const firstDecl = useRef(true);
  useEffect(() => {
    setJSON('declination', declText);
    if (firstDecl.current) {
      firstDecl.current = false;
      return;
    }
    if (!source) return;
    const t = setTimeout(() => measure(source), 400);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [declination]);

  const finishDrawing = () => {
    if (!drawPoints || drawPoints.length < 3) return fail('Click at least three points on the map to make a polygon.');
    const name = result?.format === 'Drawn on map' ? result.filename : 'Drawn plot';
    onDraw(null);
    measure({ geojson: drawnPolygon(drawPoints, name), name });
  };

  const editVertices = result ? editableVertices(result.geojson) : null;
  const polygonArea = result ? result.features.reduce((a, f) => a + (f.kind === 'Polygon' && f.area !== null ? f.area : 0), 0) : 0;
  const base = result ? safeFilename(result.filename) : 'survey';

  const polys = result ? result.features.filter(f => f.kind === 'Polygon') : [];
  const boundaryName = polys.length === 1 ? polys[0].name : (result?.filename ?? '');
  const isBoundary = Boolean(result && boundary?.name === boundaryName && Math.abs(boundary.areaM2 - polygonArea) < 1e-6);

  const useAsBoundary = () => {
    if (!result) return;
    const b = out?.boundary ? { ...out.boundary, name: boundaryName } : null;
    if (!b) {
      notify('Only polygons can be used as an analysis boundary.', 'error');
      return;
    }
    onBoundary(b);
    notify(`“${boundaryName}” is now the analysis boundary. Forest, terrain and satellite tools will analyse only pixels inside it.`, 'success');
  };

  return (
    <div className="tool-body">
      {drawPoints && (
        <div className="draw-bar" role="region" aria-label="Drawing">
          <span>
            <strong>Drawing:</strong> click the map to add points ({drawPoints.length} so far). Drag a point to move it; double-click it to delete.
          </span>
          <div className="button-row push-right">
            <button type="button" className="btn btn-small" onClick={() => onDraw(drawPoints.slice(0, -1))} disabled={!drawPoints.length}>
              Undo
            </button>
            <button type="button" className="btn btn-small" onClick={() => onDraw(null)}>
              Cancel
            </button>
            <button type="button" id="draw-finish" className="btn btn-small btn-primary" onClick={finishDrawing} disabled={drawPoints.length < 3}>
              Finish polygon
            </button>
          </div>
        </div>
      )}
      <p className="tool-intro">
        Upload a plot boundary, a walked traverse or survey points: WGS84 latitude/longitude (decimal or degrees–minutes–seconds), or CSV eastings/northings with
        their UTM zone or EPSG code. Shapefiles are reprojected from their .prj. The boundary is drawn on the map.
      </p>
      <FileDrop id="survey-file" label="Boundary, track or points" accept={ACCEPT} hint="GeoJSON · KML/KMZ · GPX · GeoPackage · CSV or Excel (lat, lon or eastings, northings) · zipped Shapefile" busy={job.busy === 'upload'} loaded={result?.filename} onFile={f => analyse(f)} />
      <div className="param-row">
        <label className="check">
          <input
            id="survey-close"
            type="checkbox"
            checked={closeRing}
            onChange={e => {
              setCloseRing(e.target.checked);
              if (source && 'file' in source && /\.(csv|txt|tsv)$/i.test(source.file.name)) measure(source, e.target.checked);
            }}
          />
          CSV points form a closed boundary
        </label>
        <label className="param" title="For CSV eastings/northings: a UTM zone such as 46N or 33S, or an EPSG code such as 32646.">
          <span>Coordinate system of eastings/northings</span>
          <input
            id="survey-crs"
            type="text"
            placeholder="e.g. 46N or EPSG:32646"
            value={crs}
            onChange={e => setCrs(e.target.value)}
            onBlur={() => {
              setJSON('survey-crs', crs);
              if (source && 'file' in source && /\.(csv|txt|tsv)$/i.test(source.file.name)) measure(source);
            }}
          />
        </label>
        <label className="param" title="For a bearing–distance traverse CSV (Bearing and Distance columns): the first point, as latitude, longitude.">
          <span>Traverse start point (lat, lon)</span>
          <input
            id="survey-start"
            type="text"
            placeholder="e.g. 25.6712, 94.1065"
            value={start}
            onChange={e => setStart(e.target.value)}
            onBlur={() => {
              setJSON('survey-start', start);
              if (source && 'file' in source) measure(source);
            }}
          />
        </label>
        <label className="check" title="Compass bearings: turned to true north with the declination entered.">
          <input
            id="survey-magnetic"
            type="checkbox"
            checked={magnetic}
            onChange={e => {
              setMagnetic(e.target.checked);
              if (source && 'file' in source) measure(source, closeRing, declination, crs, start, e.target.checked);
            }}
          />
          Traverse bearings are magnetic
        </label>
        <label className="param" title="Local magnetic declination, east positive. Leave empty to use the World Magnetic Model (WMM2025) for the place and survey date.">
          <span>Declination (° E)</span>
          <input id="survey-declination" type="number" step="0.1" min="-90" max="90" placeholder="auto" value={declText} onChange={e => setDeclText(e.target.value)} />
        </label>
        <label className="param" title="The date of the survey, for the magnetic declination (it changes from year to year). Empty: today.">
          <span>Survey date</span>
          <input
            id="survey-date"
            type="date"
            value={surveyDate}
            onChange={e => {
              setSurveyDate(e.target.value);
              if (source) measure(source, closeRing, declination, crs, start, magnetic, e.target.value);
            }}
          />
        </label>
        <div className="button-row push-right">
          <button type="button" id="draw-start" className="btn" disabled={busy || Boolean(drawPoints)} onClick={() => onDraw([])}>
            Draw on map
          </button>
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => analyse('survey_plot_synthetic.geojson')}
          >
            Try sample plot
          </button>
        </div>
      </div>

      <JobStatus job={job} />
      {result && (
        <div className="result-block">
          <div className="button-row">
            {polygonArea > 0 && (
              <button type="button" id="use-boundary" className="btn btn-primary" onClick={useAsBoundary} disabled={isBoundary}>
                {isBoundary ? 'Is the analysis boundary' : 'Use as analysis boundary'}
              </button>
            )}
            {editVertices && editVertices.length >= 3 && !drawPoints && (
              <button type="button" id="edit-vertices" className="btn" onClick={() => onDraw(editVertices)}>
                Edit on map
              </button>
            )}
            <span className="push-right muted">Export:</span>
            <button type="button" className="btn btn-small" onClick={() => downloadText(JSON.stringify(result.geojson, null, 2), `${base}.geojson`, 'application/geo+json')}>
              GeoJSON
            </button>
            <button type="button" className="btn btn-small" onClick={() => downloadText(toKml(result.geojson, result.filename), `${base}.kml`, 'application/vnd.google-earth.kml+xml')}>
              KML
            </button>
            <button type="button" className="btn btn-small" onClick={() => downloadText(toGpx(result.geojson, result.filename), `${base}.gpx`, 'application/gpx+xml')}>
              GPX
            </button>
          </div>
          {result.declination && (
            <p className="field-hint" id="survey-auto-declination">
              Magnetic bearings use the declination {Math.abs(result.declination.declination).toFixed(2)}° {result.declination.declination >= 0 ? 'east' : 'west'} from the{' '}
              {result.declination.model} for {result.declination.date}. Enter a value to use your own instead.
            </p>
          )}
          {result.traverse && (
            <section className="feature-card" id="survey-traverse">
              <div className="feature-head">
                <h3>Traverse closure</h3>
                <span className="muted">{result.traverse.legs} legs</span>
              </div>
              <div className="stat-grid">
                <Stat label="Surveyed length" value={units === 'imperial' ? lengthM(result.traverse.length, units) : formatLength(result.traverse.length)} />
                {result.traverse.closed && result.traverse.misclosure !== undefined && (
                  <>
                    <Stat label="Misclosure" value={result.traverse.precision ? `${fmt(result.traverse.misclosure, 4)} m towards ${result.traverse.misclosureBearing!.toFixed(1)}°` : 'none'} />
                    <Stat label="Precision" value={result.traverse.precision ? `1 : ${fmt(result.traverse.precision, 4)}` : 'closes exactly'} />
                  </>
                )}
              </div>
              {result.traverse.closed && result.traverse.precision ? (
                <p className="field-hint">Adjusted by the Bowditch (compass) rule; the boundary below is the adjusted one. The precision a survey needs depends on its purpose and local rules.</p>
              ) : null}
            </section>
          )}
          {result.warnings.length > 0 && (
            <ul className="data-notes">
              {result.warnings.map(w => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          {result.features.map((f, fi) => (
            <section key={`${f.name}-${fi}`} className="feature-card">
              <div className="feature-head">
                <h3>{f.name}</h3>
                <span className="muted">{f.kind === 'Points' ? `${f.vertices.length} point${f.vertices.length === 1 ? '' : 's'}` : f.kind.toLowerCase()}</span>
              </div>
              <div className="stat-grid">
                {f.area !== null && <Stat label="Area" value={units === 'imperial' ? `${areaHa(f.area / 10_000, units)} (${formatAreaM2(f.area).split(' (')[0]})` : formatAreaM2(f.area)} />}
                {f.length !== null && <Stat label={f.kind === 'Polygon' ? 'Perimeter' : 'Length'} value={units === 'imperial' ? lengthM(f.length, units) : formatLength(f.length)} />}
                <Stat label="Centroid" value={`${toDms(f.centroid[0], 'N', 'S')}, ${toDms(f.centroid[1], 'E', 'W')}`} />
                {f.elevation && <Stat label="Elevation (file)" value={`${elevationM(f.elevation.min, units)} – ${elevationM(f.elevation.max, units)}`} />}
              </div>
              {f.near && (
                <p className="field-hint feature-near">
                  Location: {nearText(f.near)}. If that is not where the land is, latitude and longitude may be swapped or the coordinate system is wrong.
                </p>
              )}
              <p className="field-hint">Method: {f.method}.</p>
              {(() => {
                const prof = f.profile;
                if (!prof) return null;
                return (
                  <div className="render-window elevation-profile">
                    <div className="eyebrow">
                      Elevation profile · ascent {fmt(prof.gain)} m, descent {fmt(prof.loss)} m (changes over {prof.threshold} m)
                    </div>
                    <ResponsiveContainer width="100%" height={180}>
                      <LineChart data={prof.points.map(p => ({ km: p.distance / 1000, elevation: p.elevation }))} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#16283c" />
                        <XAxis dataKey="km" type="number" domain={['dataMin', 'dataMax']} tickFormatter={v => `${fmt(v, 3)} km`} stroke="#4a6580" fontSize={11} />
                        <YAxis domain={['auto', 'auto']} width={56} tickFormatter={v => `${fmt(v, 4)}`} stroke="#4a6580" fontSize={11} />
                        <Tooltip formatter={v => `${fmt(Number(v))} m`} labelFormatter={v => `${fmt(Number(v), 4)} km`} contentStyle={{ background: '#030814', border: '1px solid #38bdf8' }} />
                        <Line dataKey="elevation" stroke="#e0a458" dot={false} isAnimationActive={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                );
              })()}

              {f.legs.length > 0 && (
                <details open={f.legs.length <= 12}>
                  <summary>Traverse · {f.legs.length} legs</summary>
                  <div className="tabular-view">
                    <table>
                      <thead>
                        <tr>
                          <th>Leg</th>
                          <th>Distance</th>
                          <th>Bearing (true N)</th>
                          {usedDecl !== null && <th>Bearing (magnetic)</th>}
                        </tr>
                      </thead>
                      <tbody>
                        {f.legs.map(l => (
                          <tr key={`${l.from}-${l.to}`}>
                            <td>
                              {l.from} → {l.to}
                            </td>
                            <td className="num">{units === 'imperial' ? lengthM(l.distance, units) : `${fmt(l.distance, 5)} m`}</td>
                            <td className="num">{l.bearing.toFixed(1)}°</td>
                            {usedDecl !== null && <td className="num">{magneticBearing(l.bearing, usedDecl).toFixed(1)}°</td>}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              )}

              <details>
                <summary>Vertices · {f.vertices.length}</summary>
                <div className="tabular-view">
                  <table>
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Latitude</th>
                        <th>Longitude</th>
                        <th>UTM</th>
                        {f.elevation && <th>Elev.</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {f.vertices.slice(0, 500).map(v => (
                        <tr key={v.index}>
                          <td>{v.index}</td>
                          <td className="num">{v.lat.toFixed(6)}</td>
                          <td className="num">{v.lon.toFixed(6)}</td>
                          <td>{v.utm}</td>
                          {f.elevation && <td className="num">{v.elevation !== null ? `${fmt(v.elevation)} m` : '—'}</td>}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {f.vertices.length > 500 && <p className="field-hint">First 500 of {f.vertices.length} vertices shown.</p>}
                </div>
              </details>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
