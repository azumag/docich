import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2i", "N"], ["3g", "P"], ["4a", "+P"],
  ["4f", "S"], ["4i", "K"], ["5e", "P"], ["5g", "S"], ["6f", "G"],
  ["6g", "P"], ["7g", "P"], ["8g", "P"], ["8h", "B"], ["8i", "N"],
  ["9f", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 59. The
 * sente king is in check. v22 first probes 4i3i; after that king probe is
 * rejected, it continues with another blind king probe 4i5i and spends five
 * fouls before the accepted silver move. v23 uses only that already observed
 * same-turn foul to re-weight checker hypotheses: a checker consistent with
 * attacking the failed destination becomes more likely, inconsistent ones less
 * likely, and the next choice is the accepted 5g4h. No hidden piece and no
 * later foul is supplied.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 59,
  pieces,
  hand: { P: 3 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 10,
  knownEnemies: [
    { square: "4c", age: 3 },
    { square: "5c", age: 8 },
    { square: "2g", age: 13 },
    { square: "6b", age: 23 },
  ],
};

test("v23 uses a failed king probe as soft checker-hypothesis evidence", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v23");
  const first = chooseMove(state, { profile, seed: "fixture:59" });
  assert.equal(first.usi, "4i3i");
  const second = chooseMove({ ...state, attemptBudget: 9 }, {
    profile,
    seed: "fixture:59",
    forbiddenMoves: ["4i3i"],
    foulMoves: ["4i3i"],
  });
  assert.equal(second.usi, "5g4h");
  assert.equal(second.features.kingMove, 0);
});

test("v23 does not use non-king fouls as king-probe hypothesis evidence", () => {
  const second = chooseMove({ ...state, attemptBudget: 9 }, {
    profile,
    seed: "fixture:59",
    forbiddenMoves: ["4i3i"],
    foulMoves: ["5g4h"],
  });
  assert.notEqual(second.usi, "5g4h");
});
