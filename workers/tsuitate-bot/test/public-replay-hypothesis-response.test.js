import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1a", "L"], ["1c", "P"], ["2c", "P"], ["3a", "S"], ["3c", "B"],
  ["4a", "K"], ["4c", "P"], ["4h", "+N"], ["5e", "P"], ["5g", "+N"],
  ["7c", "P"], ["8a", "N"], ["8c", "R"], ["9a", "L"], ["9c", "P"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 68. The
 * gote king on 4a is in check; the checker itself is hidden. v18 probed four
 * king escapes first and all four were fouls. v19 uses weighted single-checker
 * hypotheses (adjacent checkers are more plausible, and capture evidence is
 * only evidence) to try the silver move 3a4b first. In the public game that
 * move was accepted. No opponent piece or future foul result is supplied.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 68,
  pieces,
  hand: { P: 3, S: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    { square: "6d", age: 2 },
    { square: "5c", age: 9 },
    { square: "5i", age: 10 },
    { square: "5h", age: 11 },
    { square: "6i", age: 15 },
  ],
};

test("v19 tries a high-coverage adjacent response before speculative king escapes", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v35");
  const choice = chooseMove(state, { profile, seed: "fixture:68" });
  assert.equal(choice.usi, "3a4b");
  assert.notEqual(choice.usi, "4a3b");
  assert.equal(choice.features.kingMove, 0);
});

test("the hypothesis probe is available with three attempts but not two before a king failure", () => {
  const three = chooseMove({ ...state, attemptBudget: 3 }, { profile, seed: "fixture:68" });
  assert.equal(three.usi, "3a4b");
  assert.equal(three.features.kingMove, 0);
  const two = chooseMove({ ...state, attemptBudget: 2 }, { profile, seed: "fixture:68" });
  assert.equal(two.usi, "4a3b");
  assert.equal(two.features.kingMove, 1);
});
