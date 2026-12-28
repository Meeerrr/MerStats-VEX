// Run with: node --test supabase/functions/vex-api/handler.test.ts
import assert from "node:assert/strict";
import { afterEach, beforeEach, mock, test } from "node:test";
import { createHandler } from "./handler.ts";

const BASE = "https://project.supabase.co/vex-api";
let upstream: { url: string; headers: Record<string, string> }[] = [];
let reply: () => Response;

beforeEach(() => {
  upstream = [];
  reply = () => new Response('{"data":[1]}');
  mock.method(globalThis, "fetch", async (url: string, init: { headers: Record<string, string> }) => {
    upstream.push({ url, headers: init.headers });
    return reply();
  });
  mock.method(console, "error", () => {});
});
afterEach(() => mock.restoreAll());

const get = (path: string, handler = createHandler("secret-key")) => handler(new Request(BASE + path));

test("forwards allowed requests with the key", async () => {
  const res = await get("/teams?number%5B%5D=229V");
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { data: [1] });
  assert.equal(upstream[0].url, "https://events.vex.com/api/v2/teams?number%5B%5D=229V");
  assert.equal(upstream[0].headers.Authorization, "Bearer secret-key");
});

test("supports every endpoint the app uses, with or without the gateway prefix", async () => {
  for (const path of ["/events?sku[]=RE-V5RC-26-0001", "/teams/1/skills?per_page=250&page=2",
    "/events/1/divisions/2/rankings?page=1", "/events/1/divisions/2/matches?page=1"]) {
    assert.equal((await get(path)).status, 200, path);
  }
  const prefixed = new Request("https://project.supabase.co/functions/v1/vex-api/teams");
  assert.equal((await createHandler("k")(prefixed)).status, 200);
});

test("refuses everything else without contacting VEX", async () => {
  for (const [path, status] of [["", 404], ["/seasons", 404], ["/teams/1/awards", 404], ["/teams/../seasons", 404],
    ["/teams?token=x", 400], ["/teams?constructor=x", 400], ["/teams?number[]=a%26b", 400]] as const) {
    assert.equal((await get(path)).status, status, path);
  }
  const post = await createHandler("k")(new Request(BASE + "/teams", { method: "POST" }));
  assert.equal(post.status, 405);
  assert.equal(upstream.length, 0);
});

test("answers repeated requests from the cache, but never caches errors", async () => {
  const handler = createHandler("k");
  reply = () => new Response("", { status: 500 });
  assert.equal((await get("/teams?page=1", handler)).status, 500);
  reply = () => new Response("{}");
  await get("/teams?page=1", handler);
  await get("/teams?page=1", handler);
  assert.equal(upstream.length, 2);
});

test("explains failures without leaking the key", async () => {
  reply = () => new Response("secret-key", { status: 401 });
  const rejected = await get("/teams");
  assert.equal(rejected.status, 502);
  assert.ok(!(await rejected.text()).includes("secret-key"));

  reply = () => new Response("", { status: 429, headers: { "Retry-After": "7" } });
  const limited = await get("/teams");
  assert.equal(limited.status, 429);
  assert.equal(limited.headers.get("Retry-After"), "7");

  reply = () => { throw new TypeError("network"); };
  assert.equal((await get("/teams")).status, 504);
  assert.equal((await get("/teams", createHandler(""))).status, 500);
});
