import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

const age2Terminal = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 125,
  pieces: [
    { square: "1g", role: "P" },
    { square: "1i", role: "L" },
    { square: "2g", role: "P" },
    { square: "2h", role: "K" },
    { square: "3g", role: "N" },
    { square: "3i", role: "N" },
    { square: "4e", role: "P" },
    { square: "5i", role: "G" },
    { square: "6e", role: "P" },
    { square: "6i", role: "B" },
    { square: "7e", role: "P" },
    { square: "9g", role: "P" },
    { square: "9i", role: "L" },
  ],
  hand: { P: 5, G: 2, R: 1, S: 1, N: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "3h", age: 2 },
    { square: "6h", age: 11 },
    { square: "5g", age: 13 },
    { square: "5h", age: 18 },
    { square: "8g", age: 27 },
    { square: "7g", age: 31 },
    { square: "4h", age: 36 },
    { square: "5e", age: 41 },
    { square: "4c", age: 43 },
    { square: "5b", age: 53 },
  ],
};

const recentMoves = [
  "6i5h", "5g5f", "5h5g", "4i5h", "5f5e", "5e5d", "5d5c+", "P*5e",
  "5c5b", "7i6h", "4g4f", "6h5g", "4f4e", "5h5g", "5i6h", "N*5i",
  "5i4g", "4g3e", "3e4c+", "5g4f", "4f5e", "B*5i", "P*5h", "6h7h",
  "6g6f", "3i4h", "5i4h", "8i7g", "S*4i", "8h7g", "4h5g", "7h7i",
  "P*7e", "4i4h", "6f6e", "4h4g", "7i6i", "2i3g", "B*4i", "5h5g",
  "6i5i", "2h6h", "G*3i", "6h5h", "4g5h", "5h6i", "6i5h", "5h5g",
  "B*6i", "G*7i", "7i6h", "5i4h", "4h3h", "3h2i", "2i1h", "3i2h",
  "1h2h", "4i3h", "G*5i", "N*3i", "2h3h", "3h2h",
];

const pastFoulMoves = ["7h7g", "7i8i", "4g5h", "2h4h", "6i5h", "5i6h", "6i4g", "3i2h", "1h2i"];

test("v42 lets adjacent age-2 evidence inform the final king fallback", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(age2Terminal, {
    profile,
    seed: "fixture:v42-age2-terminal",
    recentMoves,
    pastFoulMoves,
  });
  assert.equal(choice.usi, "2h1h");
  assert.notEqual(choice.usi, "1i1h");
});
