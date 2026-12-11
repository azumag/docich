import test from "node:test";
import assert from "node:assert/strict";

import worker, { CodeResearchContainer } from "../src/index.js";
import { LIMITS, parseAllowedRepos, strictJsonParse, validateRequest } from "../src/validate.js";
import { ALLOWED, REPO, TOKEN } from "./helpers.js";

const ANSWER = { status: "ok", notes: "n", sources: [{ url: "https://github.com/x" }] };

function makeEnv(stubFetch = async () => Response.json(ANSWER)) {
  const requests = [];
  const ids = [];
  let next = 0;
  return {
    requests,
    ids,
    CODE_RESEARCH_TOKEN: TOKEN,
    ALLOWED_REPOS: ALLOWED,
    CODE_RESEARCH: {
      newUniqueId() {
        next += 1;
        return `id-${next}`;
      },
      get(id) {
        ids.push(id);
        return {
          fetch: async (request) => {
            requests.push(request);
            return stubFetch(request);
          },
        };
      },
    },
  };
}

function post(body, { auth = `Bearer ${TOKEN}`, type = "application/json", headers = {} } = {}) {
  const all = { ...headers };
  if (auth !== null) all.authorization = auth;
  if (type !== null) all["content-type"] = type;
  return new Request("https://example.test/v1/code-research", {
    method: "POST",
    headers: all,
    body: typeof body === "string" || body instanceof Uint8Array ? body : JSON.stringify(body),
  });
}

const VALID = { question: "ローテーションはどこで決まる？", repos: [REPO] };

test("exports the Durable Object class", () => {
  assert.equal(typeof CodeResearchContainer, "function");
});

test("GET /healthz needs no auth", async () => {
  const response = await worker.fetch(new Request("https://example.test/healthz"), {});
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("cache-control"), "no-store");
  assert.deepEqual(await response.json(), { ok: true });
});

test("unknown routes and methods are rejected", async () => {
  const env = makeEnv();
  assert.equal((await worker.fetch(new Request("https://example.test/"), env)).status, 404);
  assert.equal((await worker.fetch(new Request("https://example.test/v1/code-research"), env)).status, 405);
});

test("authorization happens before the body is read", async () => {
  for (const [env, auth, status] of [
    [{ ...makeEnv(), CODE_RESEARCH_TOKEN: "" }, `Bearer ${TOKEN}`, 503],
    [makeEnv(), "Bearer nope", 401],
    [makeEnv(), null, 401],
  ]) {
    const request = post(VALID, { auth, type: "text/plain" });
    const response = await worker.fetch(request, env);
    assert.equal(response.status, status);
    assert.equal(request.bodyUsed, false);
  }
});

test("content type must be JSON", async () => {
  for (const type of [null, "text/plain", "application/x-www-form-urlencoded", "application/jsonx"]) {
    const request = post(new TextEncoder().encode(JSON.stringify(VALID)), { type });
    assert.equal((await worker.fetch(request, makeEnv())).status, 415, String(type));
  }
  const withCharset = post(VALID, { type: "application/json; charset=utf-8" });
  assert.equal((await worker.fetch(withCharset, makeEnv())).status, 200);
});

test("bodies over 16 KiB get 413, with or without Content-Length", async () => {
  const big = JSON.stringify({ ...VALID, question: "a".repeat(LIMITS.BODY_BYTES) });
  assert.equal((await worker.fetch(post(big), makeEnv())).status, 413);

  const declared = post(VALID, { headers: { "content-length": String(LIMITS.BODY_BYTES + 1) } });
  assert.equal((await worker.fetch(declared, makeEnv())).status, 413);

  const streamed = new Request("https://example.test/v1/code-research", {
    method: "POST",
    headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" },
    body: new ReadableStream({
      start(controller) {
        for (let i = 0; i < 5; i += 1) controller.enqueue(new Uint8Array(4096).fill(32));
        controller.close();
      },
    }),
    duplex: "half",
  });
  assert.equal((await worker.fetch(streamed, makeEnv())).status, 413);
});

test("malformed or invalid requests get 400 and never reach the Durable Object", async () => {
  const bodies = [
    "",
    "{",
    "null",
    "[]",
    new Uint8Array([0x7b, 0x22, 0xff, 0x22, 0x7d]),
    `{"question":"a","question":"b","repos":["${REPO}"]}`,
    { ...VALID, extra: 1 },
    { repos: [REPO] },
    { question: "q" },
    { ...VALID, question: "   " },
    { ...VALID, question: 1 },
    { ...VALID, question: "a".repeat(LIMITS.QUESTION_MAX + 1) },
    `{"question":"\\ud800","repos":["${REPO}"]}`,
    { ...VALID, repos: [] },
    { ...VALID, repos: REPO },
    { ...VALID, repos: [REPO, REPO] },
    { ...VALID, repos: ["evil/repo"] },
    { ...VALID, repos: ["Azumag/docich"] },
    { ...VALID, repos: [REPO, "azumag/soviet_now", "azumag/twica", "azumag/other"] },
    { ...VALID, timeout_ms: 4999 },
    { ...VALID, timeout_ms: 40001 },
    { ...VALID, timeout_ms: 10000.5 },
    { ...VALID, timeout_ms: "10000" },
    { ...VALID, timeout_ms: null },
  ];
  for (const body of bodies) {
    const env = makeEnv();
    const response = await worker.fetch(post(body), env);
    assert.equal(response.status, 400, JSON.stringify(body));
    assert.equal(response.headers.get("cache-control"), "no-store");
    assert.equal(env.requests.length, 0);
  }
});

test("a valid request is forwarded to a fresh Durable Object", async () => {
  const env = makeEnv(async () => Response.json({ ...ANSWER, internal: "hidden" }));
  const response = await worker.fetch(post(VALID), env);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("cache-control"), "no-store");
  assert.deepEqual(await response.json(), ANSWER);
  assert.deepEqual(await env.requests[0].json(), { ...VALID, timeout_ms: LIMITS.TIMEOUT_DEFAULT });
  assert.equal(env.requests[0].headers.get("authorization"), null);

  await worker.fetch(post(VALID), env);
  assert.deepEqual(env.ids, ["id-1", "id-2"]);
});

test("Durable Object failures become a 200 unavailable without internal detail", async () => {
  for (const stubFetch of [
    async () => { throw new Error(`boom ${TOKEN}`); },
    async () => new Response("boom", { status: 500 }),
    async () => new Response("not json"),
    async () => Response.json({ status: "ok" }),
  ]) {
    const response = await worker.fetch(post(VALID), makeEnv(stubFetch));
    assert.equal(response.status, 200);
    const text = await response.text();
    assert.equal(JSON.parse(text).status, "unavailable");
    assert.ok(!text.includes("boom"));
    assert.ok(!text.includes(TOKEN));
  }
  const broken = { CODE_RESEARCH_TOKEN: TOKEN, ALLOWED_REPOS: ALLOWED };
  const response = await worker.fetch(post(VALID), broken);
  assert.equal(response.status, 200);
  assert.equal((await response.json()).status, "unavailable");
});

test("strictJsonParse rejects duplicate keys, including escaped spellings", () => {
  for (const text of [
    '{"a":1,"a":2}',
    '{"a":1,"\\u0061":2}',
    '{"o":{"k":1,"k":2}}',
    '[{"k":1,"k":2}]',
    '{"a":{"b":1},"a":2}',
    '{"__proto__":1,"__proto__":2}',
  ]) {
    assert.throws(() => strictJsonParse(text), text);
  }
  for (const text of [
    '{"a":{"a":1},"b":[{"a":1},{"a":2}]}',
    '{"a":"a","b":"\\"a\\":1,{","c":["a","a"]}',
    '{"a\\\\":1,"a":2}',
  ]) {
    assert.deepEqual(strictJsonParse(text), JSON.parse(text));
  }
  assert.throws(() => strictJsonParse("{a:1}"));
});

test("parseAllowedRepos keeps only owner/repo entries", () => {
  assert.deepEqual(
    [...parseAllowedRepos(" a/b , c/d.e_f-g,bad,a/b/c,../x,x/..,,https://x/y")],
    ["a/b", "c/d.e_f-g"],
  );
  assert.equal(parseAllowedRepos(undefined).size, 0);
});

test("validateRequest counts code points and trims the question", () => {
  const allowed = parseAllowedRepos(ALLOWED);
  const emoji = "😀".repeat(LIMITS.QUESTION_MAX);
  assert.equal(validateRequest({ ...VALID, question: ` ${emoji} ` }, allowed).question, emoji);
  assert.throws(() => validateRequest({ ...VALID, question: `${emoji}a` }, allowed));
  assert.equal(validateRequest({ ...VALID, timeout_ms: 5000 }, allowed).timeout_ms, 5000);
  assert.equal(validateRequest({ ...VALID, timeout_ms: 40000 }, allowed).timeout_ms, 40000);
});
