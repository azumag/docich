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
 * sente king is in check. v35 admitted the close high-coverage response pool
 * once three attempts remained. v37 keeps that three-attempt behavior, but at
 * two attempts it compares the best visible king escape's exposure plus active
 * checker-hypothesis risk before spending an attempt on a speculative response.
 * In this fixture that risk is low, so the two-attempt pool probes king moves;
 * the final-attempt response fallback is unchanged. No hidden piece, future
 * foul, or terminal result is supplied.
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

test("v37 keeps close hypothesis responses in the three-attempt pool", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const first = chooseMove(state, { profile, seed: "fixture:75" });
  assert.equal(first.usi, "8h7g");
  assert.equal(first.features.kingMove, 0);
});

test("v37 gates two-attempt hypothesis probes by visible king risk", () => {
  const first = chooseMove({ ...state, attemptBudget: 2 }, {
    profile,
    seed: "fixture:75",
    forbiddenMoves: [],
    foulMoves: [],
  });
  assert.equal(first.usi, "7h8i");
  assert.equal(first.features.kingMove, 1);
  const second = chooseMove({ ...state, attemptBudget: 2 }, {
    profile,
    seed: "fixture:75",
    forbiddenMoves: ["7h8i"],
    foulMoves: ["7h8i"],
  });
  assert.equal(second.usi, "7h7i");
  assert.equal(second.features.kingMove, 1);
});

test("v37 keeps the final-attempt non-king response fallback", () => {
  const final = chooseMove({ ...state, attemptBudget: 1 }, {
    profile,
    seed: "fixture:75",
    forbiddenMoves: ["7h8i"],
    foulMoves: ["7h8i"],
  });
  assert.equal(final.usi, "8h7i");
  assert.equal(final.features.kingMove, 0);
});
