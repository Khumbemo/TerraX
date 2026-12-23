import assert from "node:assert/strict";
import { test } from "node:test";
import { request } from "@terrax/core/api.ts";

// A browser without a guest cookie gets one from its first write. Two writes sent at once would each get a different
// guest and the browser would keep only one, so the first writes go one at a time until the server has answered one.
test("first writes go one at a time until the server has answered one; reads never wait", async () => {
  const sent: string[] = [];
  const answers = new Map<string, () => void>();
  globalThis.fetch = ((url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url}`;
    sent.push(key);
    return new Promise<Response>((resolve) =>
      answers.set(key, () => resolve(new Response("{}", { status: 201 }))),
    );
  }) as typeof fetch;
  const tick = () => new Promise((r) => setTimeout(r, 0));

  const sample = request("/api/samples", {
    method: "POST",
    json: { name: "a.tif" },
  });
  const job = request("/api/jobs", {
    method: "POST",
    json: { tool: "raster" },
  });
  const site = request("/api/site");
  await tick();
  assert.deepEqual(sent, ["POST /api/samples", "GET /api/site"]); // the job waits; the read does not

  answers.get("POST /api/samples")!();
  await sample;
  await tick();
  assert.deepEqual(sent, [
    "POST /api/samples",
    "GET /api/site",
    "POST /api/jobs",
  ]);

  // With an answer in hand (and so a cookie), writes no longer wait for one another.
  const a = request("/api/files/x", { method: "DELETE" });
  const b = request("/api/projects", { method: "POST", json: {} });
  await tick();
  assert.deepEqual(sent.slice(3), [
    "DELETE /api/files/x",
    "POST /api/projects",
  ]);
  for (const k of [
    "POST /api/jobs",
    "GET /api/site",
    "DELETE /api/files/x",
    "POST /api/projects",
  ])
    answers.get(k)!();
  await Promise.all([job, site, a, b]);
});
