import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2h", "R"], ["2i", "N"],
  ["3g", "P"], ["4e", "P"], ["4g", "S"], ["4i", "N"], ["5a", "+S"],
  ["5e", "P"], ["6g", "P"], ["7f", "P"], ["7h", "K"], ["8g", "P"],
  ["9g", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 65. The
 * one-turn-old evidence on 5i is visible information at the start of the turn.
 * v30 probes 7h8i first and fouls; v31 weights that recent evidence in escape
 * exposure and chooses the accepted 7h8h. No hidden board or future foul is used.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 65,
  pieces,
  hand: { P: 1, B: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 3,
  knownEnemies: [
    { square: "5i", age: 1 },
    { square: "7g", age: 6 },
    { square: "5g", age: 10 },
    { square: "5c", age: 15 },
    { square: "5b", age: 23 },
  ],
};

test("v31 uses one-turn-old capture evidence when ordering king escapes", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(state, { profile, seed: "fixture:65", recentMoves: [], pastFoulMoves: [] });
  assert.equal(choice.usi, "7h8h");
  assert.notEqual(choice.usi, "7h8i");
  assert.equal(choice.features.kingMove, 1);
});
