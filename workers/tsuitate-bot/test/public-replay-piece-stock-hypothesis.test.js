import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2h", "R"], ["2i", "N"],
  ["3g", "P"], ["3i", "S"], ["4d", "+B"], ["4f", "P"], ["5a", "+P"],
  ["5e", "P"], ["5i", "K"], ["6g", "R"], ["7g", "P"], ["8g", "P"],
  ["8h", "B"], ["8i", "N"], ["9g", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));
const recentMoves = [
  "6i5h", "5g5f", "5h5g", "4i5h", "7i7h", "5f5e", "5e5d", "5d5c+",
  "P*5e", "5c5b", "5b5a", "4g4f", "5g6f", "6f6e", "N*5f", "5f4d",
  "B*5c", "5c4d+", "5h6g", "7h6g", "R*5g", "5g6g",
];

/**
 * Own-view only, reconstructed from a finished public replay at ply 45. The
 * bot visibly controls two bishops (8h and the horse on 4d) and two rooks
 * (2h and 6g). Since each side starts with only one of each, the surplus is
 * public proof that the opponent has no hidden bishop/horse or rook/dragon.
 * Without that stock bound the ordering probed king move 5i4i, which was an
 * into_check foul in the replay; v29 instead uses the rook response 2h5h,
 * which was accepted. The fixture contains no hidden placement or result label.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 45,
  pieces,
  hand: { P: 3 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [{ square: "6e", age: 8 }],
};

test("v29 uses exact piece-stock bounds when ordering check hypotheses", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(state, { profile, seed: "fixture:45", recentMoves, pastFoulMoves: [] });
  assert.equal(choice.usi, "2h5h");
  assert.notEqual(choice.usi, "5i4i");
  assert.equal(choice.features.kingMove, 0);
});
