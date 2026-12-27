import assert from 'node:assert/strict';
import { test } from 'node:test';
import config from '../vite.config.ts';

// The development server hands out source files and passes /api on: other computers on the network must not reach it unasked.
test('the development and preview servers answer this computer only', () => {
  const c = (config as unknown as (env: { mode: string; command: string }) => { server: { host?: unknown }; preview: { host?: unknown } })({ mode: 'development', command: 'serve' });
  for (const s of [c.server, c.preview]) assert.ok(s.host === undefined || s.host === 'localhost' || s.host === '127.0.0.1', String(s.host));
});
