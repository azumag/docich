import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2h", "R"], ["2i", "N"],
  ["3g", "P"], ["3i", "S"], ["4g", "P"], ["5e", "P"], ["5h", "G"],
  ["5i", "K"], ["6e", "P"], ["7e", "G"], ["7g", "P"], ["9g", "P"],
].map(([square, role]) => ({ square, role }));
const recentMoves = [
  "4i5h", "5g5f", "5f5e", "5e5d", "5d5c+", "P*5f", "5c4b", "5h5g",
  "6i5h", "5g6f", "7i8h", "6f7e", "6g6f", "P*5e", "6f6e",
];

/**
 * Own-view only, reconstructed from a finished public replay at ply 31. v28
 * probed the king move 5i4i and it was rejected as into_check; v29's stronger
 * check-hypothesis coverage ordering instead probes 5i4h, which was accepted
 * in that replay. The fixture contains only the bot-visible pieces, capture
 * evidence, public check flag, and public own-move history.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 31,
  pieces,
  hand: {},
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    { square: "8i", age: 0 },
    { square: "5f", age: 2 },
    { square: "9i", age: 3 },
    { square: "8h", age: 4 },
    { square: "8g", age: 7 },
    { square: "4b", age: 8 },
  ],
};

test("v29 orders the public replay king escape away from the rejected ray square", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  const choice = chooseMove(state, { profile, seed: "fixture:31", recentMoves, pastFoulMoves: [] });
  assert.equal(choice.usi, "5i4h");
  assert.notEqual(choice.usi, "5i4i");
  assert.equal(choice.features.kingMove, 1);
});
