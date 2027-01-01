import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

const terminalState = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 75,
  pieces: [
    { square: "1g", role: "P" },
    { square: "1i", role: "L" },
    { square: "2g", role: "P" },
    { square: "2i", role: "N" },
    { square: "3g", role: "P" },
    { square: "4e", role: "P" },
    { square: "5e", role: "N" },
    { square: "5f", role: "P" },
    { square: "6e", role: "P" },
    { square: "7g", role: "G" },
    { square: "9g", role: "P" },
    { square: "9h", role: "K" },
    { square: "9i", role: "L" },
  ],
  hand: { P: 2, S: 1, N: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "8g", age: 12 },
    { square: "4b", age: 15 },
    { square: "6b", age: 19 },
    { square: "2h", age: 21 },
    { square: "3i", age: 22 },
    { square: "5g", age: 23 },
    { square: "5b", age: 28 },
  ],
};

const recentMoves = [
  "5g5f", "4i5h", "5f5e", "5e5d", "5d5c+", "P*5f", "5h5g", "6i5h",
  "5c5b", "5g6f", "6f5e", "7i6h", "6h5g", "5h5g", "N*5h", "5h6f",
  "6f5d", "5d6b+", "G*5h", "5e6d", "6d5c", "5c4b", "6g6f", "4g4f",
  "6f6e", "4f4e", "8i7g", "8h7g", "5h6h", "5i6i", "6i7i", "N*5i",
  "7i8i", "8i9h", "5i4g", "4g5e", "6h7g",
];
const optionsFor = (foulMoves) => ({
  profile,
  seed: "fixture:v51-shared-evidence-king",
  recentMoves,
  forbiddenMoves: [...foulMoves],
  foulMoves: [...foulMoves],
  pastFoulMoves: [],
});

test("v51 uses a stale strongest evidence origin for a first final king response", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v53");
  const penultimate = chooseMove({ ...terminalState, attemptBudget: 2 }, optionsFor([]));
  assert.equal(penultimate.usi, "7g8g");
  const finalDecision = chooseMove(terminalState, optionsFor([]));
  assert.equal(finalDecision.usi, "9h8g");
  const afterSameTurnFoul = chooseMove(terminalState, optionsFor(["9h8i"]));
  assert.equal(afterSameTurnFoul.usi, "7g8g");
});
