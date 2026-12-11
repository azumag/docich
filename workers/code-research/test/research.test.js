import test from "node:test";
import assert from "node:assert/strict";

import { BUDGET, PROMPT_BYTES, runResearch, verifyAnswer } from "../src/research.js";
import { createSandbox } from "../src/sandbox.js";
import { validateAction } from "../src/validate.js";
import { fakeExec, fakeLlm, REPO, REVISION } from "./helpers.js";

const OTHER = "azumag/twica";
const PATH = "src/a b#.js";
const FILES = { [PATH]: "const answer = 42;\nexport default answer;\nthird\n" };

const READ = { action: "read", repo: REPO, path: PATH, start: 1, end: 2 };
const GREP = { action: "grep", repo: REPO, pattern: "answer" };
const answer = (...sources) => ({ action: "answer", sources });
const SOURCE = { repo: REPO, path: PATH, line: 1, quote: "answer = 42" };

function run(actions, { exec = fakeExec({ files: FILES }), repos = [REPO], ...options } = {}) {
  const llm = fakeLlm(actions);
  const deadline = options.deadline ?? Date.now() + 30000;
  const sandbox = options.sandbox ?? createSandbox({ exec, deadline });
  return runResearch({ question: "答えは？", repos, deadline, sandbox, llm, ...options })
    .then((result) => ({ result, llm, exec }));
}

const observations = (llm, index = llm.calls.length - 1) =>
  JSON.parse(llm.calls[index].messages[1].content).observations;

const commands = (exec, word) => exec.calls.filter((call) => call.argv.includes(word));

test("budget is fixed", () => {
  assert.deepEqual(BUDGET, { rounds: 8, grep: 4, read: 4, readLines: 80 });
});

test("a verified answer returns fixed-format notes and a pinned URL", async () => {
  const { result } = await run([GREP, READ, answer(SOURCE)]);
  const url = `https://github.com/${REPO}/blob/${REVISION}/src/a%20b%23.js#L1`;
  assert.deepEqual(result, {
    status: "ok",
    notes: `取得資料 ${url}\n完全一致引用: answer = 42`,
    sources: [{ ...SOURCE, revision: REVISION, url }],
  });
});

test("clone is lazy: only repositories that are accessed", async () => {
  const idle = await run([{ action: "clarify" }], { repos: [REPO, OTHER] });
  assert.equal(idle.result.status, "clarify");
  assert.deepEqual(idle.result.sources, []);
  assert.equal(idle.exec.calls.length, 0);

  const used = await run([READ, READ, answer(SOURCE)], { repos: [REPO, OTHER] });
  const clones = commands(used.exec, "clone");
  assert.equal(clones.length, 1);
  assert.ok(clones[0].argv.includes(`https://github.com/${REPO}.git`));
});

test("an answer is rejected unless every source was read and quoted exactly", async () => {
  const bad = [
    { ...SOURCE, quote: "answer = 43" },
    { ...SOURCE, quote: "const answer = 42;\nexport" },
    { ...SOURCE, line: 2 },
    { ...SOURCE, line: 3, quote: "third" },
    { ...SOURCE, path: "src/other.js" },
  ];
  for (const source of bad) {
    const { result, llm } = await run([READ, answer(SOURCE, source), { action: "clarify" }]);
    assert.equal(result.status, "unavailable", JSON.stringify(source));
    assert.deepEqual(result.sources, []);
    assert.equal(llm.calls.length, 2);
  }
});

test("grep results alone are not evidence", async () => {
  const exec = fakeExec({ files: FILES, rg: { stdout: `./${PATH}\x001:const answer = 42;\n`, exitCode: 0 } });
  const { result } = await run([GREP, answer(SOURCE)], { exec });
  assert.equal(result.status, "unavailable");
  assert.deepEqual(result.sources, []);
});

test("verifyAnswer is all-or-nothing", () => {
  const ctx = {
    reads: new Map([[`${REPO}\0${PATH}`, new Map([[1, "const answer = 42;"]])]]),
    revisions: new Map([[REPO, REVISION]]),
  };
  assert.equal(verifyAnswer([SOURCE], ctx).length, 1);
  assert.equal(verifyAnswer([], ctx), null);
  assert.equal(verifyAnswer([SOURCE, { ...SOURCE, quote: "" }], ctx), null);
  assert.equal(verifyAnswer([{ ...SOURCE, repo: OTHER }], ctx), null);
  assert.equal(verifyAnswer([{ ...SOURCE, quote: "a".repeat(1025) }], ctx), null);
});

test("validateAction enforces exact schemas", () => {
  const options = { repos: [REPO] };
  for (const action of [GREP, { ...GREP, glob: "*.js" }, READ, answer(SOURCE), { action: "clarify" }]) {
    assert.equal(validateAction(action, options), action);
  }
  for (const action of [
    null, [], "grep", {}, { action: "shell", command: "id" },
    { ...GREP, extra: 1 }, { ...GREP, repo: OTHER }, { ...GREP, pattern: 1 }, { ...GREP, glob: null },
    { ...GREP, glob: "!x" }, { action: "grep", repo: REPO },
    { ...READ, repo: OTHER }, { ...READ, start: "1" }, { ...READ, end: 2.5 }, { ...READ, path: "../x" },
    { ...READ, extra: true },
    answer(), { action: "answer", sources: SOURCE }, answer({ ...SOURCE, url: "https://evil.example" }),
    answer({ ...SOURCE, repo: OTHER }), answer({ ...SOURCE, line: 0 }), answer({ ...SOURCE, quote: "" }),
    answer(...Array(9).fill(SOURCE)), { ...answer(SOURCE), notes: "free text" },
    { action: "clarify", question: "?" },
  ]) {
    assert.throws(() => validateAction(action, options), JSON.stringify(action));
  }
});

test("invalid actions fail closed immediately without retrying", async () => {
  const { result, llm, exec } = await run([{ action: "shell", command: "env" }, { action: "clarify" }]);
  assert.equal(result.status, "unavailable");
  assert.equal(llm.calls.length, 1);
  assert.equal(exec.calls.length, 0);
});

test("round budget stops after 8 rounds", async () => {
  const { result, llm } = await run([GREP]);
  assert.equal(result.status, "unavailable");
  assert.equal(llm.calls.length, BUDGET.rounds);
});

test("grep and read are each limited to 4 attempts", async () => {
  const greps = await run([GREP]);
  assert.equal(commands(greps.exec, "rg").length, 4);
  assert.deepEqual(observations(greps.llm).at(-1), { status: "grep_limit" });

  const reads = await run([READ]);
  assert.equal(commands(reads.exec, "cat-file").length, 4);
  assert.deepEqual(observations(reads.llm).at(-1), { status: "read_limit" });
});

test("failed attempts count against the budget", async () => {
  const missing = { ...READ, path: "missing.js" };
  const { llm, exec } = await run([missing, missing, missing, missing, READ, { action: "clarify" }]);
  assert.equal(commands(exec, "cat-file").length, 0);
  assert.deepEqual(observations(llm).map((item) => item.status), [
    "read_rejected", "read_rejected", "read_rejected", "read_rejected", "read_limit",
  ]);
});

test("a failed clone is not retried", async () => {
  const exec = fakeExec({ overrides: { clone: () => ({ stdout: new Uint8Array(), exitCode: 128 }) } });
  const { result, llm } = await run([READ, GREP, { action: "clarify" }], { exec });
  assert.equal(result.status, "clarify");
  assert.equal(commands(exec, "clone").length, 1);
  assert.deepEqual(observations(llm).map((item) => item.status), ["repo_unavailable", "repo_unavailable"]);
});

test("stops when less than 1.5 seconds remain", async () => {
  const { result, llm } = await run([GREP], { deadline: 1499, now: () => 0 });
  assert.equal(result.status, "unavailable");
  assert.equal(llm.calls.length, 0);

  let time = 0;
  const llmClock = await run([GREP], { deadline: 10000, now: () => (time += 3000) });
  assert.ok(llmClock.llm.calls.length < BUDGET.rounds);
});

test("never throws and never exposes internal errors", async () => {
  const secret = "sk-internal-detail";
  const cases = [
    await run([new Error(secret)]),
    await run([READ], {
      sandbox: {
        prepareRepo: async () => ({ revision: REVISION }),
        readLines: async () => { throw new Error(secret); },
      },
    }),
    await run([READ], { sandbox: null }),
  ];
  for (const { result } of cases) {
    assert.equal(result.status, "unavailable");
    assert.ok(!JSON.stringify(result).includes(secret));
  }
  assert.equal((await runResearch({})).status, "unavailable");
});

test("requireAllRepos downgrades incomplete coverage to partial", async () => {
  const strict = await run([READ, answer(SOURCE)], { repos: [REPO, OTHER], requireAllRepos: true });
  assert.equal(strict.result.status, "partial");
  assert.equal(strict.result.sources.length, 1);
  assert.match(strict.result.notes, /不足/);

  const lenient = await run([READ, answer(SOURCE)], { repos: [REPO, OTHER] });
  assert.equal(lenient.result.status, "ok");

  const both = answer(SOURCE, { ...SOURCE, repo: OTHER });
  const full = await run([READ, { ...READ, repo: OTHER }, both], {
    repos: [REPO, OTHER], requireAllRepos: true,
  });
  assert.equal(full.result.status, "ok");
});

test("the prompt stays under 80 KiB by eliding the oldest grep results first", async () => {
  const sandbox = {
    prepareRepo: async () => ({ revision: REVISION }),
    grepRepo: async () => Array.from({ length: 20 }, (_, i) => ({ path: "a", line: i + 1, text: "あ".repeat(500) })),
    readLines: async () => ({ path: PATH, start: 1, end: 1, text: "1: keep", lines: ["keep"], truncated: false }),
  };
  const { llm } = await run([READ, GREP, GREP, GREP, GREP, { action: "clarify" }], { sandbox });
  for (const { messages } of llm.calls) {
    const bytes = messages.reduce((sum, message) => sum + Buffer.byteLength(message.content), 0);
    assert.ok(bytes <= PROMPT_BYTES, String(bytes));
  }
  const last = observations(llm);
  assert.equal(last[0].action, "read");
  assert.deepEqual(last[1], { status: "elided" });
  assert.equal(last.at(-1).action, "grep");
});
