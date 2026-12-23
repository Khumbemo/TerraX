// The workspace with a tool open: the heights of the sheet on phones, and how much of the map the panels cover.
import type { Insets } from '@terrax/core/insets.ts';

/** Heights of the sheet: its top row only, half of the stage, or all of it. */
export type Stop = 'low' | 'half' | 'full';
const STOPS: Stop[] = ['low', 'half', 'full'];

/** Height of the low sheet in pixels (also in index.css): room for the handle and the tool's name. */
export const LOW_PX = 88;
/** Pixels the tool panel covers from the left, with its margin (index.css: .tool-panel.over). */
export const toolCover = (width: number) => 12 + Math.min(600, Math.max(420, width * 0.4)) + 4;
/** Pixels the Layers panel covers from the right, with its margin (index.css: .map-stage.over .map-layers-panel). */
export const LAYERS_COVER = 312;
/** Always left open each way. The map keeps a 32 px margin around a result, and refuses to frame one without room. */
const OPEN_PX = 160;

/** Where a sheet dragged to this share of the stage's height settles. */
export const nearestStop = (share: number): Stop => (share < 0.3 ? 'low' : share < 0.75 ? 'half' : 'full');

/** The next height up or down; stays at the ends. */
export const stepStop = (stop: Stop, by: -1 | 1): Stop => STOPS[Math.min(2, Math.max(0, STOPS.indexOf(stop) + by))];

export interface Stage {
  /** Sheets instead of side panels. */
  narrow: boolean;
  width: number;
  height: number;
  /** Pixels covered by each panel from its edge, 0 when closed. */
  tool: number;
  layers: number;
  stop: Stop;
}

/** The covered edges of the map. A full sheet counts as a half one, so a result is framed where it shows once the sheet is lowered. */
export function stageInsets({ narrow, width, height, tool, layers, stop }: Stage): Insets {
  if (narrow) {
    const sheet = tool > 0 ? (stop === 'low' ? LOW_PX : Math.round(height / 2)) : 0;
    return { top: 0, right: 0, bottom: Math.min(sheet, Math.max(0, height - OPEN_PX)), left: 0 };
  }
  const room = Math.max(0, width - OPEN_PX);
  const left = Math.min(tool, room);
  return { top: 0, right: Math.min(layers, room - left), bottom: 0, left };
}
