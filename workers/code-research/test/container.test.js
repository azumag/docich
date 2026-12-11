import test from "node:test";
import assert from "node:assert/strict";

import { CodeResearchContainer, createExec } from "../src/container.js";
import {
  ALLOWED, chatResponse, encode, fakeContainer, fakeExec, LLM_KEY, REPO, REVISION, streamOf, TOKEN,
} from "./helpers.js";

const ENV = {
  ALLOWED_REPOS: ALLOWED,
  LLM_BASE_URL: "https://llm.example.test/v1",
  LLM_MODEL: "test-model",
  LLM_API_KEY: LLM_KEY,
  CODE_RESEARCH_TOKEN: TOKEN,
};
const ACTIONS = [
  { action: "read", repo: REPO, path: "a.js", start: 1, end: 1 },
  { action: "answer", sources: [{ repo: REPO, path: "a.js", line: 1, quote: "hello" }] },
];

function setup({ env = ENV, exec = fakeExec({ files: { "a.js": "hello\n" } }), actions = ACTIONS, deps = {} } = {}) {
  const container = fakeContainer(exec);
  let turn = 0;
  const object = new CodeResearchContainer({ container }, env, {
    fetch: async () => chatResponse(actions[turn++]),
    sleep: async () => {},
    ...deps,
  });
  return { container, object };
}

const call = async (object, body = { question: "q", repos: [REPO], timeout_ms: 30000 }) => {
  const response = await object.fetch(new Request("https://code-research.internal/research", {
    method: "POST",
    body: JSON.stringify(body),
  }));
  assert.equal(response.headers.get("cache-control"), "no-store");
  return response.json();
};

const names = (container) => container.events.map(([name]) => name);

test("runs research in a fresh container and destroys it", async () => {
  const { container, object } = setup();
  const result = await call(object);
  assert.equal(result.status, "ok");
  assert.equal(result.sources[0].url, `https://github.com/${REPO}/blob/${REVISION}/a.js#L1`);
  assert.deepEqual(names(container), ["start", "setInactivityTimeout", "destroy"]);
  assert.deepEqual(container.events[0][1], {
    image: container.images.workspace,
    enableInternet: true,
    env: {},
    instance: "lite",
  });
  assert.equal(container.events[1][1], 60000);
  assert.deepEqual(container.execCalls[0].argv, ["git", "--version"]);
});

test("no secret ever reaches the container", async () => {
  const { container, object } = setup();
  await call(object);
  const seen = JSON.stringify([container.events, container.execCalls]);
  assert.ok(!seen.includes(LLM_KEY));
  assert.ok(!seen.includes(TOKEN));
  for (const { options } of container.execCalls) assert.equal(options.user, "10001:10001");
});

test("waits for readiness by retrying git --version", async () => {
  let failures = 3;
  const base = fakeExec({ files: { "a.js": "hello\n" } });
  const exec = async (argv, options) => {
    if (argv[1] === "--version" && failures-- > 0) throw new Error("not ready");
    return base(argv, options);
  };
  const { object } = setup({ exec });
  assert.equal((await call(object)).status, "ok");
});

test("destroys the container when it never becomes ready", async () => {
  let attempts = 0;
  const { container, object } = setup({
    exec: async () => {
      attempts += 1;
      throw new Error("not ready");
    },
  });
  assert.equal((await call(object)).status, "unavailable");
  assert.equal(attempts, 20);
  assert.equal(names(container).at(-1), "destroy");
});

test("destroys the container when start or the model fails", async () => {
  const startFails = setup();
  startFails.container.start = () => { throw new Error("no capacity"); };
  assert.equal((await call(startFails.object)).status, "unavailable");
  assert.deepEqual(names(startFails.container), ["destroy"]);

  const modelFails = setup({ deps: { fetch: async () => new Response("x", { status: 500 }) } });
  assert.equal((await call(modelFails.object)).status, "unavailable");
  assert.equal(names(modelFails.container).at(-1), "destroy");
});

test("setInactivityTimeout or destroy failing does not lose the result", async () => {
  const { container, object } = setup();
  container.setInactivityTimeout = async () => { throw new Error("x"); };
  container.destroy = async () => { throw new Error("y"); };
  assert.equal((await call(object)).status, "ok");
});

test("does not start a container for bad configuration or bad input", async () => {
  for (const env of [{ ...ENV, LLM_BASE_URL: "" }, { ...ENV, LLM_API_KEY: undefined }]) {
    const { container, object } = setup({ env });
    assert.equal((await call(object)).status, "unavailable");
    assert.deepEqual(names(container), []);
  }
  const { container, object } = setup();
  assert.equal((await call(object, { question: "q", repos: ["evil/repo"] })).status, "unavailable");
  assert.deepEqual(names(container), []);
});

test("createExec caps stdout and kills the process", async () => {
  let killed;
  let options;
  const exec = createExec({
    async exec(argv, given) {
      options = given;
      return {
        stdout: streamOf("a".repeat(60), "b".repeat(60), "c".repeat(60)),
        exitCode: new Promise(() => {}),
        kill(signal) { killed = signal; },
      };
    },
  });
  const result = await exec(["x"], { env: { A: "1" }, user: "u", maxBytes: 100 });
  assert.equal(result.overflow, true);
  assert.equal(result.stdout.length, 100);
  assert.equal(killed, 9);
  assert.equal(options.signal.aborted, true);
  assert.equal(options.stderr, "ignore");
  assert.deepEqual(options.env, { A: "1" });
  assert.equal("cwd" in options, false);
});

test("createExec returns output and exit code, passing cwd", async () => {
  let options;
  const exec = createExec({
    async exec(argv, given) {
      options = given;
      return { stdout: streamOf("hi"), exitCode: Promise.resolve(1), kill() {} };
    },
  });
  assert.deepEqual(await exec(["x"], { cwd: "/w" }), { stdout: encode("hi"), exitCode: 1, overflow: false });
  assert.equal(options.cwd, "/w");
});
