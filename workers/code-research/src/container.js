// 1 リクエスト = 1 Durable Object = 1 コンテナ。終わったら必ず destroy する。
// API キーは Worker/DO 側だけで使い、コンテナには何も渡さない。
//
// `cloudflare:workers` を import しない（依存ゼロの node:test で読み込めるようにする）。
// そのため RPC ではなく fetch() で呼び出される。

import { createLlmClient } from "./llm.js";
import { runResearch } from "./research.js";
import { createSandbox, GIT_ENV } from "./sandbox.js";
import { parseAllowedRepos, validateRequest } from "./validate.js";

const INACTIVITY_MS = 60000;
const READY_ATTEMPTS = 20;
const READY_DELAY_MS = 250;

// ExecProcess.output() は上限なしでメモリに溜めるので、stdout を数えながら読み、超えたら SIGKILL する。
export function createExec(container) {
  return async function exec(argv, { env, user, cwd, maxBytes = 65536, signal } = {}) {
    const abort = new AbortController();
    const forward = () => abort.abort(signal.reason);
    if (signal?.aborted) forward();
    else signal?.addEventListener("abort", forward, { once: true });
    try {
      const options = { env, user, stdout: "pipe", stderr: "ignore", signal: abort.signal };
      if (cwd) options.cwd = cwd;
      const child = await container.exec(argv, options);

      const chunks = [];
      let total = 0;
      let overflow = false;
      const reader = child.stdout.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (total + value.byteLength > maxBytes) {
          chunks.push(value.subarray(0, maxBytes - total));
          total = maxBytes;
          overflow = true;
          child.kill(9);
          abort.abort();
          await reader.cancel().catch(() => {});
          break;
        }
        chunks.push(value);
        total += value.byteLength;
      }
      const stdout = new Uint8Array(total);
      let offset = 0;
      for (const chunk of chunks) {
        stdout.set(chunk, offset);
        offset += chunk.byteLength;
      }
      const exitCode = overflow ? 137 : await child.exitCode;
      return { stdout, exitCode, overflow };
    } finally {
      signal?.removeEventListener("abort", forward);
    }
  };
}

function unavailable() {
  return { status: "unavailable", notes: "調査を実行できませんでした。", sources: [] };
}

export class CodeResearchContainer {
  // deps はテスト用。Workers ランタイムは (ctx, env) だけを渡す。
  constructor(ctx, env, deps = {}) {
    this.ctx = ctx;
    this.env = env;
    this.fetchImpl = deps.fetch ?? ((input, init) => fetch(input, init));
    this.now = deps.now ?? Date.now;
    this.sleep = deps.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  }

  async fetch(request) {
    let body;
    try {
      const input = validateRequest(await request.json(), parseAllowedRepos(this.env.ALLOWED_REPOS));
      body = await this.research(input);
    } catch {
      body = unavailable();
    }
    return Response.json(body, { headers: { "cache-control": "no-store" } });
  }

  async research({ question, repos, timeout_ms: timeout }) {
    const deadline = this.now() + timeout;
    // 設定不備ならコンテナを起動する前に失敗させる。
    const llm = createLlmClient({
      fetch: this.fetchImpl,
      baseUrl: this.env.LLM_BASE_URL,
      apiKey: this.env.LLM_API_KEY,
      model: this.env.LLM_MODEL,
    });
    const container = this.ctx.container;
    try {
      if (!container.running) {
        container.start({
          image: container.images.workspace,
          enableInternet: true,
          env: {},
          instance: "lite",
        });
      }
      try {
        await container.setInactivityTimeout(INACTIVITY_MS);
      } catch {
        // 保険の設定なので、失敗しても finally の destroy で止める。
      }
      const exec = createExec(container);
      await this.waitUntilReady(exec, deadline);
      const sandbox = createSandbox({ exec, deadline, now: this.now });
      return await runResearch({ question, repos, deadline, sandbox, llm, now: this.now });
    } finally {
      try {
        await container.destroy();
      } catch {
        // 停止済み。調査結果は変えない。
      }
    }
  }

  async waitUntilReady(exec, deadline) {
    for (let attempt = 0; attempt < READY_ATTEMPTS; attempt += 1) {
      const remaining = deadline - this.now();
      if (remaining <= 0) break;
      try {
        const { exitCode } = await exec(["git", "--version"], {
          env: { ...GIT_ENV },
          user: "10001:10001",
          maxBytes: 4096,
          signal: AbortSignal.timeout(Math.ceil(remaining)),
        });
        if (exitCode === 0) return;
      } catch {
        // 起動途中。読み取り専用のコマンドなので再試行してよい。
      }
      await this.sleep(READY_DELAY_MS);
    }
    throw new Error("container_not_ready");
  }
}
