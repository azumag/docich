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
 * the next attempt on another king probe. v26 keeps the same first probe, but
 * once it fails and two attempts remain, the checker-hypothesis responses join
 * the candidate pool. The next choice is the non-king bishop response 8h7i.
 * No hidden piece, future foul, or terminal result is supplied.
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

test("v26 admits hypothesis responses after a failed king probe at budget two", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v34");
  const first = chooseMove(state, { profile, seed: "fixture:75" });
  assert.equal(first.usi, "7h8i");
  const second = chooseMove({ ...state, attemptBudget: 2 }, {
    profile,
    seed: "fixture:75",
    forbiddenMoves: ["7h8i"],
    foulMoves: ["7h8i"],
  });
  assert.equal(second.usi, "8h7i");
  assert.equal(second.features.kingMove, 0);
});

test("v26 does not admit the low-budget response pool before a king probe fails", () => {
  const second = chooseMove({ ...state, attemptBudget: 2 }, {
    profile,
    seed: "fixture:75",
    forbiddenMoves: ["7h8i"],
    foulMoves: [],
  });
  assert.notEqual(second.usi, "8h7i");
  assert.equal(second.features.kingMove, 1);
});
