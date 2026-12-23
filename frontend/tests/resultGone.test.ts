import assert from "node:assert/strict";
import { test } from "node:test";
import { resultGone } from "@terrax/core/api.ts";

// Only the server's own "not found" means a result is gone: a lost connection or a server error may pass.
test("a result is gone only when the server answers 404, asked past the browser's cache", async () => {
  let init: RequestInit | undefined;
  const answer = (status: number) => {
    globalThis.fetch = (async (_url: string, i?: RequestInit) => {
      init = i;
      return new Response("x", { status });
    }) as typeof fetch;
  };
  answer(404);
  assert.equal(await resultGone("/api/jobs/a/artifacts/p.png"), true);
  assert.equal(init?.cache, "no-store");
  assert.equal(init?.credentials, "include");
  for (const status of [200, 403, 500]) {
    answer(status);
    assert.equal(await resultGone("/api/jobs/a/artifacts/p.png"), false);
  }
  globalThis.fetch = (async () => {
    throw new TypeError("Failed to fetch");
  }) as typeof fetch;
  assert.equal(await resultGone("/api/jobs/a/artifacts/p.png"), false);
});
