import type { ComparePair, LayerState, ResultLayer } from './layers';
import { DEPTH_CLASSES, FRP_CLASSES, QUAKE_LEVEL_LABELS, QUAKE_WINDOW_LABELS, type EarthStatus, type FireView, type LiveLayers, type QuakeFeed, type WeatherGrid } from './earth';
import MapChooser from './MapChooser';
import ResultLayers from './ResultLayers';
import { PLATE_CLASSES, type LayerVis } from './MapController';

/** Something fetched from the server. */
export type Loaded<T> = { data: T | null; error: string | null; loading: boolean };

interface LegendItem {
  label: string;
  color: string;
  dashed?: boolean;
}

/** Colours of the climate zones and biomes. */
export interface Legends {
  koppen: { code: string; name: string; color: string }[];
  biomes: { name: string; color: string }[];
}

function ClassLegend({ title, items }: { title: string; items: LegendItem[] }) {
  return (
    <details className="class-legend" open={items.length <= 15}>
      <summary>{title}</summary>
      <div className="map-legend">
        {items.map(l => (
          <span key={l.label} title={l.label}>
            <i className={`class-swatch ${l.dashed ? 'dashed' : ''}`} style={{ background: l.dashed ? 'transparent' : l.color, borderColor: l.color }} /> {l.label}
          </span>
        ))}
      </div>
    </details>
  );
}

interface Props {
  layers: ResultLayer[];
  compare: ComparePair | null;
  onCompareStart?: () => void;
  /** A boundary is being drawn, which needs the map as it is. */
  drawing?: boolean;
  onLayers: (change: (s: LayerState) => LayerState) => void;
  vis: LayerVis;
  onToggle: (layer: keyof LayerVis) => void;
  baseName: string;
  hasBoundary: boolean;
  /** Number of saved reports with a place on the map. */
  areas: number;
  live: LiveLayers;
  onLive: (change: Partial<LiveLayers>) => void;
  earth: EarthStatus | null;
  quakes: Loaded<QuakeFeed>;
  fires: Loaded<FireView>;
  weather: Loaded<WeatherGrid>;
  classLayers: string[];
  legends: Legends | null;
  showPlates: boolean;
}

/** What is on the map: results, base map and overlays, live layers, and their legends. */
export default function LayersPanel({ layers, compare, onCompareStart, drawing, onLayers, vis, onToggle, baseName, hasBoundary, areas, live, onLive, earth, quakes, fires, weather, classLayers, legends, showPlates }: Props) {
  return (
    <div id="map-layers-panel" className="map-layers-panel">
      <ResultLayers layers={layers} compare={compare} onLayers={onLayers} onCompareStart={onCompareStart} drawing={drawing} />
      <MapChooser idPrefix="layers-map" compact />
      <label className="check">
        <input type="checkbox" checked={vis.tiles} onChange={() => onToggle('tiles')} /> Show base map ({baseName})
      </label>
      <label className="check">
        <input type="checkbox" checked={vis.outlines} onChange={() => onToggle('outlines')} /> Country outlines (offline)
      </label>
      {hasBoundary && (
        <label className="check">
          <input type="checkbox" checked={vis.boundary} onChange={() => onToggle('boundary')} /> Analysis boundary
        </label>
      )}
      {areas > 0 && (
        <label className="check">
          <input id="layer-areas" type="checkbox" checked={vis.areas} onChange={() => onToggle('areas')} /> My areas ({areas} saved report{areas === 1 ? '' : 's'})
        </label>
      )}
      <fieldset className="live-layers" aria-label="Live Earth">
        <legend>Live Earth</legend>
        <label className="check">
          <input id="layer-quakes" type="checkbox" checked={live.quakes} onChange={() => onLive({ quakes: !live.quakes })} /> Earthquakes (USGS)
        </label>
        {live.quakes && (
          <div className="live-opts">
            <select aria-label="Earthquake magnitudes" value={live.quakeFeed.split('_')[0]} onChange={e => onLive({ quakeFeed: `${e.target.value}_${live.quakeFeed.split('_')[1]}` })}>
              {Object.entries(QUAKE_LEVEL_LABELS).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <select aria-label="Earthquake period" value={live.quakeFeed.split('_')[1]} onChange={e => onLive({ quakeFeed: `${live.quakeFeed.split('_')[0]}_${e.target.value}` })}>
              {Object.entries(QUAKE_WINDOW_LABELS).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <p className="field-hint" id="quake-status">
              {quakes.error
                ? `Not loading: ${quakes.error}`
                : quakes.data
                  ? `${quakes.data.count} event${quakes.data.count === 1 ? '' : 's'}${quakes.data.generated ? `, feed of ${new Date(quakes.data.generated).toISOString().slice(11, 16)} UTC` : ''}${quakes.data.stale ? ' (an older copy: the USGS did not answer)' : ''}. Size: magnitude; colour: depth.`
                  : 'Loading…'}
            </p>
            <ClassLegend title="Depth" items={DEPTH_CLASSES.map(c => ({ label: c.label, color: c.color }))} />
          </div>
        )}
        <label className="check">
          <input id="layer-fires" type="checkbox" checked={live.fires} onChange={() => onLive({ fires: !live.fires })} /> Active fires (NASA FIRMS)
        </label>
        {live.fires && (
          <div className="live-opts">
            {earth && !earth.fires.available ? (
              <p className="field-hint" id="fire-status">
                This server has no FIRMS MAP_KEY yet. An administrator can add one (free from NASA FIRMS) in Admin → Site settings.
              </p>
            ) : (
              <>
                <select aria-label="Fire satellite" value={live.fireSource} onChange={e => onLive({ fireSource: e.target.value })}>
                  {Object.entries(earth?.fires.sources ?? { [live.fireSource]: live.fireSource }).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
                <select aria-label="Fire days" value={live.fireDays} onChange={e => onLive({ fireDays: Number(e.target.value) })}>
                  {Array.from({ length: earth?.fires.maxDays ?? 5 }, (_, i) => i + 1).map(d => (
                    <option key={d} value={d}>
                      {d === 1 ? 'Today (UTC)' : `Last ${d} days (UTC)`}
                    </option>
                  ))}
                </select>
                <p className="field-hint" id="fire-status">
                  {fires.error
                    ? `Not loading: ${fires.error}`
                    : fires.data
                      ? `${fires.data.total.toLocaleString()} detection${fires.data.total === 1 ? '' : 's'} in view${fires.data.total > fires.data.rows.length ? ` (the ${fires.data.rows.length.toLocaleString()} strongest shown; zoom in for all)` : ''}${fires.data.stale ? ' (an older copy: FIRMS did not answer)' : ''}. Colour: fire radiative power.`
                      : 'Loading…'}
                </p>
                <ClassLegend title="Fire radiative power" items={FRP_CLASSES.map(c => ({ label: c.label, color: c.color }))} />
              </>
            )}
          </div>
        )}
        <label className="check">
          <input id="layer-weather" type="checkbox" checked={live.weather} onChange={() => onLive({ weather: !live.weather })} /> Today’s weather (Open-Meteo)
        </label>
        {live.weather && (
          <p className="field-hint" id="weather-status">
            {weather.error
              ? `Not loading: ${weather.error}`
              : weather.data
                ? `${weather.data.points.length} forecast points, every ${weather.data.step}°${weather.data.error ? ` (some missing: ${weather.data.error})` : ''}. Click one for today’s range, rain and wind.`
                : 'Loading…'}
          </p>
        )}
      </fieldset>
      {classLayers.includes('koppen') && legends && <ClassLegend title="Köppen–Geiger climate zones" items={legends.koppen.map(k => ({ label: `${k.code} ${k.name}`, color: k.color }))} />}
      {classLayers.includes('biomes') && legends && <ClassLegend title="Biomes (RESOLVE 2017)" items={legends.biomes.map(b => ({ label: b.name, color: b.color }))} />}
      {showPlates && <ClassLegend title="Plate boundaries (Bird 2003)" items={Object.values(PLATE_CLASSES).map(c => ({ label: c.name, color: c.color, dashed: Boolean(c.dash) }))} />}
      {(classLayers.length > 0 || showPlates) && <p className="field-hint">Click the map to read the climate zone, biome and more; hover a plate boundary for its type and speed.</p>}
    </div>
  );
}
