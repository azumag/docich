import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1a", "L"], ["1c", "P"], ["2a", "N"], ["2b", "B"], ["2c", "P"],
  ["3b", "K"], ["3c", "P"], ["4i", "+R"], ["5d", "G"], ["5e", "P"],
  ["6b", "S"], ["6d", "P"], ["7c", "P"], ["8a", "N"], ["8b", "R"],
  ["8c", "P"], ["9a", "L"], ["9c", "P"],
].map(([square, role]) => ({ square, role }));
const recentMoves = [
  "6a5b", "5c5d", "4a4b", "5d5e", "5b5c", "5e5f", "5f5g+", "P*5e",
  "6c6d", "4b5c", "3a4b", "4b4c", "5c4c", "R*5i", "5i4i+", "G*5b",
  "5b4c", "P*4a", "4c5d", "7a6b", "4a4b", "5a4a", "4a3a", "3a3b",
];
function state(rayEvidenceAge, destinationEvidenceAge = 0) {
  return {
    ruleset: "tsuitate-9x9",
    color: "w",
    turn: "w",
    moveNumber: 50,
    pieces,
    hand: { P: 2, G: 1 },
    inCheck: true,
    opponentInCheck: false,
    attemptBudget: 7,
    knownEnemies: [
      { square: "4b", age: destinationEvidenceAge },
      { square: "4c", age: rayEvidenceAge },
      { square: "5c", age: 15 },
      { square: "5g", age: 17 },
    ],
  };
}

test("v37 crosses an older check-time ray only toward strictly fresher evidence", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  for (const age of [3, 4]) {
    const choice = chooseMove(state(age, 0), { profile, seed: "fixture:50", recentMoves });
    assert.equal(choice.usi, "4i4b");
  }
});

test("v37 still stops at evidence that is not older than the destination evidence", () => {
  for (const age of [3, 4]) {
    const choice = chooseMove(state(age, 4), { profile, seed: "fixture:50", recentMoves });
    assert.notEqual(choice.usi, "4i4b");
    assert.equal(choice.usi, "4i4c");
  }
});

test("v37 limits the fresher-evidence crossing to public check situations", () => {
  for (const age of [3, 4]) {
    const unchecked = { ...state(age, 0), inCheck: false };
    const choice = chooseMove(unchecked, { profile, seed: "fixture:50", recentMoves });
    assert.notEqual(choice.usi, "4i4b");
  }
});
