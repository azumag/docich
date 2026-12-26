import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2i", "N"], ["3g", "P"],
  ["3i", "N"], ["4g", "P"], ["5d", "G"], ["5h", "P"], ["5i", "K"],
  ["6g", "S"], ["6i", "P"], ["8g", "P"], ["8h", "B"], ["9g", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 71. The
 * sente king is in check immediately after evidence appeared on 4h. Both v26
 * and v27 first probe 5i4h; after that foul is observed, v26 still spends the
 * next attempt on 5i4i. v27 weights the exact fresh enemy square in escape
 * exposure and chooses the accepted 5i6h instead. Only the same-turn foul is
 * supplied as feedback.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 71,
  pieces,
  hand: { P: 3 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 9,
  knownEnemies: [
    { square: "4h", age: 0 },
    { square: "4e", age: 1 },
    { square: "5b", age: 7 },
    { square: "6e", age: 10 },
    { square: "5c", age: 11 },
    { square: "5e", age: 14 },
    { square: "7g", age: 20 },
  ],
};

test("v27 uses fresh capture evidence when ordering king escapes", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const first = chooseMove(state, { profile, seed: "fixture:71" });
  assert.equal(first.usi, "5i4h");
  const second = chooseMove({ ...state, attemptBudget: 8 }, {
    profile,
    seed: "fixture:71",
    forbiddenMoves: [first.usi],
    foulMoves: [first.usi],
  });
  assert.equal(second.usi, "5i6h");
  assert.notEqual(second.usi, "5i4i");
});
