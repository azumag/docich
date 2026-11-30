import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };

/**
 * Own-view only: a gote king on 5a, a bishop on 3c and a silver on 5c. v15
 * retried the blocked long promotion 3c7g+ with 3c8h+ (the real game repeated
 * this for 10 fouls); v16 paid an extra penalty per unseen square beyond the
 * first. v18 raises that penalty, so the long ray is already below the short
 * safe 5c5d before any foul feedback.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "w",
  turn: "w",
  moveNumber: 30,
  pieces: [{ square: "5a", role: "K" }, { square: "3c", role: "B" }, { square: "5c", role: "S" }],
  hand: {},
  inCheck: false,
  opponentInCheck: false,
  attemptBudget: 9,
  knownEnemies: [],
};

test("v18 stops retrying a blocked long ray after a foul", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v18");
  const retry = chooseMove(state, {
    profile,
    seed: "fixture:30",
    forbiddenMoves: ["3c7g+"],
    foulMoves: ["3c7g+"],
  });
  assert.equal(retry.usi, "5c5d");
  assert.notEqual(retry.usi, "3c8h+");
  // v18 orders the long ray below the safe move even on the first attempt.
  const first = chooseMove(state, { profile, seed: "fixture:30" });
  assert.equal(first.usi, "5c5d");
});
