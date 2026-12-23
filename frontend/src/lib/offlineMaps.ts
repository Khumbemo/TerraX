// The offline world imagery this TerraX keeps (backend services/offline_maps.py): NASA Blue Marble, downloaded once.
import { request } from '@terrax/core/api.ts';

export const OFFLINE_MAP_ID = 'bluemarble-offline';

export interface OfflineStatus {
  state: 'missing' | 'downloading' | 'incomplete' | 'ready' | 'error';
  done?: number;
  total?: number;
  bytes?: number;
  maxzoom?: number;
  phase?: string;
  error?: string;
}

export const offlineStatus = () => request<{ bluemarble: OfflineStatus }>('/api/maps/offline').then(r => r.bluemarble);
export const startOfflineDownload = () => request<OfflineStatus>('/api/maps/offline/bluemarble', { method: 'POST' });
