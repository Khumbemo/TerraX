import 'maplibre-gl/dist/maplibre-gl.css';
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import type { FeatureCollection } from 'geojson';
import { mapDef, resolveBase, withResultBase } from '@terrax/core/basemaps.ts';
import { request } from '@terrax/core/api.ts';
import type { Map as MlMap } from 'maplibre-gl';
import { comparedLayers, type LayerState, type ResultLayer } from './layers';
import MapCompare from './MapCompare';
import type { MapPlace } from './savedMap';
import { onLocalPmtilesChange } from './pmtiles-store';
import { usePrefs } from '@terrax/ui/prefs.tsx';
import { cellSize } from '@terrax/core/units.ts';
import type { Boundary } from '@terrax/core/zonal.ts';
import { NO_INSETS, type Insets } from '@terrax/core/insets.ts';
import { DEFAULT_LIVE, fireCollection, viewKey, type EarthStatus, type FireView, type LiveLayers, type QuakeFeed, type WeatherGrid } from './earth';
import { reportError } from '@terrax/core/errorReport.ts';
import { OFFLINE_MAP_ID, offlineStatus, type OfflineStatus } from './offlineMaps';
import LayersPanel, { type Legends, type Loaded } from './LayersPanel';
import { MapController, type DrawState, type LayerStatus, type LayerVis, type LiveData, type MapState, type MapView } from './MapController';

/** A place to go to: a flight there, or the exact view a project was saved with. A new `n` is a new request. */
export type MapFocus = { n: number } & ({ lat: number; lon: number; zoom?: number; card?: boolean } | { place: MapPlace });

interface Props {
  target: { lat: number; lon: number; name: string };
  /** Results kept on the map, and where the map should go. */
  layers: LayerState;
  onLayers: (change: (s: LayerState) => LayerState) => void;
  boundary?: Boundary | null;
  draw?: DrawState | null;
  /** Footprints of saved reports ("My areas"). */
  areas?: FeatureCollection | null;
  /** The point whose place card is open (a marker is shown there). */
  pick?: { lat: number; lon: number } | null;
  onPick?: (lat: number, lon: number) => void;
  onArea?: (id: string) => void;
  /** Fly here whenever `n` changes (place search, card). */
  focus?: MapFocus | null;
  /** The focus has been used: a map made later must not go there again. */
  onFocused?: () => void;
  /** Where a map made now starts, instead of at the target. */
  startAt?: MapPlace | null;
  /** The map came to rest here. */
  onPlace?: (at: MapPlace) => void;
  /** The edges of the map that lie under panels: results, searches and the map's buttons keep clear of them. */
  insets?: Insets;
  /** The map is one of the blocks of a page that scrolls, and must not stop the wheel (MapController.setInPage). */
  inPage?: boolean;
  /** The Layers panel: the app holds it, since it covers part of the map. */
  layersOpen: boolean;
  onLayersOpen: (open: boolean) => void;
  /** Compare was opened from the Layers panel. */
  onCompareStart?: () => void;
  /** Drawn over the map: the search box and the place card. */
  children?: ReactNode;
}

let legendsPromise: Promise<Legends> | null = null;
const loadLegends = () => (legendsPromise ??= request<Legends>('/api/maps/catalog').catch(err => {
  legendsPromise = null;
  throw err;
}));

/** One side of Compare: its result alone, whether or not it is switched on in the list. */
const alone = (l?: ResultLayer): ResultLayer[] => (l ? [{ ...l, visible: true }] : []);

const START_ZOOM = 10;
const LIVE_KEY = 'terrax.liveLayers';
const QUAKE_REFRESH_MS = 60_000; // the USGS feeds are updated every minute
const FIRE_REFRESH_MS = 600_000;
const WEATHER_REFRESH_MS = 900_000; // Open-Meteo's current conditions are 15-minutely

function loadLive(): LiveLayers {
  try {
    const v = JSON.parse(localStorage.getItem(LIVE_KEY) ?? 'null');
    return v && typeof v === 'object' ? { ...DEFAULT_LIVE, ...v } : DEFAULT_LIVE;
  } catch {
    return DEFAULT_LIVE;
  }
}

const idle = <T,>(): Loaded<T> => ({ data: null, error: null, loading: false });

/** Fetches `url` (null: nothing), again every `every` ms while it stays the same; keeps the last data on a failed refresh. */
function usePolled<T>(url: string | null, every: number): Loaded<T> {
  const [st, setSt] = useState<Loaded<T>>(idle);
  useEffect(() => {
    if (!url) {
      setSt(idle());
      return;
    }
    let alive = true;
    const load = () => {
      setSt(s => ({ ...s, loading: true }));
      request<T>(url)
        .then(data => alive && setSt({ data, error: null, loading: false }))
        .catch(err => alive && setSt(s => ({ data: s.data, error: err instanceof Error ? err.message : String(err), loading: false })));
    };
    // A new view keeps the points already shown until the new ones arrive.
    setSt(s => ({ ...s, error: null }));
    load();
    const t = window.setInterval(load, every);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [url, every]);
  return st;
}

export default function MapPanel({ target, layers: results, onLayers, boundary = null, draw = null, areas = null, pick = null, onPick, onArea, focus = null, onFocused, startAt = null, onPlace, insets = NO_INSETS, inPage = false, layersOpen, onLayersOpen, onCompareStart, children }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const ctl = useRef<MapController | null>(null);
  const [mainMap, setMainMap] = useState<MlMap | null>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const { theme, units, map: chosenMap } = usePrefs();
  // Satellite under a result unless the user picked a base map (basemaps.withResultBase).
  const { layers, zoom, compare } = results;
  const topImage = layers.find(l => l.visible && l.image && !l.lost)?.image ?? null;
  const hasResult = topImage !== null || compare !== null;
  const mapSettings = useMemo(() => withResultBase(chosenMap, hasResult), [chosenMap, hasResult]);
  const [status, setStatus] = useState<Record<string, LayerStatus>>({});
  const [vis, setVis] = useState<LayerVis>({ tiles: true, outlines: true, boundary: true, areas: true });
  const [dismissed, setDismissed] = useState('');
  const [legends, setLegends] = useState<Legends | null>(null);
  const [engineError, setEngineError] = useState<string | null>(null);
  const [offline, setOffline] = useState<OfflineStatus | null>(null);
  // Each new value makes the map anew (after the browser took its graphics context); after two, the user decides.
  const [mapEpoch, setMapEpoch] = useState(0);
  const rebuilds = useRef(0);
  const [stalled, setStalled] = useState(false);
  const [pmtilesVersion, setPmtilesVersion] = useState(0);
  const [live, setLive] = useState<LiveLayers>(loadLive);
  const [view, setView] = useState<MapView | null>(null);
  const [earth, setEarth] = useState<EarthStatus | null>(null);
  useEffect(() => {
    try {
      localStorage.setItem(LIVE_KEY, JSON.stringify(live));
    } catch {
      /* private mode: the choice lasts for this visit */
    }
  }, [live]);
  useEffect(() => {
    if ((layersOpen || live.fires) && !earth)
      request<EarthStatus>('/api/live/earth/status')
        .then(setEarth)
        .catch(() => undefined);
  }, [layersOpen, live.fires, earth]);
  const vk = view ? viewKey(view) : null;
  const quakes = usePolled<QuakeFeed>(live.quakes ? `/api/live/earth/quakes?feed=${encodeURIComponent(live.quakeFeed)}` : null, QUAKE_REFRESH_MS);
  const firesOn = live.fires && earth?.fires.available === true;
  const fires = usePolled<FireView>(firesOn && vk ? `/api/live/earth/fires?source=${encodeURIComponent(live.fireSource)}&days=${live.fireDays}&${vk}` : null, FIRE_REFRESH_MS);
  const weather = usePolled<WeatherGrid>(live.weather && vk ? `/api/live/earth/weather?${vk}` : null, WEATHER_REFRESH_MS);
  const fireFc = useMemo(() => (fires.data ? fireCollection(fires.data.rows) : null), [fires.data]);
  const fireLabel = earth?.fires.sources[live.fireSource] ?? live.fireSource;
  const liveData = useMemo<LiveData>(
    () => ({
      quakes: live.quakes && quakes.data ? ({ type: 'FeatureCollection', features: quakes.data.features } as FeatureCollection) : null,
      fires: firesOn ? fireFc : null,
      fireLabel: `NASA FIRMS, ${fireLabel}`,
      weather: live.weather ? (weather.data?.points ?? null) : null,
    }),
    [live.quakes, live.weather, quakes.data, firesOn, fireFc, fireLabel, weather.data],
  );
  const setL = (p: Partial<LiveLayers>) => setLive(l => ({ ...l, ...p }));
  useEffect(() => onLocalPmtilesChange(() => setPmtilesVersion(v => v + 1)), []);
  const baseDef = resolveBase(mapSettings, theme);
  useEffect(() => {
    if (baseDef.id === OFFLINE_MAP_ID) offlineStatus().then(setOffline, () => setOffline(null));
  }, [baseDef.id]);
  const classLayers = mapSettings.overlays.map(o => o.id).filter(id => id === 'koppen' || id === 'biomes');
  const showPlates = mapSettings.overlays.some(o => o.id === 'plates');

  useEffect(() => {
    if (!el.current) return;
    try {
      ctl.current = new MapController(el.current, [target.lat, target.lon], START_ZOOM, setStatus, () => {
        if (rebuilds.current < 2) {
          rebuilds.current++;
          setMapEpoch(e => e + 1);
        } else setStalled(true);
      });
      if (startAt) ctl.current.goTo(startAt);
      setMainMap(ctl.current.map);
    } catch (err) {
      setEngineError(err instanceof Error ? err.message : String(err));
      reportError(err, 'MapWebGLUnavailable');
    }
    return () => {
      ctl.current?.destroy();
      ctl.current = null;
      setMainMap(null);
    };
    // The map is created once (and again only after losing its graphics); the target or startAt only sets where it starts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mapEpoch]);
  useEffect(() => ctl.current?.setInPage(inPage), [inPage, mapEpoch]);

  const onView = useCallback(
    (v: MapView) => {
      setView(v);
      onPlace?.(v.at);
    },
    [onPlace],
  );

  // While comparing, each map draws its side's result alone; everything else is on both.
  const sides = useMemo(() => {
    if (!compare) return null;
    const { left, right } = comparedLayers(results);
    return { left: alone(left), right: alone(right) };
  }, [results, compare]);
  const common = useMemo<MapState>(
    () => ({ settings: mapSettings, theme, vis, layers: [], zoom, boundary, draw, pmtilesVersion, areas, pick, live: liveData, insets }),
    [mapSettings, theme, vis, zoom, boundary, draw, pmtilesVersion, areas, pick, liveData, insets],
  );
  const drawn = sides?.left ?? layers;
  useEffect(() => ctl.current?.update({ ...common, layers: drawn }), [common, drawn, mapEpoch]);
  const rightState = useMemo<MapState | null>(() => sides && { ...common, layers: sides.right }, [common, sides]);

  useEffect(() => {
    if (ctl.current) ctl.current.handlers = { onPick: compare ? undefined : onPick, onArea, onView };
  }, [onPick, onArea, onView, compare, mapEpoch]);

  useEffect(() => {
    if (!focus || !ctl.current) return;
    if ('place' in focus) ctl.current.goTo(focus.place);
    else ctl.current.flyTo(focus.lat, focus.lon, focus.zoom, focus.card);
    onFocused?.();
    // Only a new request (n) moves the map.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.n]);

  useEffect(() => {
    if (classLayers.length && !legends) loadLegends().then(setLegends).catch(() => undefined);
  }, [classLayers.length, legends]);

  // The offline imagery before it is downloaded: say so, rather than that its server cannot be reached.
  const offlineMissing = baseDef.id === OFFLINE_MAP_ID && vis.tiles && offline !== null && offline.state !== 'ready' && offline.state !== 'incomplete';
  const failing = [baseDef.id, ...mapSettings.overlays.map(o => o.id)].filter(
    (id, i) => (i === 0 ? vis.tiles && !offlineMissing : true) && status[id]?.state === 'error',
  );
  // Tile servers that could not be reached report just the map name; other problems carry a full sentence.
  const unreachable = failing.filter(id => status[id].message === mapDef(id).name || status[id].message === 'Custom WMS').map(id => status[id].message!);
  const other = failing.map(id => status[id].message!).filter(m => !unreachable.includes(m));
  const problemKey = [...unreachable, ...other].join('|');
  const toggle = (k: keyof LayerVis) => setVis(v => ({ ...v, [k]: !v[k] }));

  if (engineError)
    return (
      <div className="map-container map-unavailable" role="alert">
        <p>
          The map needs WebGL, which this browser or device has turned off ({engineError}). Results and reports still work; enable hardware acceleration to see them on the map.
        </p>
      </div>
    );

  const covered = { '--in-left': `${insets.left}px`, '--in-right': `${insets.right}px`, '--in-bottom': `${insets.bottom}px` } as CSSProperties;

  return (
    <div className={`map-container${rightState ? ' comparing' : ''}`} style={covered}>
      <div ref={el} className="map-canvas" data-testid="map" />
      {offlineMissing && (
        <div className="map-status" role="status" id="offline-imagery-missing">
          <div>
            NASA Blue Marble (offline) is {offline?.state === 'downloading' ? 'still downloading' : 'not downloaded yet'} on this TerraX: Settings → Map → Offline world
            imagery.
          </div>
        </div>
      )}
      {stalled && (
        <div className="map-status" role="alert">
          <div>The map stopped drawing: the browser took back its graphics (WebGL) and did not return it. Results and reports still work.</div>
          <button
            type="button"
            id="map-reload"
            className="btn btn-small"
            onClick={() => {
              rebuilds.current = 0;
              setStalled(false);
              setMapEpoch(e => e + 1);
            }}
          >
            Reload map
          </button>
        </div>
      )}
      {problemKey && problemKey !== dismissed && !draw && (
        <div className="map-status" role="status">
          <div>
            {unreachable.length > 0 && (
              <div>
                Not loading: <strong>{unreachable.join(', ')}</strong> (offline, blocked, or the server needs a key).
              </div>
            )}
            {other.map(m => (
              <div key={m}>{m}</div>
            ))}
            <div className="muted">The offline outlines are shown underneath.</div>
          </div>
          <button type="button" className="link-btn" aria-label="Dismiss" onClick={() => setDismissed(problemKey)}>
            ×
          </button>
        </div>
      )}
      {rightState && mainMap && <MapCompare main={mainMap} state={rightState} layers={results} onLayers={onLayers} insets={insets} />}
      {children}
      <div
        className="map-layers"
        onKeyDown={e => {
          if (e.key !== 'Escape' || !layersOpen) return;
          onLayersOpen(false);
          toggleRef.current?.focus();
        }}
      >
        <button ref={toggleRef} type="button" className="map-layers-toggle" aria-expanded={layersOpen} aria-controls="map-layers-panel" onClick={() => onLayersOpen(!layersOpen)}>
          Layers
        </button>
        {!compare && topImage?.tiles?.cellM && (
          <span id="map-cell-size" className="map-cell-size" title="Each square of the result is one analysed cell, so its edges step by this much. Finer detail needs finer input images.">
            Result cells: {cellSize(topImage.tiles.cellM, units)}
          </span>
        )}
        {layersOpen && (
          <LayersPanel
            layers={layers}
            compare={compare}
            onCompareStart={onCompareStart}
            drawing={draw !== null}
            onLayers={onLayers}
            vis={vis}
            onToggle={toggle}
            baseName={baseDef.name}
            hasBoundary={boundary !== null}
            areas={areas?.features.length ?? 0}
            live={live}
            onLive={setL}
            earth={earth}
            quakes={quakes}
            fires={fires}
            weather={weather}
            classLayers={classLayers}
            legends={legends}
            showPlates={showPlates}
          />
        )}
      </div>
    </div>
  );
}
