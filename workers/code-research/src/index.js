import { authorize } from "./auth.js";
import { LlmError, readCapped } from "./llm.js";
import { LIMITS, parseAllowedRepos, strictJsonParse, validateRequest } from "./validate.js";

export { CodeResearchContainer } from "./container.js";

const DO_GRACE_MS = 2000;

function json(body, status = 200) {
  return Response.json(body, { status, headers: { "cache-control": "no-store" } });
}

function unavailable() {
  return json({ status: "unavailable", notes: "調査を実行できませんでした。", sources: [] });
}

function raceAbort(promise, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) reject(signal.reason);
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    promise.then(resolve, reject);
  });
}

async function research(request, env) {
  // 認証が通るまで本文は読まない。
  const denied = await authorize(request, env);
  if (denied) return denied;

  const mediaType = (request.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
  if (mediaType !== "application/json") return json({ error: "unsupported_media_type" }, 415);

  let bytes;
  try {
    bytes = await readCapped(request, LIMITS.BODY_BYTES);
  } catch (error) {
    if (error instanceof LlmError && error.code === "llm_too_large") {
      return json({ error: "payload_too_large" }, 413);
    }
    return json({ error: "invalid_request" }, 400);
  }

  let input;
  try {
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    input = validateRequest(strictJsonParse(text), parseAllowedRepos(env.ALLOWED_REPOS));
  } catch {
    return json({ error: "invalid_request" }, 400);
  }

  // コンテナは調査後に destroy されるので、リクエストごとに別の ID を使う。
  const namespace = env.CODE_RESEARCH;
  const stub = namespace.get(namespace.newUniqueId());
  const signal = AbortSignal.timeout(input.timeout_ms + DO_GRACE_MS);
  const response = await raceAbort(stub.fetch(new Request("https://code-research.internal/research", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
    signal,
  })), signal);
  if (!response.ok) return unavailable();
  const { status, notes, sources } = await response.json();
  if (typeof status !== "string" || typeof notes !== "string" || !Array.isArray(sources)) return unavailable();
  return json({ status, notes, sources });
}

async function handle(request, env) {
  try {
    const { pathname } = new URL(request.url);
    if (pathname === "/healthz" && request.method === "GET") return json({ ok: true });
    if (pathname === "/v1/code-research") {
      if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405);
      return await research(request, env);
    }
    return json({ error: "not_found" }, 404);
  } catch {
    // 内部の例外は外に出さない。
    return unavailable();
  }
}

export default { fetch: handle };
