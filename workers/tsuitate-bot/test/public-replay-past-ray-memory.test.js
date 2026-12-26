import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Reduced own-view shape distilled from the public replay memory regression.
 * The white bishop ray 3e1g+ crosses exactly one unknown square, so v29's
 * stronger deep-path penalty does not already reorder it. The promoted pawn on
 * 4f blocks the symmetric 3e5g+ ray and makes 3e1g+ the unique first probe.
 * A pawn drop is close enough in score that the soft one-point memory penalty
 * reorders the ray once one confirmed past foul is recorded. v29 gated that
 * memory on two past fouls and only for paths with unknown squares; v39 uses
 * the first occurrence for every non-king non-drop move outside check. v34
 * orders the reordering drop toward the home side.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 10,
  pieces: [
    { square: "5a", role: "K" },
    { square: "3e", role: "B" },
    { square: "4f", role: "+P" },
  ],
  hand: { P: 1 },
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 8,
  knownEnemies: [],
};

test("v39 uses the first past foul for cross-turn ray memory", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const first = chooseMove(state, { profile, seed: "fixture:memory", pastFoulMoves: [] });
  assert.equal(first.usi, "3e1g+");
  const one = chooseMove(state, { profile, seed: "fixture:memory", pastFoulMoves: ["3e1g+"] });
  assert.equal(one.usi, "P*4a");
  assert.notEqual(one.usi.replace(/\+$/, ""), "3e1g");
  const two = chooseMove(state, { profile, seed: "fixture:memory", pastFoulMoves: ["3e1g+", "3e1g+"] });
  assert.equal(two.usi, "P*4a");
});

test("v36 uses one past occupied-drop foul as cross-turn ordering evidence", () => {
  const dropState = {
    ruleset: "tsuitate-9x9",
    color: "b",
    turn: "b",
    moveNumber: 10,
    pieces: [{ square: "5i", role: "K" }],
    hand: { P: 1 },
    inCheck: false,
    opponentInCheck: false,
    attemptBudget: 8,
    knownEnemies: [],
  };
  const first = chooseMove(dropState, { profile, seed: "fixture:drop-memory", pastFoulMoves: [] });
  assert.equal(first.usi, "P*4i");
  const second = chooseMove(dropState, { profile, seed: "fixture:drop-memory", pastFoulMoves: ["P*4i"] });
  assert.equal(second.usi, "P*6i");
  assert.notEqual(second.usi, first.usi);
});
