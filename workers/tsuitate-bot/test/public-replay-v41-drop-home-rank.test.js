import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view distilled from a public replay turn. Both S*3e and S*7i were legal
 * drops, and the actual replay used S*3e. v41 does not make drops more or less
 * likely; when the ordinary selector has already chosen a drop, the slightly
 * stronger home-rank ordering prefers the home-side silver drop. The exact
 * replay move list is included because repeat ordering is part of the public
 * observation available at the start of the turn.
 */
const dropHomeRank = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 51,
  pieces: [
    { square: "1g", role: "P" },
    { square: "1h", role: "R" },
    { square: "1i", role: "L" },
    { square: "2g", role: "P" },
    { square: "2i", role: "N" },
    { square: "3g", role: "P" },
    { square: "3i", role: "S" },
    { square: "4c", role: "+S" },
    { square: "4g", role: "P" },
    { square: "5f", role: "P" },
    { square: "5h", role: "G" },
    { square: "5i", role: "K" },
    { square: "6e", role: "P" },
    { square: "6f", role: "G" },
    { square: "7g", role: "P" },
    { square: "8g", role: "P" },
    { square: "8i", role: "N" },
    { square: "9g", role: "P" },
    { square: "9i", role: "L" },
  ],
  hand: { P: 3, S: 1 },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 4,
  knownEnemies: [
    { square: "8h", age: 1 },
    { square: "7h", age: 5 },
    { square: "4i", age: 8 },
    { square: "6h", age: 9 },
    { square: "5b", age: 14 },
    { square: "6i", age: 17 },
    { square: "6g", age: 18 },
  ],
};

const recentMoves = [
  "4i5h", "5g5f", "5f5e", "5e5d", "5d5c+", "P*5f", "5h6g", "P*6e",
  "5i6i", "R*5i", "5c5b", "5i5h", "7i6h", "5h5g", "6i5i", "5g5h",
  "5h6h", "G*5g", "6h5h", "5g5h", "G*6f", "S*4e", "2h1h", "4e5d", "5d4c+",
];

const pastFoulMoves = ["5g5h", "6i7i", "6i7h", "6h7i", "G*4i", "G*7h"];

test("v41 orders an already-selected drop toward the home side", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(dropHomeRank, {
    profile,
    seed: "fixture:v41-drop-home-rank",
    recentMoves,
    pastFoulMoves,
  });
  assert.equal(choice.usi, "S*7i");
  assert.notEqual(choice.usi, "S*3e");
  assert.equal(choice.features.drop, 1);
});
