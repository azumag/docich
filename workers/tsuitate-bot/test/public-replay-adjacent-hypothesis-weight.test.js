import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2i", "K"], ["3c", "+N"], ["3g", "S"],
  ["4i", "P"], ["5b", "G"], ["5c", "P"], ["5e", "G"], ["5i", "S"],
  ["6i", "P"], ["7g", "P"], ["8g", "P"], ["8h", "B"], ["8i", "N"],
  ["9f", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 93. The
 * sente king on 2i is in check and only one attempt remains after the first
 * king probe 2i3i was rejected. v19 still ordered the lance retreat 1i1h
 * ahead of the close silver response and exhausted the foul budget. v20 gives
 * adjacent single-checker hypotheses more weight and drops distant hypothesis
 * noise, so the silver move 3g2h is tried first. The only foul supplied here
 * is the already observed rejection; no future foul or hidden piece is used.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 93,
  pieces,
  hand: { P: 1, B: 1, N: 1, S: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "7c", age: 7 }, { square: "2g", age: 9 },
    { square: "4g", age: 11 }, { square: "5h", age: 18 },
    { square: "6f", age: 21 }, { square: "5f", age: 33 },
  ],
};

test("v20 orders the final close response by adjacent checker hypotheses", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v24");
  const choice = chooseMove(state, {
    profile,
    seed: "fixture:93",
    forbiddenMoves: ["2i3i"],
    foulMoves: ["2i3i"],
  });
  assert.equal(choice.usi, "3g2h");
  assert.notEqual(choice.usi, "1i1h");
  assert.equal(choice.features.kingMove, 0);
});
