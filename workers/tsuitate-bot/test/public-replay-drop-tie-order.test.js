import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1a", "L"], ["1c", "P"], ["2c", "P"], ["3a", "S"], ["4c", "P"],
  ["4i", "+N"], ["5a", "K"], ["5b", "G"], ["5e", "P"], ["5g", "G"],
  ["5i", "+P"], ["6c", "P"], ["7a", "S"], ["7c", "P"], ["8a", "N"],
  ["8b", "R"], ["8c", "P"], ["9b", "L"], ["9c", "P"],
].map(([square, role]) => ({ square, role }));

const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 42,
  pieces,
  hand: { P: 2 },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 9,
  knownEnemies: [
    { square: "7g", age: 3 },
    { square: "5d", age: 4 },
    { square: "3c", age: 8 },
  ],
};

const recentMoves = [
  "6a5b", "5c5d", "5d5e", "5e5f", "5f5g+", "P*5d", "5b5c",
  "9a9b", "5g5h", "4a5b", "5h5i", "2a3c", "2b3c", "N*5g",
  "5c5d", "5g4i+", "3c7g+", "G*5f", "5f5g", "P*5e",
];

test("v25 breaks an all-drop tie toward the home-side square", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v25");
  const choice = chooseMove(state, {
    profile,
    seed: "UJnLMoHoJICP:42",
    recentMoves,
  });
  assert.equal(choice.usi, "P*3d");
  assert.notEqual(choice.usi, "P*3e");
  assert.notEqual(choice.usi, "P*3h");
  assert.equal(choice.features.drop, 1);
});
