import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1a", "L"], ["1c", "P"], ["2b", "B"], ["2c", "P"], ["3a", "S"],
  ["4e", "P"], ["5a", "K"], ["5b", "S"], ["5d", "B"], ["5h", "+P"],
  ["5i", "+P"], ["6c", "P"], ["7a", "S"], ["7c", "P"], ["8a", "N"],
  ["8b", "R"], ["8c", "P"], ["9a", "L"], ["9c", "P"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 48. The
 * bishop ray 5d8g+ had already been rejected on two earlier own turns. v26 had
 * no cross-turn memory and probed it again; v27 keeps only the public foul USI
 * strings, requires two earlier failures of the same path, and applies a small
 * score penalty rather than forbidding the move. The first two failures remain
 * necessary evidence, so zero or one remembered foul does not reorder it.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 48,
  pieces,
  hand: {},
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 8,
  knownEnemies: [
    { square: "3g", age: 2 },
    { square: "3c", age: 6 },
    { square: "5e", age: 7 },
    { square: "4c", age: 13 },
  ],
};
const recentMoves = ["4c4d", "4d5e", "5d5e", "S*5b", "2a3c", "B*5d", "3c2e", "2e3g+", "P*5g", "5g5h+"];

test("v27 penalizes a ray only after two earlier fouls on the same path", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v28");
  for (const pastFoulMoves of [[], ["5d8g+"]]) {
    const choice = chooseMove(state, { profile, seed: "fixture:48", recentMoves, pastFoulMoves });
    assert.equal(choice.usi, "5d8g+");
  }
  const choice = chooseMove(state, {
    profile,
    seed: "fixture:48",
    recentMoves,
    pastFoulMoves: ["5d8g+", "5d8g+"],
  });
  assert.equal(choice.usi, "5b5c");
  assert.notEqual(choice.usi.replace(/\+$/, ""), "5d8g");
});
