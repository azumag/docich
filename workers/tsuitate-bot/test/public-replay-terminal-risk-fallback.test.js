import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

function pieces(rows) {
  return rows.map(([square, role]) => ({ square, role }));
}

/**
 * Own-view only, reconstructed from a finished public replay at ply 72. The
 * first king probe is already a confirmed foul; hidden-piece truth and the
 * future foul sequence are not inputs. v31 uses the same profile ordering for
 * every final fallback king and probes 6b5c; v32 orders the low-exposure
 * fallback pool by the same capture-evidence/exposure/hypothesis-risk rule as
 * ordinary king escapes and chooses the accepted 6b6a.
 */
const lowExposureState = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 72,
  pieces: pieces([
    ["1a", "L"], ["1c", "P"], ["3c", "P"], ["5b", "P"], ["5f", "N"],
    ["6b", "K"], ["6e", "P"], ["7c", "P"], ["8a", "N"], ["8c", "P"],
    ["9a", "L"], ["9c", "P"],
  ]),
  hand: { P: 3, R: 1, G: 1, B: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "5a", age: 4 }, { square: "5e", age: 6 },
    { square: "5d", age: 10 }, { square: "4f", age: 11 },
    { square: "2a", age: 20 }, { square: "2b", age: 21 },
    { square: "2c", age: 23 }, { square: "5g", age: 30 },
  ],
};
const lowExposureOptions = {
  profile,
  seed: "fixture:terminal",
  recentMoves: [
    "4a5b", "5c5d", "5d5e", "5e5f", "5f5g+", "P*5d", "5b5c", "6a5b",
    "6c6d", "6d6e", "4c4d", "7a6b", "5b4c", "3a2b", "5c6d", "5a4b",
    "6b5c", "4c5d", "P*5a", "6d5d", "5a5b", "4d4e", "5c5d", "4e4f",
    "S*5a", "4b5c", "5c5d", "5d6c", "6c6b", "N*5f", "6b6a", "6a5a",
    "5a6a", "8b6b", "6a6b",
  ],
  forbiddenMoves: ["6b5a"],
  foulMoves: ["6b5a"],
  pastFoulMoves: ["5a6a", "4b4a", "4b3a", "4b3b", "6c7b", "5a6b", "N*5e", "6a5a"],
};

/**
 * Own-view only, reconstructed from another finished public replay at ply 50.
 * Every fallback king is far above the exposure limit, so v32 keeps the v31
 * profile-order fallback instead of letting the risk ordering probe 5b6a. v37
 * still keeps the final fallback within the king pool; pruning impossible
 * enemy-king hypotheses changes the adjusted ordering to 5b6b.
 */
const highExposureState = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 50,
  pieces: pieces([
    ["1a", "L"], ["1c", "P"], ["2a", "N"], ["3c", "P"], ["4d", "P"],
    ["5b", "K"], ["5d", "R"], ["5e", "S"], ["5i", "G"], ["6c", "P"],
    ["7c", "P"], ["8a", "N"], ["8c", "P"], ["9a", "L"], ["9c", "P"],
  ]),
  hand: { P: 3, B: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "6a", age: 1 }, { square: "4b", age: 1 },
    { square: "4a", age: 1 }, { square: "6b", age: 1 },
    { square: "7a", age: 1 }, { square: "3a", age: 1 },
    { square: "5c", age: 1 }, { square: "5g", age: 8 },
    { square: "5h", age: 15 }, { square: "2b", age: 17 },
    { square: "2c", age: 21 },
  ],
};
const highExposureOptions = {
  profile,
  seed: "fixture:terminal",
  recentMoves: [
    "4a5b", "5c5d", "5b5c", "5d5e", "6a5b", "3a2b", "5e5f", "5f5g+",
    "P*5h", "P*5e", "5c4d", "4d4e", "4e5f", "R*5d", "8b5b", "5f5g",
    "4c4d", "7a6b", "6b5c", "5c6d", "6d5e", "5b5d", "G*5i", "5a5b",
  ],
  forbiddenMoves: ["5d5c"],
  foulMoves: ["5d5c"],
  pastFoulMoves: ["5a4a"],
};

test("v32 risk-orders low-exposure final fallback king candidates", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(lowExposureState, lowExposureOptions);
  assert.equal(choice.usi, "6b6a");
  assert.notEqual(choice.usi, "6b5c");
  assert.equal(choice.features.kingMove, 1);
});

test("v37 keeps highly exposed final fallback choices within the king pool", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(highExposureState, highExposureOptions);
  assert.equal(choice.usi, "5b6b");
  assert.notEqual(choice.usi, "5b6a");
  assert.equal(choice.features.kingMove, 1);
});
