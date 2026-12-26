import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2h", "P"], ["2i", "N"], ["3g", "P"],
  ["4f", "G"], ["4g", "P"], ["5h", "P"], ["6f", "P"], ["6h", "K"],
  ["7g", "P"], ["7i", "S"], ["8g", "P"], ["8h", "B"], ["8i", "N"],
  ["9g", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

// Own-view only, reconstructed from a finished public replay at ply 53. At
// this point the gold on 4f is the only own piece on the long diagonal behind
// the king on 6h. Moving it sideways opens three still-hidden tail squares
// (3e, 2d, 1c); the fixture does not use the later foul result as an input.
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 53,
  pieces,
  hand: {},
  inCheck: false,
  opponentInCheck: false,
  knownEnemies: [
    { square: "6d", age: 2 }, { square: "5e", age: 3 },
    { square: "4c", age: 10 }, { square: "2g", age: 13 },
    { square: "5b", age: 16 },
  ],
};
const recentMoves = [
  "4i5h", "3i4h", "5g5f", "4h5g", "5f5e", "5e5d", "5d5c+",
  "P*5e", "6i7h", "5c5b", "5g6f", "5h5g", "2h2g", "6f6e",
  "6e5d", "5d4c+", "5g4f", "6g6f", "5i6h", "7h6g", "6g5f",
  "5f6e", "6e6d", "P*5i", "5i5h", "P*2h",
];
const options = {
  profile,
  seed: "fixture:late-vacated-ray",
  recentMoves,
  forbiddenMoves: [],
  foulMoves: [],
  pastFoulMoves: [],
};

test("v34 demotes a low-budget move that opens a long hidden king ray", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove({ ...state, attemptBudget: 1 }, options);
  assert.equal(choice.usi, "3g3f");
  assert.notEqual(choice.usi, "4f5e");
});

test("v36 also demotes the vacated-ray move outside the low-budget endgame", () => {
  const choice = chooseMove({ ...state, attemptBudget: 3 }, options);
  assert.equal(choice.usi, "3g3f");
});
