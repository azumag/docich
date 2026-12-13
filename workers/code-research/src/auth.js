const BEARER_RE = /^Bearer ([\x21-\x7e]{1,512})$/;
const MIN_TOKEN_LENGTH = 32;

// 長さや一致位置が時間に出ないよう、両辺を SHA-256 にしてから 32 バイトを全部比べる。
export async function bearerMatches(header, expected, subtle = crypto.subtle) {
  if (typeof header !== "string" || typeof expected !== "string" || expected === "") return false;
  const match = BEARER_RE.exec(header);
  if (!match) return false;
  const encoder = new TextEncoder();
  const [left, right] = (await Promise.all([
    subtle.digest("SHA-256", encoder.encode(match[1])),
    subtle.digest("SHA-256", encoder.encode(expected)),
  ])).map((digest) => new Uint8Array(digest));
  let difference = 0;
  for (let i = 0; i < 32; i += 1) difference |= left[i] ^ right[i];
  return difference === 0;
}

function deny(status, error) {
  return Response.json({ error }, { status, headers: { "cache-control": "no-store" } });
}

export async function authorize(request, env) {
  const expected = env?.CODE_RESEARCH_TOKEN;
  if (typeof expected !== "string" || expected.length < MIN_TOKEN_LENGTH) return deny(503, "not_configured");
  if (!await bearerMatches(request.headers.get("authorization"), expected)) return deny(401, "unauthorized");
  return null;
}
