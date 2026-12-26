import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1a", "L"], ["1c", "P"], ["2a", "N"], ["2b", "B"], ["3a", "S"],
  ["3c", "P"], ["4d", "P"], ["5a", "K"], ["5g", "P"], ["6c", "P"],
  ["7c", "P"], ["8a", "N"], ["8b", "R"], ["8c", "P"], ["9a", "L"], ["9c", "P"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 30. The
 * unchecked-side king on 5a is in check immediately after an own piece on 5c
 * was captured. That age-0 evidence is two squares away on the same file. v26
 * ignored distant checker hypotheses and probed 5a4a/3a4b before the rook
 * block; v27 keeps the exact capture square in the distant ray hypotheses and
 * chooses 8b5b first. No opponent piece or future foul result is supplied.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 30,
  pieces,
  hand: { P: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    { square: "5c", age: 0 },
    { square: "5e", age: 3 },
    { square: "2c", age: 11 },
  ],
};

test("v27 uses exact fresh evidence in a distant ray-check hypothesis", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(state, { profile, seed: "fixture:30" });
  assert.equal(choice.usi, "8b5b");
  assert.equal(choice.features.kingMove, 0);
});

test("the distant hypothesis remains disabled once the evidence is stale", () => {
  const older = {
    ...state,
    knownEnemies: state.knownEnemies.map((item) => item.square === "5c" ? { ...item, age: 1 } : item),
  };
  const choice = chooseMove(older, { profile, seed: "fixture:30" });
  assert.equal(choice.usi, "5a4a");
  assert.equal(choice.features.kingMove, 1);
});
