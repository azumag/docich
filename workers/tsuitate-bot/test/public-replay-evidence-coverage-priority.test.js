import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1a", "L"], ["1c", "P"], ["2a", "N"], ["3c", "P"], ["4c", "P"],
  ["5b", "P"], ["5e", "G"], ["6a", "K"], ["6c", "P"], ["7c", "P"],
  ["8a", "N"], ["8b", "R"], ["8c", "P"], ["9a", "L"], ["9c", "P"],
].map(([square, role]) => ({ square, role }));

const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 48,
  pieces,
  hand: {},
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    { square: "5c", age: 1 },
    { square: "4h", age: 2 },
    { square: "5h", age: 10 },
    { square: "5f", age: 14 },
    { square: "5g", age: 15 },
    { square: "2b", age: 16 },
    { square: "2c", age: 20 },
  ],
};

test("v30 does not force a low-coverage capture-evidence response ahead of other responses", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(state, { profile, seed: "fixture:48", recentMoves: [], pastFoulMoves: [] });
  assert.equal(choice.usi, "8b6b");
  assert.notEqual(choice.usi, "5b5c");
  assert.equal(choice.features.kingMove, 0);
});
