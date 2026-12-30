// The optional offline AI (backend: terrax/agents/offline_ai.py): a small model that runs beside TerraX, without
// internet or key. It adds to the built-in assistant's answer; it never replaces it.
import { request } from '@terrax/core/api.ts';

export interface OfflineModel {
  id: string;
  label: string;
  about: string;
  bytes: number;
  needsMb: number;
  done: number;
  state: 'missing' | 'downloading' | 'incomplete' | 'ready';
  error?: string;
}

export interface OfflineAiStatus {
  /** off: this TerraX has no AI server; stopped: it does not answer. */
  server: 'off' | 'stopped' | 'running';
  models: OfflineModel[];
  freeMemoryMb: number | null;
}

export const offlineAiStatus = () => request<OfflineAiStatus>('/api/agents/offline');

export const downloadModel = (id: string) => request<OfflineAiStatus>(`/api/agents/offline/models/${encodeURIComponent(id)}`, { method: 'POST' });

export const removeModel = (id: string) => request<OfflineAiStatus>(`/api/agents/offline/models/${encodeURIComponent(id)}`, { method: 'DELETE' });

export interface OfflineAnswer {
  text: string | null;
  model: string | null;
  reason: string;
}

/** The offline AI's addition to an answer. It can take from seconds to a minute or two, so it can be cancelled. */
export const offlineAnswer = (body: { agent: 'guide' | 'results'; question: string; results?: object }, signal: AbortSignal) =>
  request<OfflineAnswer>('/api/agents/offline/answer', { method: 'POST', json: body, signal });
