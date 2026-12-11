// 入力・LLM アクション・リポジトリパスの検査。すべて fail-closed。

export const LIMITS = Object.freeze({
  BODY_BYTES: 16384,
  QUESTION_MAX: 1024,
  REPOS_MAX: 3,
  TIMEOUT_MIN: 5000,
  TIMEOUT_MAX: 40000,
  TIMEOUT_DEFAULT: 30000,
  PATH_MAX: 512,
  PATTERN_MAX: 200,
  GLOB_MAX: 128,
  QUOTE_MAX: 1024,
});

// answer が一度に挙げられる根拠の件数。
export const SOURCES_MAX = 8;

const REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const CONTROL_RE = /[\u0000-\u001f\u007f-\u009f]/;
const GLOB_RE = /^[A-Za-z0-9_.\-/*?{},]+$/;

const SENSITIVE_SEGMENT_RES = [
  /(^|[^a-z])(secrets?|credentials?|tokens?|passwords?|passwd|private[-_]?(key|file)?)([^a-z]|$)/,
  /(^\.|\.)?env(\.|$)/,
  /\.(pem|key|p12|pfx|p7b|p7c|p8|jks|keystore)$/,
  /(^|[^a-z])(id_rsa|id_ed25519|authorized_keys)([^a-z]|$)/,
];

export class ValidationError extends Error {
  constructor(code) {
    super(code);
    this.name = "ValidationError";
    this.code = code;
  }
}

function fail(code) {
  throw new ValidationError(code);
}

// JSON.parse は重複キーを黙って後勝ちにするので、構文が正しいと分かった後で走査する。
function assertNoDuplicateKeys(text) {
  const stack = [];
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    if (char === '"') {
      let end = i + 1;
      while (text[end] !== '"') end += text[end] === "\\" ? 2 : 1;
      const frame = stack[stack.length - 1];
      if (frame?.keys && frame.expectKey) {
        // "a" と "a" を同じキーとして扱うため、復号してから比べる。
        const key = JSON.parse(text.slice(i, end + 1));
        if (frame.keys.has(key)) fail("duplicate_key");
        frame.keys.add(key);
        frame.expectKey = false;
      }
      i = end;
    } else if (char === "{") {
      stack.push({ keys: new Set(), expectKey: true });
    } else if (char === "[") {
      stack.push({ keys: null, expectKey: false });
    } else if (char === "}" || char === "]") {
      stack.pop();
    } else if (char === ",") {
      const frame = stack[stack.length - 1];
      if (frame?.keys) frame.expectKey = true;
    }
  }
}

export function strictJsonParse(text) {
  if (typeof text !== "string") fail("invalid_json");
  const value = JSON.parse(text);
  assertNoDuplicateKeys(text);
  return value;
}

function codePointLength(value) {
  return [...value].length;
}

function isText(value, max) {
  return typeof value === "string"
    && value.length > 0
    && value.isWellFormed()
    && codePointLength(value) <= max;
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function hasKeys(value, required, optional = []) {
  const keys = Object.keys(value);
  return required.every((key) => Object.hasOwn(value, key))
    && keys.every((key) => required.includes(key) || optional.includes(key));
}

export function isRepoName(value) {
  return typeof value === "string"
    && REPO_RE.test(value)
    && value.split("/").every((part) => part !== "." && part !== "..");
}

export function parseAllowedRepos(envValue) {
  if (typeof envValue !== "string") return new Set();
  return new Set(envValue.split(",").map((item) => item.trim()).filter(isRepoName));
}

export function validateRequest(obj, allowedSet) {
  if (!isPlainObject(obj) || !hasKeys(obj, ["question", "repos"], ["timeout_ms"])) fail("invalid_request");

  const { question, repos } = obj;
  if (typeof question !== "string" || !question.isWellFormed()) fail("invalid_question");
  const trimmed = question.trim();
  if (!isText(trimmed, LIMITS.QUESTION_MAX)) fail("invalid_question");

  if (!Array.isArray(repos) || repos.length < 1 || repos.length > LIMITS.REPOS_MAX) fail("invalid_repos");
  if (new Set(repos).size !== repos.length) fail("invalid_repos");
  if (!repos.every((repo) => typeof repo === "string" && allowedSet.has(repo))) fail("invalid_repos");

  const timeout = Object.hasOwn(obj, "timeout_ms") ? obj.timeout_ms : LIMITS.TIMEOUT_DEFAULT;
  if (!Number.isInteger(timeout) || timeout < LIMITS.TIMEOUT_MIN || timeout > LIMITS.TIMEOUT_MAX) {
    fail("invalid_timeout");
  }
  return { question: trimmed, repos: [...repos], timeout_ms: timeout };
}

export function isSafeRepoPath(p) {
  if (!isText(p, LIMITS.PATH_MAX) || CONTROL_RE.test(p) || p.includes("\\")) return false;
  // 先頭・末尾の "/" と "//" は空セグメントになる。"." 始まりは ".." と .git も含めて拒否する。
  return p.split("/").every((segment) => segment !== "" && !segment.startsWith("."));
}

export function isSensitivePath(p) {
  return p.toLowerCase().split("/")
    .some((segment) => SENSITIVE_SEGMENT_RES.some((pattern) => pattern.test(segment)));
}

export function isValidPattern(pattern) {
  return isText(pattern, LIMITS.PATTERN_MAX) && !CONTROL_RE.test(pattern);
}

export function isValidGlob(glob) {
  return typeof glob === "string"
    && glob.length >= 1
    && glob.length <= LIMITS.GLOB_MAX
    && GLOB_RE.test(glob)
    && !glob.startsWith("!")
    && !glob.startsWith("/")
    && !glob.includes("..")
    && !glob.includes("//");
}

function isSource(source, repos) {
  return isPlainObject(source)
    && Object.keys(source).length === 4
    && hasKeys(source, ["repo", "path", "line", "quote"])
    && repos.includes(source.repo)
    && isSafeRepoPath(source.path)
    && Number.isInteger(source.line)
    && source.line >= 1
    && isText(source.quote, LIMITS.QUOTE_MAX);
}

export function validateAction(obj, { repos }) {
  if (!isPlainObject(obj)) fail("invalid_action");
  switch (obj.action) {
    case "grep":
      if (!hasKeys(obj, ["action", "repo", "pattern"], ["glob"])
          || !repos.includes(obj.repo)
          || !isValidPattern(obj.pattern)
          || (Object.hasOwn(obj, "glob") && !isValidGlob(obj.glob))) fail("invalid_action");
      break;
    case "read":
      if (!hasKeys(obj, ["action", "repo", "path", "start", "end"])
          || !repos.includes(obj.repo)
          || !isSafeRepoPath(obj.path)
          || !Number.isInteger(obj.start)
          || !Number.isInteger(obj.end)) fail("invalid_action");
      break;
    case "answer":
      if (!hasKeys(obj, ["action", "sources"])
          || !Array.isArray(obj.sources)
          || obj.sources.length < 1
          || obj.sources.length > SOURCES_MAX
          || !obj.sources.every((source) => isSource(source, repos))) fail("invalid_action");
      break;
    case "clarify":
      if (!hasKeys(obj, ["action"])) fail("invalid_action");
      break;
    default:
      fail("invalid_action");
  }
  return obj;
}
