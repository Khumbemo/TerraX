import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react';
import { LOW_PX, nearestStop, stepStop, type Stop } from '../lib/workspace';

interface Props {
  /** Over the map; without a map the tool takes the full width as a plain block. */
  over: boolean;
  /** A sheet along the bottom instead of a panel at the side. */
  narrow: boolean;
  open: boolean;
  onOpen: (open: boolean) => void;
  stop: Stop;
  onStop: (stop: Stop) => void;
  /** The Layers sheet is in this one's place. */
  covered: boolean;
  children: ReactNode;
}

const NEXT: Record<Stop, Stop> = { half: 'full', full: 'low', low: 'half' };

/** The open tool with its report and assistant. Hidden or moved, it stays mounted, so forms and running analyses are kept. */
export default function ToolPanel({ over, narrow, open, onOpen, stop, onStop, covered, children }: Props) {
  const sheet = over && narrow;
  const shown = !over || (sheet ? !covered : open);
  const panel = useRef<HTMLDivElement>(null);
  // The button to press next takes the focus when the side panel is hidden or shown, not when a tablet is turned.
  const before = useRef(open);
  useEffect(() => {
    if (before.current === open) return;
    before.current = open;
    document.getElementById(open ? 'tool-panel-hide' : 'tool-panel-show')?.focus();
  }, [open]);

  // Dragging the handle: the height in pixels while it moves, then the nearest of the three heights.
  const [dragged, setDragged] = useState<number | null>(null);
  const grip = useRef<{ y: number; height: number; moved: boolean } | null>(null);
  const stageHeight = () => panel.current?.parentElement?.clientHeight ?? 1;
  const onDown = (e: PointerEvent<HTMLButtonElement>) => {
    if (!panel.current || e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    grip.current = { y: e.clientY, height: panel.current.offsetHeight, moved: false };
  };
  const onMove = (e: PointerEvent) => {
    const g = grip.current;
    if (!g || (!g.moved && Math.abs(e.clientY - g.y) < 6)) return;
    g.moved = true;
    setDragged(Math.min(stageHeight(), Math.max(LOW_PX, g.height + g.y - e.clientY)));
  };
  const wasDragged = useRef(false);
  const onUp = () => {
    wasDragged.current = grip.current?.moved ?? false;
    if (wasDragged.current && dragged !== null) onStop(nearestStop(dragged / stageHeight()));
    grip.current = null;
    setDragged(null);
  };
  const onCancel = () => {
    grip.current = null;
    setDragged(null);
  };
  // Letting go after a drag also counts as a press; only a press without a drag changes the height.
  const onPress = () => {
    if (!wasDragged.current) onStop(NEXT[stop]);
    wasDragged.current = false;
  };
  const onKey = (e: KeyboardEvent) => {
    wasDragged.current = false;
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    e.preventDefault();
    onStop(stepStop(stop, e.key === 'ArrowUp' ? 1 : -1));
  };

  return (
    <>
      <div
        ref={panel}
        className={`tool-panel${over ? ' over' : ''}${sheet ? ` sheet sheet-${stop}` : ''}${dragged !== null ? ' dragging' : ''}`}
        style={sheet && dragged !== null ? { height: dragged } : undefined}
        hidden={!shown}
        onFocus={e => {
          // The keyboard moved into a sheet too low to show where it is.
          if (sheet && stop === 'low' && e.target.id !== 'sheet-handle' && e.target.matches(':focus-visible')) onStop('half');
        }}
      >
        {sheet && (
          <button
            type="button"
            id="sheet-handle"
            aria-label={`Tool panel height: ${stop}`}
            title="Drag, or press to change the height"
            onPointerDown={onDown}
            onPointerMove={onMove}
            onPointerUp={onUp}
            onPointerCancel={onCancel}
            onClick={onPress}
            onKeyDown={onKey}
          />
        )}
        {children}
      </div>
      {over && !sheet && !open && (
        <button type="button" id="tool-panel-show" className="btn btn-small" onClick={() => onOpen(true)}>
          Show tool
        </button>
      )}
    </>
  );
}
