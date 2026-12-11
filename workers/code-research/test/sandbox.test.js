import test from "node:test";
import assert from "node:assert/strict";

import { createSandbox, GIT_ENV, SandboxError } from "../src/sandbox.js";
import { isSafeRepoPath, isSensitivePath, isValidGlob, isValidPattern } from "../src/validate.js";
import { encode, fakeExec, lsTree, REPO, REVISION } from "./helpers.js";

const DIR = `/workspace/${REPO}`;

async function prepared(options, sandboxOptions = {}) {
  const exec = fakeExec(options);
  const sandbox = createSandbox({ exec, deadline: Date.now() + 30000, ...sandboxOptions });
  await sandbox.prepareRepo(REPO);
  exec.calls.length = 0;
  return { exec, sandbox };
}

const rejects = (promise, code) => assert.rejects(promise, (error) => {
  assert.ok(error instanceof SandboxError);
  assert.equal(error.code, code);
  return true;
});

test("isSafeRepoPath", () => {
  for (const path of ["a", "src/docich/x.py", "dir with space/file.md", "日本語/ファイル.txt", "a".repeat(512)]) {
    assert.equal(isSafeRepoPath(path), true, path);
  }
  for (const path of [
    "", "a".repeat(513), "/a", "a/", "a//b", "a\\b", "a\nb", "a\0b", ".", "..", "a/../b", "a/./b",
    ".git/config", "a/.hidden", ".env", "\ud800", 5, null,
  ]) {
    assert.equal(isSafeRepoPath(path), false, JSON.stringify(path));
  }
});

test("isSensitivePath", () => {
  for (const path of [
    "secret.txt", "secrets/a.js", "config/Credentials.json", "token_store.js", "src/tokens.py",
    "password.md", "etc/passwd", "private_key.txt", "private-file", "privatekey", "private/a",
    "env", "prod.env", "env.example", "a/env/b", "server.PEM", "a.key", "a.p12", "a.pfx", "a.p7b",
    "a.p7c", "a.p8", "a.jks", "a.keystore", "id_rsa", "id_ed25519.pub", "ssh/authorized_keys",
  ]) {
    assert.equal(isSensitivePath(path), true, path);
  }
  for (const path of [
    "tokenizer.py", "src/secretary.js", "environment.md", "keyboard.js", "monkey.py",
    "docs/privately.md", "README.md",
  ]) {
    assert.equal(isSensitivePath(path), false, path);
  }
});

test("pattern and glob validation", () => {
  assert.equal(isValidPattern("def main("), true);
  for (const pattern of ["", "a".repeat(201), "a\nb", "a\tb", "a\0"]) assert.equal(isValidPattern(pattern), false);
  for (const glob of ["*.py", "src/**/*.{js,ts}", "a?b"]) assert.equal(isValidGlob(glob), true, glob);
  for (const glob of ["", "!*.py", "/etc/*", "../*", "a//b", "a b", "[ab]", "a;rm", "a".repeat(129)]) {
    assert.equal(isValidGlob(glob), false, glob);
  }
});

test("prepareRepo clones with a fixed, secret-free, shell-free command line", async () => {
  const exec = fakeExec({ files: { "a.js": "x\n" } });
  const sandbox = createSandbox({ exec, deadline: 10_000, now: () => 0 });
  assert.deepEqual(await sandbox.prepareRepo(REPO), { revision: REVISION, files: 1 });

  const [clone, head, tree] = exec.calls;
  for (const { argv, options } of exec.calls) {
    assert.deepEqual(argv.slice(0, 4), ["timeout", "-k", "2", "10"]);
    assert.ok(!argv.includes("sh") && !argv.includes("-c sh") && !argv.includes("bash"));
    assert.equal(options.user, "10001:10001");
    assert.deepEqual(options.env, { ...GIT_ENV });
  }
  assert.deepEqual(Object.keys(GIT_ENV).filter((key) => /KEY|TOKEN|SECRET|PASSWORD/.test(key)), []);

  const tail = clone.argv.slice(clone.argv.indexOf("clone"));
  assert.deepEqual(tail, [
    "clone", "--depth", "1", "--single-branch", "--no-tags", "--quiet", "--",
    `https://github.com/${REPO}.git`, DIR,
  ]);
  for (const setting of [
    "protocol.allow=never", "protocol.https.allow=always", "core.symlinks=false", "core.hooksPath=/dev/null",
  ]) {
    assert.ok(clone.argv.includes(setting), setting);
  }
  assert.deepEqual(head.argv.slice(4), [
    "git", "-c", `safe.directory=${DIR}`, "-C", DIR, "rev-parse", "--verify", "HEAD^{commit}",
  ]);
  assert.deepEqual(tree.argv.slice(-4), ["ls-tree", "-r", "-z", "--full-tree", "HEAD"].slice(-4));

  await sandbox.prepareRepo(REPO);
  assert.equal(exec.calls.length, 3);
});

test("prepareRepo fails closed on bad names, clone errors and bad revisions", async () => {
  const exec = fakeExec();
  const sandbox = createSandbox({ exec, deadline: Date.now() + 30000 });
  for (const name of ["x", "a/b/c", "../x", "a/..", "a/b c"]) await rejects(sandbox.prepareRepo(name), "repo_rejected");
  assert.equal(exec.calls.length, 0);

  const failing = (overrides) => createSandbox({ exec: fakeExec({ overrides }), deadline: Date.now() + 30000 });
  const result = (exitCode, stdout = "", overflow = false) => () => ({ exitCode, stdout: encode(stdout), overflow });
  await rejects(failing({ clone: result(128) }).prepareRepo(REPO), "clone_failed");
  await rejects(failing({ clone: result(124) }).prepareRepo(REPO), "deadline");
  await rejects(failing({ "rev-parse": result(0, "HEAD\n") }).prepareRepo(REPO), "revision_failed");
  await rejects(failing({ "ls-tree": result(137, "", true) }).prepareRepo(REPO), "manifest_failed");
  await rejects(failing({ clone: () => { throw new Error("x"); } }).prepareRepo(REPO), "exec_failed");
});

test("no command runs after the deadline", async () => {
  const exec = fakeExec();
  const sandbox = createSandbox({ exec, deadline: 1000, now: () => 1000 });
  await rejects(sandbox.prepareRepo(REPO), "deadline");
  assert.equal(exec.calls.length, 0);
});

test("the manifest keeps only regular, safe, non-sensitive blobs", async () => {
  const { sandbox, exec } = await prepared({
    files: { "ok.js": "x\n", "bin/run": "x\n" },
    tree: [
      ["100644", "blob", "ok.js"],
      ["100755", "blob", "bin/run"],
      ["120000", "blob", "link"],
      ["160000", "commit", "submodule"],
      ["100644", "blob", ".env"],
      ["100644", "blob", ".github/workflows/x.yml"],
      ["100644", "blob", "token_store.js"],
      ["100644", "blob", "bad\nname"],
    ],
  });
  await sandbox.readLines(REPO, "ok.js", 1, 1);
  await sandbox.readLines(REPO, "bin/run", 1, 1);
  exec.calls.length = 0;
  for (const path of ["link", "submodule", ".env", ".github/workflows/x.yml", "token_store.js", "bad\nname"]) {
    await rejects(sandbox.readLines(REPO, path, 1, 1), "read_rejected");
  }
  assert.equal(exec.calls.length, 0);
});

test("the manifest is capped at 20,000 entries", async () => {
  const tree = Array.from({ length: 20005 }, (_, i) => ["100644", "blob", `f${i}`]);
  const sandbox = createSandbox({
    exec: fakeExec({
      overrides: { "ls-tree": () => ({ stdout: encode(lsTree(tree)), exitCode: 0, overflow: false }) },
    }),
    deadline: Date.now() + 30000,
  });
  assert.equal((await sandbox.prepareRepo(REPO)).files, 20000);
});

test("grepRepo puts the model glob before the exclusions", async () => {
  const { sandbox, exec } = await prepared({ files: { "a.js": "x\n" } });
  assert.deepEqual(await sandbox.grepRepo(REPO, "-x --pre=sh", "*.js"), []);
  const [{ argv, options }] = exec.calls;
  assert.equal(options.cwd, DIR);
  assert.deepEqual(argv.slice(4, 19), [
    "rg", "--no-config", "--no-heading", "--line-number", "--max-count", "5", "--max-columns", "200",
    "--fixed-strings", "--color", "never", "--null", "--max-filesize", "1M", "--no-follow",
  ]);
  assert.deepEqual(argv.slice(19, 21), ["--glob", "*.js"]);
  const exclusions = argv.slice(21, -4);
  assert.ok(exclusions.length > 0);
  for (let i = 0; i < exclusions.length; i += 2) {
    assert.equal(exclusions[i], "--glob");
    assert.ok(exclusions[i + 1].startsWith("!"));
  }
  assert.deepEqual(argv.slice(-4), ["-e", "-x --pre=sh", "--", "."]);
});

test("grepRepo parses --null output and filters by the manifest", async () => {
  const stdout = [
    "./src/a.js\x003:const a = 1;",
    "./not-in-manifest.js\x001:hidden",
    "./.env\x001:SECRET=1",
    "./src/a.js\x009:[Omitted long matching line]",
    "./src/a.js\x0010:[Omitted long line with 2 matches]",
    "./src/a.js\x0012:crlf\r",
    "",
  ].join("\n");
  const { sandbox } = await prepared({ files: { "src/a.js": "x\n" }, rg: { stdout, exitCode: 0 } });
  assert.deepEqual(await sandbox.grepRepo(REPO, "a"), [
    { path: "src/a.js", line: 3, text: "const a = 1;" },
    { path: "src/a.js", line: 12, text: "crlf" },
  ]);
});

test("grepRepo returns at most 20 matches", async () => {
  const stdout = Array.from({ length: 30 }, (_, i) => `./a.js\x00${i + 1}:x\n`).join("");
  const { sandbox } = await prepared({ files: { "a.js": "x\n" }, rg: { stdout, exitCode: 0 } });
  assert.equal((await sandbox.grepRepo(REPO, "x")).length, 20);
});

test("grepRepo treats exit 1 as empty and other failures as errors", async () => {
  const none = await prepared({ files: { "a.js": "x\n" }, rg: { stdout: "", exitCode: 1 } });
  assert.deepEqual(await none.sandbox.grepRepo(REPO, "x"), []);
  const broken = await prepared({ files: { "a.js": "x\n" }, rg: { stdout: "./a.js\x001:x\n", exitCode: 2 } });
  await rejects(broken.sandbox.grepRepo(REPO, "x"), "grep_failed");
  const flooded = await prepared({
    files: { "a.js": "x\n" },
    rg: { stdout: "./a.js\x001:x\n./a.js\x002:cut", exitCode: 137, overflow: true },
  });
  assert.deepEqual(await flooded.sandbox.grepRepo(REPO, "x"), [{ path: "a.js", line: 1, text: "x" }]);
});

test("grepRepo rejects bad input without running anything", async () => {
  const { sandbox, exec } = await prepared({ files: { "a.js": "x\n" } });
  for (const [repo, pattern, glob] of [
    [REPO, ""], [REPO, "a\nb"], [REPO, "a", "!x"], [REPO, "a", "../x"], [REPO, "a", ""], ["azumag/twica", "a"],
  ]) {
    await rejects(sandbox.grepRepo(repo, pattern, glob), "grep_rejected");
  }
  assert.equal(exec.calls.length, 0);
});

test("readLines returns numbered text and raw lines from the committed blob", async () => {
  const { sandbox, exec } = await prepared({ files: { "a.txt": "one\r\ntwo\nthree\n" } });
  assert.deepEqual(await sandbox.readLines(REPO, "a.txt", 1, 3), {
    path: "a.txt",
    start: 1,
    end: 3,
    text: "1: one\n2: two\n3: three",
    lines: ["one", "two", "three"],
    truncated: false,
  });
  assert.deepEqual(exec.calls[0].argv.slice(4), [
    "git", "-c", `safe.directory=${DIR}`, "-C", DIR, "cat-file", "blob", "HEAD:a.txt",
  ]);
  assert.equal(exec.calls[0].options.maxBytes, 1024 * 1024);
});

test("readLines rejects bad ranges and unknown paths without calling exec", async () => {
  const { sandbox, exec } = await prepared({ files: { "a.txt": "x\n" } });
  for (const [path, start, end] of [
    ["a.txt", 0, 1], ["a.txt", 2, 1], ["a.txt", 1, 81], ["a.txt", 1.5, 2], ["a.txt", "1", 2],
    ["a.txt", 1, undefined], ["b.txt", 1, 1], ["./a.txt", 1, 1], ["../a.txt", 1, 1],
  ]) {
    await rejects(sandbox.readLines(REPO, path, start, end), "read_rejected");
  }
  await rejects(sandbox.readLines("azumag/twica", "a.txt", 1, 1), "read_rejected");
  assert.equal(exec.calls.length, 0);
});

test("readLines accepts exactly 80 lines", async () => {
  const { sandbox } = await prepared({ files: { "a.txt": "x\n".repeat(100) } });
  assert.equal((await sandbox.readLines(REPO, "a.txt", 11, 90)).lines.length, 80);
});

test("readLines reports binary, non-UTF-8, oversized and short files", async () => {
  const cases = [
    [new Uint8Array([97, 0, 98]), "binary"],
    [new Uint8Array([0xff, 0xfe, 10]), "not_utf8"],
    [encode("only\n"), "range_unavailable"],
  ];
  for (const [content, code] of cases) {
    const { sandbox } = await prepared({ files: { f: content } });
    await rejects(sandbox.readLines(REPO, "f", 1, 2), code);
  }
  const huge = await prepared({
    files: { f: "x" },
    overrides: { "cat-file": () => ({ stdout: encode("x"), exitCode: 137, overflow: true }) },
  });
  await rejects(huge.sandbox.readLines(REPO, "f", 1, 1), "file_too_large");
});

test("readLines truncates by whole lines at 16 KiB", async () => {
  const line = "あ".repeat(2000); // 6000 バイト
  const { sandbox } = await prepared({ files: { f: `${line}\n`.repeat(4), g: `${"x".repeat(17000)}\n` } });
  const read = await sandbox.readLines(REPO, "f", 1, 4);
  assert.equal(read.truncated, true);
  assert.equal(read.end, 2);
  assert.equal(read.lines.length, 2);
  assert.ok(encode(read.text).length <= 16 * 1024);
  await rejects(sandbox.readLines(REPO, "g", 1, 1), "line_too_long");
});
