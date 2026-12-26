import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

const terminalState = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 125,
  pieces: [
    { square: "1f", role: "P" },
    { square: "1g", role: "N" },
    { square: "1i", role: "L" },
    { square: "2g", role: "P" },
    { square: "3g", role: "P" },
    { square: "3i", role: "R" },
    { square: "4g", role: "P" },
    { square: "5g", role: "K" },
    { square: "6g", role: "P" },
    { square: "7g", role: "P" },
    { square: "9g", role: "P" },
    { square: "9i", role: "L" },
  ],
  hand: { P: 2, S: 1, B: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "5h", age: 0 },
    { square: "5i", age: 1 },
    { square: "6i", age: 5 },
    { square: "7i", age: 10 },
    { square: "7h", age: 14 },
    { square: "6e", age: 23 },
    { square: "5b", age: 25 },
    { square: "8i", age: 26 },
    { square: "8g", age: 27 },
    { square: "6c", age: 36 },
    { square: "5d", age: 39 },
    { square: "5e", age: 42 },
    { square: "4d", age: 44 },
    { square: "5c", age: 54 },
  ],
};

const recentMoves = ["4i5h", "5g5f", "5f5e", "5e5d", "5d5c+", "P*5f", "5h5g", "6i5h", "5g6f", "6f5e", "7i6h", "6h5g", "5g4f", "3i4h", "4h5g", "6g6f", "6f6e", "5e4d", "4f5e", "5f5e", "S*4i", "P*5d", "5h5g", "4g4f", "6e6d", "6d6c+", "P*6i", "4i4h", "4h4g", "4g5f", "P*5h", "5h5g", "4f4e", "4e4d", "1g1f", "4d4c+", "4c5b", "R*4i", "5f6e", "P*4g", "6i6h", "6h6g", "2i1g", "2h5h", "N*6i", "6i5g", "5i6i", "5h7h", "6i7h", "8h7i", "4i7i", "N*5i", "7h7i", "7i6i", "6i5h", "B*4i", "R*6i", "5h6i", "6i5h", "R*3i", "5h5g", "4i5h"];
const pastFoulMoves = ["P*5b", "5h6h", "5h4h", "5i4h", "5h6h", "7h8i", "5h6i", "5h4h", "5h6h"];

test("v44 prefers an equally covered sheltered king over an exposed evidence capture on the final attempt", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(terminalState, {
    profile,
    seed: "fixture:v44-sheltered-final-evidence",
    recentMoves,
    pastFoulMoves,
  });
  assert.equal(choice.usi, "5g4f");
  assert.notEqual(choice.usi, "5g5h");
  assert.equal(choice.features.kingMove, 1);
});
