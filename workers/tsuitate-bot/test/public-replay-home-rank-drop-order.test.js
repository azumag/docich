import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2h", "R"], ["2i", "N"],
  ["3g", "P"], ["3i", "S"], ["4g", "P"], ["5d", "G"], ["5e", "P"],
  ["5g", "G"], ["5i", "K"], ["6g", "P"], ["7g", "P"], ["8h", "B"],
  ["8i", "N"], ["9g", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 29,
  pieces,
  hand: { P: 2, R: 1 },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    { square: "5c", age: 6 },
    { square: "8g", age: 10 },
  ],
};

const recentMoves = [
  "4i5h", "5g5f", "5h5g", "6i5h", "5f5e", "5e5d", "5d5c+",
  "P*5e", "5g4f", "7i6h", "6h5g", "4f4e", "5h5g", "4e5d",
];

test("v33 orders an already-selected non-check drop toward the home side", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(state, {
    profile,
    seed: "fixture:drop-order",
    recentMoves,
    pastFoulMoves: [],
  });
  assert.equal(choice.usi, "R*4i");
  assert.notEqual(choice.usi, "R*5b");
  assert.equal(choice.features.drop, 1);
});
