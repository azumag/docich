import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view only: a gote king on 6a, a pawn on 3c and a gold in hand while in
 * check. The distant pawn response has no adjacent single-checker coverage, so
 * v30 first uses the final attempt on a king response. Once the king responses
 * are unavailable, the non-king move still precedes the drop.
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

test("v30 uses king responses before a coverageless final move, but not before drops", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v30");
  const choice = chooseMove(state, { profile, seed: "fixture:42" });
  assert.equal(choice.usi, "6a5b");
  assert.equal(choice.features.kingMove, 1);
  const kingEscapes = ["6a5b", "6a5a", "6a6b", "6a7b", "6a7a"];
  const blocked = chooseMove(state, {
    profile,
    seed: "fixture:42",
    forbiddenMoves: kingEscapes,
    foulMoves: kingEscapes,
  });
  assert.equal(blocked.usi, "3c3d");
  assert.equal(blocked.features.kingMove, 0);
  const fallback = chooseMove(state, {
    profile,
    seed: "fixture:42",
    forbiddenMoves: [...kingEscapes, "3c3d"],
    foulMoves: [...kingEscapes, "3c3d"],
  });
  assert.equal(fallback.usi, "G*5a");
  assert.equal(fallback.features.drop, 1);
});
