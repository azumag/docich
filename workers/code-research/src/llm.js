// OpenAI 互換 chat/completions の最小クライアント。
// 例外は固定コードだけを持ち、上流の本文・URL・API キーを含めない。

import { strictJsonParse } from "./validate.js";

export class LlmError extends Error {
  constructor(code) {
    super(code);
    this.name = "LlmError";
    this.code = code;
  }
}

async function discard(response) {
  try {
    await response.body?.cancel();
  } catch {
    // 破棄に失敗しても結果は変わらない。
  }
}

// Request / Response のどちらの本文にも使う。maxBytes を超えた時点で読むのをやめる。
export async function readCapped(response, maxBytes) {
  const declared = response.headers.get("content-length");
  if (declared !== null && Number(declared) > maxBytes) {
    await discard(response);
    throw new LlmError("llm_too_large");
  }
  if (!response.body) return new Uint8Array(0);
  const reader = response.body.getReader();
  const chunks = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > maxBytes) {
      await reader.cancel().catch(() => {});
      throw new LlmError("llm_too_large");
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return bytes;
}

function endpointFor(baseUrl) {
  let base;
  try {
    base = new URL(baseUrl);
  } catch {
    throw new LlmError("llm_config");
  }
  if (base.protocol !== "https:" || base.username || base.password || base.search || base.hash) {
    throw new LlmError("llm_config");
  }
  const endpoint = new URL(`${base.origin}${base.pathname.replace(/\/+$/, "")}/chat/completions`);
  if (endpoint.origin !== base.origin) throw new LlmError("llm_config");
  return endpoint;
}

export function createLlmClient({ fetch, baseUrl, apiKey, model, maxResponseBytes = 65536 }) {
  const endpoint = endpointFor(baseUrl);
  if (typeof apiKey !== "string" || !/^[\x21-\x7e]+$/.test(apiKey) || typeof model !== "string" || !model) {
    throw new LlmError("llm_config");
  }

  return {
    async complete(messages, { signal } = {}) {
      let response;
      try {
        response = await fetch(endpoint.href, {
          method: "POST",
          redirect: "manual",
          signal,
          headers: {
            authorization: `Bearer ${apiKey}`,
            "content-type": "application/json",
            accept: "application/json",
          },
          body: JSON.stringify({
            model,
            messages,
            response_format: { type: "json_object" },
            max_tokens: 512,
            temperature: 0,
            stream: false,
          }),
        });
      } catch {
        throw new LlmError("llm_network");
      }
      // redirect: "manual" なので 3xx / opaqueredirect もここで落ちる。
      if (response.status !== 200 || response.type === "opaqueredirect") {
        await discard(response);
        throw new LlmError("llm_http");
      }

      try {
        const bytes = await readCapped(response, maxResponseBytes);
        const outer = strictJsonParse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
        const choice = outer?.choices?.[0];
        if (choice?.finish_reason === "length") throw new LlmError("llm_truncated");
        const content = choice?.message?.content;
        const inner = strictJsonParse(content);
        if (inner === null || typeof inner !== "object" || Array.isArray(inner)) {
          throw new LlmError("llm_invalid");
        }
        return inner;
      } catch (error) {
        if (error instanceof LlmError) throw error;
        throw new LlmError("llm_invalid");
      }
    },
  };
}
