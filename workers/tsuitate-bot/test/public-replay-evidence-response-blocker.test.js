import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1b", "L"], ["1c", "P"], ["2a", "N"], ["2b", "B"], ["3c", "P"],
  ["4e", "P"], ["5a", "K"], ["5e", "P"], ["6b", "S"], ["6d", "P"],
  ["7c", "P"], ["8a", "N"], ["8b", "R"], ["8c", "P"], ["9a", "L"], ["9c", "P"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 40. The
 * checked king on 5a has capture evidence on 5b, between the king and 5c on
 * the checking file. v26 treated that intervening square as empty inside
 * check-response geometry even though candidate generation treats evidence as
 * occupied, and first tried the non-king capture 6b5c. v27 uses the same
 * occupancy in both places and starts with the accepted king move 5a6a.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 40,
  pieces,
  hand: { P: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    { square: "5c", age: 1 },
    { square: "5h", age: 8 },
    { square: "5d", age: 9 },
    { square: "5g", age: 12 },
    { square: "5b", age: 13 },
    { square: "2c", age: 16 },
  ],
};

test("v27 keeps capture-evidence occupancy consistent in check responses", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v27");
  const choice = chooseMove(state, { profile, seed: "fixture:40" });
  assert.equal(choice.usi, "5a6a");
  assert.equal(choice.features.kingMove, 1);
  assert.notEqual(choice.usi, "6b5c");
});
