import react from '@vitejs/plugin-react';
import { readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { defineConfig, loadEnv, type Plugin } from 'vite';

/** Vite leaves browser workers out of its asset manifest; listed there, the service worker keeps them for offline use. */
function listWorkers(): Plugin {
  return {
    name: 'terrax-list-workers',
    apply: 'build',
    writeBundle(o) {
      const path = join(o.dir!, 'asset-manifest.json');
      const manifest = JSON.parse(readFileSync(path, 'utf8')) as Record<string, { file: string }>;
      for (const f of readdirSync(join(o.dir!, 'assets'))) if (/worker-[\w-]+\.js$/.test(f)) manifest[`worker:${f}`] = { file: `assets/${f}` };
      writeFileSync(path, JSON.stringify(manifest, null, 2));
    },
  };
}

// The Python API (FastAPI) serves /api. In development Vite proxies it, so the
// browser talks to one origin; in production nginx does the same (see the
// frontend Dockerfile). TERRAX_API points the proxy at another API address.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const api = env.TERRAX_API || 'http://127.0.0.1:8000';
  const proxy = { '/api': { target: api, changeOrigin: false, ws: false } };
  return {
    base: './',
    plugins: [react(), listWorkers()],
    // A new number for every build: the service worker is registered with it, so each release installs a fresh worker
    // that drops the previous release's cached files.
    define: { __TERRAX_BUILD__: JSON.stringify(Date.now().toString(36)) },
    // Both answer this computer only. For another device on your network, add "-- --host" to the npm command.
    server: { port: 5173, proxy, hmr: process.env.DISABLE_HMR !== 'true' },
    preview: { port: 4173, proxy },
    build: {
      outDir: 'dist',
      chunkSizeWarningLimit: 1500,
      // Lists every built file so the service worker can precache the app shell.
      manifest: 'asset-manifest.json',
    },
  };
});
