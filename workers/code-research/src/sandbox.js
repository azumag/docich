// コンテナ内で実行するコマンドを固定する層。シェルは使わず、argv はここで組み立てる。
//
// exec(argv, { env, user, cwd, maxBytes, signal }) は
// { stdout: Uint8Array, exitCode: number, overflow: boolean } を返す関数。

import { isRepoName, isSafeRepoPath, isSensitivePath, isValidGlob, isValidPattern } from "./validate.js";

// exec の env はコンテナの環境を置き換えるので、必要な値はすべてここに書く。秘密は入れない。
export const GIT_ENV = Object.freeze({
  HOME: "/workspace",
  PATH: "/usr/local/bin:/usr/bin:/bin",
  LANG: "C.UTF-8",
  LC_ALL: "C.UTF-8",
  GIT_CONFIG_NOSYSTEM: "1",
  GIT_CONFIG_GLOBAL: "/dev/null",
  GIT_TERMINAL_PROMPT: "0",
  GIT_ALLOW_PROTOCOL: "https",
  GIT_LFS_SKIP_SMUDGE: "1",
  GIT_NO_REPLACE_OBJECTS: "1",
});

const USER = "10001:10001";
const MANIFEST_MAX = 20000;
const LS_TREE_BYTES = 8 * 1024 * 1024;
const BLOB_BYTES = 1024 * 1024;
const GREP_BYTES = 256 * 1024;
const GREP_RESULTS = 20;
const READ_TEXT_BYTES = 16 * 1024;
const READ_LINES = 80;

const CLONE_CONFIG = [
  "protocol.allow=never",
  "protocol.https.allow=always",
  "core.symlinks=false",
  "core.hooksPath=/dev/null",
  "core.fsmonitor=false",
  "credential.helper=",
  "http.followRedirects=false",
  "submodule.recurse=false",
];

// rg は後に書いた glob を優先するので、LLM の glob より後ろに置く。
const EXCLUDE_GLOBS = [
  "!.*",
  "!**/.*/**",
  "!*.pem",
  "!*.key",
  "!*.p12",
  "!*.pfx",
  "!*.p7b",
  "!*.p7c",
  "!*.p8",
  "!*.jks",
  "!*.keystore",
  "!id_rsa*",
  "!id_ed25519*",
  "!authorized_keys*",
];

export class SandboxError extends Error {
  constructor(code) {
    super(code);
    this.name = "SandboxError";
    this.code = code;
  }
}

function parseManifest(bytes) {
  const manifest = new Set();
  // 各レコードは "<mode> <type> <sha>\t<path>\0"。
  for (const record of new TextDecoder().decode(bytes).split("\0")) {
    const tab = record.indexOf("\t");
    if (tab < 0) continue;
    const [mode, type] = record.slice(0, tab).split(" ");
    const path = record.slice(tab + 1);
    // 120000 (symlink) と 160000 (submodule) はここで除外される。
    if (type !== "blob" || (mode !== "100644" && mode !== "100755")) continue;
    if (path.includes("�") || !isSafeRepoPath(path) || isSensitivePath(path)) continue;
    manifest.add(path);
    if (manifest.size >= MANIFEST_MAX) break;
  }
  return manifest;
}

function parseMatches(bytes, manifest) {
  const output = new TextDecoder().decode(bytes);
  const results = [];
  let position = 0;
  // --null の出力は "<path>\0<line>:<text>\n"。
  while (results.length < GREP_RESULTS) {
    const nul = output.indexOf("\0", position);
    if (nul < 0) break;
    const newline = output.indexOf("\n", nul);
    if (newline < 0) break;
    const path = output.slice(position, nul).replace(/^\.\//, "");
    const match = /^(\d+):(.*)$/s.exec(output.slice(nul + 1, newline));
    position = newline + 1;
    if (!match || !manifest.has(path)) continue;
    const text = match[2].replace(/\r$/, "");
    if (text.startsWith("[Omitted long ")) continue;
    results.push({ path, line: Number(match[1]), text });
  }
  return results;
}

export function createSandbox({ exec, deadline, now = Date.now }) {
  const prepared = new Map();

  async function run(command, { cwd, maxBytes }) {
    const remaining = deadline - now();
    if (remaining <= 0) throw new SandboxError("deadline");
    const seconds = String(Math.max(1, Math.ceil(remaining / 1000)));
    let result;
    try {
      result = await exec(["timeout", "-k", "2", seconds, ...command], {
        env: { ...GIT_ENV },
        user: USER,
        cwd,
        maxBytes,
        signal: AbortSignal.timeout(Math.ceil(remaining) + 3000),
      });
    } catch {
      throw new SandboxError("exec_failed");
    }
    if (!result.overflow && result.exitCode === 124) throw new SandboxError("deadline");
    return result;
  }

  function git(dir, ...args) {
    return ["git", "-c", `safe.directory=${dir}`, "-C", dir, ...args];
  }

  async function prepareRepo(repo) {
    if (prepared.has(repo)) {
      const { revision, manifest } = prepared.get(repo);
      return { revision, files: manifest.size };
    }
    if (!isRepoName(repo)) throw new SandboxError("repo_rejected");
    const dir = `/workspace/${repo}`;

    const clone = await run([
      "git",
      ...CLONE_CONFIG.flatMap((setting) => ["-c", setting]),
      "clone", "--depth", "1", "--single-branch", "--no-tags", "--quiet",
      "--", `https://github.com/${repo}.git`, dir,
    ], { maxBytes: 4096 });
    if (clone.exitCode !== 0) throw new SandboxError("clone_failed");

    const head = await run(git(dir, "rev-parse", "--verify", "HEAD^{commit}"), { maxBytes: 4096 });
    const revision = new TextDecoder().decode(head.stdout).trim();
    if (head.exitCode !== 0 || !/^[0-9a-f]{40}$/.test(revision)) throw new SandboxError("revision_failed");

    const tree = await run(git(dir, "ls-tree", "-r", "-z", "--full-tree", "HEAD"), { maxBytes: LS_TREE_BYTES });
    if (tree.overflow || tree.exitCode !== 0) throw new SandboxError("manifest_failed");
    const manifest = parseManifest(tree.stdout);

    prepared.set(repo, { dir, revision, manifest });
    return { revision, files: manifest.size };
  }

  async function grepRepo(repo, pattern, glob) {
    const entry = prepared.get(repo);
    if (!entry || !isValidPattern(pattern) || (glob !== undefined && !isValidGlob(glob))) {
      throw new SandboxError("grep_rejected");
    }
    const result = await run([
      "rg", "--no-config", "--no-heading", "--line-number", "--max-count", "5",
      "--max-columns", "200", "--fixed-strings", "--color", "never", "--null",
      "--max-filesize", "1M", "--no-follow",
      ...(glob === undefined ? [] : ["--glob", glob]),
      ...EXCLUDE_GLOBS.flatMap((exclude) => ["--glob", exclude]),
      "-e", pattern, "--", ".",
    ], { cwd: entry.dir, maxBytes: GREP_BYTES });
    // 出力が上限を超えて打ち切った場合は、読めた完全な行だけを使う。
    if (!result.overflow) {
      if (result.exitCode === 1) return [];
      if (result.exitCode !== 0) throw new SandboxError("grep_failed");
    }
    return parseMatches(result.stdout, entry.manifest);
  }

  async function readLines(repo, path, start, end) {
    const entry = prepared.get(repo);
    if (!entry
        || !Number.isInteger(start) || !Number.isInteger(end)
        || start < 1 || end < start || end > start + READ_LINES - 1
        || !entry.manifest.has(path)) {
      throw new SandboxError("read_rejected");
    }
    const result = await run(git(entry.dir, "cat-file", "blob", `HEAD:${path}`), { maxBytes: BLOB_BYTES });
    if (result.overflow) throw new SandboxError("file_too_large");
    if (result.exitCode !== 0) throw new SandboxError("read_failed");
    if (result.stdout.includes(0)) throw new SandboxError("binary");

    let content;
    try {
      content = new TextDecoder("utf-8", { fatal: true }).decode(result.stdout);
    } catch {
      throw new SandboxError("not_utf8");
    }
    const all = content.split("\n");
    if (all[all.length - 1] === "") all.pop();
    if (end > all.length) throw new SandboxError("range_unavailable");

    const encoder = new TextEncoder();
    const lines = [];
    const numbered = [];
    let bytes = 0;
    for (let number = start; number <= end; number += 1) {
      const line = all[number - 1].replace(/\r$/, "");
      const rendered = `${number}: ${line}`;
      const size = encoder.encode(rendered).length + (numbered.length ? 1 : 0);
      if (bytes + size > READ_TEXT_BYTES) break;
      bytes += size;
      lines.push(line);
      numbered.push(rendered);
    }
    if (!lines.length) throw new SandboxError("line_too_long");
    const last = start + lines.length - 1;
    return { path, start, end: last, text: numbered.join("\n"), lines, truncated: last < end };
  }

  return { prepareRepo, grepRepo, readLines };
}
