import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = (rows) => rows.map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 53. Two
 * attempts remain. v36 spent the first one on a speculative close response;
 * v37 sees that the best visible king escape has low combined risk and probes
 * the king capture 5i6i first. No hidden piece or future foul is supplied.
 */
const lowRiskKingState = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 53,
  pieces: pieces([
    ["1g", "P"], ["1i", "L"], ["2g", "P"], ["3f", "P"], ["4g", "P"],
    ["4i", "N"], ["5e", "P"], ["5g", "N"], ["5h", "R"], ["5i", "K"],
    ["6e", "P"], ["7g", "P"], ["7i", "S"], ["8g", "P"], ["8h", "B"],
    ["8i", "N"], ["9g", "P"], ["9h", "L"],
  ]),
  hand: { P: 2, G: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 2,
  knownEnemies: [
    { square: "3i", age: 7 }, { square: "3g", age: 8 }, { square: "5b", age: 17 },
  ],
};
const lowRiskKingMoves = [
  "4i5h", "5g5f", "5h5g", "6i5h", "5f5e", "5e5d", "5d5c+", "P*5e",
  "5c5b", "5g4f", "6g6f", "4f5e", "P*5f", "5f5e", "3i4h", "9i9h",
  "2i3g", "4h3g", "N*4i", "P*3f", "2h5h", "6f6e", "N*6i", "6i5g",
  "5h4h", "4h5h",
];

/**
 * Own-view only, reconstructed from a finished public replay at ply 70. The
 * freshest capture evidence is 5b, while older evidence on 6b blocks the rook
 * ray in v36. v37 keeps the capture candidate 8b5b because the destination
 * evidence is strictly fresher than the crossed evidence. The hidden checker
 * and the terminal result are not inputs.
 */
const fresherEvidenceState = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 70,
  pieces: pieces([
    ["1a", "L"], ["1c", "P"], ["2a", "N"], ["2b", "B"], ["2c", "P"],
    ["3c", "P"], ["4c", "P"], ["5c", "S"], ["5e", "G"], ["6a", "K"],
    ["7a", "S"], ["7c", "P"], ["8a", "N"], ["8b", "R"], ["8c", "P"],
    ["9a", "L"], ["9c", "P"],
  ]),
  hand: {},
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 9,
  knownEnemies: [
    { square: "5b", age: 0 }, { square: "6b", age: 3 }, { square: "4b", age: 5 },
    { square: "6d", age: 11 }, { square: "6e", age: 13 }, { square: "6f", age: 14 },
    { square: "5g", age: 18 }, { square: "5d", age: 23 }, { square: "5h", age: 26 },
  ],
};
const fresherEvidenceMoves = [
  "5c5d", "4a5b", "5d5e", "5e5f", "5f5g+", "P*5d", "5b5c", "5g5h",
  "G*4a", "6a5b", "3a4b", "5c5d", "5d4d", "4d5d", "P*5f", "5f5g",
  "4b5c", "5c4d", "4d5e", "5e6f", "5d6e", "P*5e", "6c6d", "P*6a",
  "5b6c", "6c6d", "6d5e", "6a6b", "4a4b", "5a6a", "S*5a", "5a6b",
  "P*5b", "6b5c",
];

/**
 * Own-view only, reconstructed from a finished public replay at ply 76. Two
 * same-turn king probes are already confirmed fouls. v37 removes the impossible
 * enemy-king hypotheses and uses the remaining checker feedback to choose the
 * king capture 2b3b on the final attempt. Only the confirmed same-turn fouls
 * are supplied, never their hidden-board reasons or future results.
 */
const feedbackCaptureState = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 76,
  pieces: pieces([
    ["1a", "L"], ["1c", "P"], ["2b", "K"], ["2c", "P"], ["3c", "N"],
    ["4a", "R"], ["4c", "P"], ["6a", "B"], ["6b", "S"], ["6d", "P"],
    ["7c", "P"], ["8a", "N"], ["8c", "P"], ["9a", "L"], ["9c", "P"],
  ]),
  hand: { P: 2, G: 2, S: 1, N: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "4b", age: 11 }, { square: "5b", age: 16 }, { square: "5g", age: 18 },
    { square: "5e", age: 19 }, { square: "5h", age: 23 }, { square: "5d", age: 25 },
  ],
};
const feedbackCaptureMoves = [
  "6a5b", "5c5d", "5d5e", "5e5f", "5f5g+", "P*5d", "5b5c", "5g5h",
  "R*6a", "4a5b", "5c5d", "P*5f", "5f5g", "5g5h+", "G*4a", "4a5b",
  "P*5e", "8b5b", "P*5g", "6c6d", "7a6b", "5a5b", "5b5a", "5a5b",
  "5b5a", "3a4b", "5a4b", "4b3b", "3b3a", "3a2b", "6a3a", "B*6a",
  "2a3c", "3a3c", "N*4a", "4a3c", "R*4a",
];

test("v37 probes a low-risk king escape before a two-attempt hypothesis response", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(lowRiskKingState, {
    profile, seed: "fixture:53", recentMoves: lowRiskKingMoves,
  });
  assert.equal(choice.usi, "5i6i");
  assert.notEqual(choice.usi, "7i6h");
  assert.equal(choice.features.kingMove, 1);
});

test("v37 keeps a ray open toward strictly fresher check evidence", () => {
  const choice = chooseMove(fresherEvidenceState, {
    profile, seed: "fixture:70", recentMoves: fresherEvidenceMoves,
  });
  assert.equal(choice.usi, "8b5b");
  assert.notEqual(choice.usi, "6a5b");
  assert.equal(choice.features.kingMove, 0);
});

test("v37 uses king-probe feedback without impossible enemy-king hypotheses", () => {
  const fouls = ["2b1b", "2b2a"];
  const choice = chooseMove(feedbackCaptureState, {
    profile,
    seed: "fixture:76",
    recentMoves: feedbackCaptureMoves,
    forbiddenMoves: [...fouls],
    foulMoves: [...fouls],
  });
  assert.equal(choice.usi, "2b3b");
  assert.notEqual(choice.usi, "2b2a");
  assert.equal(choice.features.kingMove, 1);
});
