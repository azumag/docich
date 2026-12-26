import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2h", "S"], ["2i", "N"],
  ["3g", "P"], ["3h", "K"], ["5a", "+P"], ["5c", "+R"], ["5i", "P"],
  ["6a", "+P"], ["6g", "R"], ["7g", "P"], ["8g", "P"], ["8h", "B"],
  ["8i", "N"], ["9g", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 81,
  pieces,
  hand: { P: 2, B: 1, S: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 1,
  knownEnemies: [
    { square: "4h", age: 0 },
    { square: "4g", age: 7 },
    { square: "5g", age: 10 },
    { square: "5f", age: 10 },
    { square: "5e", age: 14 },
    { square: "6f", age: 17 },
    { square: "5h", age: 30 },
  ],
};

test("v30 replaces a coverageless final close response with the evidence-backed king capture", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v48");
  const choice = chooseMove(state, { profile, seed: "fixture:81", recentMoves: [], pastFoulMoves: [] });
  assert.equal(choice.usi, "3h4h");
  assert.notEqual(choice.usi, "2g2f");
  assert.equal(choice.features.kingMove, 1);
});
