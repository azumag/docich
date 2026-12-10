import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view only: a gote king on 6a, a pawn on 3c and a gold in hand while in
 * check. 3c3d travels the king's diagonal and can block; G*5a can only block.
 * v14 chose the gold drop first; v15 prefers the non-king move.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 42,
  pieces: [{ square: "6a", role: "K" }, { square: "3c", role: "P" }],
  hand: { G: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [],
};

test("v19 prefers a non-king move over a drop in the check response pool", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v23");
  const choice = chooseMove(state, { profile, seed: "fixture:42" });
  assert.equal(choice.usi, "3c3d");
  assert.equal(choice.features.kingMove, 0);
  // Hypothesis coverage can prefer a king escape over a blind drop once the
  // non-king move has been rejected. The drop is still deferred, not forbidden:
  // it returns when the visible king escapes are excluded as well.
  const retry = chooseMove(state, {
    profile,
    seed: "fixture:42",
    forbiddenMoves: [choice.usi],
    foulMoves: [choice.usi],
  });
  assert.equal(retry.usi, "6a5b");
  assert.equal(retry.features.kingMove, 1);
  const kingEscapes = ["6a7a", "6a5a", "6a7b", "6a6b", "6a5b"];
  const excluded = [choice.usi, ...kingEscapes];
  const fallback = chooseMove(state, {
    profile,
    seed: "fixture:42",
    forbiddenMoves: excluded,
    foulMoves: excluded,
  });
  assert.equal(fallback.usi, "G*5a");
  assert.equal(fallback.features.kingMove, 0);
});
