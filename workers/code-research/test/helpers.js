// テスト用の偽物。ネットワークにも本物の git にも触れない。

export const REPO = "azumag/docich";
export const REVISION = "0123456789abcdef0123456789abcdef01234567";
export const TOKEN = "t".repeat(40);
export const LLM_KEY = "sk-test-llm-key-value";
export const ALLOWED = "azumag/docich,azumag/soviet_now,azumag/twica";

export const encode = (text) => new TextEncoder().encode(text);

export function streamOf(...chunks) {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(typeof chunk === "string" ? encode(chunk) : chunk);
      controller.close();
    },
  });
}

export function lsTree(entries) {
  return entries
    .map(([mode, type, path]) => `${mode} ${type} ${REVISION}\t${path}\0`)
    .join("");
}

// sandbox に渡す exec の偽物。argv は ["timeout","-k","2",秒, ...コマンド]。
export function fakeExec({ files = {}, tree, rg = { stdout: "", exitCode: 1 }, overrides = {} } = {}) {
  const calls = [];
  const entries = tree ?? Object.keys(files).map((path) => ["100644", "blob", path]);
  const ok = (stdout) => ({
    stdout: typeof stdout === "string" ? encode(stdout) : stdout,
    exitCode: 0,
    overflow: false,
  });
  const exec = async (argv, options) => {
    calls.push({ argv, options });
    const command = argv[0] === "timeout" ? argv.slice(4) : argv;
    const name = command[0] === "rg"
      ? "rg"
      : ["clone", "rev-parse", "ls-tree", "cat-file", "--version"].find((word) => command.includes(word));
    if (overrides[name]) return overrides[name](command, options);
    if (name === "rg") {
      return { stdout: encode(rg.stdout), exitCode: rg.exitCode, overflow: rg.overflow ?? false };
    }
    if (name === "clone") return ok("");
    if (name === "--version") return ok("git version 2.47.0\n");
    if (name === "rev-parse") return ok(`${REVISION}\n`);
    if (name === "ls-tree") return ok(lsTree(entries));
    if (name === "cat-file") {
      const path = command.at(-1).slice("HEAD:".length);
      return ok(files[path]);
    }
    throw new Error("unexpected command");
  };
  exec.calls = calls;
  return exec;
}

// 順番に行動を返す LLM。要素が Error なら throw する。
export function fakeLlm(actions) {
  const calls = [];
  return {
    calls,
    async complete(messages, options) {
      calls.push({ messages: structuredClone(messages), options });
      const next = actions[Math.min(calls.length - 1, actions.length - 1)];
      if (next instanceof Error) throw next;
      return structuredClone(next);
    },
  };
}

export function chatResponse(action, finishReason = "stop") {
  return Response.json({
    choices: [{ finish_reason: finishReason, message: { content: JSON.stringify(action) } }],
  });
}

// ctx.container の偽物。execImpl は fakeExec の関数。
export function fakeContainer(execImpl = fakeExec()) {
  const events = [];
  const execCalls = [];
  const container = {
    running: false,
    images: { workspace: { name: "workspace-image-handle" } },
    events,
    execCalls,
    start(options) {
      events.push(["start", options]);
      container.running = true;
    },
    async setInactivityTimeout(ms) {
      events.push(["setInactivityTimeout", ms]);
    },
    async destroy() {
      events.push(["destroy"]);
      container.running = false;
    },
    async exec(argv, options) {
      execCalls.push({ argv, options });
      const result = await execImpl(argv, options);
      return {
        stdout: streamOf(result.stdout),
        exitCode: Promise.resolve(result.exitCode),
        kill() {},
      };
    },
  };
  return container;
}
