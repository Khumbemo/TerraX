import type { FeatureCollection } from 'geojson';
import type { ResultImage } from './api';
import type { LatLngBounds } from './geo';

/** A tool's id: its package is tool-<id>. Any text, since saved reports may name a tool that is no longer installed. */
export type ToolId = string;

/** What a tool hands back to the app: report text, AI context and map layers. */
export interface ToolOutput {
  tool: ToolId;
  /** Name of the analysed file(s), used for report titles. */
  name: string;
  /** Computed results as Markdown (the report, from the server). */
  markdown: string;
  /** Extra context for the AI (e.g. a data sample); markdown is always included. */
  extraContext?: string;
  /** Uploaded table the results came from, so the assistant can answer from its statistics. */
  fileId?: string;
  focus?: string | null;
  /** Summary for "Export summary (JSON)". */
  summary?: unknown;
  /** Pictures to embed in a saved report (artifact URLs). */
  figures?: { title: string; url: string }[];
  map?: { bounds?: LatLngBounds | null; geojson?: FeatureCollection | null; image?: ResultImage | null };
  /** Key of the map layer this result takes the place of (a rerun that only renames classes). */
  replaces?: string | null;
}
