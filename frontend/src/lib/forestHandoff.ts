// Images made in Satellite imagery (cloud-free composites) waiting to be used in Forest loss. They stay here while the
// user switches tools, and Forest loss takes them when it opens.
import type { RasterMeta, StoredFile } from './api';
import type { BandMap } from './types';

export type ForestMode = 'ndvi' | 'burn';
export type ForestSlot = 'a' | 'b';

export interface ForestHandoff {
  mode: ForestMode;
  slot: ForestSlot;
  file: StoredFile<RasterMeta>;
  bands: BandMap;
}

let pending: ForestHandoff[] = [];

/** Sets one image (replacing any earlier one for the same mode and slot); images for the other mode are dropped. */
export function handOffToForest(h: ForestHandoff): void {
  pending = [...pending.filter(p => p.mode === h.mode && p.slot !== h.slot), h];
}

export function pendingForest(): readonly ForestHandoff[] {
  return pending;
}

/** The waiting images, removed from the store. */
export function takeForestHandoffs(): ForestHandoff[] {
  const out = pending;
  pending = [];
  return out;
}
