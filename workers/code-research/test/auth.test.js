import test from "node:test";
import assert from "node:assert/strict";

import { authorize, bearerMatches } from "../src/auth.js";
import { TOKEN } from "./helpers.js";

const request = (header) => new Request("https://example.test/v1/code-research", {
  method: "POST",
  headers: header === undefined ? {} : { authorization: header },
});

test("bearerMatches accepts only the exact token in Bearer form", async () => {
  assert.equal(await bearerMatches(`Bearer ${TOKEN}`, TOKEN), true);
  for (const header of [
    null, undefined, "", TOKEN, `bearer ${TOKEN}`, `Bearer  ${TOKEN}`, `Bearer ${TOKEN} `,
    `Bearer ${TOKEN}x`, `Bearer ${TOKEN.slice(1)}`, "Bearer ", `Basic ${TOKEN}`,
    `Bearer ${"a".repeat(513)}`, `Bearer ${TOKEN}\n`,
  ]) {
    assert.equal(await bearerMatches(header, TOKEN), false, String(header));
  }
  assert.equal(await bearerMatches(`Bearer ${TOKEN}`, ""), false);
  assert.equal(await bearerMatches(`Bearer ${TOKEN}`, undefined), false);
});

test("bearerMatches compares SHA-256 digests of both sides", async () => {
  const algorithms = [];
  const subtle = {
    digest(algorithm, data) {
      algorithms.push(algorithm);
      return crypto.subtle.digest(algorithm, data);
    },
  };
  assert.equal(await bearerMatches("Bearer short", TOKEN, subtle), false);
  assert.deepEqual(algorithms, ["SHA-256", "SHA-256"]);
});

test("authorize fails closed with 503 when the token is missing or short", async () => {
  for (const configured of [undefined, "", "x".repeat(31), 12345]) {
    const response = await authorize(request(`Bearer ${configured}`), { CODE_RESEARCH_TOKEN: configured });
    assert.equal(response.status, 503, String(configured));
    assert.equal(response.headers.get("cache-control"), "no-store");
  }
});

test("authorize returns 401 on mismatch and null on success", async () => {
  const env = { CODE_RESEARCH_TOKEN: TOKEN };
  for (const header of [undefined, "Bearer wrong"]) {
    const response = await authorize(request(header), env);
    assert.equal(response.status, 401);
    assert.equal(response.headers.get("cache-control"), "no-store");
    assert.ok(!(await response.text()).includes(TOKEN));
  }
  assert.equal(await authorize(request(`Bearer ${TOKEN}`), env), null);
  const exact = "y".repeat(32);
  assert.equal(await authorize(request(`Bearer ${exact}`), { CODE_RESEARCH_TOKEN: exact }), null);
});
