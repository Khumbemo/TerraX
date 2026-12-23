// The tools of this TerraX. Each tool's package registers itself once; the app shows whatever is registered.
import type { ComponentType } from 'react';
import type { ToolId, ToolOutput } from '@terrax/core/output.ts';
import type { Boundary } from '@terrax/core/zonal.ts';

/** What the app gives every tool's screen; a screen takes the ones it needs. */
export interface ToolProps {
  onOutput: (out: ToolOutput | null) => void;
  boundary: Boundary | null;
  onBoundary: (b: Boundary | null) => void;
  /** Corners of the boundary being drawn on the map ([lat, lon]); null when not drawing. */
  drawPoints: [number, number][] | null;
  onDraw: (p: [number, number][] | null) => void;
  /** The place to fetch data for: the telemetry target, or the place chosen on the map. */
  target: { lat: number; lon: number; name: string };
  /** Open the fetch panel at once (the place card sent a location). */
  openFetch: boolean;
  onOpenTool: (id: ToolId) => void;
}

export interface Tool {
  id: ToolId;
  /** The texts are English; ui/src/locales may translate name, group and summary under tool.<id>. */
  name: string;
  /** Short label for the card's category line. */
  group: string;
  summary: string;
  measures: string[];
  formats: string;
  /** A two-letter mark drawn on the card instead of an emoji. */
  mark: string;
  /** The tool's screen, loaded when first opened (lazyRetry). */
  component: ComponentType<ToolProps>;
  /** False for tools that work on tables, not places: no map, the tool takes the full width. */
  map: boolean;
  /** What the analysis boundary does in this tool, for the banner; null when the tool ignores it. */
  boundaryNote: string | null;
  /** The map's place card can open it: it starts afresh for each place. */
  takesPlace?: boolean;
  /** The server jobs it runs, with their names in the history. */
  jobs: Record<string, string>;
}

/** The usual boundaryNote. */
export const INSIDE_ONLY = 'Only pixels inside it are analysed.';

const registered: Tool[] = [];

export function registerTool(tool: Tool): void {
  if (registered.some(t => t.id === tool.id)) throw new Error(`Two tools are called “${tool.id}”.`);
  registered.push(tool);
}

/** The tools in the order they were registered. */
export function tools(): readonly Tool[] {
  return registered;
}

export function hasTool(id: ToolId): boolean {
  return registered.some(t => t.id === id);
}

/** A tool's names. A saved report or layer can come from a tool that is no longer installed; it shows its id. */
export function toolInfo(id: ToolId): Pick<Tool, 'id' | 'name' | 'group'> {
  return registered.find(t => t.id === id) ?? { id, name: id, group: '' };
}

/** What the history calls a server job. */
export function jobName(job: string): string {
  return registered.find(t => job in t.jobs)?.jobs[job] ?? job;
}
