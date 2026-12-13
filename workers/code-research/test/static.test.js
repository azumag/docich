// 設定ファイルと依存に関する受入条件。

import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";

const read = (name) => readFileSync(new URL(`../${name}`, import.meta.url), "utf8");

test("package.json has no dependencies", () => {
  const pkg = JSON.parse(read("package.json"));
  assert.equal(pkg.name, "docich-code-research");
  assert.equal(pkg.private, true);
  assert.equal(pkg.type, "module");
  assert.deepEqual(pkg.engines, { node: "^22.23.4 || ^24.22.1 || ^26.12.1" });
  assert.deepEqual(pkg.scripts, { test: "node --test test/*.test.js" });
  for (const key of ["dependencies", "devDependencies", "peerDependencies", "optionalDependencies"]) {
    assert.equal(pkg[key], undefined, key);
  }
});

test("sources import only relative modules", () => {
  for (const file of readdirSync(new URL("../src/", import.meta.url))) {
    for (const [, specifier] of read(`src/${file}`).matchAll(/\bfrom\s+"([^"]+)"/g)) {
      assert.ok(specifier.startsWith("./"), `${file}: ${specifier}`);
    }
  }
});

test("wrangler.toml declares the container, binding and migration without secrets", () => {
  const toml = read("wrangler.toml");
  for (const line of [
    'name = "docich-code-research"',
    'main = "src/index.js"',
    'compatibility_date = "2026-11-01"',
    'compatibility_flags = ["nodejs_compat"]',
    'ALLOWED_REPOS = "azumag/docich,azumag/soviet_now,azumag/twica"',
    'LLM_BASE_URL = ""',
    'LLM_MODEL = ""',
    "[[containers]]",
    'class_name = "CodeResearchContainer"',
    'scheduling_policy = "durable_object"',
    "max_instances = 3",
    "[containers.images.workspace]",
    'dockerfile = "./Dockerfile"',
    "[[durable_objects.bindings]]",
    'name = "CODE_RESEARCH"',
    "[[migrations]]",
    'tag = "v1"',
    'new_sqlite_classes = ["CodeResearchContainer"]',
  ]) {
    assert.ok(toml.split("\n").includes(line), line);
  }
  assert.doesNotMatch(toml, /^\s*(CODE_RESEARCH_TOKEN|LLM_API_KEY)\s*=/m);
});

test("Dockerfile is minimal, non-root and secret-free", () => {
  const dockerfile = read("Dockerfile");
  assert.match(dockerfile, /^FROM debian:trixie-slim$/m);
  assert.match(dockerfile, /apt-get install -y --no-install-recommends git ripgrep ca-certificates coreutils /);
  assert.match(dockerfile, /rm -rf \/var\/lib\/apt\/lists\/\*/);
  assert.match(dockerfile, /--uid 10001 --gid 10001/);
  assert.match(dockerfile, /chown 10001:10001 \/workspace/);
  assert.match(dockerfile, /^USER 10001$/m);
  assert.match(dockerfile, /^WORKDIR \/workspace$/m);
  assert.match(dockerfile, /^CMD \["sleep", "infinity"\]$/m);
  assert.doesNotMatch(dockerfile, /^\s*(ENV|ARG|ADD|COPY)\b/im);
  assert.doesNotMatch(dockerfile, /secret|token|password|api[_-]?key|credential|private/i);
});
