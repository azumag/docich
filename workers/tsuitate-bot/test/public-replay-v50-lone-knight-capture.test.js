import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view only, reconstructed from a finished public replay at ply 76.
 * The king is on the edge, so only one knight origin can give check. Both
 * king responses and five other responses are confirmed same-turn fouls.
 * Hidden-piece truth and the later accepted result are not inputs.
 */
const terminalState = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 76,
  pieces: [
    { square: "1a", role: "L" },
    { square: "1c", role: "P" },
    { square: "2c", role: "P" },
    { square: "3a", role: "S" },
    { square: "3h", role: "+P" },
    { square: "4a", role: "G" },
    { square: "4c", role: "P" },
    { square: "5i", role: "+P" },
    { square: "6d", role: "P" },
    { square: "7c", role: "N" },
    { square: "8c", role: "P" },
    { square: "9a", role: "L" },
    { square: "9b", role: "K" },
    { square: "9c", role: "P" },
  ],
  hand: { P: 2, S: 1, R: 1, B: 1, N: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "8a", age: 3 },
    { square: "6b", age: 8 },
    { square: "7g", age: 11 },
    { square: "5c", age: 12 },
    { square: "5e", age: 15 },
    { square: "4e", age: 22 },
    { square: "3c", age: 25 },
  ],
};

const recentMoves = [
  "4a5b", "5c5d", "5b5c", "5d5e", "6a5b", "5e5f", "5f5g+", "P*5e",
  "5g5h", "5h5i", "6c6d", "7a6b", "2a3c", "3c4e", "2b3c", "P*3g",
  "6b5c", "5b5c", "3g3h+", "N*4a", "8b6b", "5a6b", "3c5e", "4a5c",
  "6b7a", "5e7g+", "B*5a", "5a6b", "G*4a", "7a6b", "6b7a", "7a8b",
  "8b9b", "N*6a", "9b8a", "6a7c", "8a9b",
];
const firstFouls = ["9b8a", "9b8b", "3a4b", "4a4b", "3a3b"];
const finalFouls = [...firstFouls, "4a3b"];
const optionsFor = (foulMoves) => ({
  profile,
  seed: "fixture:v50-lone-knight",
  recentMoves,
  forbiddenMoves: [...foulMoves],
  foulMoves: [...foulMoves],
  pastFoulMoves: [],
});

test("v50 prefers the lone knight-origin capture over a final blocking drop", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v53");
  const penultimate = chooseMove({ ...terminalState, attemptBudget: 2 }, optionsFor(firstFouls));
  assert.equal(penultimate.usi, "4a3b");
  const finalDecision = chooseMove(terminalState, optionsFor(finalFouls));
  assert.equal(finalDecision.usi, "8c8d");
  assert.equal(finalDecision.features.drop, 0);
});
