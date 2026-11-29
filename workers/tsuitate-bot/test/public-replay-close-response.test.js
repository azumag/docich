import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view only: a gote king on 5i, a gold on 5h and one pawn in hand while in
 * check, on the final attempt (responses only). v16 moved the gold to 4g/6g
 * (two squares from the king); v17 prefers 4h/6h, right next to the king,
 * which is the more likely block of a hidden checker.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 20,
  pieces: [{ square: "5i", role: "K" }, { square: "5h", role: "G" }],
  hand: { P: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [],
};

test("v17 prefers a response next to the king over a farther block", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v17");
  const choice = chooseMove(state, { profile, seed: "fixture:20" });
  assert.equal(choice.usi, "5h4h");
  assert.notEqual(choice.usi, "5h4g");
  assert.equal(choice.features.kingMove, 0);
  const other = chooseMove(state, { profile, seed: "public-close" });
  assert.equal(other.usi, "5h6h");
  assert.notEqual(other.usi, "5h6g");
});

test("the close preference does not displace evidence responses", () => {
  const evidenced = { ...state, knownEnemies: [{ square: "4g", age: 0 }] };
  const choice = chooseMove(evidenced, { profile, seed: "fixture:20" });
  assert.equal(choice.usi, "5h4g", "a fresh evidence capture stays first");
});
