import assert from "node:assert/strict";
import { test } from "node:test";
import { BRAIN_VERSION, LINEAR_PROFILE, chooseMove } from "../src/brain/index.js";

const profile = { ...LINEAR_PROFILE, exploration: 0 };
const pieces = [
  ["1g", "P"], ["1i", "L"], ["2g", "P"], ["2i", "N"], ["3g", "P"],
  ["3i", "S"], ["4f", "P"], ["5a", "+P"], ["5b", "+N"], ["5c", "G"],
  ["5f", "P"], ["5i", "R"], ["6c", "+P"], ["7g", "P"], ["7h", "K"],
  ["8g", "P"], ["8h", "B"], ["8i", "N"], ["9g", "P"], ["9i", "L"],
].map(([square, role]) => ({ square, role }));

const state = {
  ruleset: "tsuitate-9x9",
  color: "b",
  turn: "b",
  moveNumber: 87,
  pieces,
  hand: { P: 1, R: 1, S: 1 },
  inCheck: true,
  opponentInCheck: false,
  attemptBudget: 4,
  knownEnemies: [
    { square: "6h", age: 2 },
    { square: "4g", age: 6 },
    { square: "5e", age: 10 },
    { square: "5h", age: 19 },
    { square: "6g", age: 22 },
    { square: "4d", age: 27 },
    { square: "6e", age: 29 },
  ],
};

function choose(attemptBudget, foulMoves) {
  return chooseMove({ ...state, attemptBudget }, {
    profile,
    seed: "fixture:87",
    forbiddenMoves: [...foulMoves],
    foulMoves,
  });
}

test("v35/v42 blends checker-hypothesis risk with adaptive low-budget responses", () => {
  assert.equal(BRAIN_VERSION, "tsuitate-brain-v47");
  assert.equal(choose(4, []).usi, "7h7i");
  assert.equal(choose(3, ["7h7i"]).usi, "7h6i");
  assert.equal(choose(3, ["7h7i"]).features.kingMove, 1);
  assert.equal(choose(2, ["7h7i", "7h6i"]).usi, "7h6h");
});

test("v24 uses only same-turn fouls already observed before the choice", () => {
  const withoutFeedback = choose(4, []);
  assert.equal(withoutFeedback.usi, "7h7i");
  assert.notEqual(withoutFeedback.usi, "7h6h");
});
