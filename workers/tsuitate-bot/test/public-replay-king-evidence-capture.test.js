import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2i", "N"], ["3g", "P"],
  ["3i", "S"], ["4e", "G"], ["4g", "P"], ["4i", "R"], ["5b", "G"],
  ["5e", "P"], ["6e", "S"], ["6g", "P"], ["6i", "K"], ["7g", "P"],
  ["8i", "N"], ["9g", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

/**
 * Own-view only, reconstructed from a finished public replay at ply 53. The
 * sente king is checked and the piece that was on 6h disappeared with the
 * opponent's immediately preceding move, so 6h is age-1 capture evidence. v21
 * probed the lower-exposure blind escape 6i5i first; v22 first tries the king
 * capture on the freshest evidence square. The fixture supplies only the public
 * own-view evidence available at the start of the turn, not the hidden checker
 * or any later foul.
 */
const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 53,
  pieces,
  hand: { B: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 4,
  knownEnemies: [
    { square: "6h", age: 1 },
    { square: "8h", age: 4 },
    { square: "4c", age: 4 },
    { square: "5f", age: 5 },
    { square: "5c", age: 16 },
    { square: "4b", age: 18 },
    { square: "8g", age: 22 },
  ],
};

test("v22 probes a fresh-evidence king capture before blind king escapes", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v23");
  const choice = chooseMove(state, { profile, seed: "fixture:53" });
  assert.equal(choice.usi, "6i6h");
  assert.equal(choice.features.kingMove, 1);
});

test("v22 does not use older capture evidence to order king escapes", () => {
  const older = {
    ...state,
    knownEnemies: state.knownEnemies.map((item) => (
      item.square === "6h" ? { ...item, age: 2 } : item
    )),
  };
  const choice = chooseMove(older, { profile, seed: "fixture:53" });
  assert.equal(choice.usi, "6i5i");
  assert.equal(choice.features.kingMove, 1);
});
