import test from "node:test";
import assert from "node:assert/strict";

import { createLlmClient, LlmError } from "../src/llm.js";
import { chatResponse, LLM_KEY } from "./helpers.js";

const config = { baseUrl: "https://llm.example.test/v1/", apiKey: LLM_KEY, model: "test-model" };
const MESSAGES = [{ role: "user", content: "json" }];

const clientFor = (response, extra = {}) => createLlmClient({
  ...config,
  fetch: async () => (typeof response === "function" ? response() : response),
  ...extra,
});

async function rejectsWith(promise, code) {
  await assert.rejects(promise, (error) => {
    assert.ok(error instanceof LlmError);
    assert.equal(error.code, code);
    assert.equal(error.message, code);
    return true;
  });
}

test("sends a bounded, non-redirecting JSON-mode request", async () => {
  const calls = [];
  const client = createLlmClient({
    ...config,
    fetch: async (url, init) => {
      calls.push({ url, init });
      return chatResponse({ action: "clarify" });
    },
  });
  const signal = AbortSignal.timeout(1000);
  assert.deepEqual(await client.complete(MESSAGES, { signal }), { action: "clarify" });
  const [{ url, init }] = calls;
  assert.equal(url, "https://llm.example.test/v1/chat/completions");
  assert.equal(init.method, "POST");
  assert.equal(init.redirect, "manual");
  assert.equal(init.signal, signal);
  assert.equal(init.headers.authorization, `Bearer ${LLM_KEY}`);
  assert.deepEqual(JSON.parse(init.body), {
    model: "test-model",
    messages: MESSAGES,
    response_format: { type: "json_object" },
    max_tokens: 512,
    temperature: 0,
    stream: false,
  });
});

test("rejects configuration that is not https or is incomplete", () => {
  for (const override of [
    { baseUrl: "" },
    { baseUrl: "http://llm.example.test/v1" },
    { baseUrl: "https://user:pw@llm.example.test/v1" },
    { baseUrl: "https://llm.example.test/v1?x=1" },
    { apiKey: "" },
    { apiKey: undefined },
    { model: "" },
  ]) {
    assert.throws(() => createLlmClient({ ...config, fetch, ...override }), { code: "llm_config" });
  }
});

test("a base path starting with // cannot change the origin", async () => {
  let seen;
  const client = createLlmClient({
    ...config,
    baseUrl: "https://llm.example.test//evil.example/v1",
    fetch: async (url) => {
      seen = new URL(url);
      return chatResponse({ action: "clarify" });
    },
  });
  await client.complete(MESSAGES);
  assert.equal(seen.origin, "https://llm.example.test");
});

test("non-200 responses become a fixed code without upstream detail", async () => {
  for (const response of [
    new Response(`upstream says ${LLM_KEY}`, { status: 500 }),
    new Response("denied", { status: 401 }),
    new Response(null, { status: 302, headers: { location: "https://evil.example/" } }),
    new Response("created", { status: 201 }),
    { status: 0, type: "opaqueredirect", body: null },
  ]) {
    await rejectsWith(clientFor(response).complete(MESSAGES), "llm_http");
  }
});

test("network errors do not leak the original message", async () => {
  const client = clientFor(() => { throw new Error(`connect failed ${LLM_KEY}`); });
  await rejectsWith(client.complete(MESSAGES), "llm_network");
});

test("a large Content-Length is rejected up front and the body cancelled", async () => {
  let cancelled = false;
  const body = new ReadableStream({ cancel() { cancelled = true; } });
  const response = new Response(body, { headers: { "content-length": "65537" } });
  await rejectsWith(clientFor(response).complete(MESSAGES), "llm_too_large");
  assert.equal(cancelled, true);
});

test("a streamed body over the cap is cancelled", async () => {
  let cancelled = false;
  let pulls = 0;
  const body = new ReadableStream({
    pull(controller) {
      pulls += 1;
      // 打ち切られなくてもテストが終わるように上限を置く。
      if (pulls > 100) controller.close();
      else controller.enqueue(new Uint8Array(8192));
    },
    cancel() { cancelled = true; },
  });
  await rejectsWith(clientFor(new Response(body)).complete(MESSAGES), "llm_too_large");
  assert.equal(cancelled, true);
  assert.ok(pulls < 20);
});

test("truncated completions are errors", async () => {
  await rejectsWith(
    clientFor(chatResponse({ action: "clarify" }, "length")).complete(MESSAGES),
    "llm_truncated",
  );
});

test("outer and inner JSON are parsed strictly", async () => {
  const wrap = (content) => Response.json({ choices: [{ finish_reason: "stop", message: { content } }] });
  for (const response of [
    new Response("not json"),
    new Response('{"choices":[],"choices":[]}'),
    new Response(new Uint8Array([0xff, 0xfe])),
    Response.json({}),
    wrap("not json"),
    wrap('{"action":"clarify","action":"answer"}'),
    wrap('```json\n{"action":"clarify"}\n```'),
    wrap('["clarify"]'),
    wrap("null"),
    wrap(null),
  ]) {
    await rejectsWith(clientFor(response).complete(MESSAGES), "llm_invalid");
  }
});
