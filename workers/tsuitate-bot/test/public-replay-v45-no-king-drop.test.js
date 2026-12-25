import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view only, reconstructed from a finished public replay at ply 79. All
 * five king responses are already confirmed same-turn fouls, so the final
 * response has no king candidate left. v44 spends the last attempt on the
 * speculative move 5g6h; v45 keeps evidence captures ahead but orders the
 * remaining drop interpositions before that probe. Hidden-piece truth and the
 * later foul result are not inputs.
 */
const terminalState = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 79,
  pieces: [
    { square: "1g", role: "P" },
    { square: "1i", role: "L" },
    { square: "2g", role: "P" },
    { square: "4g", role: "P" },
    { square: "5d", role: "P" },
    { square: "5g", role: "S" },
    { square: "6e", role: "G" },
    { square: "6g", role: "N" },
    { square: "7i", role: "K" },
    { square: "8g", role: "P" },
    { square: "9g", role: "P" },
    { square: "9i", role: "L" },
  ],
  hand: { P: 5, G: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "5i", age: 0 },
    { square: "7g", age: 5 },
    { square: "5a", age: 6 },
    { square: "2h", age: 16 },
    { square: "3g", age: 17 },
    { square: "5c", age: 25 },
    { square: "5b", age: 30 },
  ],
};

const recentMoves = [
  "6i5h", "5g5f", "5h5g", "4i5h", "5f5e", "5e5d", "5d5c+", "P*5e",
  "5c5b", "5g4f", "6g6f", "4f4e", "4e5d", "5d5c", "7i6h", "6h5g",
  "5h6g", "6g5f", "3i4h", "6f6e", "2i3g", "4h3g", "N*5h", "5h6f",
  "5i4i", "4i5i", "5i6i", "6f5d", "5e5d", "5f6e", "G*5i", "8i7g",
  "R*5a", "N*6g", "8h7g", "7g5i", "5i7g", "7g5i", "6i7i",
];
const exhaustedKingProbes = ["7i8i", "7i8h", "7i6i", "7i7h", "7i6h"];
const pastFoulMoves = ["5i6i", "5g6h", "5i6h", "6i5h"];

test("v45 orders a final drop interposition before a speculative move when no king response remains", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(terminalState, {
    profile,
    seed: "fixture:terminal",
    recentMoves,
    forbiddenMoves: [...exhaustedKingProbes],
    foulMoves: [...exhaustedKingProbes],
    pastFoulMoves,
  });
  assert.equal(choice.usi, "P*6i");
  assert.notEqual(choice.usi, "5g6h");
  assert.equal(choice.features.drop, 1);
});
