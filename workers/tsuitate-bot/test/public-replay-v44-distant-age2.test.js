import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 78,
  pieces: [
    { square: "1a", role: "L" },
    { square: "1c", role: "P" },
    { square: "3c", role: "P" },
    { square: "5a", role: "B" },
    { square: "5d", role: "P" },
    { square: "5i", role: "S" },
    { square: "6c", role: "P" },
    { square: "7c", role: "P" },
    { square: "8a", role: "N" },
    { square: "8b", role: "K" },
    { square: "8c", role: "P" },
    { square: "9a", role: "L" },
    { square: "9c", role: "P" },
  ],
  hand: { P: 4, S: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 3,
  knownEnemies: [
    { square: "5b", age: 2 },
    { square: "4b", age: 8 },
    { square: "6f", age: 13 },
    { square: "4c", age: 16 },
    { square: "5h", age: 17 },
    { square: "4f", age: 24 },
    { square: "2a", age: 25 },
    { square: "2b", age: 26 },
    { square: "2c", age: 27 },
    { square: "5g", age: 33 },
  ],
};

const recentMoves = ["6a5b", "5c5d", "5d5e", "5e5f", "5f5g+", "P*5d", "5b5c", "4a5b", "7a6b", "4c4d", "5b4c", "3a4b", "4d4e", "4e4f", "S*5f", "5f4g+", "4g4f", "P*4a", "4f5g", "4b4c", "5g5h", "5c6d", "6d5e", "6b5c", "5e6f", "4a4b", "5a4a", "4a5a", "5c4b", "R*5b", "5b4b", "5a6a", "B*5a", "4b5b", "8b5b", "S*5i", "6a7a", "7a8b"];
const pastFoulMoves = ["8b5b", "4b5b", "8b6b", "4b6b", "5a4a", "5a6b", "S*4a", "6a5b"];

test("v44 uses distant age-2 evidence for path-safe check responses", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(state, {
    profile,
    seed: "fixture:v44-age2-pathsafe",
    recentMoves,
    pastFoulMoves,
  });
  assert.equal(choice.usi, "8b9b");
  assert.notEqual(choice.usi, "9a9b");
  assert.equal(choice.features.kingMove, 1);
});
