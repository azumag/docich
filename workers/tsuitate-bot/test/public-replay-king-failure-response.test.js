import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2i", "N"], ["3g", "P"],
  ["3i", "N"], ["4g", "P"], ["5d", "G"], ["5h", "P"], ["6g", "S"],
  ["6i", "P"], ["7h", "K"], ["8g", "P"], ["8h", "B"], ["9g", "P"],
  ["9i", "L"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 75. The
 * sente king is in check with three attempts remaining. v25 first probes the
 * king move 7h8i; after only that same-turn foul is observed, v25 still spends
 * the next attempt on another king probe. v26 admitted checker-hypothesis
 * responses only after that king probe failed with two attempts left. v35
 * admits the close high-coverage response pool as soon as three attempts
 * remain, so the first choice here is the non-king bishop response 8h7g. v36
 * keeps that response pool available with two attempts, before any king probe
 * has failed. No hidden piece, future foul, or terminal result is supplied.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 75,
  pieces,
  hand: { P: 3 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 3,
  knownEnemies: [
    { square: "4h", age: 2 },
    { square: "4e", age: 3 },
    { square: "5b", age: 9 },
    { square: "6e", age: 12 },
    { square: "5c", age: 13 },
    { square: "5e", age: 16 },
    { square: "7g", age: 22 },
  ],
};

test("v35 uses close hypothesis responses in the three-attempt and post-failure pools", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v36");
  const first = chooseMove(state, { profile, seed: "fixture:75" });
  assert.equal(first.usi, "8h7g");
  assert.equal(first.features.kingMove, 0);
  const second = chooseMove({ ...state, attemptBudget: 2 }, {
    profile,
    seed: "fixture:75",
    forbiddenMoves: ["7h8i"],
    foulMoves: ["7h8i"],
  });
  assert.equal(second.usi, "8h7i");
  assert.equal(second.features.kingMove, 0);
});

test("v36 uses close hypothesis responses at two attempts before a king probe fails", () => {
  const second = chooseMove({ ...state, attemptBudget: 2 }, {
    profile,
    seed: "fixture:75",
    forbiddenMoves: ["7h8i"],
    foulMoves: [],
  });
  assert.equal(second.usi, "8h7g");
  assert.equal(second.features.kingMove, 0);
});
