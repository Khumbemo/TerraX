import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from 'react';
import type { Map as MlMap } from 'maplibre-gl';
import { cellSize } from '@terrax/core/units.ts';
import type { Insets } from '@terrax/core/insets.ts';
import { reportError } from '@terrax/core/errorReport.ts';
import { usePrefs } from '@terrax/ui/prefs.tsx';
import { useToast } from '@terrax/ui/toast.tsx';
import { apart, closeCompare, comparedLayers, setSide, swapSides, type LayerState, type ResultLayer } from './layers';
import { MapController, type MapState } from './MapController';

interface Props {
  /** The first map: it draws the left side and moves both. */
  main: MlMap;
  /** What the right side draws. */
  state: MapState;
  layers: LayerState;
  onLayers: (change: (s: LayerState) => LayerState) => void;
  insets: Insets;
}

const BASE = 'Base map only';
const STEP = 2;
/** The divider's place in the open part of the map, in per cent: a little of each side always shows. */
const clamp = (share: number) => Math.min(98, Math.max(2, share));

/** The divider, the right side's map and the choice of both sides. */
export default function MapCompare({ main, state, layers, onLayers, insets }: Props) {
  const { units } = usePrefs();
  const notify = useToast();
  const [share, setShare] = useState(50);
  const [width, setWidth] = useState(() => main.getContainer().clientWidth);
  const root = useRef<HTMLDivElement>(null);
  const handle = useRef<HTMLDivElement>(null);
  const side = useRef<{ el: HTMLElement; ctl: MapController } | null>(null);

  useEffect(() => {
    // Right after the first map's canvas: above its picture, below its markers, pop-ups and buttons.
    const el = document.createElement('div');
    el.className = 'compare-side';
    el.setAttribute('aria-hidden', 'true');
    el.style.setProperty('--cut', root.current!.style.getPropertyValue('--cut')); // later changes: the layout effect below
    const view = document.createElement('div');
    el.append(view);
    main.getCanvas().after(el);
    const fail = (err?: unknown) => {
      if (err) reportError(err, 'MapCompareUnavailable');
      notify('Compare closed: this browser could not draw a second map.', 'error');
      onLayers(closeCompare);
    };
    let ctl: MapController;
    let stop: () => void;
    try {
      const c = main.getCenter();
      ctl = new MapController(view, [c.lat, c.lng], main.getZoom(), () => undefined, fail, 'side');
      stop = ctl.follow(main);
    } catch (err) {
      el.remove();
      fail(err);
      return;
    }
    side.current = { el, ctl };
    const seen = new ResizeObserver(() => setWidth(main.getContainer().clientWidth));
    seen.observe(main.getContainer());
    return () => {
      seen.disconnect();
      stop();
      side.current = null;
      ctl.destroy();
      el.remove();
    };
  }, [main, notify, onLayers]);

  useEffect(() => side.current?.ctl.update(state), [state, main]);

  const open = Math.max(1, width - insets.left - insets.right);
  const cut = insets.left + (open * share) / 100;
  // In the same step as the handle, which would otherwise run ahead of the picture's edge.
  useLayoutEffect(() => {
    side.current?.el.style.setProperty('--cut', `${cut}px`);
  }, [cut, main]);

  useEffect(() => handle.current?.focus({ preventScroll: true }), []);

  const drag = (e: PointerEvent<HTMLDivElement>) => {
    if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
    const box = main.getContainer().getBoundingClientRect();
    setShare(clamp(((e.clientX - box.x - insets.left) / open) * 100));
  };
  const onKey = (e: KeyboardEvent) => {
    const to = { ArrowLeft: share - STEP, ArrowDown: share - STEP, ArrowRight: share + STEP, ArrowUp: share + STEP, Home: 0, End: 100 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    setShare(clamp(to));
  };
  const close = () => {
    root.current?.closest('.map-container')?.querySelector<HTMLElement>('.map-layers-toggle')?.focus();
    onLayers(closeCompare);
  };

  const { left, right } = comparedLayers(layers);
  const pictures = useMemo(() => layers.layers.filter(l => l.image), [layers.layers]);
  // Two runs of one tool have the same name: their time tells them apart.
  const label = (l: ResultLayer) => (pictures.some(o => o !== l && o.name === l.name) ? `${l.name} · ${new Date(l.createdAt).toLocaleTimeString()}` : l.name);
  const title = (l?: ResultLayer) => {
    if (!l) return BASE;
    const cell = l.image?.tiles?.cellM;
    return cell ? `${label(l)} · ${cellSize(cell, units)} cells` : label(l);
  };
  const choice = (name: string, at: 'left' | 'right', l?: ResultLayer) => (
    <label>
      <span>{name}</span>
      <select aria-label={`${name} side`} value={l?.key ?? ''} onChange={e => onLayers(s => setSide(s, at, e.target.value || null))}>
        {pictures.map(p => (
          <option key={p.key} value={p.key}>
            {label(p)}
          </option>
        ))}
        <option value="">{BASE}</option>
      </select>
    </label>
  );

  return (
    <div ref={root} className="map-compare" style={{ '--cut': `${cut}px` } as CSSProperties}>
      <div className="compare-line" />
      <span className="compare-name left">{title(left)}</span>
      <span className="compare-name right">{title(right)}</span>
      <div
        ref={handle}
        className="compare-handle"
        role="slider"
        tabIndex={0}
        aria-label="Divider between left and right"
        aria-orientation="horizontal"
        aria-valuemin={2}
        aria-valuemax={98}
        aria-valuenow={Math.round(share)}
        onPointerDown={e => e.button === 0 && e.currentTarget.setPointerCapture(e.pointerId)}
        onPointerMove={drag}
        onKeyDown={onKey}
      >
        ◂▸
      </div>
      <div id="compare-bar" role="group" aria-label="Compare">
        {choice('Left', 'left', left)}
        {choice('Right', 'right', right)}
        <button type="button" id="compare-swap" className="btn btn-small" onClick={() => onLayers(swapSides)}>
          Swap
        </button>
        <button type="button" id="compare-close" className="btn btn-small" onClick={close}>
          Close
        </button>
        {apart(layers) && <p className="field-hint">These two results are in different places. Use Zoom to in Layers to see each one.</p>}
      </div>
    </div>
  );
}
