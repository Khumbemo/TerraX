/**
 * @license
 * SPDX-License-Identifier: Apache-2.0
 */
import { Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { lazyRetry } from '@terrax/ui/chunks.ts';
import ChatPanel, { type ChatReply } from './components/ChatPanel';
import ErrorBoundary from '@terrax/ui/ErrorBoundary.tsx';
import LiveTelemetryDock from './components/LiveTelemetryDock';
import type { DrawState } from '@terrax/map/MapController.ts';
import PlanetaryTelemetry from './components/PlanetaryTelemetry';
import ReportPanel from './components/ReportPanel';
import SessionGate from './components/SessionGate';
import { useAccount } from '@terrax/ui/account.tsx';
import type { Target } from './components/SettingsModal';
import ToolHub from './components/ToolHub';
import ToolPanel from './components/ToolPanel';
import { chat, getAiMode, type AiMode, type ChatTurn } from './lib/ai';
import { offlineAnswer } from './lib/offlineAi';
import { request } from '@terrax/core/api.ts';
import { downloadText, safeFilename } from '@terrax/core/download.ts';
import type { MapFocus } from '@terrax/map/MapPanel.tsx';
import { jobIds, openMap, saveMap, type MapPlace } from '@terrax/map/savedMap.ts';
import { NO_LAYERS, addResult, closeCompare, keepsLayers, type LayerState } from '@terrax/map/layers.ts';
import { usePrefs } from '@terrax/ui/prefs.tsx';
import { buildProject, mergeReports, parseProject, type Project } from './lib/project';
import { loadReports, saveReports } from './lib/reports';
import { getJSON, removeItem, setJSON } from '@terrax/core/storage.ts';
import { useToast } from '@terrax/ui/toast.tsx';
import { useMedia, useNarrow } from '@terrax/ui/useNarrow.ts';
import { NO_INSETS } from '@terrax/core/insets.ts';
import { LAYERS_COVER, stageInsets, toolCover, type Stop } from './lib/workspace';
import { useSite } from './lib/site';
import type { ToolId, ToolOutput } from '@terrax/core/output.ts';
import { hasTool, toolInfo, tools } from '@terrax/ui/registry.ts';
import type { ReportRecord } from '@terrax/core/types.ts';
import type { Boundary } from '@terrax/core/zonal.ts';

// Tools and rarely needed views load on demand to keep the first load small.
const MapPanel = lazyRetry(() => import('@terrax/map/MapPanel.tsx'));
const ReportsView = lazyRetry(() => import('./components/ReportsView'));
const SettingsModal = lazyRetry(() => import('./components/SettingsModal'));
const Tour = lazyRetry(() => import('./components/Tour'));
const AccountDialog = lazyRetry(() => import('./components/AccountDialog'));
import SpaceBackground from './components/SpaceBackground';
import PlaceSearch from '@terrax/map/PlaceSearch.tsx';
import PlaceCard from '@terrax/map/PlaceCard.tsx';
import { areasFromReports } from './lib/areas';

const AI_MODE_TEXT: Record<AiMode, string> = {
  'own-key': 'AI on: using your API key(s) from this browser',
  server: 'AI on: using the TerraX server’s key',
  offline: 'The built-in assistant and the offline AI answer: no key, no internet',
  off: 'The built-in assistant answers: no key, no internet',
};

const Loading = () => <div className="loading-block">Loading…</div>;

const DEFAULT_TARGET: Target = { lat: 25.674, lon: 94.108, name: 'Kohima' };

type View = 'explore' | 'reports';

const STARTER_SUGGESTIONS = ['What can you do?', 'How do I estimate forest loss?', 'How do I measure a plot?', 'What is NDVI?'];

export default function App() {
  const notify = useToast();
  const { t } = usePrefs();
  const account = useAccount();
  const [session, setSession] = useState<{ operator: string } | null>(() => getJSON('session', null));
  const [view, setView] = useState<View>('explore');
  const [settings, setSettings] = useState<{ open: boolean; tab?: 'settings' | 'map' | 'guide' | 'gee' | 'about' }>({ open: false });
  const [target, setTarget] = useState<Target>(() => getJSON('target', DEFAULT_TARGET));
  const [aiMode, setAiMode] = useState<AiMode | null>(null);

  // The open tool is remembered for this browser tab, so a reload (also the automatic one after an update) reopens it.
  const [tool, setToolState] = useState<ToolId | null>(() => {
    try {
      const t = sessionStorage.getItem('terrax_tool');
      return t && hasTool(t) ? t : null;
    } catch {
      return null;
    }
  });
  const setTool = (id: ToolId | null) => {
    setToolState(id);
    try {
      if (id) sessionStorage.setItem('terrax_tool', id);
      else sessionStorage.removeItem('terrax_tool');
    } catch {
      /* private mode: nothing to remember */
    }
  };
  const [output, setOutput] = useState<ToolOutput | null>(null);
  // Results stay on the map as layers when another tool opens or runs; the report area shows the open tool's only.
  const [layers, setLayers] = useState<LayerState>(NO_LAYERS);
  const showResult = useCallback((out: ToolOutput | null) => {
    setOutput(out);
    if (out) setLayers(s => addResult(s, out, new Date()));
  }, []);
  // Signing out or changing account takes the results off the map. While the account is unknown (null: the server could
  // not be reached) nothing changes.
  const userId = account.me ? (account.me.user?.id ?? null) : undefined;
  const lastUser = useRef<string | null>(null);
  useEffect(() => {
    if (userId === undefined) return;
    if (!keepsLayers(lastUser.current, userId)) setLayers(NO_LAYERS);
    lastUser.current = userId;
  }, [userId]);
  const [boundary, setBoundaryState] = useState<Boundary | null>(() => getJSON('boundary', null));
  const [drawPts, setDrawPts] = useState<[number, number][] | null>(null);
  // The map's place card and search: the clicked point, where to fly, and a point handed to a tool from the card.
  const [pick, setPick] = useState<{ lat: number; lon: number } | null>(null);
  const [focus, setFocus] = useState<MapFocus | null>(null);
  // Where the map is, for saving, and where a map made anew (back from Reports) starts: there too, or at a new target.
  const mapAt = useRef<MapPlace | null>(null);
  const startAt = useRef<MapPlace | null>(null);
  const onPlace = useCallback((at: MapPlace) => void (mapAt.current = startAt.current = at), []);
  const [toolPlace, setToolPlace] = useState<Target | null>(null);
  // The map view: the front-page map over the whole workspace with only its own features (search, layers, place card).
  const [mapView, setMapView] = useState(false);
  const [mapFull, setMapFull] = useState(false);
  const mapStage = useRef<HTMLDivElement>(null);
  const info = tools().find(t => t.id === tool) ?? null;
  // Tools that work on tables, not places: no map, the tool takes the full width.
  const noMap = info?.map === false;
  // With a tool that uses the map, or in the map view, the map fills the workspace and the panels lie over it.
  const over = session !== null && view === 'explore' && (tool ? !noMap : mapView);
  const narrow = useNarrow();
  const wide = useMedia('(min-width: 1201px)');
  const [toolOpen, setToolOpen] = useState(true);
  const [stop, setStop] = useState<Stop>('half');
  // Beside the map the Layers panel is open or closed as last chosen in this browser; elsewhere it is a menu, closed at first.
  const docked = over && !narrow;
  const [layersDocked, setLayersDocked] = useState<boolean | null>(() => getJSON('layersPanel', null));
  const [layersMenu, setLayersMenu] = useState(false);
  const layersOpen = docked ? (layersDocked ?? wide) : layersMenu;
  const setLayersOpen = (open: boolean) => {
    if (!docked) return setLayersMenu(open);
    setLayersDocked(open);
    setJSON('layersPanel', open);
  };
  useEffect(() => setLayersMenu(false), [over, view, session, tool]);
  const stage = useRef<HTMLDivElement>(null);
  const [stageSize, setStageSize] = useState<{ width: number; height: number } | null>(null);
  useLayoutEffect(() => {
    const el = stage.current;
    if (!over || !el) return setStageSize(null);
    const measure = () => setStageSize({ width: el.clientWidth, height: el.clientHeight });
    measure();
    const seen = new ResizeObserver(measure);
    seen.observe(el);
    return () => seen.disconnect();
  }, [over]);
  const toolShown = over && tool !== null && (narrow || toolOpen);
  const insets = useMemo(
    () =>
      stageSize
        ? stageInsets({ narrow, ...stageSize, tool: toolShown ? toolCover(stageSize.width) : 0, layers: layersOpen ? LAYERS_COVER : 0, stop })
        : NO_INSETS,
    [stageSize, narrow, toolShown, layersOpen, stop],
  );
  // Every page opens at its top, and the list of tools where it was left.
  const page = !session ? 'start' : view === 'reports' ? 'reports' : (tool ?? (mapView ? 'map' : 'tools'));
  const listAt = useRef(0);
  useLayoutEffect(() => {
    window.scrollTo(0, page === 'tools' ? listAt.current : 0);
    if (page !== 'tools') return;
    const keep = () => void (listAt.current = window.scrollY);
    window.addEventListener('scroll', keep, { passive: true });
    return () => window.removeEventListener('scroll', keep);
  }, [page]);
  useEffect(() => {
    const sync = () => setMapFull(document.fullscreenElement != null && document.fullscreenElement === mapStage.current);
    document.addEventListener('fullscreenchange', sync);
    return () => document.removeEventListener('fullscreenchange', sync);
  }, []);
  const leaveMapView = () => {
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    setMapView(false);
    setPick(null);
  };
  const toggleMapFull = () => {
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    else void mapStage.current?.requestFullscreen?.().catch(() => notify('This browser did not allow full screen.', 'error'));
  };

  /** Starts (a list of points) or ends (null) drawing. A full sheet makes room for the map, with the drawing bar in view. */
  const setDrawing = (pts: [number, number][] | null) => {
    if (pts && !drawPts) {
      setStop(s => (s === 'full' ? 'half' : s));
      if (narrow) stage.current?.querySelector('.tool-panel')?.scrollTo({ top: 0 });
    }
    setDrawPts(pts);
  };

  // Drawing needs clicks on the map as it is, so it closes Compare.
  const drawing = drawPts !== null;
  useEffect(() => {
    if (drawing) setLayers(closeCompare);
  }, [drawing]);
  /** Compare takes the map: the place card closes, and on phones both sheets make room. */
  const onCompareStart = () => {
    setPick(null);
    if (!docked) setLayersMenu(false);
    if (narrow) setStop('low');
  };

  const setBoundary = (b: Boundary | null) => {
    setBoundaryState(b);
    if (b) setJSON('boundary', b);
    else removeItem('boundary');
  };

  const draw: DrawState | null = drawPts
    ? {
        points: drawPts,
        onAdd: p => setDrawPts(pts => (pts ? [...pts, p] : pts)),
        onMove: (i, p) => setDrawPts(pts => (pts ? pts.map((q, j) => (j === i ? p : q)) : pts)),
        onRemove: i => setDrawPts(pts => (pts ? pts.filter((_, j) => j !== i) : pts)),
      }
    : null;

  const [reports, setReports] = useState<ReportRecord[]>(() => loadReports());
  const [openReportId, setOpenReportId] = useState<string | null>(null);

  const refreshAi = useCallback(() => {
    getAiMode().then(setAiMode);
  }, []);
  // Again after signing in or out: a server that needs a sign-in only answers then.
  useEffect(refreshAi, [refreshAi, account.user?.id]);

  const [tour, setTour] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const [resultsChatOpen, setResultsChatOpen] = useState(false);
  const [hiddenNotice, setHiddenNotice] = useState<string | null>(null);
  const site = useSite();
  // A new result starts with its assistant docked under it.
  useEffect(() => setResultsChatOpen(false), [output]);
  const endTour = useCallback(() => {
    setTour(false);
    setJSON('tour_done', true);
  }, []);

  const startSession = (operator: string) => {
    const s = { operator };
    setJSON('session', s);
    setSession(s);
    // First visit: offer the guided tour once (not in automated browsers).
    if (!getJSON('tour_done', false) && !navigator.webdriver) setTour(true);
  };

  const endSession = () => {
    removeItem('session');
    setSession(null);
    setTool(null);
    setOutput(null);
    setLayers(NO_LAYERS);
    startAt.current = null;
    listAt.current = 0;
    setDrawPts(null);
    setView('explore');
  };

  const openTool = (id: ToolId | null) => {
    if (id) leaveMapView();
    setTool(id);
    setToolOpen(true);
    setStop('half');
    setDrawPts(null);
    setOutput(null);
    setView('explore');
    setToolPlace(null);
  };

  /** From the place card: open a tool with its location set to the clicked point. */
  const openToolAt = (id: ToolId, place: Target) => {
    openTool(id);
    // 5 decimals is about 1 m: enough, and no floating-point tails in the tool's fields.
    setToolPlace({ ...place, lat: Number(place.lat.toFixed(5)), lon: Number(place.lon.toFixed(5)) });
    setPick(null);
  };
  const onFocused = useCallback(() => setFocus(null), []);
  const flyTo = (lat: number, lon: number, zoom?: number, card = false) => setFocus(f => ({ lat, lon, zoom, card, n: (f?.n ?? 0) + 1 }));
  const areas = useMemo(() => areasFromReports(reports), [reports]);

  const persistReports = (next: ReportRecord[]) => {
    setReports(next);
    if (!saveReports(next)) notify('Browser storage is unavailable or full, so reports will be lost when you close this tab. Download them to keep a copy.', 'error');
  };

  const saveReport = (r: ReportRecord) => {
    const next = [r, ...reports.filter(x => x.id !== r.id)];
    if (r.figures?.length && !saveReports(next)) {
      // Figures are the bulky part; keep the text if storage is short.
      const { figures: _f, ...text } = r;
      persistReports([text, ...reports.filter(x => x.id !== r.id)]);
      notify('Report saved without its figures: browser storage is nearly full. Download the PDF to keep them.');
      return;
    }
    persistReports(next);
    notify('Report saved. Find it in the Reports view.', 'success');
  };

  const PREF_KEYS = ['declination', 'units', 'theme', 'lang'];
  const currentProject = (): Project => {
    const preferences: Record<string, unknown> = {};
    for (const k of PREF_KEYS) {
      const v = getJSON<unknown>(k, null);
      if (v !== null) preferences[k] = v;
    }
    return buildProject({ target, boundary, reports, preferences, map: saveMap(layers, mapAt.current) });
  };
  const exportProject = () => {
    downloadText(JSON.stringify(currentProject()), `TerraX_project_${new Date().toISOString().slice(0, 10)}.terrax.json`, 'application/json').catch(err =>
      notify(err instanceof Error ? err.message : 'The download failed.', 'error'),
    );
  };

  // Opening a project waits for the server: what it then joins or replaces is what there is at that moment.
  const current = useRef({ reports, layers, drawing });
  useEffect(() => void (current.current = { reports, layers, drawing }));

  /** Opens a project (from a file or the server): its reports join the saved ones; boundary, target, results on the map
   *  and preferences replace the current ones. `own`: the user's own project. False: the user kept what is on the map. */
  const applyProject = async (p: Project, done: string, own: boolean): Promise<boolean> => {
    const ids = p.map ? jobIds(p.map) : [];
    // Which pictures can be opened. Null: the server did not say, so none is called gone.
    const links = ids.length ? await request<{ links: Record<string, string | null> }>('/api/jobs/links', { method: 'POST', json: { ids } }).then(r => r.links, () => null) : {};
    const now = current.current;
    const n = now.layers.layers.length;
    const m = p.map?.layers.length ?? 0;
    if (n && m && !window.confirm(`Replace the ${n} result${n === 1 ? '' : 's'} on the map with the ${m} in this project?`)) return false;
    const { reports: merged, added } = mergeReports(now.reports, p.reports);
    persistReports(merged);
    if (p.target) updateTarget(p.target);
    if (p.boundary) setBoundary(p.boundary);
    for (const k of PREF_KEYS) if (k in p.preferences) setJSON(k, p.preferences[k]);
    let results = '';
    if (p.map) {
      const opened = openMap(p.map, links, own);
      setLayers(now.drawing ? closeCompare(opened) : opened);
      const { at } = p.map;
      if (at) {
        onPlace(at);
        setFocus(f => ({ place: at, n: (f?.n ?? 0) + 1 }));
      }
      const lost = opened.layers.filter(l => l.lost).length;
      results = `, ${m} result${m === 1 ? '' : 's'} on the map${lost ? ` (${lost} without ${lost === 1 ? 'its picture' : 'their pictures'})` : ''}`;
    }
    notify(`${done}: ${added} new report${added === 1 ? '' : 's'}${p.boundary ? ', analysis boundary' : ''}${p.target ? ', target location' : ''}${results}. Reload to apply display preferences.`, 'success');
    return true;
  };

  const saveReportText = (title: string, datasetName: string, markdown: string) =>
    saveReport({ id: `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, title, datasetName, createdAt: new Date().toISOString(), source: 'local', content: markdown });

  const importProject = async (file: File) => {
    try {
      await applyProject(parseProject(JSON.parse(await file.text())), 'Project imported', false);
    } catch (err) {
      notify(err instanceof SyntaxError ? `${file.name} is not valid JSON.` : err instanceof Error ? err.message : 'Could not import the project.', 'error');
    }
  };

  const deleteReport = (id: string) => {
    persistReports(reports.filter(r => r.id !== id));
    if (openReportId === id) setOpenReportId(null);
    notify('Report deleted.');
  };

  const updateTarget = (t: Target) => {
    startAt.current = null;
    setTarget(t);
    setJSON('target', t);
  };

  // The built-in assistant keeps a little memory (last topic) per chat; the server sends it back with each reply.
  const guideState = useRef<Record<string, unknown>>({});
  const resultsState = useRef<Record<string, unknown>>({});
  useEffect(() => {
    resultsState.current = {};
  }, [output?.tool, output?.name]);

  const ask = useCallback(
    async (agent: 'guide' | 'results', question: string, history: ChatTurn[]): Promise<ChatReply> => {
      const state = agent === 'guide' ? guideState : resultsState;
      const results = agent === 'results' && output ? { toolName: toolInfo(output.tool).name, name: output.name, markdown: output.markdown, extraContext: output.extraContext, fileId: output.fileId, focus: output.focus } : undefined;
      const r = await chat({
        agent,
        question,
        history,
        target,
        operator: session?.operator,
        results,
        state: state.current,
      });
      state.current = r.state;
      const followUp = r.followUp
        ? (signal: AbortSignal) => offlineAnswer({ agent, question, results }, signal).then(a => (a.text ? { text: a.text, label: `Offline AI (${a.model})` } : null))
        : undefined;
      return { text: r.text, sources: r.sources, suggestions: r.suggestions, followUp };
    },
    [target, session, output],
  );
  const askData = useCallback((q: string, h: ChatTurn[]) => ask('results', q, h), [ask]);
  const askGuide = useCallback((q: string, h: ChatTurn[]) => ask('guide', q, h), [ask]);

  const exportSummary = async () => {
    if (!output?.summary) return;
    try {
      await downloadText(JSON.stringify(output.summary, null, 2), `TerraX_${safeFilename(output.name)}_summary.json`, 'application/json');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'The download failed.', 'error');
    }
  };

  const accountDialog = (page = false) => (
    <Suspense fallback={null}>
      <AccountDialog currentProject={currentProject} applyProject={applyProject} saveReport={saveReportText} page={page} />
    </Suspense>
  );

  // A server with TERRAX_AUTH=required: sign in before anything else.
  if (account.me?.mode === 'required' && !account.user)
    return (
      <>
        <SpaceBackground target={target} />
        {accountDialog(true)}
      </>
    );

  if (!session)
    return (
      <>
        <SpaceBackground target={target} />
        <SessionGate onStart={startSession} account={account.me && account.me.mode !== 'off' ? account : null} />
        {account.dialog && accountDialog()}
      </>
    );

  const place = info?.takesPlace ? toolPlace : null;

  return (
    <div className={`terrax-app${over ? ' staged' : ''}`}>
      <SpaceBackground target={target} />
      <header className="top-navbar">
        <div className="brand">
          <img src="./logo.svg" alt="" className="brand-logo" width={30} height={30} />
          <span>
            TERRA<span className="brand-x">X</span>
          </span>
        </div>
        <nav className="nav-links" aria-label="Main">
          <button
            type="button"
            className={view === 'explore' ? 'active-link' : ''}
            aria-current={view === 'explore' ? 'page' : undefined}
            onClick={() => {
              if (view === 'explore') {
                openTool(null);
                leaveMapView();
              } else setView('explore');
            }}
          >
            {t('nav.tools')}
          </button>
          <button
            type="button"
            id="nav-reports"
            className={view === 'reports' ? 'active-link' : ''}
            aria-current={view === 'reports' ? 'page' : undefined}
            onClick={() => {
              leaveMapView();
              setView('reports');
            }}
          >
            {t('nav.reports')}
            {reports.length ? ` (${reports.length})` : ''}
          </button>
          <button type="button" id="nav-settings" onClick={() => setSettings({ open: true, tab: 'settings' })}>
            {t('nav.settings')}
          </button>
          {/* Only when the OS Guide box is out of sight: inside a tool, or on narrower screens where it sits at the bottom (CSS). */}
          <button type="button" id="nav-assistant" className={`nav-assistant${view === 'explore' && tool ? ' guide-hidden' : ''}`} onClick={() => setGuideOpen(true)}>
            {t('nav.assistant')}
          </button>
        </nav>
        <div className="nav-right">
          <span className={`ai-pill ai-${aiMode ?? 'off'}`} title={aiMode ? AI_MODE_TEXT[aiMode] : 'Checking AI status'}>
            {aiMode === 'off' ? 'Built-in help' : aiMode === 'offline' ? 'Offline AI' : aiMode ? 'AI on' : 'AI …'}
          </span>
          {session.operator && !(account.user && (account.user.name || account.user.email || '').trim().toLowerCase() === session.operator.trim().toLowerCase()) && (
            <span className="operator">{session.operator}</span>
          )}
          {account.me && account.me.mode !== 'off' && (
            <button type="button" id="account-button" className="link-btn" onClick={() => account.openDialog(account.user ? 'history' : 'signin')}>
              {account.user ? account.user.name || account.user.email : t('nav.signin')}
            </button>
          )}
          {account.me?.mode === 'off' && (
            <button type="button" id="account-button" className="link-btn" onClick={() => account.openDialog('history')}>
              History
            </button>
          )}
          <button type="button" className="link-btn" onClick={endSession}>
            {t('nav.end')}
          </button>
        </div>
      </header>


      {settings.open && (
        <Suspense fallback={null}>
          <SettingsModal
            initialTab={settings.tab}
            target={target}
            onTargetChange={updateTarget}
            onAiChange={refreshAi}
            onClose={() => setSettings({ open: false })}
            onStartTour={() => {
              setSettings({ open: false });
              setView('explore');
              setTour(true);
            }}
          />
        </Suspense>
      )}

      {account.dialog && accountDialog()}

      {tour && (
        <Suspense fallback={null}>
          <Tour onClose={endTour} />
        </Suspense>
      )}

      <main className={`terrax-workspace${view === 'explore' && tool ? ' focus' : ''}${view === 'explore' && noMap ? ' no-map' : ''}${view === 'explore' && !tool && mapView ? ' map-view' : ''}`}>
        <aside className="telemetry-panel">
          <ErrorBoundary area="Telemetry" inline>
            <PlanetaryTelemetry target={target} />
          </ErrorBoundary>
        </aside>

        <div className={`center-column${mapFull ? ' map-full' : ''}`} ref={mapStage}>
          {site?.maintenance && (
            <div className="site-notice site-maintenance" role="status" id="site-maintenance">
              <strong>Maintenance.</strong> {site.maintenance}
            </div>
          )}
          {site?.announcement && hiddenNotice !== site.announcement && (
            <div className="site-notice" role="status" id="site-announcement">
              <span>{site.announcement}</span>
              <button type="button" className="icon-btn push-right" aria-label="Hide this announcement" onClick={() => setHiddenNotice(site.announcement)}>
                ×
              </button>
            </div>
          )}
          {view === 'reports' ? (
            <Suspense fallback={<Loading />}>
              <ReportsView
                reports={reports}
                openId={openReportId}
                onOpen={setOpenReportId}
                onDelete={deleteReport}
                onGoExplore={() => setView('explore')}
                onExportProject={exportProject}
                onImportProject={importProject}
              />
            </Suspense>
          ) : (
            <>
              {mapView && !tool && (
                <div className="map-view-bar">
                  <button type="button" id="map-view-back" className="link-btn" onClick={leaveMapView}>
                    {t('workspace.all')}
                  </button>
                  <div>
                    <div className="eyebrow">Explore</div>
                    <h2>Map</h2>
                  </div>
                  <button type="button" id="map-view-full" className="btn btn-small push-right" aria-pressed={mapFull} onClick={toggleMapFull}>
                    {mapFull ? 'Exit full screen' : 'Full screen'}
                  </button>
                </div>
              )}
              <div className={`map-stage${over ? ' over' : ''}`} ref={stage}>
              {!noMap && (
              <ErrorBoundary area="Map" inline>
                <Suspense fallback={<div className="map-container map-loading" aria-busy="true" />}>
                <MapPanel
                  target={target}
                  layers={layers}
                  onLayers={setLayers}
                  boundary={boundary}
                  draw={draw}
                  areas={areas}
                  pick={tool ? null : pick}
                  focus={focus}
                  onFocused={onFocused}
                  startAt={startAt.current}
                  onPlace={onPlace}
                  insets={insets}
                  inPage={!over}
                  layersOpen={layersOpen}
                  onLayersOpen={setLayersOpen}
                  onCompareStart={onCompareStart}
                  onPick={
                    tool
                      ? undefined
                      : (lat, lon) => {
                          setPick({ lat, lon });
                          setMapView(true);
                        }
                  }
                  onArea={
                    tool
                      ? undefined
                      : id => {
                          leaveMapView();
                          setOpenReportId(id);
                          setView('reports');
                        }
                  }
                >
                  {!drawPts && (
                    <PlaceSearch
                      onSelect={h => {
                        flyTo(h.lat, h.lon, h.zoom, !tool && h.kind !== 'country');
                        // Inside a tool the search only moves the map; on the front page it opens the map view.
                        if (tool) return;
                        setPick(h.kind === 'country' ? null : { lat: h.lat, lon: h.lon });
                        setMapView(true);
                      }}
                    />
                  )}
                  {pick && !tool && !drawPts && (
                    <PlaceCard
                      at={pick}
                      onClose={() => setPick(null)}
                      onWeather={hasTool('weather') ? (lat, lon, name) => openToolAt('weather', { lat, lon, name }) : null}
                      onSatellite={hasTool('satellite') ? (lat, lon, name) => openToolAt('satellite', { lat, lon, name }) : null}
                      onTarget={(lat, lon, name) => {
                        updateTarget({ lat, lon, name });
                        notify(`Telemetry target set to ${name}.`, 'success');
                      }}
                      onBoundary={
                        hasTool('survey')
                          ? (lat, lon) => {
                              openTool('survey');
                              setPick(null);
                              setDrawPts([[lat, lon]]);
                            }
                          : null
                      }
                    />
                  )}
                </MapPanel>
                </Suspense>
              </ErrorBoundary>
              )}

              {!tool || !info ? (
                !mapView && <ToolHub onOpen={openTool} />
              ) : (
                <ToolPanel over={over} narrow={narrow} open={toolOpen} onOpen={setToolOpen} stop={stop} onStop={setStop} covered={layersOpen}>
                <ErrorBoundary area={info.name} inline key={tool}>
                  <section className="tool-workspace" aria-label={info.name}>
                    <div className="tool-workspace-head">
                      <button type="button" className="link-btn" onClick={() => openTool(null)}>
                        {t('workspace.all')}
                      </button>
                      <div>
                        <div className="eyebrow">{t(`tool.${info.id}.group`, info.group)}</div>
                        <h2 data-name={info.name}>{t(`tool.${info.id}.name`, info.name)}</h2>
                      </div>
                      <div className="button-row push-right">
                        {output?.summary != null && (
                          <button type="button" className="btn btn-small" onClick={exportSummary}>
                            Export summary (JSON)
                          </button>
                        )}
                        {docked && (
                          <button type="button" id="tool-panel-hide" className="btn btn-small" title="Hide the tool" aria-label="Hide the tool" onClick={() => setToolOpen(false)}>
                            «
                          </button>
                        )}
                      </div>
                    </div>
                    {boundary && info.boundaryNote && (
                      <div className="boundary-banner" role="status">
                        <span>
                          Analysis boundary: <strong>{boundary.name}</strong> ({(boundary.areaM2 / 10_000).toFixed(2)} ha).{' '}
                          {info.boundaryNote}
                        </span>
                        <button type="button" id="boundary-clear" className="btn btn-small push-right" onClick={() => setBoundary(null)}>
                          Clear boundary
                        </button>
                      </div>
                    )}
                    <Suspense fallback={<Loading />}>
                      <info.component
                        key={`${info.id}:${place?.lat ?? ''},${place?.lon ?? ''}`}
                        onOutput={showResult}
                        boundary={boundary}
                        onBoundary={setBoundary}
                        drawPoints={drawPts}
                        onDraw={setDrawing}
                        target={place ?? target}
                        openFetch={place != null}
                        onOpenTool={openTool}
                      />
                    </Suspense>
                  </section>

                  {output && (
                    <>
                      <ReportPanel output={output} aiMode={aiMode} operator={session.operator} onSave={saveReport} />
                      <ChatPanel
                        key={`chat-${output.tool}-${output.name}`}
                        id="dataset-chat"
                        title="Results assistant"
                        greeting={`Ask about these ${info.name.toLowerCase()} results for ${output.name}.${aiMode === 'off' ? ' The built-in assistant answers from the computed results.' : ''}`}
                        placeholder="Ask about these results"
                        onAsk={askData}
                        starters={['Summarise the results', 'How was this calculated?', 'How reliable is this?']}
                        expanded={resultsChatOpen}
                        onExpand={setResultsChatOpen}
                      />
                    </>
                  )}
                </ErrorBoundary>
                </ToolPanel>
              )}
              </div>
            </>
          )}
        </div>

        <aside className="right-links-panel">
          <ChatPanel
            id="guide-chat"
            variant="guide"
            title="OS Guide"
            greeting={`Hi${session.operator ? ` ${session.operator.split(/\s+/)[0]}` : ''}! I’m the TerraX assistant. Ask me about the tools, remote-sensing terms, area units, sun times, or what a number means.`}
            placeholder="Ask about TerraX"
            onAsk={askGuide}
            starters={STARTER_SUGGESTIONS}
            expanded={guideOpen}
            onExpand={setGuideOpen}
            showTitle={false}
          />
          <LiveTelemetryDock />
        </aside>
      </main>
    </div>
  );
}
